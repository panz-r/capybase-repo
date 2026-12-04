"""What the pre-continue stash takes away comes back after the continue.

``git rebase --continue`` refuses a worktree that is dirty beyond the
staged resolution, so the orchestrator stashes every other unstaged file
before it continues. Those files are not only what a build regenerated: the
eval patches tracked sources so that an old tree compiles with the current
toolchain, and leaves the patches unstaged. The stash used to be the end of
it, so the scoring build and the pristine baseline ran on a tree without
them, and a case whose session had built read ERA_DEAD.

The stash helpers keep what the files held and write it back once the
continue has run. These tests drive them on a synthetic repository stopped
on a rebase conflict, the shape the run loop sees.
"""
from __future__ import annotations

import inspect
import os
import subprocess
from pathlib import Path

from capybase.git_backend import GitBackend, GitResult
from capybase.orchestrator import Orchestrator

_ID = ("-c", "user.name=test", "-c", "user.email=test@example.invalid",
      "-c", "commit.gpgsign=false")
_ENV = {"GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
        "GIT_EDITOR": ":true", "EDITOR": ":true"}


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    p = subprocess.run(["git", "-C", str(repo), *_ID, *args], capture_output=True,
                       text=True, input="", env={**os.environ, **_ENV})
    if check:
        assert p.returncode == 0, f"git {' '.join(args)}: {p.stderr}"
    return p


def _stopped_on_a_conflict(tmp_path: Path) -> Path:
    """A repository stopped on a rebase conflict (see _at_topic)."""
    repo = _at_topic(tmp_path)
    _rebase_onto_main(repo)
    return repo


def _at_topic(tmp_path: Path) -> Path:
    """A repository on branch ``topic``, about to be rebased onto ``main``:
    the two changed the same line of src/gen.c. Tracked beside it:
    include/gen.h, the symlink include/alias.h (to gen.h) and
    include/extra.h, all clean."""
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "include").mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "src/gen.c").write_text("int base;\n")
    (repo / "include/gen.h").write_text("int a;\n")
    (repo / "include/alias.h").symlink_to("gen.h")
    (repo / "include/extra.h").write_text("int extra;\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "checkout", "-q", "-b", "topic")
    (repo / "src/gen.c").write_text("int topic;\n")
    _git(repo, "commit", "-q", "-am", "topic")
    _git(repo, "checkout", "-q", "main")
    (repo / "src/gen.c").write_text("int main_side;\n")
    _git(repo, "commit", "-q", "-am", "main")
    _git(repo, "checkout", "-q", "topic")
    return repo


def _rebase_onto_main(repo: Path) -> None:
    stopped = _git(repo, "rebase", "main", check=False)
    assert stopped.returncode != 0, "the rebase should stop on the conflict"


def _stage_resolution(orch: Orchestrator) -> None:
    """The step's resolution, staged — as the run loop has it when it
    stashes: git cannot write the index over unmerged entries."""
    (orch.git.repo / "src/gen.c").write_text("int topic;\n")
    _git(Path(orch.git.repo), "add", "src/gen.c")


def _continue(orch: Orchestrator) -> None:
    cont, _ = orch.git.continue_rebase_seeded("capybase: test continuation")
    assert cont.ok, cont.stderr


class _Journal:
    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def emit(self, event, payload=None, **_fields):
        self.events.append((event, dict(payload or {})))


def _orchestrator(repo: Path) -> Orchestrator:
    orch = Orchestrator.__new__(Orchestrator)
    orch.git = GitBackend(repo)
    orch.journal = _Journal()
    orch.step = 1
    return orch


def _events(orch: Orchestrator, name: str) -> list[dict]:
    return [payload for event, payload in orch.journal.events if event == name]


def test_the_stashed_patch_is_back_after_the_continue(tmp_path):
    """The defect's shape: a tracked header carries an unstaged patch the
    tree needs. The stash takes it so the continue can run; once the
    continue has run the patch is back, as an unstaged modification, and
    the stash entry made for it is gone."""
    repo = _stopped_on_a_conflict(tmp_path)
    orch = _orchestrator(repo)
    _stage_resolution(orch)
    header = repo / "include" / "gen.h"
    patched = "int a;\n#include <stddef.h>\n"
    header.write_text(patched)
    assert orch.git.dirty_tracked_files() == ["include/gen.h"]

    aside = orch._stash_dirty_for_continue(
        ["include/gen.h"], orch._shadow_emit, "continue_stash")
    assert aside is not None
    assert header.read_text() == "int a;\n"       # taken away for the continue
    assert orch.git.dirty_tracked_files() == []
    assert "stash@{0}" in _git(repo, "stash", "list").stdout
    (event,) = _events(orch, "continue_stash")
    assert event["files"] == ["include/gen.h"] and event["ok"] is True

    _continue(orch)
    orch._return_after_continue(aside, orch._shadow_emit, "continue_unstash")

    assert header.read_text() == patched          # what the session built with
    assert orch.git.dirty_tracked_files() == ["include/gen.h"]   # unstaged again
    assert _git(repo, "diff", "--cached", "--name-only").stdout == ""   # unstaged
    assert _git(repo, "stash", "list").stdout == ""       # our entry is dropped
    (event,) = _events(orch, "continue_unstash")
    assert event["files"] == ["include/gen.h"]
    assert event["restored"] == 1 and event["of"] == 1
    assert event["stash_dropped"] is True


def test_nothing_to_save_is_nothing_to_return(tmp_path):
    """git answers 0 for a push that has nothing to save and makes no
    entry. That is not a stash: nothing is returned, and nothing is
    written over the tree afterwards."""
    repo = _stopped_on_a_conflict(tmp_path)
    orch = _orchestrator(repo)
    _stage_resolution(orch)
    aside = orch._stash_dirty_for_continue(
        ["include/gen.h"], orch._shadow_emit, "continue_stash")
    assert aside is None
    (event,) = _events(orch, "continue_stash")
    assert event["ok"] is True and event["returncode"] == 0
    assert _git(repo, "stash", "list").stdout == ""
    orch._return_after_continue(None, orch._shadow_emit, "continue_unstash")
    assert _events(orch, "continue_unstash") == []


def test_a_push_that_did_not_take_leaves_the_tree_alone(tmp_path):
    """A push that fails (a locked index, say) took nothing away: None is
    returned even though the file was read, and the refusal is journaled."""
    repo = _stopped_on_a_conflict(tmp_path)
    orch = _orchestrator(repo)
    _stage_resolution(orch)
    header = repo / "include" / "gen.h"
    patched = "int a;\n#include <stddef.h>\n"
    header.write_text(patched)
    orch.git.stash_files = lambda files: GitResult(
        ok=False, returncode=128, stdout="",
        stderr="fatal: unable to create 'index.lock': File exists")
    aside = orch._stash_dirty_for_continue(
        ["include/gen.h"], orch._shadow_emit, "continue_stash")
    assert aside is None
    assert header.read_text() == patched
    (event,) = _events(orch, "continue_stash")
    assert event["ok"] is False and event["returncode"] == 128


def test_an_older_stash_is_never_dropped(tmp_path):
    """A stash that was there before this run belongs to whoever made it.
    Only the entry this push made is dropped after the return."""
    repo = _at_topic(tmp_path)
    header = repo / "include" / "gen.h"
    header.write_text("int a;\n/* set aside by someone */\n")
    _git(repo, "stash", "push", "-m", "an older entry", "--", "include/gen.h")
    older = _git(repo, "rev-parse", "refs/stash").stdout.strip()
    _rebase_onto_main(repo)
    orch = _orchestrator(repo)
    _stage_resolution(orch)

    patched = "int a;\n#include <stddef.h>\n"
    header.write_text(patched)
    aside = orch._stash_dirty_for_continue(
        ["include/gen.h"], orch._shadow_emit, "continue_stash")
    assert aside is not None and aside.entry != older
    _continue(orch)
    orch._return_after_continue(aside, orch._shadow_emit, "continue_unstash")

    assert header.read_text() == patched
    assert _git(repo, "rev-parse", "refs/stash").stdout.strip() == older
    assert "an older entry" in _git(repo, "stash", "list").stdout


def test_a_modified_symlink_comes_back_as_a_symlink(tmp_path):
    """A tracked symlink is dirty when its target changed. It is kept as
    its target and written back as a link, never as a copy of what it
    points to."""
    repo = _stopped_on_a_conflict(tmp_path)
    orch = _orchestrator(repo)
    _stage_resolution(orch)
    link = repo / "include" / "alias.h"
    link.unlink()
    link.symlink_to("extra.h")
    assert "include/alias.h" in orch.git.dirty_tracked_files()

    aside = orch._stash_dirty_for_continue(
        ["include/alias.h"], orch._shadow_emit, "continue_stash")
    assert aside is not None
    assert link.is_symlink() and str(link.readlink()) == "gen.h"
    _continue(orch)
    orch._return_after_continue(aside, orch._shadow_emit, "continue_unstash")

    assert link.is_symlink(), "the link came back as a link"
    assert str(link.readlink()) == "extra.h"
    assert _git(repo, "stash", "list").stdout == ""


def test_a_file_that_cannot_be_read_keeps_the_stash_entry(tmp_path, monkeypatch):
    """A tracked file whose bytes cannot be read (e.g. PermissionError) is
    omitted from kept. The stash entry holds it and is kept, and the event
    says that not every file is back."""
    import capybase.continue_stash as _cs

    repo = _stopped_on_a_conflict(tmp_path)
    orch = _orchestrator(repo)
    _stage_resolution(orch)
    header = repo / "include" / "gen.h"
    extra = repo / "include" / "extra.h"
    patched = "int a;\n#include <stddef.h>\n"
    header.write_text(patched)
    extra.write_text("int b = 2;\n")
    dirty = orch.git.dirty_tracked_files()
    assert {"include/gen.h", "include/extra.h"} <= set(dirty)

    real_held = _cs.held
    monkeypatch.setattr(
        _cs, "held",
        lambda p: None if p == extra else real_held(p),
    )

    aside = orch._stash_dirty_for_continue(
        ["include/gen.h", "include/extra.h"], orch._shadow_emit, "continue_stash")
    assert aside is not None
    assert list(aside.kept) == ["include/gen.h"]
    _continue(orch)
    orch._return_after_continue(aside, orch._shadow_emit, "continue_unstash")

    assert header.read_text() == patched
    assert "stash@{0}" in _git(repo, "stash", "list").stdout   # kept: not all is back
    (event,) = _events(orch, "continue_unstash")
    assert (event["restored"], event["of"], event["stash_dropped"]) == (1, 2, False)


def test_a_file_the_continue_itself_changed_is_left_alone(tmp_path):
    """A later commit of the series may touch a stashed file while the
    rebase continues. Its old content on the new commit's place would be a
    tree of two versions: the file is left as the continue left it, and
    the stash entry stays for it."""
    repo = _stopped_on_a_conflict(tmp_path)
    orch = _orchestrator(repo)
    _stage_resolution(orch)
    header = repo / "include" / "gen.h"
    header.write_text("int a;\n#include <stddef.h>\n")
    aside = orch._stash_dirty_for_continue(
        ["include/gen.h"], orch._shadow_emit, "continue_stash")
    assert aside is not None
    _continue(orch)
    moved = "int a;\n/* a later commit's own change */\n"
    header.write_text(moved)             # what the continue brought
    orch._return_after_continue(aside, orch._shadow_emit, "continue_unstash")
    assert header.read_text() == moved   # not overwritten with the old content
    assert "stash@{0}" in _git(repo, "stash", "list").stdout
    (event,) = _events(orch, "continue_unstash")
    assert (event["restored"], event["skipped"], event["of"],
            event["stash_dropped"]) == (0, 1, 1, False)


def test_a_permission_bit_comes_back_too(tmp_path):
    """A change can be the executable bit alone — a prepare making a
    tracked script runnable (git tracks that bit and no other). It is
    dirty to git, the stash takes it, and it comes back with the file."""
    repo = _stopped_on_a_conflict(tmp_path)
    orch = _orchestrator(repo)
    _stage_resolution(orch)
    script = repo / "include" / "gen.h"
    committed = script.stat().st_mode & 0o777
    assert not committed & 0o111
    script.chmod(0o755)
    assert orch.git.dirty_tracked_files() == ["include/gen.h"]
    aside = orch._stash_dirty_for_continue(
        ["include/gen.h"], orch._shadow_emit, "continue_stash")
    assert aside is not None
    assert script.stat().st_mode & 0o777 == committed     # taken away
    _continue(orch)
    orch._return_after_continue(aside, orch._shadow_emit, "continue_unstash")
    assert script.stat().st_mode & 0o111
    assert orch.git.dirty_tracked_files() == ["include/gen.h"]
    assert _git(repo, "stash", "list").stdout == ""


def test_an_extra_field_rides_the_stash_event(tmp_path):
    """The plan-rescue landing names its commit in the same event."""
    repo = _stopped_on_a_conflict(tmp_path)
    orch = _orchestrator(repo)
    _stage_resolution(orch)
    (repo / "include" / "gen.h").write_text("int a;\n#include <stddef.h>\n")
    aside = orch._stash_dirty_for_continue(
        ["include/gen.h"], orch._shadow_emit, "plan_rescue_stash",
        {"commit": "abc123"})
    assert aside is not None
    (event,) = _events(orch, "plan_rescue_stash")
    assert event["commit"] == "abc123" and event["ok"] is True


def test_both_stash_sites_return_what_they_stash():
    """WIRING: each site that stashes before a continue returns it after
    the continue call, and no site pushes a stash on its own."""
    run_loop = inspect.getsource(Orchestrator._run_inner)
    assert "self._continue_stash_files(" in run_loop     # the exclusion law stays
    assert run_loop.count("self._stash_dirty_for_continue(") == 1
    assert run_loop.index("continue_rebase_seeded(") < run_loop.index(
        "self._return_after_continue(")
    rescue = inspect.getsource(Orchestrator._plan_rescue_attempt)
    assert rescue.count("self._stash_dirty_for_continue(") == 1
    assert rescue.index("continue_rebase_seeded(") < rescue.index(
        "self._return_after_continue(")
    for src in (run_loop, rescue):
        assert "git.stash_files(" not in src


def test_an_unstaged_deletion_is_reapplied_and_stash_dropped(tmp_path):
    """An unstaged deletion of a tracked file is kept as ('absent', b'', 0);
    after the continue, the re-created file is unlinked again and the stash
    entry is dropped when all stashed files return cleanly."""
    repo = _stopped_on_a_conflict(tmp_path)
    orch = _orchestrator(repo)
    _stage_resolution(orch)
    victim = repo / "include" / "gen.h"
    victim.unlink()
    assert orch.git.dirty_tracked_files() == ["include/gen.h"]
    aside = orch._stash_dirty_for_continue(
        ["include/gen.h"], orch._shadow_emit, "continue_stash")
    assert aside is not None
    assert victim.exists()  # stash restored it to HEAD
    _continue(orch)
    orch._return_after_continue(aside, orch._shadow_emit, "continue_unstash")
    assert not victim.exists()  # deletion re-applied
    assert orch.git.dirty_tracked_files() == ["include/gen.h"]
    (ev,) = _events(orch, "continue_unstash")
    assert ev["restored"] == 1
    assert ev["skipped"] == 0
    assert ev["stash_dropped"] is True
    assert _git(repo, "stash", "list").stdout == ""


def test_the_stash_entry_is_named_once_it_exists(tmp_path):
    """The stash event goes out before the push moves the stash's tip, so
    it cannot name the entry. A session that dies between the stash and
    its return leaves the user's unstaged work in exactly that entry. The
    entry is journaled as soon as it exists: the stash's tip, and how
    many files went into it."""
    repo = _stopped_on_a_conflict(tmp_path)
    orch = _orchestrator(repo)
    _stage_resolution(orch)
    (repo / "include" / "gen.h").write_text("int a;\n#include <stddef.h>\n")
    aside = orch._stash_dirty_for_continue(
        ["include/gen.h"], orch._shadow_emit, "continue_stash")
    (event,) = _events(orch, "continue_stash_entry")
    tip = _git(repo, "rev-parse", "refs/stash").stdout.strip()
    assert event == {"entry": aside.entry, "of": 1}
    assert event["entry"] == tip


def test_no_entry_no_entry_event(tmp_path):
    """A push with nothing to save makes no entry, so none is named."""
    repo = _stopped_on_a_conflict(tmp_path)
    orch = _orchestrator(repo)
    _stage_resolution(orch)
    aside = orch._stash_dirty_for_continue(
        ["include/gen.h"], orch._shadow_emit, "continue_stash")
    assert aside is None
    assert _events(orch, "continue_stash_entry") == []


def test_both_stash_sites_give_the_stash_back_on_an_error_too():
    """WIRING: at each site the continue sits inside a try whose finally
    returns the stash. Before, the return came only on the clean path: a
    raising probe, a continue that raised or an interrupt inside it left
    the user's unstaged work inside a stash entry, unmentioned."""
    import ast
    import textwrap
    for name in ("_run_inner", "_plan_rescue_attempt"):
        src = textwrap.dedent(inspect.getsource(getattr(Orchestrator, name)))
        tree = ast.parse(src)

        def calls(attr):
            return [n for n in ast.walk(tree)
                    if isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Attribute)
                    and n.func.attr == attr]

        (stash,) = calls("_stash_dirty_for_continue")
        (cont,) = calls("continue_rebase_seeded")
        holders = [t for t in ast.walk(tree) if isinstance(t, ast.Try)
                   and t.lineno <= cont.lineno <= t.end_lineno]
        assert holders, f"{name}: the continue is not inside a try"
        guard = max(holders, key=lambda t: t.lineno)      # the innermost
        assert guard.finalbody, f"{name}: no finally returns the stash"
        returns = ast.unparse(
            ast.Module(body=guard.finalbody, type_ignores=[]))
        assert "self._return_after_continue(_aside" in returns, name
        # the stash is this try's: taken before the try opens
        assert stash.lineno < guard.lineno, name
