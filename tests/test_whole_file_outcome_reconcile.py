"""Whole-file outcome reconciliation (s27-63): whole-file swaps
(true_side_portfolio, phase1 fast path, deletion-respect, midband)
replace per-unit candidates without recording outcomes — the bucket
classifier attributed the file to the stale mechanism (or saw nothing,
the ~77-case harvest gap). The reconciliation supersedes the stale
per-unit outcomes and appends the whole-file ones; the classifier
skips superseded outcomes.
"""

from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass, field
from pathlib import Path

from capybase.conflict_model import (
    ConflictUnit, CandidateResolution, ConflictSide)
from capybase.orchestrator import (
    UnitOutcome,
    StepResult,
    reconcile_whole_file_outcomes,
)

_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _load(name: str, path: Path):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_lrw = _load("live_eval_realworld_reconcile_tests",
             _SCRIPTS / "live_eval_realworld.py")


def _unit(path="f.rs", kind="text_marker_block"):
    return ConflictUnit(
        session_id="s", step_index=0, path=path, language="rust",
        unit_id=f"{path}:u", unit_kind=kind,
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text="", marker_span=(0, 1),
    )


def _cand(cid, prov):
    return CandidateResolution(
        candidate_id=cid, unit_id=cid, model_name="m",
        prompt_version="v", resolved_text="x", provenance=prov,
    )


def _whole_file_unit(path="f.rs"):
    u = _unit(path, kind="whole_file")
    u.marker_span = None
    return u


def test_reconcile_supersedes_stale_and_appends_whole_file():
    stale_unit = _unit()
    stale = UnitOutcome(
        unit=stale_unit,
        accepted=_cand("stale-llm", "plain_llm"))
    result = StepResult(step_index=0, outcomes=[stale])
    wf_unit = _whole_file_unit()
    pairs = [(wf_unit, _cand("f.rs:true_side_stage:current",
                             "deterministic_source_current_only_stage"))]
    n = reconcile_whole_file_outcomes(result, {"f.rs": pairs})
    assert n == 1
    assert stale.superseded is True
    fresh = [o for o in result.outcomes if not o.superseded]
    assert len(fresh) == 1
    assert fresh[0].accepted.provenance == (
        "deterministic_source_current_only_stage")


def test_classify_skips_superseded_outcomes():
    stale = UnitOutcome(
        unit=_unit(), accepted=_cand("stale-llm", "plain_llm"))
    stale.superseded = True
    fresh = UnitOutcome(
        unit=_whole_file_unit(),
        accepted=_cand("wf", "deterministic_source_current_only_stage"))
    bucket, mix = _lrw.classify_resolution_bucket([stale, fresh])
    # Without the skip, the stale plain_llm outcome would bucket the case
    # llm_one_shot even though the whole-file swap produced the file.
    assert bucket == "deterministic"
    assert mix == {"deterministic_source_current_only_stage": 1}


def test_classify_superseded_cegis_does_not_count():
    stale1 = UnitOutcome(unit=_unit(), accepted=_cand("a", "plain_llm"))
    stale2 = UnitOutcome(unit=_unit(), accepted=_cand("b", "plain_llm"))
    stale1.superseded = stale2.superseded = True
    fresh = UnitOutcome(
        unit=_whole_file_unit(),
        accepted=_cand("wf", "deterministic_source_replayed_only_stage"))
    bucket, mix = _lrw.classify_resolution_bucket([stale1, stale2, fresh])
    assert bucket == "deterministic"


def test_reconcile_ignores_per_unit_paths():
    """Deterministic per-unit pairs (original text_marker_block units)
    are NOT whole-file — their accurate outcomes are untouched."""
    unit = _unit()
    acc = _cand("conv", "deterministic_docs_union")
    outcome = UnitOutcome(unit=unit, accepted=acc)
    result = StepResult(step_index=0, outcomes=[outcome])
    n = reconcile_whole_file_outcomes(
        result, {"f.rs": [(unit, acc)]})
    assert n == 0
    assert outcome.superseded is False
    assert len(result.outcomes) == 1


def test_reconcile_is_idempotent():
    wf_unit = _whole_file_unit()
    pairs = [(wf_unit, _cand("wf", "deterministic_source_current_only_stage"))]
    result = StepResult(step_index=0, outcomes=[])
    n1 = reconcile_whole_file_outcomes(result, {"f.rs": pairs})
    n2 = reconcile_whole_file_outcomes(result, {"f.rs": pairs})
    assert (n1, n2) == (1, 0)
    assert len([o for o in result.outcomes if not o.superseded]) == 1


def test_reconcile_mixed_paths_only_touches_whole_file_paths():
    stale_wf = UnitOutcome(unit=_unit("wf.rs"),
                           accepted=_cand("stale", "plain_llm"))
    keep = UnitOutcome(unit=_unit("keep.rs"),
                       accepted=_cand("keep", "plain_llm"))
    result = StepResult(step_index=0, outcomes=[stale_wf, keep])
    reconcile_whole_file_outcomes(result, {
        "wf.rs": [(_whole_file_unit("wf.rs"),
                   _cand("wf", "deterministic_source_current_only_stage"))],
        "keep.rs": [( _unit("keep.rs"),
                      _cand("keep2", "deterministic_structural"))],
    })
    assert stale_wf.superseded is True
    assert keep.superseded is False


def test_f4_side_pick_carries_full_splice_not_fragment():
    """s27-66 (sqlite-0016): the F4 side-pick rung verified the FULL side
    splice but returned resolved_text = the unit's BLOCK fragment (118
    bytes) on a whole_file unit — the next _resolved_buffer treated the
    fragment as the entire file. Pins the actual contract: a whole_file
    unit's resolved_text round-trips VERBATIM through _resolved_buffer,
    so the rungs must carry file-scale text."""
    from capybase.orchestrator import _resolved_buffer
    wf_unit = _whole_file_unit()
    FILE_TEXT = "line-a\nline-b\n" + "x\n" * 100 + "line-z\n"
    out = _resolved_buffer(FILE_TEXT, [
        (wf_unit, _cand("wf", "deterministic_structural").model_copy(
            update={"resolved_text": FILE_TEXT}))])
    assert out == FILE_TEXT  # verbatim — a fragment here is the bug
    # And the incident's shape (fragment on a whole_file unit) produces
    # exactly the recorded 0.0046-class divergence:
    frag = _cand("wf", "deterministic_structural").model_copy(
        update={"resolved_text": "#ifndef X\n#  define X 1\n#endif"})
    out_frag = _resolved_buffer(FILE_TEXT, [(wf_unit, frag)])
    assert len(out_frag.splitlines()) == 3  # 118 bytes IS the file
def test_is_whole_file_delete_nonseed_multi_unit_still_false():
    from capybase.orchestrator import _is_whole_file_delete
    cand = _cand("x", "plain_llm").model_copy(update={"resolved_text": ""})
    assert _is_whole_file_delete([(_unit(), cand), (_unit(), cand)]) is False


def test_synthesize_mode_matches_extractor_contract():
    """s27-67b: {2}-only is replayed-absent (UA), {3}-only is current-absent
    (AU) — the old table labeled both AA, routing them to the marker path
    where the missing sibling stage crashed extraction."""
    from capybase.git_backend import _synthesize_mode
    assert _synthesize_mode({1: "a", 2: "b", 3: "c"}) == "UU"
    assert _synthesize_mode({2: "b", 3: "c"}) == "AA"      # both added, no base
    assert _synthesize_mode({1: "a", 2: "b"}) == "UA"      # replayed deleted
    assert _synthesize_mode({1: "a", 3: "c"}) == "AU"      # current deleted
    assert _synthesize_mode({2: "b"}) == "UA"              # synthesized shape
    assert _synthesize_mode({3: "c"}) == "AU"              # synthesized shape
    assert _synthesize_mode({1: "a"}) == "DD"              # both deleted


def test_acceptance_decide_skips_superseded():
    """s27-67b D5: a stale verifier-disagreement on a DISCARDED candidate
    must not force a Tier-C STOP when a whole-file swap produced the
    file."""
    import importlib.util as _ilu
    import sys as _sys
    _p = _SCRIPTS.parent / "src" / "capybase" / "acceptance.py"
    _spec = _ilu.spec_from_file_location("acceptance_mod", _p)
    acc = _ilu.module_from_spec(_spec)
    _sys.modules["acceptance_mod"] = acc
    _spec.loader.exec_module(acc)

    from types import SimpleNamespace as _NS
    # verifier_disagreement keys on the candidate's suspected_validator_error
    # flag; deterministic safety class comes from the provenance prefix.
    def _mk(superseded: bool):
        return _NS(
            unit=_unit(),
            accepted=_cand("stale", "plain_llm").model_copy(
                update={"suspected_validator_error": True}),
            validation=None, attempts=[],
            superseded=superseded,
        )
    live = acc.decide([_mk(False)], tests_passed=True)
    assert live.decision == "STOP" and live.tier == "C"  # disagreement stops
    skipped = acc.decide([_mk(True)], tests_passed=True)
    assert not (skipped.decision == "STOP" and skipped.tier == "C")


def test_a_repaired_buffer_is_recorded_as_one_whole_file_pair():
    """The coherence rung's ride-out, the import dedup and the verifier's
    repair of a portfolio side each replace the buffer after the pairs
    were accepted. Landed with the side's pairs, the accepted map, the
    accept report and the experience store described a composition whose
    re-splice the gate refused. The repaired text is recorded as one
    whole-file pair, and the reconciliation supersedes the stale ones."""
    from capybase.orchestrator import _repaired_buffer_pairs
    from capybase.provenance import provenance_mechanism

    stale_unit = _unit()
    stale = UnitOutcome(
        unit=stale_unit, accepted=_cand("stale-llm", "plain_llm"))
    result = StepResult(step_index=0, outcomes=[stale])
    repaired = "fn a() {}\nfn b() {}\n"
    pairs = _repaired_buffer_pairs(
        "f.rs", [stale_unit], "fn a() {}\n", repaired,
        provenance="deterministic_coherence_repair",
        model_name="coherence_repair")
    (wf_unit, wf_cand), = pairs
    assert wf_unit.unit_kind == "whole_file" and wf_unit.marker_span is None
    assert wf_cand.resolved_text == repaired
    assert provenance_mechanism(wf_cand.provenance) == "deterministic"
    reconcile_whole_file_outcomes(result, {"f.rs": pairs})
    assert stale.superseded is True
    fresh = [x for x in result.outcomes if x is not stale]
    assert len(fresh) == 1 and fresh[0].accepted is wf_cand
    assert fresh[0].accepted.resolved_text == repaired

    # the unit-loop seats write the repaired pairs into the accepted map
    src = Path(__file__).parent.joinpath(
        "..", "src", "capybase", "orchestrator.py").read_text()
    i = src.index("buffer = file_validation.resolved_text")
    assert "accepted_by_path[path] = _repaired_buffer_pairs(" in src[i:i + 700]
    j = src.index("buffer = deduped")
    # the dedup seat holds its pair until the gate has judged the text, and
    # the map takes it where the verdict passes
    assert "_dedup_pairs = _repaired_buffer_pairs(" in src[j:j + 900]
    k = src.index("accepted_by_path[path] = _dedup_pairs")
    assert ("if file_validation.passed and _dedup_pairs is not None:"
            in src[k - 200:k])
    # the signature-injection application: the injected text is the file's
    # resolution, not the composition the gate refused just before
    m = src.index("if _sig_val.passed:")
    assert ("_repaired_buffer_pairs(" in src[m:m + 1400]
            and "deterministic_signature_injection" in src[m:m + 1400])
    # ...and it is the gate's text that ships: a repaired copy, when the
    # gate judged one, not the buffer written before the verdict
    assert '_sig_val, "resolved_text",' in src[m:m + 900]
    # the final deterministic repair's ride-out: a recheck the coherence
    # rung repaired adopts the repaired text, and the map says so
    o = src.index("buffer = _det_val.resolved_text")
    assert ("_repaired_buffer_pairs(" in src[o:o + 700]
            and "deterministic_coherence_repair" in src[o:o + 700])


def test_the_repaired_buffer_mint_takes_no_pre_repair_pairs():
    """The helper took the pre-repair pairs as a parameter and never read
    them; its docstring says the mint derives from nothing in them. A
    reader of the signature concluded otherwise — that the repaired pair
    derives from the pairs it replaces."""
    import inspect
    from capybase.orchestrator import _repaired_buffer_pairs

    assert list(inspect.signature(_repaired_buffer_pairs).parameters) == [
        "path", "units", "original", "buffer", "provenance", "model_name"]


def test_the_injection_ships_the_text_the_gate_judged(tmp_path, monkeypatch):
    """The signature-injection probe writes the injected buffer, lets the
    whole-file gate judge it, and on a pass ships it. The gate can judge a
    REPAIRED copy — its coherence rung repairs the candidate before the
    verdict — and the probe shipped the text it wrote, not the one that
    passed: the dedup and coherence seats beside it carry the gate's
    repaired text into the buffer (R1: write what was validated). The
    injection seat does the same now; the whole-file pair it records
    carries the repaired text."""
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine
    from capybase.verification import VerificationResult
    from tests.test_probe_restore_belt import (
        _GAP, _INJECTED, _PATH, _TakesCurrent, _conflicted, _failing)

    #: the gate's repaired copy of the injected buffer
    _REPAIRED = _INJECTED + "int b;\n"
    repo = _conflicted(tmp_path)
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.policy.max_whole_file_repair_retries = 2
    orch = Orchestrator(
        cfg, repo=str(repo),
        resolution_engine=ResolutionEngine(cfg.model, client=_TakesCurrent()),
        out=lambda *_a, **_k: None)
    orch._step_seeded_files = set()

    def verify_file(*args, **kwargs):
        if kwargs.get("whole_is_pristine_side"):
            return _failing(["a pristine side that does not build"])
        if kwargs.get("whole_text") == _INJECTED:
            # the gate repaired the candidate before it passed
            return VerificationResult(
                candidate_id="f.c:file", unit_id="f.c:file", passed=True,
                hard_failures=[],
                features={"coherence_repair_applied": True},
                resolved_text=_REPAIRED)
        return _failing([_GAP])

    monkeypatch.setattr(orch.verification, "verify_file", verify_file)
    monkeypatch.setattr(
        orch.verification, "verify",
        lambda unit, cand, **kw: VerificationResult(
            candidate_id=cand.candidate_id, unit_id=unit.unit_id,
            passed=True, hard_failures=[], features={}))
    monkeypatch.setattr(orch, "_guarded_whole_file_repair",
                        lambda *a, **k: None)
    for door in ("_try_true_side_portfolio", "_try_side_takeover_rescue",
                 "_try_zero_resolution_round",
                 "_try_context_fault_round", "_try_artifact_regeneration",
                 "_f1_tier2_adjudicate", "_try_context_merge"):
        monkeypatch.setattr(orch, door, lambda *a, **k: None)
    result = orch._resolve_step()
    kinds = [e.event_type for e in orch.journal.read_events()]
    assert "signature_injection_applied" in kinds
    # the repaired text is what ships, on disk and on the record
    assert (repo / _PATH).read_text() == _REPAIRED
    standing = [o for o in result.outcomes
                if o.accepted is not None and not o.superseded]
    assert [o.accepted.resolved_text for o in standing] == [_REPAIRED]
    assert standing[0].accepted.provenance == "deterministic_signature_injection"
