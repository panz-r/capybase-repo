"""M13-5 (S30-56): THE EVIDENCE PROVIDER — the registration's laws
pinned on real repositories: the SIDE-EFFECT BOUNDARY is code (the
plumbing allowlist refuses porcelain; the source is never even a
git process — object reads through the alternates file), the
transaction (the source mutates nothing; the scratch is removed),
the EQUAL BUDGET (exhaustion reads BUDGET_EXHAUSTED, never CLEAN),
the NAMESPACED hypothetical evidence, the ALREADY_SATISFIED shape
(registration fixture 5 — recognized, not penalized), and the
TWO-COMMIT GATE (commit two only after a deterministic unambiguous
i+1; never a hypothetical resolution to peek past a conflict)."""

from __future__ import annotations

import glob
import subprocess
import tempfile
import os
from pathlib import Path

from capybase.lookahead import (
    ALREADY_SATISFIED,
    AMBIGUOUS,
    BUDGET_EXHAUSTED,
    CLEAN,
    CONFLICT,
    BoundaryViolation,
    Budget,
    LookaheadProvider,
    _Scratch,
)


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


def _rev(repo, rev):
    return _git(repo, "rev-parse", rev).stdout.strip()


def _commit(repo, msg):
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", msg)


class Src:
    """seed -> A (a.py=1) -> B (a.py=2) -> C (adds b.py) -> M (a
    merge of side, which added c.txt off B) -> E1/E2 (a binary file
    added, then changed); D1 (a.py=100) branches from A — the
    divergent candidate whose a.py defeats B's patch."""

    def __init__(self, tmp):
        repo = Path(tempfile.mkdtemp(prefix="m13-lap-src-",
                                     dir=str(tmp)))
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "seed", "--allow-empty")
        (repo / "a.py").write_text("def foo():\n    return 1\n")
        _commit(repo, "A introduce a.py")
        self.A, self.treeA = _rev(repo, "HEAD"), _rev(repo, "HEAD^{tree}")
        (repo / "a.py").write_text("def foo():\n    return 2\n")
        _commit(repo, "B edit a.py")
        self.B, self.treeB = _rev(repo, "HEAD"), _rev(repo, "HEAD^{tree}")
        (repo / "b.py").write_text("x = 1\n")
        _commit(repo, "C add b.py")
        self.C = _rev(repo, "HEAD")
        _git(repo, "checkout", "-q", "-b", "side", self.B)
        (repo / "c.txt").write_text("side\n")
        _commit(repo, "side adds c.txt")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "merge", "-q", "--no-ff", "-m", "M merge side", "side")
        self.M = _rev(repo, "HEAD")
        (repo / "img.bin").write_bytes(b"\x00\x01\x02\xff\x00bin")
        _commit(repo, "E1 add binary")
        self.E1, self.treeE1 = _rev(repo, "HEAD"), _rev(repo, "HEAD^{tree}")
        (repo / "img.bin").write_bytes(b"\x00\x01\x02\xfe\xffbin!")
        _commit(repo, "E2 change binary")
        self.E2 = _rev(repo, "HEAD")
        _git(repo, "checkout", "-q", self.A)
        (repo / "a.py").write_text("def foo():\n    return 100\n")
        _commit(repo, "D1 diverge a.py")
        self.D1, self.treeD1 = _rev(repo, "HEAD"), _rev(repo, "HEAD^{tree}")
        _git(repo, "checkout", "-q", "main")
        self.repo = repo


def test_clean_replay(tmp_path):
    src = Src(tmp_path)
    p = LookaheadProvider(src.repo)
    ev = p.simulate_next(src.treeA, src.B, Budget(64))
    assert ev.classification == CLEAN
    assert ev.namespace == "lookahead" and ev.hypothetical is True
    assert ev.steps_spent <= 64


def test_conflict_replay(tmp_path):
    """B's patch (a.py 1->2) meets the divergent tree (a.py=100):
    neither direction applies — a REAL conflict, with the git
    diagnostic kept as namespaced evidence."""
    src = Src(tmp_path)
    p = LookaheadProvider(src.repo)
    ev = p.simulate_next(src.treeD1, src.B, Budget(64))
    assert ev.classification == CONFLICT
    assert ev.detail.strip() != ""
    assert ev.namespace == "lookahead" and ev.hypothetical is True


def test_already_satisfied_is_recognized_not_penalized(tmp_path):
    """Registration fixture 5: the later commit's change is already
    contained in the candidate — reverse-applies — ALREADY_SATISFIED,
    never CONFLICT."""
    src = Src(tmp_path)
    p = LookaheadProvider(src.repo)
    ev = p.simulate_next(src.treeB, src.B, Budget(64))
    assert ev.classification == ALREADY_SATISFIED


def test_the_two_commit_gate(tmp_path):
    """Commit two only after a deterministic unambiguous i+1: B then
    C on treeA runs both (B applies, the scratch advances, C
    applies); a conflicted i+1 STOPS at one record — never a
    hypothetical resolution to peek at C; an ALREADY_SATISFIED i+1
    (deterministic, unambiguous) leaves the tree standing and C
    still runs."""
    src = Src(tmp_path)
    p = LookaheadProvider(src.repo)
    two = p.simulate_two(src.treeA, src.B, src.C, Budget(64))
    assert [e.classification for e in two] == [CLEAN, CLEAN]
    stopped = p.simulate_two(src.treeD1, src.B, src.C, Budget(64))
    assert [e.classification for e in stopped] == [CONFLICT]
    assert len(stopped) == 1
    satisfied = p.simulate_two(src.treeB, src.B, src.C, Budget(64))
    assert [e.classification for e in satisfied] == [
        ALREADY_SATISFIED, CLEAN]


def test_budget_exhaustion_never_reads_clean(tmp_path):
    src = Src(tmp_path)
    p = LookaheadProvider(src.repo)
    for tiny in (1, 2, 3):
        ev = p.simulate_next(src.treeA, src.B, Budget(tiny))
        assert ev.classification == BUDGET_EXHAUSTED, tiny
        assert ev.steps_spent <= tiny


def test_equal_budget_accounting_is_deterministic(tmp_path):
    """Two candidates, two EQUAL budgets, identical inputs: identical
    evidence — simulation cost asymmetry cannot bias ranking."""
    src = Src(tmp_path)
    p = LookaheadProvider(src.repo)
    e1 = p.simulate_next(src.treeA, src.B, Budget(64))
    e2 = p.simulate_next(src.treeA, src.B, Budget(64))
    assert (e1.classification, e1.steps_spent) == (
        e2.classification, e2.steps_spent)
    assert e1.steps_spent == e2.steps_spent


def test_the_boundary_is_code(tmp_path):
    """Porcelain that can run hooks or mutate beyond the scratch is
    REFUSED by the allowlist — the boundary is not convention."""
    src = Src(tmp_path)
    s = _Scratch(src.repo)
    try:
        for forbidden in ("commit", "cherry-pick", "merge", "rebase",
                          "push", "pull", "checkout"):
            try:
                s.git(forbidden, "-m", "x")
            except BoundaryViolation:
                continue
            raise AssertionError(f"{forbidden} was not refused")
        rc = s.git("rev-parse", "--git-dir")   # plumbing passes
        assert rc.returncode == 0
    finally:
        s.close()


def test_the_source_is_never_mutated(tmp_path):
    src = Src(tmp_path)
    before = (_rev(src.repo, "HEAD"),
              _rev(src.repo, "HEAD^{tree}"),
              (src.repo / "a.py").read_text(),
              _git(src.repo, "status", "--porcelain").stdout)
    p = LookaheadProvider(src.repo)
    p.simulate_next(src.treeA, src.B, Budget(64))
    p.simulate_two(src.treeD1, src.B, src.C, Budget(64))
    p.simulate_next(src.treeB, src.B, Budget(64))
    after = (_rev(src.repo, "HEAD"),
             _rev(src.repo, "HEAD^{tree}"),
             (src.repo / "a.py").read_text(),
             _git(src.repo, "status", "--porcelain").stdout)
    assert before == after


def test_the_scratch_is_removed(tmp_path):
    src = Src(tmp_path)
    def scratches():
        return set(glob.glob(os.path.join(
            tempfile.gettempdir(), "capybase-lookahead-*")))
    baseline = scratches()
    p = LookaheadProvider(src.repo)
    p.simulate_two(src.treeA, src.B, src.C, Budget(64))
    assert scratches() == baseline


def test_operational_failure_reads_ambiguous(tmp_path):
    """A bogus tree oid is an operational failure — AMBIGUOUS with
    the diagnostic, never a fabricated verdict."""
    src = Src(tmp_path)
    p = LookaheadProvider(src.repo)
    ev = p.simulate_next("f" * 40, src.B, Budget(64))
    assert ev.classification == AMBIGUOUS
    assert "read-tree" in ev.detail


def test_a_source_without_objects_is_refused(tmp_path):
    try:
        LookaheadProvider(tmp_path / "nope")
    except ValueError:
        return
    raise AssertionError("accepted a source without objects")


def test_binary_patches_flow_bytes_end_to_end(tmp_path):
    """A binary file change crashes a text-decoding pipeline (the
    UnicodeDecodeError escapes the simulation entirely — nothing
    catches it); the patch must flow BYTES end-to-end and classify
    honestly."""
    src = Src(tmp_path)
    p = LookaheadProvider(src.repo)
    ev = p.simulate_next(src.treeE1, src.E2, Budget(64))
    assert ev.classification == CLEAN
    # and the satisfied direction for a binary patch too
    ev2 = p.simulate_next(src.treeE1, src.E1, Budget(64))
    assert ev2.classification == ALREADY_SATISFIED


def test_a_merge_commit_reads_ambiguous_never_clean(tmp_path):
    """diff-tree prints nothing for a merge commit, so ungated it
    would read as an empty patch -> CLEAN — silently wrong. Fail
    closed: AMBIGUOUS, and the two-commit gate stays SHUT behind
    ambiguity."""
    src = Src(tmp_path)
    p = LookaheadProvider(src.repo)
    ev = p.simulate_next(src.treeA, src.M, Budget(64))
    assert ev.classification == AMBIGUOUS
    assert "merge-shaped" in ev.detail
    two = p.simulate_two(src.treeA, src.M, src.C, Budget(64))
    assert len(two) == 1


def test_the_environment_is_pinned_and_scrubbed(
        tmp_path, monkeypatch):
    """LC_ALL=C regardless of the caller's locale (deterministic,
    parsable diagnostics — the corrupt-patch heuristic string-matches
    git's stderr) and the git-context variables stripped: a planted
    GIT_DIR must never redirect the scratch's git at another
    repository."""
    import capybase.adapters.lsp as lsp_mod
    import capybase.lookahead as L
    seen = {}
    real = lsp_mod.subprocess.Popen

    def rec(*a, **kw):
        seen["env"] = kw.get("env")
        return real(*a, **kw)

    # RR58-21: the runners route through the bounded runner (process
    # hygiene's Popen)
    monkeypatch.setattr(lsp_mod.subprocess, "Popen", rec)
    src = Src(tmp_path)
    # plant AFTER the fixture exists: the poison must reach only the
    # provider's scratch invocations, not the fixture's own git
    monkeypatch.setenv("GIT_DIR", "/definitely/not/here")
    monkeypatch.setenv("LC_ALL", "fr_FR.UTF-8")
    p = L.LookaheadProvider(src.repo)
    ev = p.simulate_next(src.treeA, src.B, L.Budget(64))
    assert ev.classification == CLEAN
    assert seen["env"]["LC_ALL"] == "C"
    assert "GIT_DIR" not in seen["env"]


def test_rr18_02_a_failed_scratch_setup_leaves_no_directory(
        tmp_path):
    """RR18-02 (fails pre-fix): _Scratch's mkdtemp landed before
    anything that can fail — a spent budget (git() spends BEFORE
    running), a missing git binary, or a failed init left the
    throwaway directory on disk, and the caller's finally never
    saw an unbound scratch to close: every simulate call on an
    exhausted budget leaked one more /tmp/capybase-lookahead-*
    tree (AGENTS.md's /tmp-headroom failure mode). Any init
    failure now removes the directory and re-raises."""
    import glob
    import shutil as _sh
    from capybase.lookahead import Budget, BudgetExhausted, _Scratch
    repo = tmp_path / "src"
    repo.mkdir()
    from tests.conftest import git
    git(repo, "init", "-q", "-b", "main")
    before = set(glob.glob("/tmp/capybase-lookahead-*"))
    try:
        _Scratch(repo, budget=Budget(0))     # spent at entry
    except BudgetExhausted:
        pass
    else:
        raise AssertionError("the spent budget did not raise")
    leaked = set(glob.glob("/tmp/capybase-lookahead-*")) - before
    assert not leaked                       # pre-fix: one tree
    for d in leaked:
        _sh.rmtree(d, ignore_errors=True)


def test_rr18_03_user_and_system_git_config_never_leaks(tmp_path):
    """RR18-03 (fails pre-fix): plumbing_env's contract ('context
    FULLY determined by cwd and -c flags') was falsified by the
    user's ~/.gitconfig — apply.whitespace = error (common in
    strict-review setups) made git apply --check fail on trailing
    whitespace, a phantom CONFLICT on patches clean elsewhere:
    machine-dependent lookahead evidence. Global and system config
    sources are now cut in the ONE source of truth (the escalation
    snapshot and counterfactual probes share it); repo-local config
    and .gitattributes still apply (the repo's content)."""
    import subprocess
    from capybase.lookahead import plumbing_env
    strict_home = tmp_path / "home"
    strict_home.mkdir()
    (strict_home / ".gitconfig").write_text(
        "[apply]\n\twhitespace = error\n")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "f.txt").write_text("old\n")
    patch = ("diff --git a/f.txt b/f.txt\n--- a/f.txt\n+++ b/f.txt\n"
             "@@ -1 +1 @@\n-old\n+new   \n").encode()
    env = dict(plumbing_env())
    env["HOME"] = str(strict_home)
    r = subprocess.run(["git", "apply", "--check", "-"], cwd=repo,
                       input=patch, capture_output=True, env=env)
    assert r.returncode == 0, r.stderr   # pre-fix: 128 (phantom)
    e = plumbing_env()
    assert e["GIT_CONFIG_GLOBAL"] == os.devnull
    assert e["GIT_CONFIG_NOSYSTEM"] == "1"
    assert e["GIT_ATTR_NOSYSTEM"] == "1"


def test_rr21_02_objects_dir_resolves_linked_worktrees(tmp_path):
    """RR21-02 (fails pre-fix): a LINKED worktree's .git is a pointer
    FILE ('gitdir: <main>/.git/worktrees/<name>'), not a directory —
    _objects_dir checked only <src>/.git/objects and <src>/objects,
    so every linked-worktree source raised 'carries no git objects
    directory' (live-probed on a real `git worktree add`) and
    lookahead simulation was unusable there. rev-parse --git-path
    objects resolves through the commondir to the MAIN object store
    (what the scratch's alternates registration actually needs)."""
    import subprocess as sp
    from capybase.lookahead import _objects_dir
    main = tmp_path / "main"
    main.mkdir()
    def g(*a, cwd=main):
        return sp.run(["git", *a], cwd=cwd, capture_output=True,
                      text=True)
    g("init", "-q", "-b", "main")
    (main / "f.txt").write_text("a\n")
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "c1")
    r = g("worktree", "add", str(tmp_path / "wt"), "-b", "feat")
    assert r.returncode == 0, r.stderr
    # .git in the linked worktree is a POINTER FILE
    assert (tmp_path / "wt" / ".git").is_file()
    objects = _objects_dir(str(tmp_path / "wt"))
    # resolved to the MAIN repository's object store
    assert objects == str(main / ".git" / "objects")
    # controls: the ordinary and bare layouts still resolve
    assert _objects_dir(str(main)) == str(main / ".git" / "objects")
    bare = tmp_path / "bare.git"
    g("clone", "-q", "--bare", str(main), str(bare))
    assert _objects_dir(str(bare)) == str(bare / "objects")
    # and a directory with no git at all still raises
    empty = tmp_path / "empty"
    empty.mkdir()
    import pytest as _pytest
    with _pytest.raises(ValueError, match="no git objects"):
        _objects_dir(str(empty))


def test_rr21_03_scratch_matches_sha256_sources(tmp_path):
    """RR21-03 (fails pre-fix): the scratch repo initialized with a
    BARE `git init -q` — always SHA-1 — so a SHA-256 source's
    alternates link fed 64-char ods to a sha1 reader and read-tree
    died with 'Not a valid object name' (live-probed pre-fix on a
    real --object-format=sha256 repo); lookahead was unusable on
    SHA-256 repositories. The scratch now inherits the source's
    object format (rev-parse --show-object-format), with the flag
    riding ONLY on sha256 (git < 2.29 lacks --object-format, and
    sha1 is the default everywhere)."""
    import subprocess as sp
    import shutil as _sh
    from capybase.lookahead import _Scratch
    # skip honestly when the host git cannot do sha256 at all
    probe = sp.run(["git", "init", "-q", "--object-format=sha256",
                    str(tmp_path / "probe")],
                   capture_output=True, text=True)
    if probe.returncode != 0:
        import pytest as _pytest
        _pytest.skip(f"host git lacks sha256: {probe.stderr[:60]}")
    src = tmp_path / "src"
    src.mkdir()
    def g(*a):
        return sp.run(["git", *a], cwd=src, capture_output=True,
                      text=True)
    g("init", "-q", "-b", "main", "--object-format=sha256")
    (src / "f.txt").write_text("a\n")
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t",
      "commit", "-qm", "c1")
    tree = sp.run(["git", "-C", str(src), "rev-parse", "HEAD^{tree}"],
                  capture_output=True, text=True).stdout.strip()
    assert len(tree) == 64                     # a sha256 oid
    s = _Scratch(str(src))
    try:
        r = s.git("read-tree", tree)
        assert r.returncode == 0, r.stderr
        # the scratch really is sha256
        fmt = sp.run(["git", "-C", s.path, "rev-parse",
                      "--show-object-format"],
                     capture_output=True, text=True)
        assert fmt.stdout.strip() == "sha256"
    finally:
        _sh.rmtree(s.path, ignore_errors=True)
    # control: a sha1 source still creates a sha1 scratch (no flag)
    src2 = tmp_path / "src2"
    src2.mkdir()
    sp.run(["git", "init", "-q", "-b", "main", str(src2)],
           capture_output=True)
    s2 = _Scratch(str(src2))
    try:
        fmt2 = sp.run(["git", "-C", s2.path, "rev-parse",
                       "--show-object-format"],
                      capture_output=True, text=True)
        assert fmt2.stdout.strip() == "sha1"
    finally:
        _sh.rmtree(s2.path, ignore_errors=True)


def test_rr25_16_non_commit_refusals_and_attribution(tmp_path):
    """RR25-16 (probes verbatim: a TREE oid fed as the simulated
    commit classified CLEAN with detail 'empty patch' — diff-tree
    with a single tree argument has no parent and prints nothing
    at rc 0; a ROOT commit's --root whole-tree creation patch
    reverse-checked clean and classified ALREADY_SATISFIED; a
    Budget(5) exhaustion during the apply steps escaped the inner
    try and emitted an UNATTRIBUTED record (commit=''); and
    Budget(True) — bool is an int subclass — armed a one-step
    budget). One probe ({sha}^1^{commit}) refuses the tree oid
    AND the root/boundary commit by name; --root left diff-tree
    (every survivor has a parent); the whole loop body rides the
    inner try so every BUDGET_EXHAUSTED names its commit."""
    from capybase.lookahead import AMBIGUOUS, BUDGET_EXHAUSTED, \
        Budget, CLEAN, LookaheadProvider

    repo = tmp_path / "la"
    repo.mkdir()
    from capybase.rewind_replay import _git
    _git(repo, "init", "-q", "-b", "main")
    (repo / "a.py").write_text("line1\n")
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-q", "-m", "root")
    root_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    tree_oid = _git(repo, "rev-parse",
                    "HEAD^{tree}").stdout.strip()
    (repo / "a.py").write_text("line1\nline2\n")
    _git(repo, "commit", "-q", "-am", "c2")
    c2_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    prov = LookaheadProvider(repo)
    # the tree oid refuses as not-a-commit
    e_tree = prov.simulate_next(tree_oid, tree_oid)
    assert e_tree.classification == AMBIGUOUS
    assert "not a replayable non-root commit" in e_tree.detail
    # the root commit refuses the same way (no --root patch to
    # reverse-check into ALREADY_SATISFIED)
    e_root = prov.simulate_next(tree_oid, root_sha)
    assert e_root.classification == AMBIGUOUS
    assert "non-root" in e_root.detail
    # an exhaustion during the APPLY steps still names its commit
    e_bud = prov.simulate_next(tree_oid, c2_sha, budget=Budget(5))
    assert e_bud.classification == BUDGET_EXHAUSTED
    assert e_bud.commit == c2_sha
    # the ordinary replay is unchanged (CLEAN on the root tree)
    assert prov.simulate_next(tree_oid, c2_sha).classification \
        == CLEAN
    # the budget intake law
    import pytest
    with pytest.raises(ValueError, match="non-negative"):
        Budget(True)
    with pytest.raises(ValueError, match="non-negative"):
        Budget(-1)
    assert Budget(0).total == 0
