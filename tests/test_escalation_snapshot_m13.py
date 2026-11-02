"""M13-12 (S30-63): PRESERVE THE ORIGINAL BRANCH — the
registration's laws pinned: the snapshot is IMMUTABLE three ways
(frozen dataclass; tuple collections; the SELF-FINGERPRINT — even
object.__setattr__ tampering is detected by verify()); capturing
writes NOTHING into the authoritative repo (plumbing reads; the
index fingerprint hashes the index FILE); the journal is
APPEND-ONLY with the four closed event kinds and refs minted
under refs/capybase/spec/<sid>/NNNN; REAL resource consumption is
charged and summarized EVEN FOR DISCARDED BRANCHES; THE REPORT
LAW (the original escalation VERBATIM, speculation attached
separately, never merged); and the COMPLETE-WHEN — injected
failures at several speculative stages leave the snapshot
intact."""

from __future__ import annotations

import dataclasses
import subprocess

import pytest
import tempfile
from pathlib import Path

from capybase.escalation_snapshot import (
    BRANCH_ATTEMPTED,
    COUNTEREVIDENCE_FOUND,
    DISCARDED,
    SPEC_STARTED,
    OriginalEscalationSnapshot,
    SpeculationJournal,
    capture_from_repo,
)


def _repo(tmp_path):
    repo = Path(tempfile.mkdtemp(prefix="m13-snap-",
                                 dir=str(tmp_path)))
    subprocess.run(["git", "-C", str(repo), "init", "-q", "-b",
                    "main"], check=True, capture_output=True)
    (repo / "a.py").write_text("def foo():\n    return 1\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "-c",
                    "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "seed"], check=True,
                   capture_output=True)
    return repo


def _capture(repo):
    return capture_from_repo(
        repo, session_id="s-1", todo_position=3,
        candidate_tree="tree-cand", verdict="ESCALATE",
        root_diagnostics=["SyntaxError: x", "residual: a.py:1"],
        validation_evidence="ve-fp", failure_state="fs-fp")


def test_capture_and_verify(tmp_path):
    repo = _repo(tmp_path)
    snap = _capture(repo)
    assert snap.verify() is True
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True, text=True).stdout.strip()
    tree = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD^{tree}"],
        capture_output=True, text=True).stdout.strip()
    assert snap.head_fingerprint == head
    assert snap.tree_fingerprint == tree
    assert snap.root_diagnostics == ("SyntaxError: x",
                                     "residual: a.py:1")


def test_immutable_three_ways(tmp_path):
    repo = _repo(tmp_path)
    snap = _capture(repo)
    # plain assignment raises (frozen)
    try:
        snap.verdict = "PASS"     # type: ignore[misc]
    except dataclasses.FrozenInstanceError:
        pass
    else:
        raise AssertionError("plain assignment allowed")
    # even object.__setattr__ tampering is detected
    object.__setattr__(snap, "verdict", "PASS")
    assert snap.verify() is False
    object.__setattr__(snap, "verdict", "ESCALATE")
    assert snap.verify() is True          # restored = verified


def test_capturing_writes_nothing_into_the_repo(tmp_path):
    repo = _repo(tmp_path)
    before = subprocess.run(
        ["git", "-C", str(repo), "for-each-ref"],
        capture_output=True, text=True).stdout
    objects_before = subprocess.run(
        ["git", "-C", str(repo), "count-objects", "-v"],
        capture_output=True, text=True).stdout
    _capture(repo)
    after = subprocess.run(
        ["git", "-C", str(repo), "for-each-ref"],
        capture_output=True, text=True).stdout
    objects_after = subprocess.run(
        ["git", "-C", str(repo), "count-objects", "-v"],
        capture_output=True, text=True).stdout
    assert before == after
    assert objects_before == objects_after


def test_the_journal_is_append_only_and_closed(tmp_path):
    j = SpeculationJournal("s-1")
    r1 = j.next_ref()
    assert r1 == "refs/capybase/spec/s-1/0000"
    # consecutive mints never collide (monotone counter)
    assert j.next_ref() != r1
    j.append(SPEC_STARTED, branch_ref=r1, detail="begin")
    j.append(BRANCH_ATTEMPTED, branch_ref=j.next_ref(),
             detail="alt-1", resources=5.0)
    j.append(COUNTEREVIDENCE_FOUND, branch_ref=r1,
             detail="still fails")
    j.append(DISCARDED, branch_ref=r1, detail="dead end")
    assert len(j.events()) == 4
    try:
        j.append("REWRITTEN", detail="no")
    except ValueError as e:
        assert "closed set" in str(e)
    else:
        raise AssertionError("garbage event kind accepted")
    # the branch-attributed kinds require their branch — a ref-less
    # DISCARDED would silently un-discard its branch in the roll-up
    for kind in (BRANCH_ATTEMPTED, COUNTEREVIDENCE_FOUND, DISCARDED):
        try:
            j.append(kind, detail="refless")
        except ValueError as e:
            assert "branch-attributed" in str(e)
        else:
            raise AssertionError(f"refless {kind} accepted")
    # no edit/removal vocabulary exists on the journal
    public = [n for n in dir(j) if not n.startswith("_")]
    for banned in ("pop", "remove", "clear", "edit", "rewrite",
                   "delete", "insert"):
        assert banned not in public, banned


def test_an_empty_repo_refuses_to_snapshot(tmp_path):
    """THE FAKE-ZERO SHAPE: failed rev-parse yields empty
    fingerprints that would still self-verify — an empty repo
    refuses rather than snapshotting garbage."""
    repo = Path(tempfile.mkdtemp(prefix="m13-snap-empty-",
                                 dir=str(tmp_path)))
    subprocess.run(["git", "-C", str(repo), "init", "-q", "-b",
                    "main"], check=True, capture_output=True)
    try:
        _capture(repo)
    except ValueError as e:
        assert "cannot resolve" in str(e)
    else:
        raise AssertionError("an empty repo was snapshotted")


def test_the_capture_shares_the_scrubbed_git_env(
        tmp_path, monkeypatch):
    """A planted GIT_DIR must never redirect the capture at another
    repository (the S30-56b class, one module over — the capture
    shares the lookahead's plumbing_env, one source of truth)."""
    import capybase.escalation_snapshot as es
    repo = _repo(tmp_path)
    seen = {}
    real = subprocess.run

    def rec(*a, **kw):
        seen["env"] = kw.get("env")
        return real(*a, **kw)

    monkeypatch.setattr(es.subprocess, "run", rec)
    monkeypatch.setenv("GIT_DIR", "/definitely/not/here")
    snap = _capture(repo)
    assert snap.verify() is True
    assert "GIT_DIR" not in seen["env"]
    assert seen["env"]["LC_ALL"] == "C"


def test_charging_includes_discarded_branches(tmp_path):
    j = SpeculationJournal("s-1")
    r_keep = j.next_ref()
    j.append(BRANCH_ATTEMPTED, branch_ref=r_keep,
             resources=3.0)
    r_dead = j.next_ref()
    j.append(BRANCH_ATTEMPTED, branch_ref=r_dead, resources=7.5)
    j.append(SPEC_STARTED, branch_ref=r_dead, resources=0.5)
    j.append(DISCARDED, branch_ref=r_dead, detail="dead end")
    summary = j.charge_summary()
    assert summary["total"] == 11.0
    assert summary["discarded"] == 8.0     # the dead branch's FULL
    #                                      # charge — never vanished
    assert summary["events"] == 4


def test_the_report_separates_speculation(tmp_path):
    repo = _repo(tmp_path)
    snap = _capture(repo)
    j = SpeculationJournal("s-1")
    r = j.next_ref()
    j.append(SPEC_STARTED, branch_ref=r)
    j.append(BRANCH_ATTEMPTED, branch_ref=r, resources=2.0)
    j.append(COUNTEREVIDENCE_FOUND, branch_ref=r,
             detail="INJECTED FAILURE: mid-replay")
    j.append(DISCARDED, branch_ref=r,
             detail="INJECTED FAILURE: late stage")
    report = snap.report(j)
    original = report["original_escalation"]
    # the original escalation is VERBATIM the snapshot
    assert original["verdict"] == "ESCALATE"
    assert original["todo_position"] == 3
    assert original["root_diagnostics"] == [
        "SyntaxError: x", "residual: a.py:1"]
    assert original["snapshot_fingerprint"] == \
        snap.snapshot_fingerprint
    # speculation lives ONLY in its own half, namespaced
    spec = report["speculative_activity"]
    assert len(spec) == 4
    assert all(e["namespace"] == "speculation" for e in spec)
    assert not any(k.startswith("spec") for k in original)
    # THE COMPLETE-WHEN: the injected failures at several stages
    # left the snapshot intact
    assert snap.verify() is True


def test_rr19_02_no_pipe_preimage_collision_in_the_fingerprint():
    """RR19-02 (fails pre-fix): _material joined freeform fields
    with an unescaped '|' — a pipe in validation_evidence or
    failure_state (compiler text, table-formatted errors) shifted
    the field boundary and two DIFFERENT escalation states hashed
    identically (probe pre-fix: ('ERR|fatal', 'aborted') vs
    ('ERR', 'fatal|aborted') -> one fingerprint 80fc866ad4a8c633,
    and the substituted state verified True against the original's
    fingerprint — the tamper barrier broken for the shifted
    shape). The <len>:<field> framing is injective."""
    import hashlib

    from capybase.escalation_snapshot import OriginalEscalationSnapshot

    def mk(**kw):
        base = dict(session_id="s", head_fingerprint="h",
                    tree_fingerprint="t", index_fingerprint="i",
                    todo_position=3, candidate_tree="c",
                    verdict="ESCALATE", root_diagnostics=(),
                    validation_evidence="", failure_state="")
        base.update(kw)
        snap = OriginalEscalationSnapshot(**base)
        object.__setattr__(
            snap, "snapshot_fingerprint",
            hashlib.sha256(
                snap._material().encode()).hexdigest()[:16])
        return snap

    a = mk(validation_evidence="ERR|fatal", failure_state="aborted")
    b = mk(validation_evidence="ERR", failure_state="fatal|aborted")
    assert a.snapshot_fingerprint != b.snapshot_fingerprint
    # the substituted state no longer verifies against A's print
    object.__setattr__(b, "snapshot_fingerprint",
                       a.snapshot_fingerprint)
    assert b.verify() is False
    # self-consistency intact, and the tamper check still catches
    # ordinary post-capture mutation
    assert a.verify() is True
    object.__setattr__(a, "failure_state", "tampered")
    assert a.verify() is False


def test_rr24_83_framed_diagnostics_and_honest_charges(tmp_path):
    """RR24-83 (legs 2+3 fail pre-fix; leg 1 observation-false,
    frozen): (2) the root-diagnostics join was the ONE unframed
    field — ('a\\x00b','c') and ('a','b\\x00c') produced IDENTICAL
    materials and fingerprints (RR19-02's injectivity law broken at
    its own site); (3) SpeculationJournal accepted negative, NaN,
    inf, and bool charges — a negative entry UNWOUND the
    append-only ledger, NaN poisoned every summary. Leg 1 frozen:
    a linked worktree's --git-path answer is ABSOLUTE — the
    original repo-root/absolute resolution never walked the .git
    pointer file (probe: worktree git-path is the worktree's own
    git dir, absolute)."""
    import subprocess
    from capybase.escalation_snapshot import (
        OriginalEscalationSnapshot, SpeculationJournal, capture_from_repo)

    def mk(diags):
        return OriginalEscalationSnapshot(
            session_id="s", head_fingerprint="h",
            tree_fingerprint="t", index_fingerprint="i",
            todo_position=1, candidate_tree="c", verdict="v",
            root_diagnostics=diags, validation_evidence="e",
            failure_state="ok")

    a, b = mk(("a\x00b", "c")), mk(("a", "b\x00c"))
    assert a._material() != b._material()      # injective again

    # through the real capture: distinct diagnostics, distinct
    # fingerprints, each verifying
    repo = tmp_path / "r"

    def g(*args):
        return subprocess.run(["git", "-C", str(repo), *args],
                              capture_output=True, check=True)

    repo.mkdir()
    g("init", "-q", "-b", "main")
    (repo / "f").write_text("x\n")
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "c")
    s1 = capture_from_repo(repo, "s", 1, "tree", "v",
                           ("a\x00b", "c"), "e", "ok")
    s2 = capture_from_repo(repo, "s", 1, "tree", "v",
                           ("a", "b\x00c"), "e", "ok")
    assert s1.snapshot_fingerprint != s2.snapshot_fingerprint
    assert s1.verify() and s2.verify()

    # honest charges
    j = SpeculationJournal(session_id="s")
    for bad in (-1.0, float("nan"), float("inf"), True):
        with pytest.raises(ValueError, match="non-negative"):
            j.append("spec_started", resources=bad)
    j.append("spec_started", resources=2.5)
    j.append("discarded", branch_ref="b1", resources=1.0)
    cs = j.charge_summary()
    assert cs["total"] == 3.5 and cs["discarded"] == 1.0
