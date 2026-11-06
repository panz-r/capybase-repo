"""REVIEW-REPORT-22 Round 34 — Phase 4 pins (accounting and
gate-truth): RR34-20 (finite loaders), 22 (the seam names its
signal; one risk scale), 25 (the outcome vocabulary), 35 (the NaN
floor), 36 (the context-tier gate), 37 (walls never fold
non-finite), 38 (NaN rung keys), 23 (the anchor axis), 30
(site-level exclusion), 24 (the registry pair), 07 (content in the
plan id), 39 (REFUTED first), 40 (the vacuous faces), 27 (atomic
priors), 26 (the body pair), 29 (the raising runner). RR34-28 is
doc-only (unpinned per RR33-36 precedent)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

REPO = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- 20

def test_rr34_20_nonfinite_models_die_at_load():
    """RR34-20 (fails pre-fix): float(d.get(...)) accepted JSON
    NaN/Infinity and the string 'nan' — a non-finite threshold made
    the logistic gate accept everything while appearing active; a
    NaN alpha killed should_escalate permanently. The family's own
    _float_value (finite-or-RAISE) at every loader field; corrupt
    models die in load's except -> None -> honest rules passthrough."""
    from capybase.calibration import (
        CalibrationModel, ConformalRiskModel,
    )
    nan = float("nan")
    for bad in (nan, float("inf"), "nan"):
        try:
            CalibrationModel.from_dict(
                {"type": "logistic", "coefficients": [0.1],
                 "threshold": bad})
            raise AssertionError(f"constructed with {bad!r}")
        except ValueError:
            pass
    try:
        ConformalRiskModel.from_dict(
            {"type": "conformal", "alpha": 0.1,
             "calibration_scores": [0.5, nan]})
        raise AssertionError("constructed with a NaN score")
    except ValueError:
        pass
    # load() -> None for a corrupt file (the honest passthrough)
    import json as _json
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "m.json"
        p.write_text('{"type": "logistic", "threshold": NaN}')
        assert CalibrationModel.load(p) is None


# ---------------------------------------------------------------- 22

def test_rr34_22_the_seam_names_its_signal_and_keeps_one_scale():
    """RR34-22 (fails pre-fix): the escalation reason asserted
    'p-value < alpha' unconditionally (false on a TECP-only fire)
    and risk_score stored the p-value (HIGH = safe) in a field whose
    convention is HIGH = risky — opposite polarity per model type."""
    from capybase.calibration import (
        CalibratedRiskEngine, ConformalRiskModel, _FEATURE_KEYS,
    )
    from capybase.conflict_model import VerificationResult
    from capybase.risk import RiskEngine as _RE

    # conformal p ~ 1 (safe), TECP entropy over threshold -> the
    # TECP arm alone fires
    m = ConformalRiskModel(coefficients=[0.0] * len(_FEATURE_KEYS),
                           intercept=10.0, alpha=0.1,
                           calibration_scores=[1.0, 1.0, 1.0],
                           tecp_entropy_threshold=1.0)
    eng = CalibratedRiskEngine(
        model=m, fallback=_RE(enable_recovery_retry=False))
    res = VerificationResult(
        candidate_id="c", unit_id="u", passed=True, hard_failures=[],
        features={"mean_token_entropy": 5.0})
    d = eng.decide(res, retry_count=0)
    assert d.action == "escalate"
    assert any("TECP entropy" in r for r in d.reasons)
    assert not any("p-value" in r and "TECP" not in r
                   for r in d.reasons)
    # ONE scale: higher-is-riskier — a safe p-value journals LOW
    # risk (pre-fix: risk_score = the p-value, maximally safe
    # numbers on an escalated decision inverted per model type)
    assert 0.0 <= d.risk_score <= 0.2

    # the conformal arm names the p-value
    m2 = ConformalRiskModel(coefficients=[0.0] * len(_FEATURE_KEYS),
                            intercept=10.0, alpha=0.1,
                            calibration_scores=[0.5] * 10)
    eng2 = CalibratedRiskEngine(
        model=m2, fallback=_RE(enable_recovery_retry=False))
    res2 = VerificationResult(
        candidate_id="c", unit_id="u", passed=True, hard_failures=[],
        features={})
    d2 = eng2.decide(res2, retry_count=0)
    assert d2.action == "escalate"
    assert any("conformal p-value" in r for r in d2.reasons)
    assert d2.risk_score > 0.8


# ---------------------------------------------------------------- 25

def test_rr34_25_unknown_outcomes_are_not_failures(tmp_path):
    """RR34-25 (fails pre-fix): every non-'accepted' outcome
    (typos, foreign values) coerced to the FAILURE label — success
    spelled wrong inflated the positive class and biased the fitted
    threshold. The exact vocabulary only; unknowns skipped."""
    from capybase.calibration import CalibrationDataset
    from capybase.memory.store import Experience, ExperienceStore

    from capybase.memory.store import HistoricalExample

    def _exp(outcome):
        return Experience(
            example=HistoricalExample(
                summary="s", language="python", path="a.py",
                conflict_kind="edit", base="b", current="c",
                replayed="r", resolved="x", validator_features={}),
            outcome=outcome)

    st = ExperienceStore(store_path=tmp_path / "store.jsonl")
    for o in ("accepted", "rejected", "escalated", "accepetd",
              "aborted", "safe_skipped"):
        st.append(_exp(o))
    ds = CalibrationDataset.from_store(st)
    assert len(ds.rows) == 3        # the typos and foreigns skipped
    assert sorted(r[1] for r in ds.rows) == [0.0, 1.0, 1.0]


# ---------------------------------------------------------------- 35

def test_rr34_35_nan_confidence_declines_at_the_floor():
    """RR34-35 (fails pre-fix): NaN is truthy, so `or 0.0` never
    replaced it and `NaN < floor` is False — the floor gate, the
    deterministic override, and the refusal message were ALL skipped
    and the candidate accepted at the tail."""
    from capybase.policy_strictness import StrictnessPolicy
    unit = NS(marker_span=None, base=NS(text="a\nb\nc\n"),
              current=NS(text="x\n"), replayed=NS(text="y\n"))
    val = NS(passed=True, hard_failures=[], warnings=[])
    sp = StrictnessPolicy(mode="unattended", min_confidence=0.6)
    ok, why = sp.should_accept(
        unit, NS(provenance="model",
                 self_reported_confidence=float("nan"),
                 resolved_text="a\nb\nc\n"), val)
    assert ok is False and "floor" in why
    # controls: a healthy confidence accepts; a NaN FLOOR clamps to
    # 0.0 (never disables the gate for everyone)
    ok2, _ = sp.should_accept(
        unit, NS(provenance="model", self_reported_confidence=0.9,
                 resolved_text="a\nb\nc\n"), val)
    assert ok2 is True
    sp_nan_floor = StrictnessPolicy(mode="unattended",
                                    min_confidence=float("nan"))
    ok3, why3 = sp_nan_floor.should_accept(
        unit, NS(provenance="model", self_reported_confidence=0.1,
                 resolved_text="a\nb\nc\n"), val)
    assert ok3 is False and "floor" in why3


# ---------------------------------------------------------------- 36

def test_rr34_36_the_context_tier_joins_the_load_gate():
    """RR34-36 (fails pre-fix): rank() reads the CONTEXT-tier
    solve_rate while the runtime validator's loop covered only
    mechanism+global — a NaN context rate passed and ordered
    arbitrarily; a STRING rate crashed rank inside the shadow's
    blanket except (the silent vanish the gate exists to prevent)."""
    from capybase.orchestrator import Orchestrator
    base = {"solve_rate": 0.5, "p90_wall_ms": 10}

    def _mk(cx):
        return {"mechanisms": {"m": dict(base, contexts={"c": cx})},
                "global": dict(base)}

    ok = Orchestrator._v1_snapshot_ok
    assert ok(_mk({"solve_rate": float("nan")})) is False
    assert ok(_mk({"solve_rate": "0.75"})) is False
    assert ok(_mk({"solve_rate": 0.9})) is True


# ---------------------------------------------------------------- 37

def test_rr34_37_nonfinite_walls_never_fold():
    """RR34-37 (fails pre-fix): `wall if isinstance(...)` folded
    NaN/inf (and bool) into the frozen artifact's medians/p90s —
    the replay twin refuses the poisoned snapshot and records
    train_snapshot as its residual; the producer now never poisons
    it (walls EXCLUDED, outcome counts kept, count named)."""
    from capybase.policy_v1 import learn
    rows = [
        {"mechanism": "m", "context": "", "outcome": "solved",
         "contribution": "unique_contribution",
         "wall_ms": float("nan")},
        {"mechanism": "m", "context": "", "outcome": "solved",
         "contribution": "unique_contribution", "wall_ms": 100.0},
        {"mechanism": "m", "context": "", "outcome": "solved",
         "contribution": "unique_contribution", "wall_ms": True},
    ]
    snap = learn(rows)
    m = snap["mechanisms"]["m"]
    assert m["p90_wall_ms"] == 100.0     # neither NaN nor bool(1)
    assert m["n"] == 1      # BOTH poisoned rows dropped (NaN + bool)
    src = (REPO / "src/capybase/policy_v1.py").read_text()
    assert '"trained_nonfinite_costs"' in src   # the audit names it


# ---------------------------------------------------------------- 38

def test_rr34_38_nonfinite_rungs_normalize_to_the_worst_end():
    """RR34-38 (fails pre-fix): NaN keys compared unequal to
    everything (the sort silently degraded to input order) and two
    distinct NaN objects hashed differently — the separating set
    counted garbage as separation -> preference=ESTABLISHED on
    evidence the docstring calls unprovable."""
    from capybase.comparator import ResolutionCandidate, rank_candidates

    def _c(name, structural_closeness, verdict="VALID"):
        return ResolutionCandidate(
            identity=name, current_verdict=verdict,
            structural_closeness=structural_closeness)

    nan_a, nan_b = float("nan"), float("nan")
    # the two-NaN tie: identical worst-end keys — NO separation, the
    # preference ABSTAINS (pre-fix: two distinct NaN objects hashed
    # differently -> separating -> ESTABLISHED on garbage)
    res = rank_candidates([_c("a", nan_a), _c("b", nan_b)])
    assert "structural_closeness" not in res.separating
    assert res.preference == "ABSTAINED"
    # control: a finite value against a NaN DOES separate (and the
    # finite candidate ranks first — the NaN sinks below UNKNOWN)
    res2 = rank_candidates([_c("a", nan_a), _c("c", 0.5)])
    assert [c.identity for c in res2.tie_set][0] == "c"
    assert "structural_closeness" in res2.separating


# ---------------------------------------------------------------- 23

def test_rr34_23_anchors_ride_the_newline_axis(tmp_path):
    """RR34-23 (fails pre-fix): the producer enumerated
    splitlines() space while the evidence windows index
    split("\\n") space — a form feed above a definition shifted
    EVERY anchor line and the ±3/±12 windows read the wrong region."""
    from capybase.search_expansion import SearchExpander
    root = tmp_path / "src"
    root.mkdir(parents=True)
    body = "x = 1\n\x0cdef target_sym():\n    pass\n"
    (root / "a.py").write_text(body, encoding="utf-8")
    exp = SearchExpander(tmp_path)
    # the REAL scan (the producer of anchor lines)
    out = [ln for _p, ln, _t, _r in exp._scan(r"target_sym")]
    # the "\n"-axis line number (the consumers' grid): the form
    # feed does NOT end a line there
    assert out == [2] and body.split("\n").index(
        "\x0cdef target_sym():") + 1 == 2
    # splitlines DISAGREES (the pre-fix producer's grid — the
    # explicit shift): it breaks the \x0c too
    assert [i + 1 for i, l in enumerate(body.splitlines())
            if "target_sym" in l] == [3]


# ---------------------------------------------------------------- 30

def test_rr34_30_site_level_exclusion(tmp_path):
    """RR34-30 (fails pre-fix): exclude_paths filtered whole FILES
    where the contract promises site-level removal — a file with
    the screened site at line 40 and a NEW candidate at line 90
    lost both."""
    from capybase.search_expansion import SearchExpander
    root = tmp_path / "src"
    root.mkdir(parents=True)
    (root / "a.py").write_text("def sym():\n    pass\n")
    (root / "b.py").write_text("def sym():\n    pass\n")
    exp = SearchExpander(tmp_path)
    res = exp.expand("moved_to_object", "sym",
                     exclude_paths={("src/a.py", 1)})
    paths = [str(h.anchor.repo_path) for h in res.hits]
    # the screened SITE is gone; the OTHER file's hit survives
    assert not any(p.endswith("a.py") for p in paths)
    assert any(p.endswith("b.py") for p in paths)
    # whole-file exclusion still available (the bare-path form)
    res2 = exp.expand("moved_to_object", "sym",
                      exclude_paths={"src/a.py"})
    paths2 = [str(h.anchor.repo_path) for h in res2.hits]
    assert not any(p.endswith("a.py") for p in paths2)


# ---------------------------------------------------------------- 24

def test_rr34_24_the_registry_keys_the_pair():
    """RR34-24 (fails pre-fix): the never-restart registry keyed by
    BARE symbol — unit B's same-named seed in another file was
    served unit A's accumulated answer and composed B's subject
    with A's chosen object without re-investigation."""
    src = (REPO / "src/capybase/investigation.py").read_text()
    i = src.index("self.registry")
    seg = src[i:i + 700]
    assert "dict[tuple[str, str], Correspondence]" in seg
    assert "self.registry.get((subject_path, symbol))" in src
    assert "self.registry[(subject_path, symbol)] = c" in src
    assert "self.registry.get(symbol)" not in src
    # the successor sweep pops EVERY path's entry for the symbol
    assert "if k[1] == _subj" in src


# ---------------------------------------------------------------- 07

def test_rr34_07_plan_ids_carry_content():
    """RR34-07 (fails pre-fix): the plan signature hashed
    origin/effect/file/mechanism/changed_lines — two plans
    differing only in new_text journaled ONE plan_id."""
    from capybase.cluster_repair import RepairApplication, \
        build_repair_plan

    def _plan(new_text):
        return build_repair_plan(
            [RepairApplication(
                file="a.py", new_text=new_text, mechanism="rename",
                evidence=("e",), changed_lines=(2,),
                rewrites=(("old", "new"),))],
            origin="model", scope=("a.py",),
            expected_effect="eliminate D0:x")

    assert _plan("a = new()\n").plan_id != \
        _plan("a = other()\n").plan_id
    assert _plan("a = new()\n").plan_id == \
        _plan("a = new()\n").plan_id


# ---------------------------------------------------------------- 39

def test_rr34_39_refuted_precedes_the_strict_proof_gate():
    """RR34-39 (fails pre-fix): the strict proof loop ran BEFORE
    the inherited REFUTED arm — a SATISFIED-key claim that was
    REFUTED and lacked upstream proof returned
    DEFERRED_TO_RESOLVER, never RESCUE_DECLINED (the rule_path
    named a signal that didn't decide)."""
    from capybase.plan_fabric_adapter import PREDICATE_FOR_PLAN_STATE
    from capybase.replay_plan import ReplayObligationState
    from capybase.policies import PlannerStrictPolicy

    class _Fab:
        def claim_state(self, k, current=None):
            return "REFUTED"

        def evidence_for(self, k):
            return []

    sat = (PREDICATE_FOR_PLAN_STATE[
        ReplayObligationState.ALREADY_SATISFIED], "o1", "c1")
    d = PlannerStrictPolicy().decide_keys(_Fab(), [sat])
    assert d.result == "RESCUE_DECLINED"
    assert d.rule_path == "v1:any-refuted"


# ---------------------------------------------------------------- 40

def test_rr34_40_the_vacuous_faces():
    """RR34-40 (fails pre-fix): RepairPolicy and PlannerPolicy
    lacked the `if not keys` face their two siblings carry — a
    zero-claim replay face journaled UNVERIFIED/DEFERRED instead of
    a named vacuous result."""
    from capybase.policies import PlannerPolicy, RepairPolicy

    class _Fab:
        def claim_state(self, k, current=None):
            return "ESTABLISHED"

        def evidence_for(self, k):
            return []

    d = RepairPolicy().decide_keys(_Fab(), [])
    assert d.result == "NO_CLAIMS" and d.rule_path == "v1:no-claims"
    d2 = PlannerPolicy().decide_keys(_Fab(), [])
    assert d2.result == "NO_OBLIGATIONS"


# ---------------------------------------------------------------- 27

def test_rr34_27_priors_saves_are_atomic(tmp_path, monkeypatch):
    """RR34-27 (fails pre-fix): save_priors was a plain write_text
    — a crash mid-write left truncated JSON, the only reader
    returns None, and priors were silently disabled for every later
    run (the family's ModelProfile.save got the tmp+PID+replace
    fix; the priors writer was left behind). MOVED-LAW (the R36
    review pass): the write now rides the shared atomic writer
    (RF-721), so the fault-injection seam is the helper's
    serialization step — the LAW is unchanged (a failing write
    leaves the original intact, no tmp)."""
    from capybase.calibration_priors import load_priors, save_priors
    p = tmp_path / "priors" / "table.json"
    save_priors({"t": {"n": 2}}, p)
    assert load_priors(p) == {"t": {"n": 2}}

    import capybase.atomic_io as aio
    real_dumps = aio.json.dumps

    def _torn(*a, **k):
        raise OSError("ENOSPC mid-write")

    monkeypatch.setattr(aio.json, "dumps", _torn)
    try:
        save_priors({"t": {"n": 9}}, p)
        raised = False
    except OSError:
        raised = True
    monkeypatch.undo()
    # the ORIGINAL table survives a failing write (pre-fix: the
    # plain write_text raised AND any partial state was the file's)
    assert raised
    assert load_priors(p) == {"t": {"n": 2}}
    # no tmp litter left behind
    assert not list(p.parent.glob("*.tmp.*"))


# ---------------------------------------------------------------- 26

def test_rr34_26_defines_body_keys_the_pair():
    """RR34-26 (fails pre-fix): defines_body kept a name-only key —
    a same-named definition in two files made rename recognition
    compare the wrong twin's body (the defines_by_path RR17-10 law
    two fields up never reached it)."""
    src = (REPO / "src/capybase/cross_commit.py").read_text()
    assert "defines_body.setdefault((path, e.name)," in src
    assert "syms.defines_body.get((_paths[0], name))" in src
    assert "Mapping[tuple[str, str], tuple[str, str]]" in src


# ---------------------------------------------------------------- 29

def test_rr34_29_a_raising_runner_terminates_with_the_audit():
    """RR34-29 (fails pre-fix): `outcome = runner()` was unguarded
    — a raising branch propagated out of the bounded loop: no
    SearchOutcome, the spent budget unaccounted, every prior
    attempt's audit discarded."""
    from capybase.search_history import (
        ORIGINAL_ESCALATION, SeriesSearchHistory, run_speculative_search,
    )

    class _Budget:
        def spend(self):
            pass

    hist = SeriesSearchHistory()

    def _pass():
        return "branch_ok"

    def _raise():
        raise RuntimeError("branch fault")

    out = run_speculative_search(
        [("k1", _pass), ("k2", _raise)], hist, _Budget(),
        run_branch=lambda r: r())
    assert out.outcome == ORIGINAL_ESCALATION
    assert out.stopped_by == "runner_error"
    assert [k for k, _ in out.attempts] == ["k1", "k2"]
    assert out.attempts[1][1] == "RuntimeError"
