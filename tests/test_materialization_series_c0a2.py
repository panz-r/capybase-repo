"""C-0A2 (S30-78): ANCESTRY-PRESERVING MATERIALIZATION — the
first slice: the mode vocabulary (SERIES_CONTEXT |
LEGACY_FLATTENED), the anchor + repository-identity check (a
wrong repo / shallow clone / rewritten history / missing object
reads ANCHOR-NOT-USABLE — content-addressed shas resolve only in
the repository that has them), and the real-ancestry
materialization (alternates to the source objects; local refs
naming the REAL commits; `git rebase` reproducing the conflict
through the real history) — with the fallback EXPLICIT AND
REASONED at every gate, never silent."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

import pytest

from capybase.materialization import (
    LEGACY_FLATTENED,
    SERIES_CONTEXT,
    materialize_series_context,
    verify_anchor,
)


def _git(repo, *a, **kw):
    kw.setdefault("check", True)
    return subprocess.run(["git", "-C", str(repo), *a],
                          capture_output=True, text=True, **kw)


def _source(tmp_path, conflict=True):
    """A source repository whose history carries a real merge:
    base(v0) -> upstream(v1); base -> topic(v2a, v2b); the merge
    on topic resolves the conflict (or not, per `conflict`)."""
    repo = Path(tempfile.mkdtemp(prefix="c0a2-src-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")

    def commit(msg, text):
        (repo / "a.py").write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("base", "def foo():\n    return 0\n")
    _git(repo, "checkout", "-q", "-b", "upstream")
    commit("u1", "def foo():\n    return 1\n")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    commit("t1", "def foo():\n    return 20\n")
    commit("t2", "def foo():\n    return 21\n")
    m = _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "merge", "--no-edit", "upstream", check=False)
    merge_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    if conflict and m.returncode != 0:
        # resolve the merge conflict to create the merge commit
        (repo / "a.py").write_text("def foo():\n    return 3\n")
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "merge resolved")
        merge_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    if not conflict:
        # a clean merge (different files): rebuild separately
        repo2 = Path(tempfile.mkdtemp(prefix="c0a2-clean-",
                                      dir=str(tmp_path)))
        _git(repo2, "init", "-q", "-b", "main")
        (repo2 / "a.py").write_text("x = 1\n")
        _git(repo2, "add", "-A")
        _git(repo2, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "base")
        _git(repo2, "checkout", "-q", "-b", "upstream")
        (repo2 / "b.py").write_text("y = 1\n")
        _git(repo2, "add", "-A")
        _git(repo2, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "u1")
        _git(repo2, "checkout", "-q", "main")
        _git(repo2, "checkout", "-q", "-b", "topic")
        (repo2 / "c.py").write_text("z = 1\n")
        _git(repo2, "add", "-A")
        _git(repo2, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "t1")
        _git(repo2, "-c", "user.email=t@t", "-c", "user.name=t",
             "merge", "--no-edit", "upstream")
        return repo2, _git(
            repo2, "rev-parse", "HEAD").stdout.strip()
    return repo, merge_sha


def _clean_series_source(tmp_path):
    """A source whose topic series touches the anchored path ONLY
    at the TIP (t1 edits an unrelated file) — the shape whose
    per-commit replay reproduces the case's OWN triple (the tip
    pick's parent still carries the merge-base's content at the
    path). The merge is made ON topic (the parent-order law's
    fixture convention)."""
    repo = Path(tempfile.mkdtemp(prefix="c0a2-cs-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")

    def commit(path, text, msg):
        (repo / path).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("a.py", "def foo():\n    return 0\n", "base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    commit("a.py", "def foo():\n    return 1\n", "u1")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    commit("other.py", "x = 1\n", "t1")
    commit("a.py", "def foo():\n    return 21\n", "t2")
    m = _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "merge", "--no-edit", "upstream", check=False)
    assert m.returncode != 0
    (repo / "a.py").write_text("def foo():\n    return 3\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "merge resolved")
    return repo, _git(repo, "rev-parse", "HEAD").stdout.strip()


def test_the_anchor_verifies_over_real_ancestry(tmp_path):
    """THE PARENT-ORDER LAW pinned: this fixture's merge was made
    ON THE TOPIC branch (topic tip = merge^1!) — the sides are
    assigned BY THE TEXTS, never positionally, and come out
    CORRECT despite the inverted parent order."""
    repo, merge_sha = _source(tmp_path)
    check = verify_anchor(
        repo, merge_sha, case_path="a.py",
        current_text="def foo():\n    return 1\n",
        replayed_text="def foo():\n    return 21\n")
    assert check.usable is True
    assert check.reason == "verified"
    assert check.topic_series_length == 2      # t1, t2 — the REAL
    #                                          # series
    assert check.upstream_sha == _git(
        repo, "rev-parse", "upstream").stdout.strip()
    # t2 = the merge's FIRST parent here (the merge was made ON
    # topic) — the branch itself has advanced to the merge
    assert check.topic_sha == _git(
        repo, "rev-parse", "topic^1").stdout.strip()


def test_a_wrong_repository_anchor_is_not_usable(tmp_path):
    """THE IDENTITY CHECK (RR47-19, RR46-86's docstring leg — retitled
    to the driven law): a merge_sha that does not resolve in THIS
    repository reads the same honest refusal whether the sha arrived
    from another repository, a shallow/partial clone, or a pruned
    object store — all three are "the object is absent" at this seat's
    check. The DRIVEN leg is the cross-repository shape (the canonical
    instance of the absent-object class); rewritten-history divergence
    is a DIFFERENT seat (the anchor resolves but the case's triple
    fails to reproduce — the fallback tests below)."""
    repo, merge_sha = _source(tmp_path)
    other = Path(tempfile.mkdtemp(prefix="c0a2-other-",
                                  dir=str(tmp_path)))
    _git(other, "init", "-q", "-b", "main")
    (other / "x.txt").write_text("x\n")
    _git(other, "add", "-A")
    _git(other, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "unrelated")
    check = verify_anchor(other, merge_sha, case_path="a.py",
                          current_text="c", replayed_text="r")
    assert check.usable is False
    assert "does not resolve" in check.reason


def test_a_non_merge_anchor_is_not_usable(tmp_path):
    repo, _ = _source(tmp_path)
    plain = _git(repo, "rev-parse", "main").stdout.strip()
    check = verify_anchor(repo, plain, case_path="a.py",
                          current_text="c", replayed_text="r")
    assert check.usable is False
    assert "both parents" in check.reason
    # and the empty anchor / missing path / indistinguishable texts
    assert verify_anchor(repo, "").usable is False
    assert "anchored path" in verify_anchor(repo, plain).reason
    assert "indistinguishable" in verify_anchor(
        repo, plain, case_path="a.py", current_text="x",
        replayed_text="x").reason


def test_series_context_materialization(tmp_path):
    """THE C-0A2 CORE: a series whose ONLY anchored-path change is
    the TIP commit materializes from the REAL ancestry — the rebase
    reproduces the case's own triple and stops AT THE TIP (the todo
    EMPTY: the consumer's `rebase --continue` replays nothing
    further), the mode reads SERIES_CONTEXT, and the series length
    is the REAL topic series (2), not the flattened 1."""
    repo, merge_sha = _clean_series_source(tmp_path)
    target = Path(tempfile.mkdtemp(prefix="c0a2-tgt-",
                                   dir=str(tmp_path))) / "r"
    result = materialize_series_context(
        repo, merge_sha, target, conflict_path="a.py",
        current_text="def foo():\n    return 1\n",
        replayed_text="def foo():\n    return 21\n")
    assert result.mode == SERIES_CONTEXT
    assert result.series_length == 2
    assert (target / ".git" / "rebase-merge").exists()
    on_disk = (target / "a.py").read_text()
    assert "<<<<<<<" in on_disk
    # the stopped conflict IS the case's triple: the sides on disk
    # are the case's own texts
    assert "return 1" in on_disk and "return 21" in on_disk
    # stopped AT THE TIP: the todo is empty (both picks done) and
    # REBASE_HEAD names the topic tip
    rm = target / ".git" / "rebase-merge"
    picks = [
        ln for ln in (
            (rm / "git-rebase-todo").read_text()
            + (rm / "done").read_text()).splitlines()
        if ln.startswith("pick")]
    assert len(picks) == 2
    todo_left = [ln for ln in (rm / "git-rebase-todo")
                 .read_text().splitlines()
                 if ln.startswith("pick")]
    assert todo_left == []
    rh = _git(target, "rev-parse", "--verify",
              "REBASE_HEAD^{commit}").stdout.strip()
    assert rh == result.anchor.topic_sha


def test_the_intermediate_path_change_falls_back(tmp_path):
    """THE CASE-EQUIVALENCE GATE: when an intermediate series
    commit NET-CHANGED the anchored path, the tip pick's 3-way base
    is NOT the case's base text — the stopped conflict would carry
    a different triple than the case's (here t1's v20, not the
    case's v21) — an explicit, reasoned fallback, never a silently
    wrong materialization."""
    repo, merge_sha = _source(tmp_path)   # t1 AND t2 touch a.py
    target = Path(tempfile.mkdtemp(prefix="c0a2-im-",
                                   dir=str(tmp_path))) / "r"
    result = materialize_series_context(
        repo, merge_sha, target, conflict_path="a.py",
        current_text="def foo():\n    return 1\n",
        replayed_text="def foo():\n    return 21\n")
    assert result.mode == LEGACY_FLATTENED
    assert "intermediate series commit changed the anchored path" \
        in result.reason


def test_the_clean_but_changed_intermediate_falls_back(tmp_path):
    """THE CONTENT GATE'S UNIQUE CATCH: an intermediate that changes
    the anchored path in a region upstream never touched replays
    CLEANLY (the rebase reaches the tip and stops there — the
    REBASE_HEAD gate passes), but the tip pick's 3-way base is the
    intermediate's text, not the case's. Only the CONTENT
    comparison refuses — proving the two gates catch disjoint
    shapes."""
    repo = Path(tempfile.mkdtemp(prefix="c0a2-cc-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")

    def commit(path, text, msg):
        (repo / path).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("a.py", "# header\ndef foo():\n    return 0\n", "base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    commit("a.py", "# header\ndef foo():\n    return 1\n", "u1")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    # t1 changes the header (a region upstream never touches —
    # replays cleanly); t2 is the case's change
    commit("a.py", "# header touched\ndef foo():\n    return 0\n",
           "t1")
    commit("a.py", "# header touched\ndef foo():\n    return 21\n",
           "t2")
    m = _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "merge", "--no-edit", "upstream", check=False)
    assert m.returncode != 0
    (repo / "a.py").write_text(
        "# header touched\ndef foo():\n    return 3\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "merge resolved")
    merge_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    target = Path(tempfile.mkdtemp(prefix="c0a2-cc-tgt-",
                                   dir=str(tmp_path))) / "r"
    result = materialize_series_context(
        repo, merge_sha, target, conflict_path="a.py",
        current_text="# header\ndef foo():\n    return 1\n",
        replayed_text="# header touched\ndef foo():\n    return 21\n")
    assert result.mode == LEGACY_FLATTENED
    assert "intermediate series commit changed the anchored path" \
        in result.reason


def test_the_touch_and_revert_series_falls_back_at_the_tip_gate(
        tmp_path):
    """THE REBASE_HEAD GATE'S UNIQUE CATCH: t1 changes the path and
    t2 reverts it — the tip's parent carries the BASE content again
    (the content gate passes), but the replay CONFLICTS at t1 (the
    reverted intermediate still fights upstream) and stops BEFORE
    the tip — the belt-and-braces refuses what the content gate
    cannot see."""
    repo = Path(tempfile.mkdtemp(prefix="c0a2-tr-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")

    def commit(path, text, msg):
        (repo / path).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("a.py", "def foo():\n    return 0\n", "base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    commit("a.py", "def foo():\n    return 1\n", "u1")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    commit("a.py", "def foo():\n    return 20\n", "t1")
    commit("a.py", "def foo():\n    return 0\n", "t2 revert")
    commit("a.py", "def foo():\n    return 21\n", "t3")
    m = _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "merge", "--no-edit", "upstream", check=False)
    assert m.returncode != 0
    (repo / "a.py").write_text("def foo():\n    return 3\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "merge resolved")
    merge_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    target = Path(tempfile.mkdtemp(prefix="c0a2-tr-tgt-",
                                   dir=str(tmp_path))) / "r"
    result = materialize_series_context(
        repo, merge_sha, target, conflict_path="a.py",
        current_text="def foo():\n    return 1\n",
        replayed_text="def foo():\n    return 21\n")
    assert result.mode == LEGACY_FLATTENED
    assert "stopped before the topic tip" in result.reason


def test_the_no_conflict_anchor_falls_back_with_reason(tmp_path):
    """A clean merge's ancestry does not reproduce a conflict —
    the fallback is EXPLICIT and REASONED, never silent."""
    repo, merge_sha = _source(tmp_path, conflict=False)
    target = Path(tempfile.mkdtemp(prefix="c0a2-clean-tgt-",
                                   dir=str(tmp_path))) / "r"
    result = materialize_series_context(
        repo, merge_sha, target, conflict_path="a.py",
        current_text="def foo():\n    return 1\n",
        replayed_text="def foo():\n    return 21\n")
    assert result.mode == LEGACY_FLATTENED
    assert "sides cannot be assigned" in result.reason


def test_the_wrong_path_reads_the_side_refusal(tmp_path):
    """A wrong anchored path refuses at the FIRST gate (the side
    assignment reads the path — the parents cannot match the case
    texts there): explicit, reasoned, never silent."""
    repo, merge_sha = _source(tmp_path)
    target = Path(tempfile.mkdtemp(prefix="c0a2-wp-",
                                   dir=str(tmp_path))) / "r"
    result = materialize_series_context(
        repo, merge_sha, target, conflict_path="not/the/path.py",
        current_text="def foo():\n    return 1\n",
        replayed_text="def foo():\n    return 21\n")
    assert result.mode == LEGACY_FLATTENED
    assert "sides cannot be assigned" in result.reason


def _delete_class_source(tmp_path):
    """A source whose merge resolved a modify/delete conflict by keeping
    the deletion: replaying it stops the rebase in the conflicted state
    with NO markers at the case path."""
    repo = Path(tempfile.mkdtemp(prefix="c0a2-del-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    (repo / "a.py").write_text("def foo():\n    return 0\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    (repo / "a.py").write_text("def foo():\n    return 1\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "u1")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    _git(repo, "rm", "-q", "a.py")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "t1 delete a.py")
    m = _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "merge", "--no-edit", "upstream", check=False)
    assert m.returncode != 0           # the modify/delete merge
    _git(repo, "rm", "-q", "a.py")     # resolve: keep deleted
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "merge resolved")
    return repo, _git(repo, "rev-parse", "HEAD").stdout.strip()


def test_the_delete_class_materializes(tmp_path):
    """THE S30-78b LOCKOUT FIX: the delete-vs-rewrite corpus class
    — a DELETED side's Case text IS empty, the deleted parent's
    `show` fails, and the modify/delete rebase conflict carries NO
    markers (the file sits in a conflicted porcelain state). All
    three gates now pass it: the sides assign (upstream = the
    editor, topic = the deleter), the rebase conflicts in state,
    and the mode reads SERIES_CONTEXT."""
    repo, merge_sha = _delete_class_source(tmp_path)

    from capybase.materialization import verify_anchor
    check = verify_anchor(
        repo, merge_sha, case_path="a.py",
        current_text="def foo():\n    return 1\n",
        replayed_text="")               # the DELETED side: empty
    assert check.usable is True
    assert check.topic_series_length == 1
    target = Path(tempfile.mkdtemp(prefix="c0a2-del-tgt-",
                                   dir=str(tmp_path))) / "r"
    result = materialize_series_context(
        repo, merge_sha, target, conflict_path="a.py",
        current_text="def foo():\n    return 1\n",
        replayed_text="")
    assert result.mode == SERIES_CONTEXT
    assert (target / ".git" / "rebase-merge").exists()


def _status_saying(monkeypatch, porcelain: bytes):
    """Make every porcelain status in the materializer answer
    ``porcelain`` (NUL-separated records); every other git call runs."""
    from types import SimpleNamespace

    import capybase.git_backend as gb

    real = gb.run_git_bytes

    def _run(cwd, *args, env=None, timeout=None):
        if "status" in args:
            return SimpleNamespace(returncode=0, stdout=porcelain,
                                   stderr=b"")
        return real(cwd, *args, env=env, timeout=timeout)

    monkeypatch.setattr(gb, "run_git_bytes", _run)


def test_a_rename_s_continuation_never_reads_as_the_case_path(
        tmp_path, monkeypatch):
    """The case-path filter read a flat ``any`` over every NUL token,
    where its twin (the sibling-conflicts walk) steps over a rename's
    ORIG_PATH continuation. A renamed file whose original path begins
    with an unmerged code and carries the case path from its fourth
    character — ``R  b.py\\0UUxa.py\\0`` for the case path ``a.py`` —
    read as a conflicted ``a.py``: the materializer answered
    SERIES_CONTEXT where its gate meant LEGACY_FLATTENED."""
    repo, merge_sha = _delete_class_source(tmp_path)
    rename_only = b"R  b.py\0UUxa.py\0"
    _status_saying(monkeypatch, rename_only)
    target = Path(tempfile.mkdtemp(prefix="c0a2-cont-tgt-",
                                   dir=str(tmp_path))) / "r"
    result = materialize_series_context(
        repo, merge_sha, target, conflict_path="a.py",
        current_text="def foo():\n    return 1\n",
        replayed_text="")
    assert result.mode == LEGACY_FLATTENED
    assert "neither markers nor a conflicted status" in result.reason

    # the control: a record of the case path itself still conflicts it
    repo, merge_sha = _delete_class_source(tmp_path)
    _status_saying(monkeypatch, rename_only + b"DU a.py\0")
    target = Path(tempfile.mkdtemp(prefix="c0a2-cont2-tgt-",
                                   dir=str(tmp_path))) / "r"
    result = materialize_series_context(
        repo, merge_sha, target, conflict_path="a.py",
        current_text="def foo():\n    return 1\n",
        replayed_text="")
    assert result.mode == SERIES_CONTEXT, result.reason


def test_a_post_build_refusal_leaves_no_target_behind(tmp_path):
    """THE TARGET CONTRACT (the S30-79 live-probe catch): a refusal
    that lands AFTER the build started (here: the touch-and-revert
    series passing the content gate, then stopping at t1's
    conflict) removes its own partial build — the caller's world is
    exactly as found, so a fallback builder starts clean."""
    repo = Path(tempfile.mkdtemp(prefix="c0a2-ln-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")

    def commit(path, text, msg):
        (repo / path).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("a.py", "def foo():\n    return 0\n", "base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    commit("a.py", "def foo():\n    return 1\n", "u1")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    commit("a.py", "def foo():\n    return 20\n", "t1")
    commit("a.py", "def foo():\n    return 0\n", "t2 revert")
    commit("a.py", "def foo():\n    return 21\n", "t3")
    m = _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "merge", "--no-edit", "upstream", check=False)
    assert m.returncode != 0
    (repo / "a.py").write_text("def foo():\n    return 3\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "merge resolved")
    merge_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    parent = Path(tempfile.mkdtemp(prefix="c0a2-ln-tgt-",
                                   dir=str(tmp_path)))
    target = parent / "r"
    result = materialize_series_context(
        repo, merge_sha, target, conflict_path="a.py",
        current_text="def foo():\n    return 1\n",
        replayed_text="def foo():\n    return 21\n")
    assert result.mode == LEGACY_FLATTENED
    assert "stopped before the topic tip" in result.reason
    # THE CONTRACT: the partial build is GONE (the parent untouched)
    assert not target.exists()
    assert parent.is_dir() and list(parent.iterdir()) == []


def test_a_populated_target_is_refused_untouched(tmp_path):
    """SA18's law at this door too: a non-empty target is refused
    WITHOUT building (and without destroying) — the workspace's
    contents survive byte-for-byte."""
    repo, merge_sha = _clean_series_source(tmp_path)
    target = Path(tempfile.mkdtemp(prefix="c0a2-ne-",
                                   dir=str(tmp_path))) / "r"
    target.mkdir()
    (target / "precious.txt").write_text("do not touch\n")
    result = materialize_series_context(
        repo, merge_sha, target, conflict_path="a.py",
        current_text="def foo():\n    return 1\n",
        replayed_text="def foo():\n    return 21\n")
    assert result.mode == LEGACY_FLATTENED
    assert "not empty" in result.reason
    assert (target / "precious.txt").read_text() == "do not touch\n"
    assert list(target.iterdir()) and not (target / ".git").exists()


def test_a_binary_conflict_blob_never_crashes_the_anchor(tmp_path):
    """THE S30-80 SCAN'S FIND: a BINARY conflict file (bytes no
    UTF-8 decoder accepts) crashed the side assignment's text read
    (UnicodeDecodeError on byte 0xab). The comparisons are BYTES
    end-to-end now — a binary blob either matches its case text's
    bytes or refuses honestly; it never crashes the check."""
    repo = Path(tempfile.mkdtemp(prefix="c0a2-bin-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    blob = b"\xab\xcd\xef binary \x00\xff content\n"
    (repo / "img.bin").write_bytes(blob)
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    (repo / "img.bin").write_bytes(blob + b"up\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "u1")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    (repo / "img.bin").write_bytes(blob + b"tp\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "t1")
    m = _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "merge", "--no-edit", "upstream", check=False)
    assert m.returncode != 0
    (repo / "img.bin").write_bytes(b"resolved\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "merge resolved")
    merge_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    # the crash shape: the check RUNS and answers (usable or
    # honestly refused) — never a UnicodeDecodeError
    check = verify_anchor(
        repo, merge_sha, case_path="img.bin",
        current_text=(blob + b"up\n").decode(
            "utf-8", "surrogateescape"),
        replayed_text=(blob + b"tp\n").decode(
            "utf-8", "surrogateescape"))
    assert check.usable is True   # the surrogateescape round-trip
    #                          # matches its own bytes exactly
    # and a NON-matching text refuses honestly (no crash)
    bad = verify_anchor(
        repo, merge_sha, case_path="img.bin",
        current_text="not the blob", replayed_text="nor this")
    assert bad.usable is False
    assert "sides cannot be assigned" in bad.reason


def test_a_source_missing_blobs_refuses_by_name(tmp_path):
    """THE PARTIAL-CLONE GATE (the S30-80 regression's find): a
    blob:none source clone has commits+trees but LAZY blobs — the
    borrowing target's checkout would silently skip unfetchable
    blobs (a dirty worktree of phantom deletions) and the rebase
    would die on unstaged changes. The pre-fetch materializes the
    series' object closure in the source; when an object cannot be
    had (here: the blob physically pruned from a fixture clone,
    standing in for the partial clone's unfetched blob), the named
    refusal — never a silent dirty checkout."""
    src, merge_sha = _clean_series_source(tmp_path)
    # prune ONE series-referenced blob: a.py at the base commit
    base_sha = _git(src, "rev-parse", "main").stdout.strip()
    blob = _git(src, "rev-parse", f"{base_sha}:a.py").stdout.strip()
    obj = src / ".git" / "objects" / blob[:2] / blob[2:]
    assert obj.is_file()          # loose in a fresh fixture
    obj.unlink()
    target = Path(tempfile.mkdtemp(prefix="c0a2-pc-",
                                   dir=str(tmp_path))) / "r"
    result = materialize_series_context(
        src, merge_sha, target, conflict_path="a.py",
        current_text="def foo():\n    return 1\n",
        replayed_text="def foo():\n    return 21\n")
    assert result.mode == LEGACY_FLATTENED
    assert "blobs are not locally available" in result.reason
    assert "partial clone" in result.reason
    # leave-no-trace: no partial build behind the refusal
    assert not target.exists()


def test_rr17_38_quoted_and_non_ascii_paths_still_materialize(tmp_path):
    """RR17-38 (fails pre-fix): porcelain v1 QUOTES paths with
    spaces (live-probed: ' M \"docs/User Guide.md\"' — even with
    core.quotePath=false) and octal-escapes non-ASCII by default,
    so the raw `ln[3:] == conflict_path` missed every special path
    and the delete-class materializer read 'not conflicted' —
    declining the series ancestry for exactly the paths whose
    names need it most. The status check now reads the -z form
    (NUL-separated, never quoted)."""
    for conflict_path, text in (
            ("docs/User Guide.md", "guide v2\n"),
            ("src/assets/icòon.png", "x\n")):
        repo = Path(tempfile.mkdtemp(prefix="c0a2-rr38-",
                                     dir=str(tmp_path)))
        parent = repo / conflict_path
        parent.parent.mkdir(parents=True, exist_ok=True)
        parent.write_text("orig\n")
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "base")
        _git(repo, "checkout", "-q", "-b", "upstream")
        parent.write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "u1")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "checkout", "-q", "-b", "topic")
        _git(repo, "rm", "-q", str(parent))
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "t1 delete")
        m = _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
                 "merge", "--no-edit", "upstream", check=False)
        assert m.returncode != 0       # the modify/delete conflict
        _git(repo, "rm", "-q", str(parent))
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "resolved")
        merge_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
        check = verify_anchor(
            repo, merge_sha, case_path=conflict_path,
            current_text=text, replayed_text="")
        assert check.usable is True
        target = Path(tempfile.mkdtemp(prefix="c0a2-rr38-t-",
                                       dir=str(tmp_path))) / "r"
        result = materialize_series_context(
            repo, merge_sha, target, conflict_path=conflict_path,
            current_text=text, replayed_text="")
        # pre-fix: LEGACY_FLATTENED — the quoted status line never
        # matched, so the materializer read the conflict as absent
        assert result.mode == SERIES_CONTEXT, \
            (conflict_path, result.reason)


def test_rr25_14_sha256_preserves_target_and_octopus(tmp_path):
    """RR25-14 (probe verbatim: a SHA-256 source materialized as
    LEGACY_FLATTENED with the MISLEADING 'the rebase failed
    without a conflict state' — the hardcoded SHA-1 init made
    every update-ref fail SILENTLY (64-char OIDs into a 40-char
    repo, exit codes unchecked) — and the finally block RMTREED
    the caller's pre-existing EMPTY target directory (tgt.exists
    False); a FILE at the target crashed NotADirectoryError).
    The target repo now speaks the source's object format
    (lookahead._Scratch's law), the plumbing exit codes are
    checked loudly, a pre-existing target directory is handed
    back EMPTY exactly as found, and an octopus anchor is
    refused by name."""
    src = Path(tempfile.mkdtemp(prefix="rr25-14-",
                                dir=str(tmp_path)))
    _git(src, "init", "-q", "--object-format=sha256", "-b", "main")

    def commit(msg, text):
        (src / "f.py").write_text(text)
        _git(src, "add", "-A")
        _git(src, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("base", "base\n")
    _git(src, "checkout", "-q", "-b", "topic")
    commit("topic", "topic\n")
    _git(src, "checkout", "-q", "main")
    commit("upstream", "upstream\n")
    _git(src, "-c", "user.email=t@t", "-c", "user.name=t",
         "merge", "--no-commit", "-s", "ours", "topic")
    (src / "f.py").write_text("resolved\n")
    _git(src, "add", "-A")
    _git(src, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "merge")
    merge_sha = _git(src, "rev-parse", "HEAD").stdout.strip()

    # SHA-256 materializes through the real ancestry now
    tgt = tmp_path / "target_preexisting_empty"
    tgt.mkdir()
    res = materialize_series_context(
        src, merge_sha, tgt, conflict_path="f.py",
        current_text="upstream\n", replayed_text="topic\n")
    assert res.mode == SERIES_CONTEXT, res.reason

    # a DECLINE on a pre-existing empty target hands the
    # directory back EMPTY (exactly as found), not deleted
    tgt2 = tmp_path / "target_decline"
    tgt2.mkdir()
    src2 = Path(tempfile.mkdtemp(prefix="rr25-14b-",
                                 dir=str(tmp_path)))
    _git(src2, "init", "-q", "-b", "main")
    (src2 / "f.py").write_text("base\n")
    _git(src2, "add", "-A")
    _git(src2, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "base")
    _git(src2, "checkout", "-q", "-b", "topic")
    (src2 / "g.py").write_text("new\n")     # no conflict at f.py
    _git(src2, "add", "-A")
    _git(src2, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "topic")
    _git(src2, "checkout", "-q", "main")
    _git(src2, "-c", "user.email=t@t", "-c", "user.name=t",
         "merge", "--no-edit", "topic")
    merge2 = _git(src2, "rev-parse", "HEAD").stdout.strip()
    res2 = materialize_series_context(
        src2, merge2, tgt2, conflict_path="f.py",
        current_text="base\n", replayed_text="base\n")
    # RR57-17: the decline asserted on the RESULT (it was only ever
    # implied by the untouched directory below)
    assert res2.mode == LEGACY_FLATTENED and res2.reason, res2.reason
    # the merge has no anchored-path difference... build one that
    # DOES anchor but rebases clean (topic touched another file)
    _git(src2, "checkout", "-q", "-b", "topic2", "topic~1")
    (src2 / "h.py").write_text("h\n")
    _git(src2, "add", "-A")
    _git(src2, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "topic2")
    _git(src2, "checkout", "-q", "main")
    (src2 / "f.py").write_text("mainv\n")
    _git(src2, "add", "-A")
    _git(src2, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "upstream2")
    _git(src2, "-c", "user.email=t@t", "-c", "user.name=t",
         "merge", "--no-edit", "topic2")
    merge3 = _git(src2, "rev-parse", "HEAD").stdout.strip()
    res3 = materialize_series_context(
        src2, merge3, tgt2, conflict_path="f.py",
        current_text="mainv\n", replayed_text="base\n")
    assert res3.mode == LEGACY_FLATTENED
    assert "did not conflict" in res3.reason
    assert tgt2.exists() and os.listdir(tgt2) == []

    # a FILE at the target path is a reasoned refusal, not a crash
    f = tmp_path / "target_file"
    f.write_text("x")
    res4 = materialize_series_context(
        src, merge_sha, f, conflict_path="f.py",
        current_text="upstream\n", replayed_text="topic\n")
    assert res4.mode == LEGACY_FLATTENED
    assert "not a directory" in res4.reason

    # an octopus anchor is refused by name
    src3 = Path(tempfile.mkdtemp(prefix="rr25-14c-",
                                 dir=str(tmp_path)))
    _git(src3, "init", "-q", "-b", "main")
    (src3 / "f.py").write_text("base\n")
    _git(src3, "add", "-A")
    _git(src3, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "base")
    _git(src3, "checkout", "-q", "-b", "b1")
    (src3 / "f.py").write_text("one\n")
    _git(src3, "add", "-A")
    _git(src3, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "b1")
    _git(src3, "checkout", "-q", "main")
    # main must not be an ancestor of b1, or the octopus
    # fast-forwards through it and collapses to two parents
    (src3 / "h.py").write_text("m\n")
    _git(src3, "add", "-A")
    _git(src3, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "main2")
    # b2 branches from BASE — a parent main2 already contains
    # would be redundant and the octopus would collapse to two
    _git(src3, "checkout", "-q", "-b", "b2", "main~1")
    (src3 / "g.py").write_text("two\n")
    _git(src3, "add", "-A")
    _git(src3, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "b2")
    _git(src3, "checkout", "-q", "main")
    oct = _git(src3, "-c", "user.email=t@t",
               "-c", "user.name=t", "merge", "--no-edit",
               "b1", "b2", check=False)
    oct_sha = _git(src3, "rev-parse", "HEAD").stdout.strip()
    assert oct.returncode == 0    # a real octopus merge
    check = verify_anchor(
        src3, oct_sha, case_path="f.py",
        current_text="one\n", replayed_text="two\n")
    assert not check.usable
    assert "octopus" in check.reason


def test_a_non_utf8_conflicted_path_is_recognised():
    """(fails pre-fix): the delete-class gate asked the porcelain
    status through the replace-decoding runner (_git → run_git): a
    path whose on-disk name is not clean UTF-8 decodes with U+FFFD
    and never equals the case's surrogateescape name — `conflicted`
    read False and the case fell back to the flattened form with the
    reason "neither markers nor a conflicted status at the anchored
    path", for exactly the path class the -z form was adopted to
    serve. The twin below (the sibling-conflicts seat) already
    parses through run_git_bytes with surrogateescape; this seat does
    the same, and checks the return code like the twin (a timed-out
    status — rc −1, empty output — read "not conflicted" too).

    The fixture builds its repo on tmpfs: a ZFS dataset mounted with
    utf8only rejects a non-UTF-8 name at creation (EILSEQ), so such
    a repo cannot exist there for any code to misread — the pin runs
    where the disease can."""
    import shutil
    import subprocess as _sp
    import tempfile
    raw = b"src/assets/ic\xffon.png"
    name = os.fsdecode(raw)
    try:
        repo = Path(tempfile.mkdtemp(prefix="c0a2-utf8-",
                                     dir="/dev/shm"))
    except OSError:
        pytest.skip("no tmpfs scratch root for a non-UTF-8 name")
    try:
        (repo / "src" / "assets").mkdir(parents=True)

        def write_raw(content: bytes) -> None:
            # a non-UTF-8 name cannot pass a text-mode open (the
            # path itself strict-encodes); create and write by bytes
            fd = os.open(os.path.join(os.fsencode(str(repo)), raw),
                         os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                         0o644)
            os.write(fd, content)
            os.close(fd)

        def gitp(*a, ok=True):
            # BYTES capture — git ECHOES the hostile name in its
            # messages (the merge conflict notice); the text decoders
            # strict-decode is exactly the crash class under test
            r = _sp.run(["git", "-C", str(repo), *a],
                        capture_output=True)
            if ok:
                assert r.returncode == 0, (a, r.stderr)
            return r

        write_raw(b"orig\n")
        gitp("init", "-q", "-b", "main")
        gitp("add", "-A")
        gitp("-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "base")
        gitp("checkout", "-q", "-b", "upstream")
        write_raw(b"guide v2\n")
        gitp("add", "-A")
        gitp("-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "u1")
        gitp("checkout", "-q", "main")
        gitp("checkout", "-q", "-b", "topic")
        gitp("rm", "-q", name)
        gitp("-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "t1 delete")
        m = gitp("-c", "user.email=t@t", "-c", "user.name=t",
                 "merge", "--no-edit", "upstream", ok=False)
        assert m.returncode != 0   # the modify/delete conflict
        gitp("rm", "-q", name)
        gitp("-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "resolved")
        # rev-parse answers ASCII hex — safe to strict-decode for
        # the str parameter the materializer takes
        merge_sha = gitp("rev-parse", "HEAD").stdout.decode().strip()
        check = verify_anchor(
            repo, merge_sha, case_path=name,
            current_text="guide v2\n", replayed_text="")
        assert check.usable is True
        # the target nests INSIDE the fixture's own scratch dir, so
        # the finally below removes everything (a separate mkdtemp
        # parent for it littered tmpfs)
        target = repo / "target-work"
        result = materialize_series_context(
            repo, merge_sha, target, conflict_path=name,
            current_text="guide v2\n", replayed_text="")
        # pre-fix: LEGACY_FLATTENED — the U+FFFD-mangled status line
        # never equaled the case's surrogateescape path, so the
        # materializer read the conflict as absent
        assert result.mode == SERIES_CONTEXT, (name, result.reason)
    finally:
        shutil.rmtree(repo, ignore_errors=True)
