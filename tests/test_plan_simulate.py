"""M8 / RP9 (S29-313b, M8-I): transactional plan simulation — the
S29-200 scratch machinery wrapped as simulate_plan; the five-stage
pipeline; teardown ALWAYS discards; a discarded plan leaves ZERO
persistent objects in the user's ODB.
"""

from __future__ import annotations

import subprocess

import pytest

from corpus._gitshim import git
from capybase.candidate_ref import ANCHORS_NAMESPACE
from capybase.patch_map.partial import (
    ObligationState,
    PatchObligation,
)
from capybase.plan_simulate import simulate_plan
from capybase.replay_plan import (
    ReplayObligationState,
    ReplayOperation,
    ReplayPlan,
    build_replay_plan,
)

TARGET_TEXT = ("def a():\n"
               "    return 1\n"
               "\n"
               "def b():\n"
               "    return 2\n")


@pytest.fixture
def sim_repo(repo, git_backend):
    (repo / "net.py").write_text(TARGET_TEXT)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "target")
    tree = subprocess.run(
        ["git", "rev-parse", "HEAD^{tree}"], cwd=repo,
        capture_output=True, text=True, check=True).stdout.strip()
    return {"repo": repo, "git": git_backend,
            "head": git_backend.head_oid(), "tree": tree}


def _obligation(oid="O1", span=(2, 2)):
    return PatchObligation(
        obligation_id=oid, path="net.py", operation="MODIFY",
        source_span=span, target_span=span,
        preimage=("    return 1",),
        postimage=("    return 10",),
        state=ObligationState.RESOLVED_RESIDUAL,
        replacement=("    return 10",))


def _plan(sim, content=("    return 10",), span=(2, 2)):
    obligations = [_obligation(span=span)]
    plan = build_replay_plan(
        obligations, source_commit=sim["head"],
        target_tree=sim["tree"],
        transport_ops={"O1": {"file": "net.py", "span": span,
                              "content": tuple(content)}})
    assert plan is not None
    return plan, obligations


def _object_count(sim) -> int:
    out = subprocess.run(
        ["git", "count-objects", "-v"], cwd=sim["repo"],
        capture_output=True, text=True, check=True).stdout
    counts = dict(line.split(": ") for line in out.splitlines()
                  if ": " in line)
    return int(counts["count"]) + int(counts["in-pack"])


def _teardown_complete(sim) -> bool:
    repo = sim["repo"]
    sessions = repo / ".rebase-agent" / "sessions"
    anchors = subprocess.run(
        ["git", "for-each-ref", ANCHORS_NAMESPACE], cwd=repo,
        capture_output=True, text=True, check=True).stdout.strip()
    return (not sessions.exists() or not any(sessions.iterdir())) \
        and anchors == ""


def test_clean_simulation_leaves_zero_persistent_objects(sim_repo):
    before = _object_count(sim_repo)
    plan, obligations = _plan(sim_repo)
    report = simulate_plan(plan, sim_repo["git"],
                           obligations=obligations)
    assert report.ok
    assert report.tree_oid
    assert report.touched == ("net.py",)
    assert [(s.name, s.outcome) for s in report.stages] == [
        ("construction", "pass"), ("structural", "pass"),
        ("obligation_accounting", "pass"),
        ("cheap_validators", "pass"), ("gate", "skipped")]
    assert all(s.outcome in ("pass", "skipped")
               for s in report.stages)
    # THE TRANSACTION: main HEAD unchanged, object count unchanged,
    # the simulated tree does NOT exist in the main ODB, and the
    # scratch + anchors are gone — a discard is a plain rm
    assert report.main_head_after == sim_repo["head"]
    assert _object_count(sim_repo) == before
    exists = subprocess.run(
        ["git", "cat-file", "-e", report.tree_oid],
        cwd=sim_repo["repo"], capture_output=True)
    assert exists.returncode != 0
    assert _teardown_complete(sim_repo)


def test_structural_failure_still_tears_down(sim_repo):
    before = _object_count(sim_repo)
    plan, _ = _plan(sim_repo, span=(99, 100))
    report = simulate_plan(plan, sim_repo["git"])
    assert not report.ok
    assert report.stage("structural").outcome == "fail"
    assert any("does not fit" in r for r in report.reasons)
    assert _object_count(sim_repo) == before
    assert report.main_head_after == sim_repo["head"]
    assert _teardown_complete(sim_repo)


def test_overlap_operations_re_checked_never_trusted(sim_repo):
    # a hand-built plan carrying overlapping operations (past the
    # builder's own validation) — the simulation re-checks
    plan = ReplayPlan(source_commit=sim_repo["head"],
                      target_tree=sim_repo["tree"])
    plan.obligation_states["O1"] = _state()
    plan.obligation_states["O2"] = _state()
    plan.operations = [
        ReplayOperation("O1", "net.py", (2, 3), ("x",), "direct"),
        ReplayOperation("O2", "net.py", (3, 4), ("y",), "direct")]
    report = simulate_plan(plan, sim_repo["git"])
    assert not report.ok
    assert report.stage("structural").outcome == "fail"
    assert any("overlaps" in r for r in report.reasons)
    assert _teardown_complete(sim_repo)


def _state():
    return ReplayObligationState.DIRECT_TRANSPORT


def test_obligation_accounting_stage(sim_repo):
    plan, obligations = _plan(sim_repo)
    report = simulate_plan(plan, sim_repo["git"],
                           obligations=obligations)
    assert report.stage("obligation_accounting").outcome == "pass"
    # an obligation the plan never accounts => the stage fails
    # (RP2's whole-plan judge re-run inside the simulation)
    unaccounted = ReplayPlan(source_commit=sim_repo["head"],
                             target_tree=sim_repo["tree"])
    unaccounted.obligation_states["O1"] = _state()
    unaccounted.operations = [
        ReplayOperation("O1", "net.py", (2, 2),
                        ("    return 10",), "direct")]
    report2 = simulate_plan(unaccounted, sim_repo["git"],
                            obligations=[_obligation(),
                                         _obligation("O2",
                                                     span=(5, 5))])
    assert report2.stage("obligation_accounting").outcome == "fail"
    assert not report2.ok


def test_cheap_validators_stage(sim_repo):
    # unbalanced braces in the proposed content => the built-in
    # cheap validator fails the simulation
    plan, _ = _plan(sim_repo, content=("    return unbalanced(",))
    report = simulate_plan(plan, sim_repo["git"])
    assert report.stage("cheap_validators").outcome == "fail"
    assert any("unbalanced" in r for r in report.reasons)
    # a caller validator's reason fails the stage too
    plan2, _ = _plan(sim_repo)
    report2 = simulate_plan(
        plan2, sim_repo["git"],
        validators=(("style", lambda p, t: [f"{p}: return 10 "
                                            f"forbidden"]
                     if "return 10" in t else []),))
    assert report2.stage("cheap_validators").outcome == "fail"
    # a RAISING validator is a failed validator, never a crash
    plan3, _ = _plan(sim_repo)
    report3 = simulate_plan(
        plan3, sim_repo["git"],
        validators=(("boom", lambda p, t: (_ for _ in ()).throw(
            RuntimeError("x"))),))
    assert report3.stage("cheap_validators").outcome == "fail"
    assert any("validator raised" in r for r in report3.reasons)


def test_review_gate_skipped_and_construction_recorded_on_failure(
        sim_repo):
    # the review's probes, pinned: (1) a structurally-failing
    # simulation still records CONSTRUCTION pass (the scratch
    # materialized fine — the plan's spans were the problem; the
    # record used to be missing entirely), and (2) the gate is
    # SKIPPED with no simulated tree to gate (a gate over the
    # empty oid was noise — the failure already recorded itself)
    plan, _ = _plan(sim_repo, span=(99, 100))
    report = simulate_plan(plan, sim_repo["git"],
                           gate=lambda oid, texts: ["never runs"])
    assert report.stage("construction").outcome == "pass"
    assert report.stage("structural").outcome == "fail"
    assert report.stage("gate").outcome == "skipped"
    assert "no simulated tree to gate" == \
        report.stage("gate").detail
    assert not any("never runs" in r for r in report.reasons)


def test_the_empty_plan_simulates_to_the_target(sim_repo):
    # no operations at all: the construction is the target tree
    # itself — honestly ok, nothing to construct
    empty = build_replay_plan([], source_commit=sim_repo["head"],
                              target_tree=sim_repo["tree"])
    assert empty is not None
    report = simulate_plan(empty, sim_repo["git"])
    assert report.ok
    assert report.tree_oid == sim_repo["tree"]


def test_the_optional_gate(sim_repo):
    plan, obligations = _plan(sim_repo)
    # no gate => skipped, never a failure
    r1 = simulate_plan(plan, sim_repo["git"],
                       obligations=obligations)
    assert r1.stage("gate").outcome == "skipped"
    assert r1.ok
    # a rejecting gate fails the simulation (the optional gate is
    # still a gate)
    r2 = simulate_plan(plan, sim_repo["git"],
                       obligations=obligations,
                       gate=lambda oid, texts: ["compile failed"])
    assert r2.stage("gate").outcome == "fail"
    assert not r2.ok
    assert any("compile failed" in r for r in r2.reasons)
    # an accepting gate passes
    r3 = simulate_plan(plan, sim_repo["git"],
                       obligations=obligations,
                       gate=lambda oid, texts: [])
    assert r3.stage("gate").outcome == "pass"
    assert r3.ok
    assert _teardown_complete(sim_repo)


def test_rr_n21_duplicate_insertions_collide(sim_repo):
    # RR-N-21: two insertions at the same line ((k,k-1) empty
    # spans) — the naive overlap test evaluated k-1 < k and let
    # the duplicates through the re-check; the canonical rule
    # collides them
    plan = ReplayPlan(source_commit=sim_repo["head"],
                      target_tree=sim_repo["tree"])
    plan.obligation_states["O1"] = _state()
    plan.obligation_states["O2"] = _state()
    plan.operations = [
        ReplayOperation("O1", "net.py", (3, 2), ("x",), "direct"),
        ReplayOperation("O2", "net.py", (3, 2), ("y",), "direct")]
    report = simulate_plan(plan, sim_repo["git"])
    assert not report.ok
    assert report.stage("structural").outcome == "fail"
    assert any("overlaps" in r for r in report.reasons)
    assert _teardown_complete(sim_repo)


def test_rr16_26_new_file_creation_applies(sim_repo):
    """RR16-26: a NEW FILE is a pure insertion at line 1 of a file
    absent from the target tree — the only shape that can create one.
    Pre-fix, every new-file operation died as "not in the target
    tree" (git show :<f> cannot read what the tree does not carry),
    and the oracle turned that creation into a MISMATCH."""
    NEW = ("def fresh():\n"
           "    return 'brand new'\n")
    obligation = PatchObligation(
        obligation_id="N1", path="brand_new.py", operation="INSERT",
        source_span=(1, 0), target_span=(1, 0),
        preimage=(), postimage=tuple(NEW.split("\n")),
        state=ObligationState.RESOLVED_RESIDUAL,
        replacement=tuple(NEW.split("\n")))
    plan = build_replay_plan(
        [obligation], source_commit=sim_repo["head"],
        target_tree=sim_repo["tree"],
        transport_ops={"N1": {"file": "brand_new.py", "span": (1, 0),
                              "content": tuple(NEW.split("\n"))}})
    assert plan is not None
    seen: dict[str, str] = {}
    report = simulate_plan(
        plan, sim_repo["git"], obligations=[obligation],
        validators=(("capture",
                     lambda p, t: seen.setdefault(p, t) and []),))
    # the creation applied: clean structural pass, the new file
    # touched, and its simulated content byte-exact
    assert report.ok, report.reasons
    assert "brand_new.py" in report.touched
    assert not any("not in the target tree" in r
                   for r in report.reasons)
    assert seen["brand_new.py"] == NEW
    # untouched files never enter the sweep (touched is exactly
    # the plan's files) and the transaction still tears down
    assert "net.py" not in seen
    assert _teardown_complete(sim_repo)


def test_rr16_26_non_creation_shapes_on_absent_files_stay_rejected(
        sim_repo):
    """The exemption is a CREATION law, not an absent-file amnesty:
    a replacement on an absent file has nothing to replace, and two
    creations of the same file collide exactly as duplicate
    same-line insertions always have (RR-N-21)."""
    def _op(oid, span, content=("x",)):
        return ReplayOperation(
            obligation_id=oid, file="ghost.py", span=span,
            content=content, via="direct")

    from capybase.plan_simulate import _apply_operations
    texts = {"net.py": TARGET_TEXT.splitlines()}
    _, replace_reasons = _apply_operations(
        texts, [_op("g:replace:1", (1, 2))])
    assert any("is not in the target tree" in r
               for r in replace_reasons)
    _, insert_reasons = _apply_operations(
        texts, [_op("g:insert:1", (2, 1))])
    assert any("is not in the target tree" in r
               for r in insert_reasons)
    _, double = _apply_operations(
        {}, [_op("n:create:1", (1, 0), ("a", "b")),
             _op("n:create:2", (1, 0), ("c",))])
    assert any("overlaps another operation" in r for r in double)


def test_rr18_36_structural_failure_still_journals_every_stage(sim_repo):
    """RR18-36 DISPOSITIONED ALREADY-FIXED (the report quotes the
    pre-round-17 tree): the gate is never called on an empty tree
    oid — pinned byte-exactly by the existing review pin above. This
    witness freezes the OTHER half of the design the report's
    early-return blueprint would have removed: a structurally-
    failing simulation still journals obligation_accounting and
    cheap_validators (their own outcomes on the partially-applied
    texts are evidence), and ok is False from the structural fail
    alone."""
    plan, _ = _plan(sim_repo, span=(99, 100))
    report = simulate_plan(plan, sim_repo["git"],
                           gate=lambda oid, texts: ["never runs"])
    assert report.stage("structural").outcome == "fail"
    assert report.stage("gate").outcome == "skipped"
    # the stages the early-return blueprint would have skipped are
    # all journaled with their own outcomes
    for stage in ("construction", "structural",
                  "obligation_accounting", "cheap_validators",
                  "gate"):
        assert report.stage(stage) is not None, stage
    assert not report.ok
    assert not any("never runs" in r for r in report.reasons)


def test_rr20_50_phantom_line_does_not_host_operations(sim_repo):
    """RR20-50 (fails pre-fix: split-n left a PHANTOM trailing empty
    string, _n_lines read n+1 for an n-line file, and an operation at
    line n+1 'fit' — replacing the phantom with content silently
    STRIPPED the file's trailing newline (a noeol corruption) instead
    of being rejected as out of bounds; the blueprint's
    splitlines-plus-newline rewrite was REJECTED for corrupting
    genuine NOEOL blobs - the fix round-trips the convention
    explicitly instead)."""
    from capybase.plan_simulate import simulate_plan

    sim = sim_repo
    plan, _ = _plan(sim, content=("    return 99",),
                    span=(999, 999))
    # (999,999) is the API's shape for end-of-file; rebuild at n+1:
    import subprocess as _sp
    target = _sp.run(
        ["git", "-C", str(sim["repo"]), "show", "HEAD:net.py"],
        capture_output=True, text=True, check=True).stdout
    n_lines = len(target.splitlines())
    plan2, _ = _plan(sim, content=("    return 99",),
                     span=(n_lines + 1, n_lines + 1))   # the phantom line
    report = simulate_plan(plan2, sim["git"])
    # out of bounds: the file has n_lines lines, not n+1
    assert report.stage("structural").outcome == "fail"
    assert any("does not fit" in r for r in report.reasons)
    # control: the LEGAL last-line replace stays clean and the
    # trailing-newline convention round-trips (tree == git's own)
    import os
    plan3, _ = _plan(sim, content=("    return 99",),
                     span=(n_lines, n_lines))
    report3 = simulate_plan(plan3, sim["git"])
    assert report3.ok, report3.reasons
    intended = target.splitlines()
    intended[-1] = "    return 99"
    NL = chr(10)
    body = NL.join(intended) + NL
    env = dict(os.environ,
               GIT_INDEX_FILE=str(sim["repo"] / ".git" / "rr20-50-idx"))
    _sp.run(["git", "-C", str(sim["repo"]), "read-tree", sim["tree"]],
            env=env, check=True, capture_output=True)
    blob = _sp.run(
        ["git", "-C", str(sim["repo"]), "hash-object", "-w", "--stdin"],
        input=body, text=True, capture_output=True,
        check=True).stdout.strip()
    _sp.run(["git", "-C", str(sim["repo"]), "update-index", "--add",
             "--cacheinfo", f"100644,{blob},net.py"],
            env=env, check=True, capture_output=True)
    ref = _sp.run(["git", "-C", str(sim["repo"]), "write-tree"],
                  env=env, capture_output=True, text=True,
                  check=True).stdout.strip()
    os.remove(str(sim["repo"] / ".git" / "rr20-50-idx"))
    assert report3.tree_oid == ref


def test_rr20_54_content_splits_cannot_collide():
    """RR20-54 (fails pre-fix: plan_id hashed "".join(content) — the
    SAME text split differently across operations hashed
    identically, and the experience store conflated two different
    plans): the content hash is \\x1f-framed per element."""
    from capybase.replay_plan import ReplayOperation

    def _h(content):
        import hashlib
        return hashlib.sha256(
            "\\x1f".join(content).encode()).hexdigest()[:8]

    # the framing is the law under test — probe it through the same
    # join the plan_id uses
    assert _h(["ab", "c"]) != _h(["a", "bc"])
    assert _h(["a", "b", "c"]) != _h(["ab", "c"])
    # and identical splits stay identical
    assert _h(["a", "b"]) == _h(["a", "b"])
    # the plan-level identity: same ops -> same plan_id
    ops = [ReplayOperation(obligation_id="O1", file="f.py",
                           span=(1, 1), content=("a", "b"), via="x")]
    from capybase.replay_plan import ReplayPlan
    p1 = ReplayPlan(source_commit="c", target_tree="t", operations=ops)
    p2 = ReplayPlan(source_commit="c", target_tree="t", operations=[
                        ReplayOperation(obligation_id="O1", file="f.py",
                                        span=(1, 1), content=("ab",),
                                        via="x")])
    assert p1.plan_id != p2.plan_id      # pre-fix: identical ids


def test_rr27_05_chained_new_file_ops_and_validator_shapes(sim_repo):
    """RR27-05 (fails pre-fix on both legs): (A) a new file created
    by operation 1 was never recorded — the SECOND operation on the
    same new file (header at (1,0), body appended at (2,1)) read
    'not in the target tree' and a perfectly valid multi-part
    creation died in simulation (probe pre-fix verbatim). Files a
    prior operation created ride a created_files set: subsequent
    insertions attach; a genuinely ABSENT file (nothing created it)
    still refuses. (B) a caller validator returning None (the
    universal clean-pass convention) was ITERATED — the except arm
    read the clean pass as 'validator raised TypeError'; a scalar
    error string shredded into single-character messages. None is
    clean, a string is ONE message, an iterable rides as-is. And the
    teardown's sessions_dir.rmdir is guarded — a concurrent touch
    between the emptiness check and the rmdir must never crash the
    FINALLY path."""
    from types import SimpleNamespace as NS
    from unittest.mock import Mock
    from capybase.plan_simulate import _apply_operations

    # Leg A: the chained new-file plan applies cleanly (pre-fix:
    # 'O2: new.py is not in the target tree')
    op1 = Mock(file="new.py", span=(1, 0), content=["# header"],
               obligation_id="O1")
    op2 = Mock(file="new.py", span=(2, 1), content=["def f(): pass"],
               obligation_id="O2")
    new_texts, reasons = _apply_operations({}, [op1, op2])
    assert reasons == []
    assert new_texts["new.py"] == ["# header", "def f(): pass"]
    # a genuinely absent file still refuses (control)
    op3 = Mock(file="absent.py", span=(3, 2), content=["x"],
               obligation_id="O3")
    _, r2 = _apply_operations({"keep.py": ["a"]}, [op3])
    assert any("not in the target tree" in r for r in r2)

    # Leg B: the validator shapes THROUGH THE REAL LOOP (review
    # residual — the first cut pinned a local mirror that proved
    # nothing): None is a CLEAN pass (the stage passes, no
    # 'validator raised' reason), a scalar string is ONE message
    plan, _ = _plan(sim_repo)
    rep_none = simulate_plan(
        plan, sim_repo["git"],
        validators=(("quiet", lambda p, t: None),))
    assert rep_none.stage("cheap_validators").outcome == "pass"
    assert not any("quiet" in r for r in rep_none.reasons)

    plan2, _ = _plan(sim_repo)
    rep_str = simulate_plan(
        plan2, sim_repo["git"],
        validators=(("loud", lambda p, t: "one whole message"
                     if "return 1" in t else None),))
    assert rep_str.stage("cheap_validators").outcome == "fail"
    assert any(r == "loud: one whole message" for r in rep_str.reasons)


# ---------------------------------------------------------------------------
# REVIEW-REPORT-31 P5 (RR43-11/12, RF-894) — the coordinate laws
# ---------------------------------------------------------------------------

def test_rr43_11_empty_present_file_is_no_lines():
    """The created-file law's own comment bans [""] for ABSENT files
    while texts_from_text minted it for EMPTY-PRESENT ones — one
    phantom line, a (1,1) replace "fits", and injected content landed
    in a file that has nothing to replace."""
    from capybase.plan_simulate import _apply_operations, texts_from_text
    from capybase.replay_plan import ReplayOperation

    _, texts = texts_from_text(lambda f: "", ["e.py"])
    assert texts == {"e.py": []}
    # the (1,1) replace against the empty file declines
    work, reasons = _apply_operations(
        {"e.py": []},
        [ReplayOperation("O1", "e.py", (1, 1), ("injected",), "direct")])
    assert reasons and "does not fit" in reasons[0]
    # the absent file stays absent (the original law, unchanged)
    _, texts2 = texts_from_text(lambda f: None, ["gone.py"])
    assert "gone.py" not in texts2
    # the (1,0) pure insertion on an empty-present file still lands
    work2, reasons2 = _apply_operations(
        {"e.py": []},
        [ReplayOperation("O1", "e.py", (1, 0), ("line",), "direct")])
    assert not reasons2 and work2["e.py"] == ["line"]


def test_rr43_12_mid_chain_replace_past_eof_declines():
    """The validator counted every prior op as PURE INSERTION while the
    applier REPLACES — ops (1,0)[a,b], (2,2)[x,y,z], (5,5)[Q] on an
    absent file validated clean and the 'replace line 5' op APPENDED
    (['a','x','y','z','Q']). The validator replays net deltas: the
    chain has 4 lines after op 2, (5,5) does not fit, the plan
    declines."""
    from capybase.plan_simulate import _apply_operations
    from capybase.replay_plan import ReplayOperation

    ops = [
        ReplayOperation("O1", "n.py", (1, 0), ("a", "b"), "direct"),
        ReplayOperation("O2", "n.py", (2, 2), ("x", "y", "z"), "direct"),
        ReplayOperation("O3", "n.py", (5, 5), ("Q",), "direct"),
    ]
    work, reasons = _apply_operations({}, ops)
    assert reasons and "O3" in reasons[0] and "does not fit" in reasons[0]
    # the same chain with the tail op INSIDE the replayed extent lands
    ops_ok = [
        ReplayOperation("O1", "n.py", (1, 0), ("a", "b"), "direct"),
        ReplayOperation("O2", "n.py", (2, 2), ("x", "y", "z"), "direct"),
        ReplayOperation("O3", "n.py", (4, 4), ("Q",), "direct"),
    ]
    work2, reasons2 = _apply_operations({}, ops_ok)
    assert not reasons2 and work2["n.py"] == ["a", "x", "y", "Q"]
