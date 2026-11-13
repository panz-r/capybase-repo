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
from capybase.rewind_replay import (
    capture_stopped_state,
    check_expected_stages,
    hash_blob,
    rewind_round_trip,
)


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


BASE = "def foo():\n    return 0\n"
CUR = "def foo():\n    return 1\n"
REP = "def foo():\n    return 21\n"


def test_the_round_trip_reproduces_the_stop(tmp_path):
    """THE C-0A3 CORE: rewind (abort) + replay forward (the
    re-rebase over the clean prefix) arrives at the IDENTICAL stop
    — the built tree, the focal identity, the stage blobs."""
    _, _, target = _materialized(tmp_path)
    before = capture_stopped_state(target)
    assert before is not None
    assert before.todo_picks == ()          # stopped at the tip
    assert {s for (_, s, _, _) in before.stages} == {1, 2, 3}
    result = rewind_round_trip(target)
    assert result.ok is True
    assert result.before == result.after
    # the state is STILL a valid stopped rebase afterwards (the
    # round trip ends where it started — the recovery loop can
    # rewind again)
    again = capture_stopped_state(target)
    assert again == before


def test_the_round_trip_is_deterministic_twice(tmp_path):
    _, _, target = _materialized(tmp_path)
    assert rewind_round_trip(target).ok is True
    assert rewind_round_trip(target).ok is True


def test_the_stage_blob_law(tmp_path):
    """The stopped state's stages ARE the case's own triple, as
    blobs — ours (2) == case.current, theirs (3) == case.replayed,
    base (1) == case.base."""
    _, _, target = _materialized(tmp_path)
    check = check_expected_stages(
        target, "a.py", base_text=BASE, current_text=CUR,
        replayed_text=REP)
    assert check.path_unmerged is True
    assert check.matched == ("base", "ours", "theirs")
    assert check.mismatched == ()
    assert check.absent == ()
    # and the blob identity is exact — the law's arithmetic
    state = capture_stopped_state(target)
    blobs = {s: b for (_, s, _, b) in state.stages}
    assert blobs[2] == hash_blob(CUR)
    assert blobs[3] == hash_blob(REP)
    assert blobs[1] == hash_blob(BASE)


def test_wrong_texts_read_as_mismatches(tmp_path):
    _, _, target = _materialized(tmp_path)
    check = check_expected_stages(
        target, "a.py", base_text=BASE, current_text=CUR,
        replayed_text="def foo():\n    return 99\n")   # wrong side
    assert ("theirs", hash_blob(
        "def foo():\n    return 99\n")) in [
        (r, e) for (r, e, _a) in check.mismatched]
    assert "theirs" not in check.matched


def test_not_a_stopped_rebase_fails_closed(tmp_path):
    """A clean repo (no rebase in progress) captures None and the
    round trip refuses BY NAME — never a fake fingerprint."""
    repo = Path(tempfile.mkdtemp(prefix="c0a3-clean-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    (repo / "x.txt").write_text("x\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "c")
    assert capture_stopped_state(repo) is None
    result = rewind_round_trip(repo)
    assert result.ok is False
    assert "not a rebase stopped in conflict" in result.reason


def test_round_trip_determinism_branch_moves_change_nothing(tmp_path):
    """RR51-04 (the re-titled determinism pin): the old name claimed
    the resolves-cleanly REFUSAL class while the body asserted the
    determinism branch — the vanishing-conflict refusal was covered
    nowhere (its production branch driven by no test; see the
    companion pin below). This is the pin the body always was: under
    OID semantics (RR16-18) the replay targets the immutable onto
    OID captured before the abort — moving the upstream BRANCH
    mid-stop changes nothing, the stop reproduces EXACTLY. The old
    pre-OID "clean re-drive" class (the replay chasing the movable
    NAME "upstream") no longer exists; the honest vanishing shape —
    the onto itself now containing the resolution — is pinned in
    test_the_resolves_cleanly_refusal_is_pinned."""
    repo = Path(tempfile.mkdtemp(prefix="c0a3-vc-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")

    def commit(path, text, msg):
        (repo / path).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("a.py", "l1\nl2\nl3\nl4\nl5\nl6\n", "base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    commit("a.py", "U1\nl2\nl3\nl4\nl5\nl6\n", "u1 overlapping")
    # a DISJOINT alternative for upstream (from base): six lines
    # away from the topic's region — adjacent hunks still conflict
    _git(repo, "checkout", "-q", "-b", "upstream-alt", "main")
    commit("a.py", "l1\nl2\nl3\nl4\nl5\nL6-ALT\n", "u1 disjoint")
    _git(repo, "checkout", "-q", "-b", "topic", "main")
    commit("a.py", "T1\nl2\nl3\nl4\nl5\nl6\n", "t1")
    r = _git(repo, "rebase", "upstream", check=False)
    assert r.returncode != 0                # stopped in conflict
    assert capture_stopped_state(repo) is not None
    # RR16-18: the replay targets the ONTO OID captured before the
    # abort — the round trip is DETERMINISTIC over immutable history.
    # The old pin moved the upstream BRANCH mid-stop and expected a
    # clean re-drive: that class existed only because the replay
    # chased the hardcoded NAME "upstream" (a movable ref); under OID
    # semantics the branch move changes nothing, and even moving the
    # topic ref is erased by rebase --abort's ORIG_HEAD restore. The
    # determinism is the law now — pinned directly.
    alt = _git(repo, "rev-parse", "upstream-alt").stdout.strip()
    _git(repo, "branch", "-f", "upstream", alt)
    result = rewind_round_trip(repo)
    assert result.ok is True            # the stop reproduces exactly
    assert result.reason == ("the round trip reproduced the "
                             "stopped state")


def test_the_resolves_cleanly_refusal_is_pinned(tmp_path):
    """RR51-04: the vanishing-conflict class — the round trip's
    re-drive completes WITHOUT stopping (rc 0), so the stop fails to
    reproduce because there is nothing to reproduce. The production
    branch naming it ("the replay resolved cleanly — the conflict
    did not reproduce", ok False) was driven by NO test (the old
    test by that class's name asserted the determinism branch).

    The honest shape under OID semantics (probed): the onto OID the
    round trip captures is whatever .git/rebase-merge/onto holds —
    point it, mid-stop, at a RESOLUTION MERGE (a commit with BOTH
    the original onto and the topic tip as parents, carrying the
    resolved tree — built by pure plumbing so the conflicted index
    and worktree stay intact for the capture). The re-drive then
    finds the topic's change already in the onto's ancestry:
    nothing to replay, the rebase completes cleanly, and the round
    trip reports the NAMED refusal, never a fake reproduction."""
    repo = Path(tempfile.mkdtemp(prefix="c0a3-clean-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")

    def commit(path, text, msg):
        (repo / path).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("a.py", "l1\nl2\nl3\nl4\nl5\nl6\n", "base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    commit("a.py", "U1\nl2\nl3\nl4\nl5\nl6\n", "u1")
    _git(repo, "checkout", "-q", "-b", "topic", "main")
    commit("a.py", "T1\nl2\nl3\nl4\nl5\nl6\n", "t1")
    r = _git(repo, "rebase", "upstream", check=False)
    assert r.returncode != 0                # stopped in conflict
    assert capture_stopped_state(repo) is not None

    onto_oid = _git(repo, "rev-parse", "upstream").stdout.strip()
    tip_oid = _git(repo, "rev-parse", "topic").stdout.strip()
    # The resolution merge, via a THROWAWAY index (GIT_INDEX_FILE):
    # u1's tree + the resolved a.py — the conflicted index the
    # capture reads is never touched.
    import os
    import subprocess as _sp
    blob = _sp.run(
        ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
        input="U1-T1\nl2\nl3\nl4\nl5\nl6\n", capture_output=True,
        text=True, check=True).stdout.strip()
    env = dict(os.environ, GIT_INDEX_FILE=str(repo / ".git" / "rr-idx"))
    _sp.run(["git", "-C", str(repo), "read-tree", onto_oid],
            capture_output=True, check=True, env=env)
    _sp.run(["git", "-C", str(repo), "update-index",
             "--cacheinfo", f"100644,{blob},a.py"],
            capture_output=True, check=True, env=env)
    tree = _sp.run(["git", "-C", str(repo), "write-tree"],
                   capture_output=True, text=True, check=True,
                   env=env).stdout.strip()
    res = _sp.run(
        ["git", "-C", str(repo), "-c", "user.email=t@t",
         "-c", "user.name=t", "commit-tree", tree,
         "-p", onto_oid, "-p", tip_oid, "-m", "resolution"],
        capture_output=True, text=True, check=True).stdout.strip()
    (repo / ".git" / "rr-idx").unlink(missing_ok=True)
    # Redirect the stop's recorded onto (the channel RR16-18 reads)
    # at the resolution merge — the conflict itself stays staged.
    gm = _git(repo, "rev-parse", "--git-path", "rebase-merge")
    onto_path = repo / gm.stdout.strip() / "onto"
    onto_path.write_text(res + "\n")
    result = rewind_round_trip(repo)
    assert result.before is not None     # the capture still saw the stop
    assert result.ok is False            # a refusal, NEVER ok=True
    assert result.reason == ("the replay resolved cleanly — the "
                             "conflict did not reproduce"), result.reason


def test_the_delete_class_stage_law(tmp_path):
    """The modify/delete stop (S30-78b's class) at the stage level:
    ours (the upstream edit) and base present and matched; theirs
    ABSENT with the empty replayed text — the delete class,
    recorded in `absent`, never a mismatch."""
    repo = Path(tempfile.mkdtemp(prefix="c0a3-del-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    base_text = "def foo():\n    return 0\n"
    (repo / "a.py").write_text(base_text)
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
    assert m.returncode != 0
    _git(repo, "rm", "-q", "a.py")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "merge resolved")
    merge_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    target = Path(tempfile.mkdtemp(prefix="c0a3-del-tgt-",
                                   dir=str(tmp_path))) / "r"
    result = materialize_series_context(
        repo, merge_sha, target, conflict_path="a.py",
        current_text="def foo():\n    return 1\n",
        replayed_text="")
    assert result.mode == SERIES_CONTEXT
    check = check_expected_stages(
        target, "a.py", base_text=base_text,
        current_text="def foo():\n    return 1\n",
        replayed_text="")
    assert check.path_unmerged is True
    assert check.matched == ("base", "ours")
    assert check.mismatched == ()
    assert check.absent == ("theirs",)


def test_the_cjk_conflict_path_stage_law(tmp_path):
    """THE S30-80b PROBE FIND, pinned: a non-ASCII conflict path
    (CJK) through the whole chain — the stage law must MATCH, not
    read vacuously. The old text-parsed ls-files carried quotepath
    quoting ('"\\351\\205\\215..."'), so the path compared unequal
    to ITSELF and path_unmerged read False — a silent exclusion.
    The -z bytes parse fixes the identity."""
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
    check = check_expected_stages(
        target, cjk, base_text=base_text, current_text=cur_text,
        replayed_text=rep_text)
    assert check.path_unmerged is True
    assert check.matched == ("base", "ours", "theirs")
    assert check.mismatched == ()
    # and the worktree signature names the path in its own bytes
    state = capture_stopped_state(target)
    assert state.worktree == ((cjk, "markers"),)


def test_rerere_contamination_and_the_override(tmp_path):
    """THE S30-80b CONTAMINATION PROBE, pinned: with rr-cache
    populated, a PLAIN re-drive replaces the markers with the
    recorded resolution (the rebase still stops, the stages read
    unchanged — the index-only fingerprint is BLIND to it); the
    module's rerere override holds, and the WORKTREE SIGNATURE is
    the component that discriminates the contaminated stop."""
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
    # the module's round trip: the OVERRIDE drives clean, and the
    # SIGNATURE discriminates (markers vs the resolution digest).
    # (Re-enter the stop with the override FIRST — the round trip
    # starts from a stopped state.)
    _git(target, "rebase", "--abort", check=False)
    _git(target, "checkout", "-q", "-B", "topic", tip)
    from capybase.rewind_replay import _git as _rgit
    rr = _rgit(target, "rebase", "upstream")
    assert rr.returncode != 0
    result = rewind_round_trip(target)
    assert result.ok is True
    assert result.before.worktree == (("a.py", "markers"),)
    assert result.after.worktree == (("a.py", "markers"),)
    assert contaminated.worktree != result.before.worktree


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


def test_rr21_07_stage_verification_matches_on_sha256_repos(tmp_path):
    """RR21-07 (fails pre-fix): hash_blob ran `git hash-object
    --stdin` AMBIENTLY — no -C repo — so the hash used whatever
    object format the process cwd sat in (or sha1 in no repo): on a
    SHA-256 repository the index stages carry 64-char hashes while
    the expected side computed a 40-char sha1, and EVERY stage
    comparison mismatched byte-for-byte-identical content (probed:
    ambient sha1 e535f7... vs in-repo 64-char 212dab...). hash_blob
    now anchors to the repo and honors ITS format."""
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
    # the stages are sha256 (64-char) hashes
    state = capture_stopped_state(repo)
    assert all(len(b) == 64 for (_, _, _, b) in state.stages)
    # verification matches from ANY process cwd (pytest runs outside
    # the repo — the ambient-hash shape that failed)
    check = check_expected_stages(
        repo, "a.py",
        base_text="def foo():\n    return 0\n",
        current_text="def foo():\n    return 1\n",
        replayed_text="def foo():\n    return 21\n")
    assert check.path_unmerged is True
    assert check.matched == ("base", "ours", "theirs")
    assert check.mismatched == ()
    # the anchored hash honors the repo's format
    from capybase.rewind_replay import hash_blob as _hb
    assert len(_hb("x\n", repo=repo)) == 64


def test_rr21_08_rebase_merge_dir_resolves_linked_worktrees(tmp_path):
    """RR21-08, CALIBRATED DISPOSITION + HARDENING: the claimed
    crash (NotADirectoryError traversing the worktree's pointer
    .git) is NOT reproducible on modern git — 2.53 answers
    --git-path rebase-merge ABSOLUTE in linked worktrees, and the
    old os.path.join(repo, abs) landed correctly BY ACCIDENT
    (live-probed: capture + round trip both work in a linked
    worktree with a stopped rebase). The resolution is now an
    explicit law (the _rebase_merge_dir helper, both call sites):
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
    # rebase in the linked worktree captures and round-trips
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
    rt = rewind_round_trip(wt)
    assert rt.ok is True


def test_rr25_15_todo_comments_empty_stages_onto_refusal(tmp_path):
    """RR25-15 (probes verbatim: a '# deadbeef1234 commented out
    pick' line rode into todo_picks as an ACTIVE pick — a stop
    with comments then 'differed' from its own replay; an empty
    onto file aborted the caller's stopped rebase and rebased the
    branch onto itself ('HEAD'), the vacuous 'resolved cleanly';
    hash_blob('surrogate:\\udcff') crashed UnicodeEncodeError —
    text=True strict-encodes input, and surrogateescaped bytes
    are exactly what the -z/ls-files parses produce). Leg 2b
    (the ''-hash guard in check_expected_stages) REJECTED as
    fail-closed already: ls-files blobs are never '', so a failed
    hash lands the role in mismatched — the safe direction."""
    from capybase.rewind_replay import (
        _git, capture_stopped_state, hash_blob, rewind_round_trip)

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

    # an unresolvable onto refuses BEFORE the abort — the stopped
    # state is still there to inspect
    (repo / ".git" / "rebase-merge" / "onto").write_text("")
    rt = rewind_round_trip(repo)
    assert not rt.ok
    assert "refusing to rewind" in rt.reason
    still = capture_stopped_state(repo)
    assert still is not None          # the abort never ran

    # surrogateescaped bytes hash without crashing, and the hash
    # matches the same bytes re-encoded
    text = "surrogate:\udcff\n"
    h = hash_blob(text, repo=repo)
    assert h and h == hash_blob(
        text.encode("utf-8", "surrogateescape").decode(
            "utf-8", "surrogateescape"), repo=repo)

    # a stop with ZERO unmerged entries is not a conflict stop:
    # REBASE_HEAD resolves, a rebase-merge dir exists, the todo
    # carries a pick — but the index has no conflict (the shape
    # of an edit/break/exec pause), so capture reads None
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
