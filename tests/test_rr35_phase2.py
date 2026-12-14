"""REVIEW-REPORT-23 Round 35 — Phase 2 pins (calibration truth):
RR35-02 (the existing-config seam wired), RR35-03 (positive_int),
RR35-07 (degenerate factors refuse, RF-714), RR35-19/25 (the finite
wall + serializer, RF-717), RR35-20 (the overlap refusal), RR35-21
(the reader lockstep), RR35-39 (the tier-a bar wall, RF-722)."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src" / "capybase"


# ---------------------------------------------------------------- 02

def test_rr35_02_the_preserve_seam_is_wired():
    """RR35-02 (fails pre-fix): the too-small-corpus guard's preserve
    contract had a dead input — the sole caller never passed
    existing_profile, so every --task config_merge calibrate
    (corpus 2 < 15) silently returned defaults while the decision
    text said "keeping existing config". The seam is wired end to
    end: the CLI passes the prior, run_calibration forwards the
    PROMPT too, and the text names what was actually kept."""
    from capybase.calibration_corpus import set_active_task_type
    from capybase.probes import MechanismChoices, probe_two_phase

    set_active_task_type("config_merge")   # corpus 2 < 15: guard fires
    hand_tuned = MechanismChoices(
        samples=5, two_pass=True, plan_search=True, prompt_variants=True,
        diverse_sampling=False, enable_self_consistency=True)

    class _Boom:
        def __getattr__(self, name):
            raise AssertionError("the guard must return before any ask")

    tp, choices, prompt = probe_two_phase(
        _Boom(), None, existing_choices=hand_tuned)
    assert tp.ok is False
    assert "keeping existing config" in tp.detail
    assert choices.samples == 5 and choices.two_pass is True
    # no prior fed: the guard records the BASE config, not fresh
    # defaults — a default-seeded keep silently downgrades a tuned
    # TOML when the saved profile is applied over it at run time —
    # and the text says which configuration was recorded
    from capybase.config import ModelConfig
    base_cfg = ModelConfig(samples=3, diverse_sampling=True)
    tp2, choices2, _ = probe_two_phase(_Boom(), base_cfg)
    assert "no stored config to keep — base config recorded" \
        in tp2.detail
    assert choices2.samples == 3
    assert choices2.diverse_sampling is True
    # the wiring legs (source-form): the CLI passes the prior and
    # run_calibration forwards the prompt profile
    cli_src = (SRC / "cli.py").read_text(encoding="utf-8")
    assert "existing_profile=_prior" in cli_src
    probes_src = (SRC / "probes.py").read_text(encoding="utf-8")
    # RR61-07's wave: the forwarding now UNWRAPS the section (the
    # guard path returns the value as prompt_winner; the bare
    # .prompt section crashed the pp_result construction one line
    # before the note dispatch)
    assert "existing_profile=(\n                # RR61-07" \
        in probes_src
    assert "existing_profile.prompt.profile" in probes_src


# ---------------------------------------------------------------- 03

def test_rr35_03_window_readers_wall_infinity_and_bool():
    """RR35-03 (fails pre-fix): the three context-window readers did
    `isinstance(v, (int, float)) and v > 0: int(v)` — a JSON
    Infinity passed both checks and int(inf) raised OverflowError
    OUTSIDE the probe's try (the "never raises" law's hole), and
    JSON true became a 1-token window."""
    from capybase.probes import _read_window_from_entry
    # inf: falls through to the next field (pre-fix: OverflowError)
    assert _read_window_from_entry(
        {"context_length": float("inf"), "context_window": 8192}) \
        == (8192, "context_window")
    # bool: refused by name (pre-fix: int(True) == 1)
    assert _read_window_from_entry({"context_length": True}) is None
    # healthy + zero/negative unchanged
    assert _read_window_from_entry({"context_length": 4096}) == (4096,
                                                                 "context_length")
    assert _read_window_from_entry({"context_length": 0}) is None
    assert _read_window_from_entry({"context_length": -8}) is None


# ---------------------------------------------------------------- 07

def test_rr35_07_degenerate_factor_manufactures_nothing():
    """RR35-07 (fails pre-fix): a degenerate factor (low == high — the
    samples axis whenever the configured samples >= 3) put every
    point in `highs` (the == high check runs first), left `lows`
    empty, mean_lo = 0.0, and the <2 fallback shipped the group mean
    as a REAL effect and t-statistic for a factor that never
    varied. No-evidence reads as None now; the builder drops the
    degenerate axis; rank_factors gives it honest zero weights."""
    from capybase.calibration_design import (
        DesignPoint, Factor, effect_tstats, main_effects, rank_factors,
    )
    degenerate = Factor("samples", 3, 3)
    real = Factor("layout", "a", "b")
    design = [DesignPoint("p1", {"samples": 3, "layout": "a"}),
              DesignPoint("p2", {"samples": 3, "layout": "b"})]
    scores = [0.9, 0.2]
    me = main_effects(scores, design, [degenerate, real])
    assert me["samples"] is None          # pre-fix: 0.55 (the mean)
    assert me["layout"] == pytest.approx(-0.7)
    ts = effect_tstats(scores, design, [degenerate, real])
    assert ts["samples"] is None
    rk = rank_factors(scores, design, [degenerate, real])
    assert rk[0].name == "layout"         # the real factor ranks first
    assert rk[1].name == "samples" and rk[1].effect == 0.0
    # the builder drops the degenerate axis (source-form + behavior
    # through the catalog): the samples Factor for base samples=3 is
    # low=3 high=3 — excluded by the low != high gate
    src = (SRC / "probes.py").read_text(encoding="utf-8")
    assert "and all_factors[name].low != all_factors[name].high" in src


# ---------------------------------------------------------------- 19 + 25

def test_rr35_19_the_envelope_walls_non_finite():
    """RR35-19 (fails pre-fix): RR25-17's wall covered the isotonic
    points only — a NaN red_threshold (the RUNTIME RETRIEVAL FLOOR)
    loaded ok=True and `s >= NaN` is False for every candidate:
    semantic retrieval returned [] forever, silently. Every envelope
    seat crosses the finite reader now; non-finite input becomes the
    documented default."""
    from capybase.embeddings_calibration import (
        DEFAULT_MIN_SIMILARITY, EmbeddingCalibration,
    )
    d = {"model": "m", "ok": True, "zones": {"red": float("nan")},
         "min_similarity": float("nan")}
    cal = EmbeddingCalibration.from_dict(d)
    assert cal.red_threshold == 0.0        # pre-fix: nan
    assert cal.min_similarity == DEFAULT_MIN_SIMILARITY
    # the string spelling (RR34-20's mechanism) walls too
    d2 = {"model": "m", "ok": True, "zones": {"red": "nan"}}
    cal2 = EmbeddingCalibration.from_dict(d2)
    assert cal2.red_threshold == 0.0


def test_rr35_25_no_inf_token_persists():
    """RR35-25 (fails pre-fix): _mad_ratio manufactures float('inf')
    for the baseline-MAD-0 state and the serializer lacked
    allow_nan=False — a bare Infinity token persisted into the
    load-bearing profile JSON. The drift telemetry serializes None;
    the profile save refuses non-finite output at the seat."""
    from capybase.embeddings_calibration import (
        DriftReport, _mad_ratio,
    )
    assert _mad_ratio(0.3, 0.0) == float("inf")   # the in-memory law kept
    dr = DriftReport(drifted=False)
    object.__setattr__(dr, "related_mad_ratio", float("inf"))
    out = dr.to_dict()
    assert out["related_mad_ratio"] is None    # pre-fix: Infinity
    # the profile serializer leg: ModelProfile.save rides the shared
    # atomic writer (allow_nan=False) — source-form
    src = (SRC / "calibration_profile.py").read_text(encoding="utf-8")
    assert "atomic_write_json(path, self.to_dict(), indent=2)" in src


# ---------------------------------------------------------------- 21

def test_rr35_21_the_reader_refuses_lockstep_violations():
    """RR35-21 (fails pre-fix): RR25-09 made the WRITER lockstep but
    the reader built mechanisms and rewrites as independent tuples —
    a pre-fix or corrupt record (permanent in the append-only store)
    loaded cleanly and the miner's zip truncated or misattributed
    every pair. A mismatched record is refused; a lockstep record
    loads."""
    from capybase.experience import (
        PROVENANCE_DETERMINISTIC_PROVEN, RepairExperience,
    )
    bad = {"provenance": PROVENANCE_DETERMINISTIC_PROVEN,
           "plan": {"plan_id": "p1", "mechanisms": ["a", "b", "c"],
                    "rewrites": [["x", "y"]]}}
    assert RepairExperience.from_dict(bad) is None    # pre-fix: loads
    good = {"provenance": PROVENANCE_DETERMINISTIC_PROVEN,
            "plan": {"plan_id": "p1", "mechanisms": ["a", "b"],
                     "rewrites": [["x", "y"], ["z", "w"]]}}
    rec = RepairExperience.from_dict(good)
    assert rec is not None and len(rec.mechanisms) == 2


# ---------------------------------------------------------------- 39

def test_rr35_39_the_two_bars_gate_refuses_vacuous_bars():
    """RR35-39 (fails pre-fix): the bar intake had no finite wall —
    `--rate-bar nan` made `x < nan` False so BOTH bars passed
    vacuously and the gate printed/recorded READY; the record then
    round-tripped the NaN it printed (`nan or RATE_BAR` keeps nan —
    truthy). The function walls to the documented defaults; the CLI
    names the refusal; the round-trip closes."""
    from capybase.tier_a import MIN_JUDGED, RATE_BAR, consider_tier_a
    d = consider_tier_a(1.0, MIN_JUDGED, rate_bar=float("nan"))
    assert d.decision == "ready" and d.rate_bar == RATE_BAR
    # pre-fix: rate 0.5 with a nan bar PRINTED READY (vacuous); now
    # the default bar gates it honestly
    d2 = consider_tier_a(0.5, MIN_JUDGED, rate_bar=float("nan"))
    assert d2.decision == "not_now"
    d3 = consider_tier_a(0.5, MIN_JUDGED, rate_bar=-1.0,
                         min_judged=-3)
    assert d3.decision == "not_now"
    assert d3.rate_bar == RATE_BAR and d3.min_judged == MIN_JUDGED
    # the round-trip: a NaN bar and a negative min_judged in a stored
    # record load as the documented defaults
    from capybase.tier_a import TierADecision
    rec = TierADecision.from_dict({
        "decision": "not_now", "correctness_rate": 0.5, "judged": 10,
        "rate_bar": float("nan"), "min_judged": -3, "rationale": []})
    assert rec is not None
    assert rec.rate_bar == RATE_BAR and rec.min_judged == MIN_JUDGED
    # the CLI names the refusal (source-form)
    src = (SRC / "cli.py").read_text(encoding="utf-8")
    assert "the two-bars gate refuses" in src
