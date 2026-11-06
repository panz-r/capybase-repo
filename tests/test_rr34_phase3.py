"""REVIEW-REPORT-22 Round 34 — Phase 3 pins (mechanism hygiene):
RR34-09 (the byte-safe todo read), 15 (masked + scope-qualified bare
evidence), 16 (the wire-error latch release), 19 (the post-loop
restore wrap — source form), 32 (candidate identity in the fabric
ids), 34 (the bare branch's own-file law)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

REPO = Path(__file__).resolve().parent.parent


def test_rr34_09_non_utf8_todo_never_raises(tmp_path):
    """RR34-09 (fails pre-fix): git writes pick lines carrying the
    subject's RAW bytes — a Latin-1 é raised UnicodeDecodeError (a
    ValueError, not OSError) out of capture_stopped_state, whose
    contract is "the fingerprint, or None"."""
    from tests.test_rewind_replay_c0a3 import _materialized
    from capybase.rewind_replay import capture_stopped_state

    _, _, target = _materialized(tmp_path)
    todo = target / ".git" / "rebase-merge" / "git-rebase-todo"
    assert todo.exists()
    todo.write_bytes(b"pick 0000000000 caf\xe9 fix\n")
    st = capture_stopped_state(target)      # pre-fix: raises
    assert st is None or isinstance(st.todo_picks, tuple)


def test_rr34_15_bare_evidence_needs_mask_and_scope():
    """RR34-15 (fails pre-fix): the widened bare-tail leg searched
    RAW text — '// struct bar {' comment ghosts and an unrelated
    bare `struct bar` in ANOTHER namespace minted merge blame for
    infra failures; true scoped evidence still found."""
    from capybase.verification import _linker_definition_evidence as E

    other_ns = ("namespace other {\n"
                "struct bar { int x; };\n}\nint main() { return 0; }\n")
    ghost = "// struct bar {\nint main() { return 0; }\n"
    assert not E("ns::Foo::bar", [other_ns])
    assert not E("ns::Foo::bar", [ghost])
    true_ev = "namespace ns {\nstruct bar { int x; };\n}\n"
    assert E("ns::Foo::bar", [true_ev])
    # a genuinely bare symbol keeps def-head evidence (no scope to
    # demand)
    assert E("bar", ["struct bar { int x; };\n"])


def test_rr34_16_wire_error_releases_the_consult_latch():
    """RR34-16 (fails pre-fix): the TRIED latch was written BEFORE
    the ask and the wire-error arm left decided empty — the next
    step's DECIDED gate passed and `path in tried` blocked the
    still-due consult with a bare None, journaled nowhere."""
    from capybase.composition_guard import intent_contradiction_consult
    import capybase.composition_guard as cg
    import capybase.decisions as dec

    orch = NS(
        config=NS(features=NS(intent_contradiction_consult=True),
                  model=NS(model="m")),
        _step_file_era={"f.py": {"vote": "current",
                                 "cur_churn": 100.0,
                                 "rep_churn": 900.0}},
        _intent_consult_decided=set(),
        # MOVED-LAW PIN (RF-702): the consult's no-repeat attribute
        # is the OutcomeLatch now (register/release at the door) —
        # the RR34-16 law unchanged, its carrier the shared latch.
        _intent_consult_tried=__import__(
            "capybase.outcome_latch", fromlist=["OutcomeLatch"]
        ).OutcomeLatch(),
        _step_file_sides={})
    unit = NS(original_worktree_text="l\n" * 50)
    accepted = [(unit, NS(model_name="other", provenance="x"))]
    real_due, real_ask = cg.intent_contradiction_due, dec.ask_question
    cg.intent_contradiction_due = lambda *a, **k: {
        "high_side": "replayed", "low_side": "current",
        "base_lines": 50, "union_share": 0.1, "high_churn": 900.0,
        "low_churn": 100.0, "vote": "current"}

    def _wire_down(*a, **k):
        raise RuntimeError("wire down")

    dec.ask_question = _wire_down
    try:
        r1 = intent_contradiction_consult(orch, "f.py", accepted, "b")
        assert r1 is not None
        assert r1[1] == "intent_contradiction_declined"
        assert r1[2].get("asked") is False
        assert "f.py" not in orch._intent_consult_tried
        # the still-due consult ASKS AGAIN (pre-fix: bare None)
        r2 = intent_contradiction_consult(orch, "f.py", accepted, "b")
        assert r2 is not None
        assert r2[1] == "intent_contradiction_declined"
        # control: a DECIDED take still declines at the top gate
        orch._intent_consult_decided.add("f.py")
        r3 = intent_contradiction_consult(orch, "f.py", accepted, "b")
        assert r3[1] == "intent_consult_declined"
    finally:
        cg.intent_contradiction_due = real_due
        dec.ask_question = real_ask


def test_rr34_19_the_post_loop_section_restores_on_raise():
    """RR34-19 (fails pre-fix): the post-loop seats (adjudication,
    fail-fast build probe, unit construction, takeover land) ran
    with the last probed side on disk and no try/restore — a raise
    escaped to the caller's belt and the end-of-step sweep staged
    the probed side (RR32-20 covered the in-loop exits only).
    Source-form pin (the wrap), per the house's orchestrator-seat
    precedent."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    i = src.index("if asym_winner is not None:")
    seg = src[max(0, i - 500):i + 6200]
    assert "RR34-19: the post-loop seats" in seg
    assert seg.index("try:") < seg.index("if asym_winner is not None:")
    j = seg.index("return [(unit, cand)], text, val")
    tail = seg[j:j + 400]
    assert "except Exception:" in tail
    assert "_restore_pre_probe()" in tail
    assert "raise" in tail


def test_rr34_32_record_ids_carry_candidate_identity():
    """RR34-32 (fails pre-fix): the three record ids keyed by
    stopped-commit + obligation with NO candidate identity —
    Fabric.from_events is first-wins on id, so the same stopped
    commit rescued at two steps DROPPED step 2's records and
    attached step 2's claims to step 1's evidence."""
    from capybase.evidence_fabric import EntityRef, Fabric
    from capybase.plan_fabric_adapter import adapt_replay_plan

    # the minimal observable: two adapters over the SAME stopped
    # commit, DIFFERENT candidates — the record ids must differ so
    # both passes survive a first-wins observe
    import inspect
    src = inspect.getsource(adapt_replay_plan)
    assert '_pass = f"{stopped_oid}:{cand.stable_id}"' in src
    # MOVED-LAW PIN (RF-708): the three id seats ride the
    # record_id() constructor now — the pass-identity law unchanged,
    # its carrier shared (adding a seat means using the constructor).
    assert 'record_id("plan", _pass, oid)' in src

    # behavioral: observing the same logical record under two
    # candidates keeps BOTH (first-wins drops one pre-fix)
    fab = Fabric()

    def _rec(rid):
        from capybase.evidence_fabric import (
            CLASS_DIRECT_OBSERVATION, EvidenceRecord, POLARITY_SUPPORT)
        return EvidenceRecord(
            id=rid, producer="replay-plan/build_replay_plan",
            producer_version="rp2",
            subjects=(EntityRef("plan_obligation", "o1"),),
            assertion="classified", polarity=POLARITY_SUPPORT,
            evidence_class=CLASS_DIRECT_OBSERVATION,
            independence_group="plan:p",
            scope=(), source_fingerprint="p")
    fab.observe(_rec(f"plan:stop1:{'cand-a'}:o1"))
    fab.observe(_rec(f"plan:stop1:{'cand-b'}:o1"))
    assert len(fab.records) == 2


def test_rr34_34_bare_entities_need_own_file_evidence():
    """RR34-34 (fails pre-fix): the bare-entity branch word-matched
    path_part across EVERY touched text — a comment '# calls
    verify_token' in an unrelated touched file admitted a dead-end
    candidate whose definition the trajectory deleted (fail-OPEN;
    RR22-39 scoped the qualified branch only)."""
    from capybase.backward_feed import (
        ADMITTED, ELIMINATED, admission_over_trajectory,
    )
    from capybase.series_counterexample import SeriesCounterexample

    def cx(regions, symbols):
        return SeriesCounterexample(
            originating_commit="abcd1234", failure_family="esc",
            witness="w", implicated_regions=regions,
            implicated_symbols=symbols).finalize()

    # the symbol appears ONLY in comments/strings of touched files —
    # the dead end is ELIMINATED (pre-fix: the raw any-file search
    # admitted it, fail-OPEN)
    c = cx([], ["verify_token"])
    a = admission_over_trajectory(
        c, {"other.py", "docs.md"},
        texts={"other.py": "# calls verify_token\nx = 1\n",
               "docs.md": 'note = "verify_token"\n'})
    assert a.decision == ELIMINATED
    # controls: a CODE definition in ANY touched file admits (a bare
    # identifier keeps RR16-06's fail-closed TEXT law — a definition
    # is code); no evidence at all stays eliminated
    a2 = admission_over_trajectory(
        c, {"other.py", "auth.py"},
        texts={"other.py": "# calls verify_token\nx = 1\n",
               "auth.py": "def verify_token(): pass\n"})
    assert a2.decision == ADMITTED
    a3 = admission_over_trajectory(
        c, {"other.py"},
        texts={"other.py": "# calls verify_token\nx = 1\n"})
    assert a3.decision == ELIMINATED
