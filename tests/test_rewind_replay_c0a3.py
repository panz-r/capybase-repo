"""C-0A3 (S30-80): THE REWIND/REPLAY ROUND-TRIP REGRESSION — the
substrate property the M13-B recovery loop depends on: the stopped
state is a DETERMINISTIC function of the ancestry (abort + re-
rebase reproduces the identical stop, structurally — the built
tree, the focal identity, the unmerged STAGE BLOBS, never marker
text), and THE STAGE-BLOB LAW (the stopped state's stages ARE the
case's own triple, as blobs)."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.materialization import (
    SERIES_CONTEXT,
    materialize_series_context,
)
from capybase.rewind_replay import capture_stopped_state


def _git(repo, *a, **kw):
    kw.setdefault("check", True)
    return subprocess.run(["git", "-C", str(repo), *a],
                          capture_output=True, text=True, **kw)


def _clean_series_source(tmp_path):
    """The S30-79 admissible shape: the topic touches the anchored
    path ONLY at the tip (t1 edits an unrelated file — the rewind's
    clean prefix step)."""
    repo = Path(tempfile.mkdtemp(prefix="c0a3-cs-",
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


def _materialized(tmp_path):
    src, merge_sha = _clean_series_source(tmp_path)
    target = Path(tempfile.mkdtemp(prefix="c0a3-tgt-",
                                   dir=str(tmp_path))) / "r"
    result = materialize_series_context(
        src, merge_sha, target, conflict_path="a.py",
        current_text="def foo():\n    return 1\n",
        replayed_text="def foo():\n    return 21\n")
    assert result.mode == SERIES_CONTEXT
    return src, merge_sha, target


def _blob_of(target, text):
    """The blob id ``text`` hashes to under ``target``'s own object
    format."""
    return subprocess.run(
        ["git", "-C", str(target), "hash-object", "--stdin"],
        input=text, capture_output=True, text=True, check=True
    ).stdout.strip()


BASE = "def foo():\n    return 0\n"
CUR = "def foo():\n    return 1\n"
REP = "def foo():\n    return 21\n"


def test_the_stopped_state_carries_the_case_triple_as_blobs(tmp_path):
    """The stopped state's stages ARE the case's own triple, as blobs —
    base (1) == case.base, ours (2) == case.current, theirs (3) ==
    case.replayed — and the stop is at the tip: no pick is pending."""
    _, _, target = _materialized(tmp_path)
    state = capture_stopped_state(target)
    assert state is not None
    assert state.todo_picks == ()          # stopped at the tip
    assert {s for (_, s, _, _) in state.stages} == {1, 2, 3}
    blobs = {s: b for (_, s, _, b) in state.stages}
    assert blobs[2] == _blob_of(target, CUR)
    assert blobs[3] == _blob_of(target, REP)
    assert blobs[1] == _blob_of(target, BASE)


def test_not_a_stopped_rebase_captures_none(tmp_path):
    """A clean repo (no rebase in progress) captures None — never a
    fake fingerprint."""
    repo = Path(tempfile.mkdtemp(prefix="c0a3-clean-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    (repo / "x.txt").write_text("x\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "c")
    assert capture_stopped_state(repo) is None


def test_a_cjk_conflict_path_is_captured_in_its_own_bytes(tmp_path):
    """THE S30-80b PROBE FIND, pinned: a non-ASCII conflict path (CJK)
    through the whole chain. The old text-parsed ls-files carried
    quotepath quoting ('"\\351\\205\\215..."'), so the path compared
    unequal to ITSELF — a silent exclusion. The -z bytes parse fixes
    the identity: the worktree signature names the path as it is."""
    src = Path(tempfile.mkdtemp(prefix="c0a3-cjk-",
                                dir=str(tmp_path)))
    _git(src, "init", "-q", "-b", "main")
    cjk = "配置文件.py"
    base_text = "def foo():\n    return 0\n"
    cur_text = "def foo():\n    return 1\n"
    rep_text = "def foo():\n    return 21\n"

    def commit(text, msg):
        (src / cjk).write_text(text)
        _git(src, "add", "-A")
        _git(src, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit(base_text, "base")
    _git(src, "checkout", "-q", "-b", "upstream")
    commit(cur_text, "u1")
    _git(src, "checkout", "-q", "main")
    _git(src, "checkout", "-q", "-b", "topic")
    commit(rep_text, "t1")
    m = _git(src, "-c", "user.email=t@t", "-c", "user.name=t",
             "merge", "--no-edit", "upstream", check=False)
    assert m.returncode != 0
    (src / cjk).write_text("def foo():\n    return 3\n")
    _git(src, "add", "-A")
    _git(src, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "merge resolved")
    merge_sha = _git(src, "rev-parse", "HEAD").stdout.strip()
    target = Path(tempfile.mkdtemp(prefix="c0a3-cjk-tgt-",
                                   dir=str(tmp_path))) / "r"
    result = materialize_series_context(
        src, merge_sha, target, conflict_path=cjk,
        current_text=cur_text, replayed_text=rep_text)
    assert result.mode == SERIES_CONTEXT
    # the worktree signature names the path in its own bytes
    state = capture_stopped_state(target)
    assert state.worktree == ((cjk, "markers"),)


def test_rerere_contamination_and_the_override(tmp_path):
    """THE S30-80b CONTAMINATION PROBE, pinned: with rr-cache
    populated, a PLAIN re-drive replaces the markers with the
    recorded resolution (the rebase still stops, the stages read
    unchanged — the index-only fingerprint is BLIND to it); the
    module's rerere override holds, and the WORKTREE SIGNATURE is
    the component that discriminates the contaminated stop: the
    overridden stop carries markers, the plain one a digest."""
    src, merge_sha, target = _materialized(tmp_path)
    # populate rr-cache: rerere on BEFORE the conflict, resolve,
    # continue; then re-enter the stop
    _git(target, "config", "rerere.enabled", "true")
    _git(target, "rebase", "--abort")
    tip = _git(src, "rev-parse", f"{merge_sha}^1").stdout.strip()
    _git(target, "checkout", "-q", "-B", "topic", tip)
    r1 = _git(target, "rebase", "upstream", check=False)
    assert r1.returncode != 0
    (target / "a.py").write_text("def foo():\n    return 3\n")
    _git(target, "add", "-A")
    _git(target, "-c", "user.email=t@t", "-c", "user.name=t",
         "rebase", "--continue")
    # the contaminated class: a PLAIN re-drive (what a consumer
    # without the override would do) carries the RESOLUTION
    _git(target, "rebase", "--abort", check=False)
    _git(target, "checkout", "-q", "-B", "topic", tip)
    r2 = _git(target, "rebase", "upstream", check=False)
    assert r2.returncode != 0             # still stops (no autoUpdate)
    contaminated_body = (target / "a.py").read_text()
    assert "return 3" in contaminated_body \
        and "<<<<<<<" not in contaminated_body
    contaminated = capture_stopped_state(target)
    # re-enter the stop through the module's own git (the override):
    # the markers stand, and the SIGNATURE discriminates (markers vs
    # the resolution digest)
    _git(target, "rebase", "--abort", check=False)
    _git(target, "checkout", "-q", "-B", "topic", tip)
    from capybase.rewind_replay import _git as _rgit
    rr = _rgit(target, "rebase", "upstream")
    assert rr.returncode != 0
    overridden = capture_stopped_state(target)
    assert overridden.worktree == (("a.py", "markers"),)
    assert contaminated.worktree != overridden.worktree


def test_the_todo_signature_counts_sha_bearing_entries(tmp_path):
    """The remaining todo's picks after the stop point are part of
    the fingerprint — matched by the second token's sha shape, not
    a command whitelist (the parser stays current with git's
    vocabulary). RR25-15 evolution: the fixture used an EDIT stop
    (zero unmerged entries) as its harness, but capture's contract
    is None for anything not stopped IN CONFLICT — the stop is now
    a real conflict at t1 with t2/t3 remaining in the todo (the
    same parser fact, through the contract-compliant stop)."""
    repo = Path(tempfile.mkdtemp(prefix="c0a3-todo-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")

    def commit(path, text, msg):
        (repo / path).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("a.py", "one\n", "c1")
    _git(repo, "checkout", "-q", "-b", "topic")
    commit("a.py", "two\n", "t1")
    commit("b.py", "x\n", "t2")
    commit("c.py", "y\n", "t3")
    _git(repo, "checkout", "-q", "-b", "upstream", "main")
    commit("a.py", "ONE\n", "u1")
    _git(repo, "checkout", "-q", "topic")
    r = subprocess.run(
        ["git", "-C", str(repo), "rebase", "upstream"],
        capture_output=True, text=True, check=False)
    assert r.returncode != 0           # stopped at t1's conflict
    state = capture_stopped_state(repo)
    assert state is not None
    assert state.stages                # a real conflict stop
    # the remaining series commits ride in the todo after the
    # stop at t1 — counted by their sha shape
    mb = _git(repo, "merge-base", "upstream", "topic").stdout.strip()
    series = _git(repo, "rev-list", "--reverse",
                  mb + "..topic").stdout.split()
    assert series[-1] in state.todo_picks
    assert series[1] in state.todo_picks


def test_the_capture_honors_a_sha256_repository(tmp_path):
    """A SHA-256 repository's index stages carry 64-char hashes; the
    capture reads them as they are, from any process cwd."""
    import subprocess as sp
    can = sp.run(["git", "init", "-q", "--object-format=sha256",
                  str(tmp_path / "probe")],
                 capture_output=True, text=True)
    if can.returncode != 0:
        import pytest as _pytest
        _pytest.skip(f"host git lacks sha256: {can.stderr[:60]}")
    repo = tmp_path / "r256"
    repo.mkdir()
    def g(*a):
        r = sp.run(["git", "-C", str(repo), *a], capture_output=True,
                   text=True)
        assert r.returncode == 0, (a, r.stderr)
        return r
    g("init", "-q", "-b", "main", "--object-format=sha256")
    (repo / "a.py").write_text("def foo():\n    return 0\n")
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
    g("checkout", "-q", "-b", "topic")
    (repo / "a.py").write_text("def foo():\n    return 21\n")
    g("commit", "-qam", "topic")
    g("checkout", "-q", "main")
    (repo / "a.py").write_text("def foo():\n    return 1\n")
    g("commit", "-qam", "main")
    sp.run(["git", "-C", str(repo), "rebase", "main", "topic"],
           capture_output=True, text=True)   # stops in conflict (rc 1)
    state = capture_stopped_state(repo)
    assert state is not None
    assert all(len(b) == 64 for (_, _, _, b) in state.stages)


def test_rr21_08_rebase_merge_dir_resolves_linked_worktrees(tmp_path):
    """RR21-08, CALIBRATED DISPOSITION + HARDENING: the claimed
    crash (NotADirectoryError traversing the worktree's pointer
    .git) is NOT reproducible on modern git — 2.53 answers
    --git-path rebase-merge ABSOLUTE in linked worktrees, and the
    old os.path.join(repo, abs) landed correctly BY ACCIDENT
    (live-probed: the capture works in a linked worktree with a
    stopped rebase). The resolution is now an explicit law (the
    _rebase_merge_dir helper):
    absolute answers pass through; RELATIVE answers join under the
    repo root in the main layout; in a LINKED worktree a relative
    answer resolves against rev-parse --git-dir (the report's
    shape — correct on any git that answers relative there)."""
    import subprocess as sp
    from capybase.rewind_replay import _rebase_merge_dir
    # unit: the three resolution branches
    assert _rebase_merge_dir(
        "/any/repo", "/abs/main/.git/worktrees/wt/rebase-merge") == \
        "/abs/main/.git/worktrees/wt/rebase-merge"      # absolute
    assert _rebase_merge_dir(
        "/tmp/r", ".git/rebase-merge") == "/tmp/r/.git/rebase-merge"
    # a REAL linked worktree handed the report's relative shape
    main = tmp_path / "m"
    main.mkdir()
    def g(*a):
        r = sp.run(["git", "-C", str(main), *a],
                   capture_output=True, text=True)
        assert r.returncode == 0, (a, r.stderr)
        return r
    g("init", "-q", "-b", "main")
    (main / "a.txt").write_text("one\n")
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "c1")
    g("worktree", "add", str(tmp_path / "wt"), "-b", "feat")
    wt = tmp_path / "wt"
    assert (wt / ".git").is_file()                     # pointer file
    resolved = _rebase_merge_dir(
        str(wt), ".git/worktrees/wt/rebase-merge")     # relative shape
    assert resolved == str(main / ".git" / "worktrees" / "wt"
                           / "rebase-merge")
    # end-to-end freeze (green both sides on absolute-answer gits —
    # the accidental-correctness the helper makes a law): a stopped
    # rebase in the linked worktree captures
    # feat lives checked-out IN the worktree — commit on it there
    (wt / "a.txt").write_text("two\n")
    sp.run(["git", "-C", str(wt), "add", "-A"], capture_output=True)
    sp.run(["git", "-C", str(wt), "-c", "user.email=t@t",
            "-c", "user.name=t", "commit", "-qm", "c2"],
           capture_output=True)
    (main / "a.txt").write_text("MAIN\n")
    g("commit", "-qam", "c3")
    sp.run(["git", "-C", str(wt), "rebase", "main"],
           capture_output=True, text=True)             # stops (rc 1)
    st = capture_stopped_state(wt)
    assert st is not None and len(st.stages) == 3


def test_the_todos_comments_are_not_picks_and_an_edit_stop_is_none(
        tmp_path):
    """A '# deadbeef1234 commented out pick' line once rode into
    todo_picks as an ACTIVE pick. A stop with ZERO unmerged entries is
    not a conflict stop: REBASE_HEAD resolves, a rebase-merge dir
    exists, the todo carries a pick — but the index has no conflict
    (the shape of an edit/break/exec pause), so capture reads None."""
    from capybase.rewind_replay import _git, capture_stopped_state

    repo = tmp_path / "repo"
    repo.mkdir()
    def g(*a):
        return _git(repo, *a)
    g("init", "-q", "-b", "main")
    g("-c", "user.email=t@t", "-c", "user.name=t",
      "commit", "-qm", "base", "--allow-empty")
    (repo / "a.py").write_text("base\n")
    g("add", "a.py")
    g("-c", "user.email=t@t", "-c", "user.name=t",
      "commit", "-qm", "base")
    g("checkout", "-q", "-b", "topic")
    (repo / "a.py").write_text("topic\n")
    g("commit", "-qam", "topic")
    g("checkout", "-q", "main")
    (repo / "a.py").write_text("main\n")
    g("commit", "-qam", "main")
    g("checkout", "-q", "topic")
    g("rebase", "main")
    # the comment line is not a pick; the real remaining pick is
    (repo / ".git" / "rebase-merge" / "git-rebase-todo").write_text(
        "# deadbeef1234 commented out pick\n")
    st = capture_stopped_state(repo)
    assert st is not None
    assert st.todo_picks == ()
    # a genuine remaining pick still records (the shape check)
    tip = _git(repo, "rev-parse", "topic").stdout.strip()
    (repo / ".git" / "rebase-merge" / "git-rebase-todo").write_text(
        f"# note\npick {tip} the topic commit\n")
    st2 = capture_stopped_state(repo)
    assert st2.todo_picks == (tip,)

    import subprocess
    clean = tmp_path / "clean"
    clean.mkdir()
    _git(clean, "init", "-q", "-b", "main")
    (clean / "z.py").write_text("z\n")
    _git(clean, "add", "-A")
    _git(clean, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "z")
    ztip = _git(clean, "rev-parse", "HEAD").stdout.strip()
    rm2 = clean / ".git" / "rebase-merge"
    rm2.mkdir(parents=True, exist_ok=True)
    (rm2 / "git-rebase-todo").write_text("pick deadbeef1234 x\n")
    subprocess.run(
        ["git", "-C", str(clean), "update-ref", "REBASE_HEAD",
         ztip],
        capture_output=True, check=True)
    assert capture_stopped_state(clean) is None
