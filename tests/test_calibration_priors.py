"""Calibrated confidence — historical per-class priors (design P3's
final piece). Priors ANNOTATE review decisions; they never flip a tier
(evidence decides — a prior alone promoting would be the
resolver-decides-safety mistake in statistical dress)."""

from __future__ import annotations

from capybase.acceptance import decide
from capybase.calibration_priors import (
    derive_priors,
    load_priors,
    prior_for,
    prior_reason,
    save_priors,
)


def test_derive_priors_excludes_denominator_classes():
    records = (
        [{"language": "python", "verdict": "PASS"}] * 70
        + [{"language": "python", "verdict": "WORKING"}] * 10
        + [{"language": "python", "verdict": "ESCALATE"}] * 20
        # excluded: no resolution outcome
        + [{"language": "python", "verdict": "ESCALATE",
            "terminal_reason": "SAFE_SKIP"}] * 5
        + [{"language": "c", "verdict": "ESCALATE"}] * 2
    )
    priors = derive_priors(records)
    # python: n=100, pass=70 — WORKING is a graded success, NOT a pass.
    assert priors["python"] == {"n": 100, "pass_rate": 0.7}
    # tiny classes are still derived (the MINIMUM applies at lookup).
    assert priors["c"]["n"] == 2


def test_prior_for_requires_meaningful_sample():
    priors = {"python": {"n": 100, "pass_rate": 0.7},
              "c": {"n": 2, "pass_rate": 0.5}}
    assert prior_for(priors, "python") == {"n": 100, "pass_rate": 0.7}
    assert prior_for(priors, "c") is None       # below the minimum (20)
    assert prior_for(priors, "rust") is None    # absent class
    assert prior_for(None, "python") is None    # priors disabled


def test_roundtrip(tmp_path):
    priors = {"python": {"n": 214, "pass_rate": 0.92}}
    save_priors(priors, tmp_path / "p" / "priors.json")
    assert load_priors(tmp_path / "p" / "priors.json") == priors
    assert load_priors(tmp_path / "absent.json") is None


class _U:
    unit_id = "u1"


class _V:
    features = {"syntax_passed": True, "markers_remaining": False}
    warnings = []


class _C:
    provenance = "plain_llm"
    suspected_validator_error = False


class _O:
    unit = _U(); unit_id = "u1"; validation = _V(); accepted = _C()


def test_prior_annotates_but_never_flips_tier():
    prior = {"n": 214, "pass_rate": 0.92}
    with_p = decide([_O()], True, class_prior=prior)
    without = decide([_O()], True)
    # Same tier/decision — the prior only informs the review reasons.
    assert (with_p.tier, with_p.decision) == (without.tier, without.decision)
    assert prior_reason(prior) in with_p.reasons
    assert not any("calibration" in r for r in without.reasons)

    weak = {"n": 40, "pass_rate": 0.35}
    with_weak = decide([_O()], True, class_prior=weak)
    assert (with_weak.tier, with_weak.decision) == ("B", "PROPOSE_FOR_REVIEW")
    assert prior_reason(weak) in with_weak.reasons


def test_rr19_34_utf8_pair_and_symmetric_case_normalization(tmp_path):
    """RR19-34 (leg 1 fails pre-fix under a non-UTF-8 locale; leg 2 fails
    pre-fix on the hand-edited shape). CALIBRATION: the report's LANG=C
    scenario is unreachable for PRODUCED tables — save_priors writes with
    json.dumps' default ensure_ascii=True (pure ASCII output), so the
    encoding fix is the read half of the write/read pair, serving
    hand-edited tables; the blanket except is the documented disable
    contract, unchanged. The case fix is SYMMETRIC (table keys AND lookup
    lowered) — the pipeline's own keys/lookups read unit.language
    verbatim on both sides, and the blueprint's lookup-only lowercasing
    would have broken that verbatim pipeline."""
    import locale as _locale
    from capybase.calibration_priors import load_priors, prior_for
    # leg 1: a non-ASCII table loads under an ASCII-preferred locale
    p = tmp_path / "priors.json"
    p.write_text('{"pythön": {"n": 50, "pass_rate": 0.8}}',
                 encoding="utf-8")
    real = _locale.getpreferredencoding
    _locale.getpreferredencoding = lambda do_cache=False: "ascii"
    try:
        loaded = load_priors(p)
    finally:
        _locale.getpreferredencoding = real
    assert loaded == {"pythön": {"n": 50, "pass_rate": 0.8}}
    # leg 2: symmetric normalization — hand-edited caps meet any case
    assert prior_for({"Python": {"n": 50, "pass_rate": 0.9}}, "python") == {
        "n": 50, "pass_rate": 0.9}
    assert prior_for({"python": {"n": 50, "pass_rate": 0.9}}, "Python") == {
        "n": 50, "pass_rate": 0.9}
    # the verbatim pipeline shape is untouched, and the n>=20 law holds
    assert prior_for({"python": {"n": 50}}, "python")["n"] == 50
    assert prior_for({"python": {"n": 19, "pass_rate": 1.0}}, "python") is None


def test_rr26_01_normalized_bins_and_tolerant_load(tmp_path):
    """RR26-01 (probe verbatim: 12 'Python' + 10 'python' PASS
    records split into two bins, prior_for folded the lookup keys
    and clobbered one with the other — n read 10, below the 20
    minimum, valid priors discarded; load_priors returned a JSON
    list verbatim and prior_for crashed AttributeError at
    .items(); a lowercased 'pass' verdict counted as a failure,
    pass_rate 0.0). Keys normalize at INGESTION, verdicts fold
    case-insensitively, and malformed tables disable priors."""
    import json

    from capybase.calibration_priors import (
        derive_priors, load_priors, prior_for)

    records = ([{"language": "Python", "verdict": "PASS"}] * 12
               + [{"language": "python", "verdict": "PASS"}] * 10)
    priors = derive_priors(records)
    assert list(priors.keys()) == ["python"]
    assert priors["python"]["n"] == 22
    got = prior_for(priors, "python")
    assert got == {"n": 22, "pass_rate": 1.0}
    # the lookup fold still matches padded/upper queries
    assert prior_for(priors, "  PYTHON ") == got
    # lowercased verdicts count as passes
    low = derive_priors(
        [{"language": "python", "verdict": " pass "}] * 3)
    assert low["python"]["pass_rate"] == 1.0
    # a whitespace-only language reads the '?' bin
    q = derive_priors([{"language": "  ", "verdict": "PASS"}])
    assert list(q.keys()) == ["?"]

    # malformed tables disable priors, never crash the caller
    for payload in ("[]", "42", '"str"', '{"python": 5}'):
        f = tmp_path / "p.json"
        f.write_text(payload, encoding="utf-8")
        assert load_priors(f) is None, payload
    good = tmp_path / "g.json"
    good.write_text(json.dumps(
        {"python": {"n": 25, "pass_rate": 0.9}}), encoding="utf-8")
    assert prior_for(load_priors(good), "python")["n"] == 25
    # prior_for itself tolerates any non-dict input
    assert prior_for([], "python") is None
    assert prior_for([1], "x") is None
    assert prior_for(None, "x") is None
