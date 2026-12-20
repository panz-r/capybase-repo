"""S30-4c — the attribution funnel (scripts/attribution_funnel.py).

The registration's demand: per gate-failed case, the terminal stage and
exact decline reason across detected -> localized -> deterministic
repair -> model repair -> full gate, capturing root-before/after,
decline reasons, cluster size, and whether the candidate changed (else
"model attempted -> gate failed" cannot distinguish progress from
noise). These pins hold the stage derivation and the tolerant reads on
synthetic journals — the four duckdb cases it was built on live in the
flights, not the repo.
"""

from __future__ import annotations

import json
from pathlib import Path

import importlib.util
import sys


def _load_funnel():
    spec = importlib.util.spec_from_file_location(
        "attribution_funnel",
        Path(__file__).resolve().parent.parent
        / "scripts" / "attribution_funnel.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["attribution_funnel"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    return mod


_f = _load_funnel()


def _ev(seq: int, et: str, **payload) -> dict:
    return {"seq": seq, "event_type": et, "payload": payload}


GATE_FAIL = dict(
    passed=False, build_gate=True, verdict="unknown",
    attributed_merge_errors=[
        "src/a.cpp:15:91: error: no matching function for call to 'X()'"])


def test_full_regressed_path_derivates_terminal():
    """The 0120 shape: detect (legacy+causal+authority) -> deterministic
    declined -> model plan applied -> re-gate worse -> stall + rollback.
    The candidate DID change (then was restored)."""
    events = [
        _ev(1, "step_started", step=1),
        _ev(2, "tests_started", label="pre_continue", command="cmake --build build"),
        _ev(3, "tests_finished", **GATE_FAIL),
        _ev(4, "causal_validation", causal_interpretation="CANDIDATE_REGRESSION",
            candidate={"outcome": "FAIL", "diagnostics": 4},
            baseline={"outcome": "FAIL", "diagnostics": 1},
            new=4, root_new=1, families=1),
        _ev(5, "causal_authority_override",
            new_diagnostics=["src/a.cpp:15:91: error: no matching function"]),
        _ev(6, "micro_cegis_started", errors=["src/a.cpp:15:91: ..."]),
        _ev(7, "micro_cegis_declined", stage1_repaired=False, stage2_patched=False),
        _ev(8, "repair_clusters", roots=1, files=1, edits=6, symbols=0,
            coalesced=False),
        _ev(9, "causal_repair_model_rung", rung=3, name="typed_plan",
            accepted=True, operations=1),
        _ev(10, "causal_repair_round", round=1, plan_id="model-xyz",
             origin="model", expected_effect="eliminate D0:src/a.cpp:",
             applications=[{"file": "src/a.cpp", "mechanism": "typed_REPLACE_REGION"}]),
        _ev(11, "tests_started", label="pre_continue", command="cmake --build build"),
        _ev(12, "tests_finished", passed=False, build_gate=True,
            verdict="unknown", attributed_merge_errors=["src/a.cpp:16:1: error: x"] * 5),
        _ev(13, "causal_repair_progress", round=1,
            progress=[[1, 0, 0, 0, 0, 2], [17, 0, 0, 0, 1, 34]]),
        _ev(14, "causal_repair_rolled_back", touched=["src/a.cpp"],
            tree="abc"),
        _ev(15, "causal_repair_stalled", round=1, verdict="stall"),
    ]
    fun = _f.build_funnel("synthetic-0001", events)
    assert fun["gate_failures"][0]["causal"]["root_new"] == 1
    assert fun["gate_failures"][0]["authority_override"] is True
    det = fun["deterministic_repair"]
    assert det["attempted"] and det["declined"]
    assert fun["clusters"][0]["roots"] == 1
    assert fun["model_repair"]["rounds"][0]["applications"][0][
        "file"] == "src/a.cpp"
    assert fun["candidate_changed"] is True
    assert fun["model_repair"]["regate"]["attributed_n"] == 5
    assert fun["model_repair"]["stalled"]
    assert fun["model_repair"]["rolled_back_files"] == ["src/a.cpp"]
    assert fun["terminal_stage"] == "model_repair_regressed_or_stalled"


def test_unparseable_and_scope_declined_paths():
    """The 0046 shape (all rungs unparseable, nothing applied) and the
    0133 shape (plans accepted but every operation deferred by the
    one-op-per-file guard -> plan construction declined)."""
    unparseable = [
        _ev(3, "tests_finished", **GATE_FAIL),
        _ev(6, "micro_cegis_declined", stage1_repaired=False,
            stage2_patched=False),
        _ev(8, "repair_clusters", roots=105, files=1, edits=15, symbols=8,
            coalesced=True),
        _ev(11, "causal_repair_model_declined", rung=3,
            reason="unparseable or out-of-vocabulary proposal"),
        _ev(12, "causal_repair_model_declined", rung=4,
            reason="unparseable or out-of-vocabulary proposal"),
        _ev(13, "causal_repair_declined", round=1,
            reason="no repair application (obligation guard)"),
    ]
    fun = _f.build_funnel("synthetic-0046", unparseable)
    assert fun["terminal_stage"] == "model_plan_unparseable"
    assert fun["candidate_changed"] is False
    assert fun["clusters"][0]["roots"] == 105

    scope = [_ev(3, "tests_finished", **GATE_FAIL)]
    scope += [_ev(10, "causal_repair_model_rung", rung=3,
                  name="typed_plan", accepted=True, operations=1)]
    scope += [_ev(100 + i, "causal_repair_deferred",
                  file="src/matcher_factory.cpp",
                  mechanism="typed_REPLACE_REGION",
                  reason="one operation per file per plan; "
                         "re-attempts next round")
              for i in range(39)]
    scope.append(_ev(200, "causal_repair_declined", round=1,
                     reason="plan construction declined (op count / scope)"))
    fun2 = _f.build_funnel("synthetic-0133", scope)
    assert fun2["terminal_stage"] == "model_plan_scope_declined"
    assert fun2["model_repair"]["deferrals"] == {
        "one operation per file per plan; re-attempts next round": 39}
    assert fun2["candidate_changed"] is False


def test_no_gate_and_stage_priorities():
    assert _f.build_funnel("x", [])["terminal_stage"] == "no_gate_failure"
    # deferrals outrank plain declines when no round ever applied
    fun = _f.build_funnel("x", [
        _ev(3, "tests_finished", **GATE_FAIL),
        _ev(4, "causal_repair_model_declined", rung=3,
            reason="operation 0: CHANGE_MEMBER_ACCESS is a cross-file "
                   "transform (P35, gated on measured misses)"),
        _ev(5, "causal_repair_deferred", reason="one operation per file"),
    ])
    assert fun["terminal_stage"] == "model_plan_scope_declined"
    # a mixed decline set (not all unparseable) is not model_plan_unparseable
    fun2 = _f.build_funnel("x", [
        _ev(3, "tests_finished", **GATE_FAIL),
        _ev(4, "causal_repair_model_declined", rung=3,
            reason="unparseable or out-of-vocabulary proposal"),
        _ev(5, "causal_repair_model_declined", rung=4,
            reason="operation 0: call text not found in src/a.cpp"),
    ])
    assert fun2["terminal_stage"] == "model_plan_declined"


def test_repaired_case_derives_succeeded_stage():
    """S30-11b: a repair round followed by a PASSING gate closes the
    funnel — model_repair_applied alone read a success as an ambiguity
    (and last_regate_seq sat dead)."""
    events = [
        _ev(3, "tests_finished", **GATE_FAIL),
        _ev(7, "micro_cegis_declined", stage1_repaired=False,
            stage2_patched=False),
        _ev(9, "causal_repair_model_rung", rung=3, name="typed_plan",
            accepted=True, operations=1),
        _ev(10, "causal_repair_round", round=1, plan_id="model-ok",
             origin="model", expected_effect="eliminate D0",
             applications=[{"file": "src/a.cpp",
                            "mechanism": "typed_REPLACE_REGION"}]),
        _ev(12, "tests_finished", passed=True, build_gate=True,
            verdict="passed"),
    ]
    fun = _f.build_funnel("synthetic-fixed", events)
    assert fun["repaired"] is True
    assert fun["terminal_stage"] == "model_repair_succeeded"
    assert fun["candidate_changed"] is True


def test_terminal_rescue_attribution():
    """S30-12b: the funnel must attribute the terminal rescue — a beam
    conversion is a DETERMINISTIC-RESCUE attribution (split from model
    variance for the paired comparison), and the rescue check outranks
    no_gate_failure (a rescued case often has no gate failure at all —
    the exact bug this pin holds)."""
    rescued = [
        _ev(3, "candidate_validated", passed=False, hard_failures=["x"]),
        _ev(4, "terminal_arms_engaged", path="a.py", substrate_units=1),
        _ev(5, "terminal_arms_declined", path="a.py", arm="pystring",
            reason="not_string_failure", detected_line=None),
        _ev(6, "terminal_arms_declined", path="a.py", arm="boundary_glue",
            reason="no_compiling_variant", substrate_units=1),
        _ev(7, "terminal_beam_engaged", path="a.py", substrate_units=1),
        _ev(9, "terminal_beam_rescued", path="a.py"),
    ]
    fun = _f.build_funnel("synthetic-beam", rescued)
    assert fun["terminal_rescue"]["rescued_by"] == "beam"
    assert fun["terminal_stage"] == "terminal_beam_rescued"
    assert fun["terminal_rescue"]["arms_declined"][0] == {
        "arm": "pystring", "reason": "not_string_failure"}

    declined = [
        _ev(4, "terminal_arms_engaged", path="b.py", substrate_units=1),
        _ev(6, "terminal_beam_engaged", path="b.py", substrate_units=1),
        _ev(7, "mismatch_closer_declined", path="b.py", line=616,
            gate_still_fails=True),
        _ev(8, "side_pick_applied", side="replayed", path="b.py",
            hoisted=True),
        _ev(9, "terminal_beam_declined", path="b.py",
            reason="unchanged_assembly"),
    ]
    fun2 = _f.build_funnel("synthetic-decline", declined)
    assert fun2["terminal_rescue"]["rescued_by"] == ""
    assert fun2["terminal_stage"] == "no_gate_failure"
    assert fun2["terminal_rescue"]["rungs_applied"] == ["side_pick_applied"]
    reasons = {r["rung"]: r["reason"]
               for r in fun2["terminal_rescue"]["rungs_declined"]}
    assert reasons["mismatch_closer"] == "gate_still_fails"
    assert reasons["beam"] == "unchanged_assembly"


def test_infra_abstention_and_tolerant_reads(tmp_path):
    fun = _f.build_funnel("x", [
        _ev(3, "tests_finished", **GATE_FAIL),
        _ev(4, "gate_infra_abstain", signature="libtool_version_mismatch",
            site="causal_gate", evidence="libtool: Version mismatch ..."),
    ])
    assert fun["infra_abstentions"] == [{
        "seq": 4, "site": "causal_gate",
        "signature": "libtool_version_mismatch"}]
    # tolerant loading: a torn trailing JSON line never aborts the funnel
    jp = tmp_path / "journal.jsonl"
    jp.write_text(
        json.dumps(_ev(1, "step_started", step=1)) + "\n"
        '{"seq": 2, "event_type": "tests_finished", "payload": {'  # torn
    )
    events = _f._load_journal(tmp_path)
    assert len(events) == 1 and events[0]["event_type"] == "step_started"
    # the renderer never raises on a sparse funnel (this journal has a
    # gate failure and no repair layers at all -> detected-only)
    out = _f._render(fun, {"verdict": "ESCALATE", "matches_oracle": 0.5,
                           "reason": "compiler authority: ..."})
    assert "TERMINAL: gate_detected_only" in out
    assert "infra-abstain" in out


def test_terminal_rescue_retarget_captured():
    """S30-14b: the retarget (the diagnostic's line number belonged to a
    different buffer; the repair acted on the scan's line) is part of
    the rescue attribution — the funnel carries it."""
    events = [
        _ev(4, "terminal_beam_engaged", path="a.py", substrate_units=3),
        _ev(5, "mismatch_closer_retargeted", path="a.py",
            from_line=1936, to_line=1941),
        _ev(6, "mismatch_closer_applied", path="a.py", line=1941),
        _ev(7, "terminal_beam_rescued", path="a.py"),
    ]
    fun = _f.build_funnel("synthetic-retarget", events)
    assert fun["terminal_rescue"]["retargets"] == [{
        "from_line": 1936, "to_line": 1941}]
    assert fun["terminal_stage"] == "terminal_beam_rescued"
    assert fun["terminal_rescue"]["rungs_applied"] == [
        "mismatch_closer_applied"]
    out = _f._render(fun, None)
    assert "retarget 1936 -> 1941" in out


def test_assembly_pass_rescue_attributed_to_beam():
    """S30-20b: the assembly-pass rescue (the substrate itself passed the
    gate; the per-unit failures were skeleton noise) must attribute to
    the BEAM — the caller emits terminal_beam_rescued on the non-None
    return — and the funnel must record WHICH beam path rescued (the
    rung-based rescue and the assembly-pass rescue both say "beam"; only
    the assembly_pass flag separates them)."""
    events = [
        _ev(4, "terminal_beam_engaged", path="a.py", substrate_units=2),
        _ev(5, "beam_assembly_pass", path="a.py"),
        _ev(6, "terminal_beam_rescued", path="a.py"),
    ]
    fun = _f.build_funnel("synthetic-assembly-pass", events)
    assert fun["terminal_rescue"]["rescued_by"] == "beam"
    assert fun["terminal_rescue"]["assembly_pass"] is True
    assert fun["terminal_stage"] == "terminal_beam_rescued"
    out = _f._render(fun, None)
    assert "assembly_pass=1" in out


def test_unit_variant_injection_captured():
    """S30-16b: the unit-level variant injection is a funnel stage — the
    injected candidates and the FREEZE declines carry (the freeze events
    are M12-2's first negative corpus entries)."""
    events = [
        _ev(3, "candidate_validated", passed=False, hard_failures=["x"]),
        _ev(4, "unit_variant_injected", provenance="deterministic_string_close",
            candidate_id="u:1:0:c1:detvar"),
        _ev(5, "unit_variant_freeze_declined", family="closer",
            changed_lines=[5], region=[2, 3]),
        _ev(6, "candidate_accepted", candidate_id="u:1:0:c1:detvar"),
    ]
    fun = _f.build_funnel("synthetic-inj", events)
    assert fun["unit_variants"]["injected"] == [{
        "provenance": "deterministic_string_close",
        "candidate_id": "u:1:0:c1:detvar"}]
    assert fun["unit_variants"]["freeze_declined"] == [{
        "family": "closer", "changed_lines": [5], "region": [2, 3]}]
    out = _f._render(fun, None)
    assert "[unit-variants] injected=1 freeze_declined=1" in out


def test_typed_plan_stage_captured():
    """S30-21: the model typed-plan rung is a funnel stage — the
    engagements (family + the candidate's own defect line), the
    applications, and the honest declines carry; an applied typed plan
    does NOT change the terminal-stage vocabulary (the unit resolved;
    the case continues)."""
    events = [
        _ev(6, "typed_plan_engaged", unit_id="a.py:2-2",
            family="mismatched_closer", own_line=2, retry_count=2),
        _ev(7, "typed_plan_declined", unit_id="a.py:2-2",
            reason="own_text_still_defective"),
        _ev(8, "typed_plan_engaged", unit_id="a.py:2-2",
            family="mismatched_closer", own_line=2, retry_count=3),
        _ev(9, "typed_plan_applied", unit_id="a.py:2-2",
            candidate_id="c5", family="mismatched_closer"),
    ]
    fun = _f.build_funnel("synthetic-typed-plan", events)
    assert len(fun["typed_plan"]["engaged"]) == 2
    assert fun["typed_plan"]["engaged"][0] == {
        "family": "mismatched_closer", "own_line": 2, "retry_count": 2}
    assert fun["typed_plan"]["applied"] == [{
        "candidate_id": "c5", "family": "mismatched_closer"}]
    assert fun["typed_plan"]["declined"] == [
        {"reason": "own_text_still_defective"}]
    out = _f._render(fun, None)
    assert "[typed-plan] engaged=2 applied=1 declined=1" in out
    assert "engaged: mismatched_closer own_line=2" in out
    assert "declined: own_text_still_defective" in out


def test_result_pattern_events_all_in_funnel_vocabulary():
    """S30-17b: THE SYSTEMATIC VOCABULARY PIN — the funnel went blind to
    a new mechanism's events three times (beam, injection, fall-through)
    because coverage was add-hoc. The rule now: every orchestrator event
    whose name carries a RESULT pattern (applied/declined/rescued/
    engaged/injected/retargeted/succeeded/error) is either in the
    funnel's vocabulary or on the explicit non-funnel allowlist (the
    takeover/adjudication/portfolio internals the funnel deliberately
    does not stage). Adding a mechanism event without covering it fails
    HERE first."""
    import re
    from pathlib import Path
    import importlib.util
    # RF-811 moved-law carry: the journal-emitting code spans the
    # concern modules now; the scan reads all of them (the guarantee
    # must not silently narrow to the core file).
    orch_src = "".join(
        (Path(__file__).resolve().parent.parent
         / "src" / "capybase" / f"{_m}.py").read_text()
        for _m in ("orchestrator", "test_execution", "reporting", "interactive",
                "whole_file_sides", "adjudication_prompts",
                "deterministic_rungs", "takeover", "era_votes",
                "whole_file_outcomes", "cross_unit",
                "model_profiles", "critic_dedup", "micro_ops",
                "dup_definition_evidence", "diagnostic_text",
                "edit_patterns", "marker_sides", "unit_outcomes"))
    emitted = sorted(set(re.findall(
        r'journal\.emit\(\s*\n?\s*"([a-z_0-9]+)"', orch_src)))
    spec = importlib.util.spec_from_file_location(
        "af_vocab", Path(__file__).resolve().parent.parent
        / "scripts" / "attribution_funnel.py")
    af = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(af)
    #: Events with result-pattern names that the funnel deliberately
    #: does NOT stage (portfolio/adjudication/takeover internals —
    #: their outcomes surface through the case row and the rescue
    #: stages). Anything new must JOIN THE FUNNEL, not this list.
    NON_FUNNEL_ALLOWLIST = {
        "alternation_collapse_applied", "asymmetry_takeover_declined",
        "cascade_mechanism_error", "causal_confirmation_error",
        "causal_validation_error",
        "closure_declined", "combination_declined",
        # RR57-62: the phase-2 rungs' decline observability (the C4
        # journals — outcome-shaped names, not funnel outcomes)
        "majority_side_rescue_declined", "wf_rung_declined",
        "comment_fast_path_applied", "defer_to_ladder_declined",
        "defer_to_ladder_engaged", "defer_to_ladder_error",
        "defer_to_ladder_rescued", "era_election_engaged",
        "f1_tier2_adjudication_declined", "f1_tier2_side_build_declined",
        "gate_judge_unavailable", "inject_arbitration_declined",
        "phase1_fast_path_declined", "semantic_assurance_error",
        "side_takeover_rescue_declined", "strictness_declined",
        "churn_fallback_evidence_flip_declined",  # TRIAL-R102-b: the
        # evidence flip's observable decline when the recorded tree
        # failure never named the merged file — a takeover internal
        # like its sibling churn_fallback_evidence_flip (which carries
        # no result-pattern word) and side_takeover_rescue_declined;
        # the outcome surfaces through the rescue's landing and the
        # case row, not a funnel stage
        "side_collapse_merge_declined",  # TRIAL-R55 IC-ADVISORY-ROUTE:
        # the confident-neither merge round's observable decline —
        # adjudication internal like its whole_side_repair sibling;
        # the outcome surfaces through the case row and the take event
        "tree_absent_trigger_declined", "true_side_portfolio_declined",
        "whole_file_side_declined",  # M12-5c: the fragment guard's
        # observable decline — admission telemetry, not a funnel stage
        "decomposed_resolve_engaged",  # M12-6: the decomposition's
        # engagement telemetry, not a funnel stage
        "decomposed_resolve_declined",  # M12-6: the observable decline
        # (the delete-vs-rewrite shapes name themselves here)
        "decomposed_component_declined",  # one component's merge ask
        # declining inside a decomposition — admission telemetry, like
        # the resolve's own decline above; the surface is the case row
        "whole_side_repair_declined",
        "series_choice_point_retained",  # S30-72: the M13-9 retention
        # law's first orchestrator seat — adoption telemetry, not a
        # funnel stage
        "series_choice_point_declined",  # S30-72b: the observable
        # decline when the journal refuses the store attribute
        "zero_resolution_file_round_declined",  # S30-161c: the round's
        # observable decline — the honest escalation stands, no funnel
        # stage (the escalation itself is the outcome)
        "zero_resolution_file_round_rescued",  # S30-161c: the rescue
        # surfaces through the ship gate and the case row, not a stage
        "post_stop_model_round_declined",  # S31-C1: the round's honest
        # decline (gate or repair) — the escalation is the outcome
        "context_merge_declined",  # S30-175b: the leg's honest decline —
        # admission telemetry; the escalation is the outcome, not a stage
        "context_merge_applied",  # S30-175b: the landing surfaces through
        # _write_and_stage and the case row, not a funnel stage
        "context_merge_region_ids_dropped",  # the over-answer's named
        # drop (ids beyond the shown regions): the merge proceeds, the
        # landing surfaces through context_merge_applied
        "whole_file_region_round_declined",  # the region repair round's
        # decline — the caller falls back to its legacy path, so the
        # outcome surfaces through the ship gate and the case row, not a
        # funnel stage
        "repair_seed_declined",  # S30-195: the repair's seed-routing
        # decline (out-of-region failures) — the context-merge owns the
        # failure downstream; admission telemetry, not a funnel stage
        "repair_draw_declined",  # TRIAL-R42 IC7b: the model leg's
        # no-content-addressable-failure decline — admission telemetry
        # (the seed decline's sibling); the escalation is the outcome
        "routing_features",  # S30-74: the M13-8 post-candidate
        # feature telemetry at the accept funnel — phase-tagged
        "original_escalation_snapshot",  # S30-76: the recovery
        # loop's entry move — the M13-12 freeze, journaled with its
        # self-verification
        "series_recovery_declined",  # S30-81: the read-only
        # recovery stages' NAMED declines (the observability law)
        "series_attribution",  # S30-81: the M13-11 eligibility gate
        # + attribution over the retained points (telemetry; the
        # acting stages are later seats)
        "series_origin_selection",  # S30-81: the M13-13 selection
        "series_recovery_error",  # S30-81: fail-open observable
        "speculation_started",  # S30-83: the M13-12 namespaced
        # speculation bridge — speculative telemetry on the session
        # journal, filtered from the authoritative flow by prefix
        "speculation_branch_attempted",
        "speculation_counterevidence_found",
        "speculation_discarded",
        "series_on_demand_generation",  # S30-91: the M13-15
        # generation (the counterexample id + the bounded package;
        # the generated text NEVER rides an event)
        "series_forecast",  # S30-89: the scheduler's forecast
        # registration — M13-6's PURE METADATA (never a gate, a
        # rank, or a waived validation; the earned-LOW law)
        "series_adoption",  # S30-88: the adoption seat's outcome
        # (adopted with the invalidations/resume, or the all-fail
        # report's essentials — states never merge)
        "series_counterfactual",  # S30-86: the probe's seat — the
        # outcome + the REAL charge + the upgraded attribution
        # level (acts in scratch only)
        "series_sibling_evidence",  # S30-97: the M14-5 slice-1
        # sibling-evidence stage — the stopped item's own diff
        # mined + conflict-local correlated (COUNTS ONLY; the text
        # rides the stash, never the event)
        "series_scheduler_advisory",  # S30-102: the M14-4
        # consumption half — the scheduler's preparation
        # disciplines over the registered metadata (PURE
        # advisory: never a gate, never a rank)
        "series_prefetch",  # S30-105: the advisory's first ACTING
        # consumer — the caches-warm discipline over the remaining
        # series' object closure (every outcome named)
        "series_admission",  # S30-112: the M13-15 admission
        # gate's composition — the counterexample's series
        # constraints over the trajectory (violations ELIMINATE
        # from the speculative search, never flip the local
        # verdict)
        "spec_refs_swept",  # S30-121: the cross-restart namespace
        # sweep — the session reclaims its refs/capybase/spec/
        # <sid>/ namespace at journal construction (pre-crash
        # orphans deleted; every outcome counted, never blocks)
        # RR43-49: the _shadow_emit wrapper's patch-map/replay-plan
        # shadow-pass telemetry — real session-journal events (the
        # wrapper is a pass-through), staged by the planner's own
        # event vocabulary, not the repair funnel's stages
        "patch_map_error", "patch_map_rescued",
        "patch_map_partial_declined",
        "replay_plan_error", "replay_plan_rescue_declined",
        # RR46-83: the conflict-chain detector's NAMED advisory error —
        # journal-visible so the detector can't regress to always-empty
        # silently; an advisory telemetry event, never a funnel stage
        "conflict_chain_detector_error",
        "asym_era_take_declined",  # TRIAL-R62 IC-ASYM-NO-LLM: the
        # composition-gap seat's NAMED decline (not_asymmetry_class /
        # no_era_vote / era_vote_not_decisive) — admission telemetry
        # like its decomposed_resolve_declined sibling; the take
        # surfaces through the rescue accept and the case row
        "deletion_respect_swap_declined",  # the pre-stage swap's NAMED
        # decline (buffer_beyond_upstream): the buffer goes to the gate
        # unchanged — admission telemetry, never a funnel stage
        "side_take_reopen_declined",  # the suite-failure re-open of a
        # side-taken unit (side_take_reopen.py): every candidate decline
        # is journaled with its stage and reason; the landing shows as
        # side_take_reopened — admission telemetry, never a funnel stage
        "side_pick_declined",  # the side-pick rung's NAMED decline
        # (no_owning_unit): the pick changes the attributed unit only
        # — admission telemetry, never a funnel stage
    }
    result_pat = re.compile(
        r"(_applied|_declined|_rescued|_engaged|_injected|_retargeted"
        r"|_succeeded|_error)$")
    missing = [
        e for e in emitted
        if result_pat.search(e)
        and e not in af._FUNNEL_EVENTS
        and e not in NON_FUNNEL_ALLOWLIST]
    assert missing == [], (
        f"result-pattern events missing from the funnel vocabulary (and "
        f"not allowlisted): {missing}")
    # RR43-49 (RF-887): the THREE BLIND CHANNELS the plain
    # `journal.emit("name")` scan cannot see. (1) ALIAS emissions —
    # deterministic_rungs' passed-in `journal("name", ...)` callables
    # and orchestrator's `_shadow_emit("name", ...)` wrapper (a thin
    # pass-through to the real journal): the names are quoted literals
    # AT EMIT-SHAPED CALL SITES, so the scan widens to any
    # emit(/journal( caller. (2) The F-STRING emits' static suffix
    # classes (the {rung_label}_revalidation_error family) — each
    # class registered here, with the funnel's quarantine bucket the
    # staging for unknown INSTANCES. (3) Future emitters ride (1).
    alias_quoted = sorted({
        m for _m in (
            "orchestrator", "test_execution", "reporting", "interactive",
            "whole_file_sides", "adjudication_prompts",
            "deterministic_rungs", "takeover", "era_votes",
            "whole_file_outcomes", "cross_unit",
            "model_profiles", "critic_dedup", "micro_ops",
            "dup_definition_evidence", "diagnostic_text",
            "edit_patterns", "marker_sides", "unit_outcomes")
        for m in re.findall(
            r'(?:emit|journal)\(\s*\n?\s*"([a-z_0-9]+)"',
            (Path(__file__).resolve().parent.parent
             / "src" / "capybase" / f"{_m}.py").read_text())})
    missing_alias = [
        e for e in alias_quoted
        if result_pat.search(e)
        and e not in af._FUNNEL_EVENTS
        and e not in NON_FUNNEL_ALLOWLIST]
    assert missing_alias == [], (
        f"alias-channel result-pattern events missing from the funnel "
        f"vocabulary (and not allowlisted): {missing_alias}")
    # the dynamic f-string suffix classes: extracted from the emit
    # sites' static tails; each must be registered here (the funnel's
    # quarantine is their staging, so an unknown INSTANCE is visible —
    # but an unknown CLASS is a new blind channel)
    fstring_suffixes = sorted({
        (fstr.split("}")[-1] or None)
        for _m in ("orchestrator", "test_execution", "reporting",
                   "interactive", "whole_file_sides",
                   "adjudication_prompts", "deterministic_rungs",
                   "takeover", "era_votes", "whole_file_outcomes",
                   "cross_unit", "model_profiles", "critic_dedup",
                   "micro_ops", "dup_definition_evidence",
                   "diagnostic_text", "edit_patterns", "marker_sides",
                   "unit_outcomes")
        for fstr in re.findall(
            r'emit\(\s*\n?\s*f"([^"]*)"',
            (Path(__file__).resolve().parent.parent
             / "src" / "capybase" / f"{_m}.py").read_text())
        if "{" in fstr} - {None})
    KNOWN_DYNAMIC_SUFFIX_CLASSES = {
        "_revalidation_error", "_failed_revalidation",
        # window_ask's decline, one name per asking seat
        # ({seat}_prompt_over_window): a window measurement, never a
        # result — the seat's own decline record carries the outcome
        "_prompt_over_window"}
    unknown = [s for s in fstring_suffixes
               if s not in KNOWN_DYNAMIC_SUFFIX_CLASSES]
    assert unknown == [], (
        f"unknown dynamic-name suffix classes at emit sites: {unknown} "
        f"— teach the guard or the quarantine")
    assert fstring_suffixes, "the f-string scan must find the known sites"


def test_rr43_49_the_quarantine_stages_unknown_result_names():
    """The funnel never again silently drops an unknown result-pattern
    event: the f-string-derived rung name (rung_*_revalidation_error)
    and a new mechanism's decline land in the NAMED quarantine bucket —
    visible to the census, bounded (32), never staged as a rung."""
    events = [
        _ev(1, "rung_sbcr_revalidation_error", error="TypeError"),
        _ev(2, "some_new_mechanism_declined", reason="x"),
        _ev(3, "plain_telemetry_event"),
    ]
    fun = _f.build_funnel("synthetic-rr43-49", events)
    names = [q["event"] for q in fun["quarantine"]]
    assert "rung_sbcr_revalidation_error" in names
    assert "some_new_mechanism_declined" in names
    assert "plain_telemetry_event" not in names
    assert len(fun["quarantine"]) <= 32


def test_stage_rollback_annotates_the_deterministic_node():
    """RR-F-04-REVIEW: the seam's rollback event reaches the funnel —
    rollbacks counted, snapshot scope carried (the live read for the
    tree-integrity fix; a stage's un-shipped edits restored)."""
    events = [
        _ev(1, "step_started", step=1),
        _ev(2, "tests_started", label="pre_continue", command="make"),
        _ev(3, "tests_finished", **GATE_FAIL),
        _ev(4, "micro_cegis_started", errors=["src/a.cpp:15:91: ..."]),
        _ev(5, "micro_cegis_patch", kind="duplicate_delete",
            path="src/a.cpp", symbol="X"),
        _ev(6, "micro_cegis_stage_rollback", paths=["src/a.cpp",
                                                    "src/b.cpp"]),
        _ev(7, "micro_cegis_declined", stage1_repaired=True,
            stage2_patched=False),
    ]
    fun = _f.build_funnel("synthetic-rr4", events)
    det = fun["deterministic_repair"]
    # the real shape: stage 1 WROTE (stage1_repaired=True), its re-gate
    # failed, the rollback fired, the function declined — the funnel's
    # own "declined" flag means "nothing repaired", so it is False here.
    assert det["attempted"] and det["stage1_repaired"]
    assert det["declined"] is False
    assert det["rollbacks"] == 1
    assert det["rollback_paths"] == 2
