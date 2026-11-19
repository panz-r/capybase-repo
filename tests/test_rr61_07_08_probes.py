"""RR61-07 + RR61-08 — probes.py's note-text cure and the factor
vocabulary's single encoding table.

RR61-07: the too-small-corpus guard's all-off shape wrote a note
asserting a comparison that never ran — "no mechanism beat the
single-sample baseline; all left off" fired when the guard had
REFUSED to run and preserved the config precisely so a bigger
corpus could re-enable selection. An operator reading the note
concluded the model was at its ceiling (no reason to grow the
corpus); the truth was the opposite. RR35-10's law ("the note must
report what HAPPENED") fixed the skipped shapes; this third shape
was the law's own sibling violating it.

RR61-08: the DOE's axis vocabulary was written out three times (the
catalog, _apply_design_point's encode, _decode_point's decode) — a
drift between any two silently un-adopts a measured axis (a missing
decode falls back to the default, indistinguishable from the
baseline). Both encoders now ride ONE table (_FACTOR_ENCODERS).

Pins: the REAL run_calibration on a monkeypatched sub-floor corpus
with an all-off stored profile (the corpus is data; the producer is
real), and the table's round-trip law.
"""
from types import SimpleNamespace as NS

import capybase.calibration_corpus as cc_mod
import capybase.probes as probes_mod
from capybase.config import ModelConfig
from capybase.adapters.llm_openai import LLMResponse
import capybase.probes as probes_mod


class _StubClient:
    """Non-JSON answers — json_success 0%, so the near-perfect
    early-exit never fires and the flow reaches probe_two_phase's
    too-small-corpus guard (the finding's own reachable shape)."""

    def complete(self, messages, **kw):
        return LLMResponse(
            text="not json at all",
            raw={"_accumulated": {"finish_reason": "stop"}})

    def complete_many(self, messages_list, **kw):
        return [self.complete(m) for m in messages_list]


def _all_off_profile():
    from capybase.calibration_profile import (
        ModelProfile, QualityProfile)
    return ModelProfile(model="stub", quality=QualityProfile())


def test_rr61_07_the_note_names_the_guard_not_a_phantom_loss(monkeypatch):
    """THE REPORT'S PIN: a task corpus below the 15-conflict floor
    with an all-off stored config through the REAL run_calibration —
    the persisted note names the guard and the floor (parent-RED:
    the stale text asserted 'no mechanism beat the single-sample
    baseline; all left off', a comparison the guard refused to
    run)."""
    monkeypatch.setattr(
        cc_mod, "conflicts_with_context",
        lambda *a, **k: [("c", NS()) for _ in range(2)])
    from capybase.calibration_profile import ModelProfile
    report = probes_mod.run_calibration(
        _StubClient(), ModelConfig(model="stub"),
        task="merge_conflict_resolution",
        existing_profile=_all_off_profile())
    notes = " | ".join(report.profile.notes or [])
    assert "corpus below the 15-conflict floor" in notes, notes
    assert "re-enables selection" in notes
    assert "no mechanism beat the single-sample baseline" not in notes


def test_rr61_08_both_encoders_ride_the_one_table():
    """The table IS the vocabulary: every catalog axis tables, the
    apply-side and the decode-side split identically, and the
    profile fields' fallbacks coincide (PromptProfile's constructor
    defaults — DEFAULT_PROFILE is PromptProfile() by construction).
    """
    from capybase.prompt_profile import DEFAULT_PROFILE, PromptProfile
    _FACTOR_ENCODERS = probes_mod._FACTOR_ENCODERS
    catalog_axes = {
        "output_layout", "instruction_position", "history_framing",
        "example_limit", "samples", "diverse_sampling",
        "prompt_variants", "rule_emphasis", "conflict_summary_mode",
        "side_ordering", "enable_self_consistency",
        "parse_repair_mode", "retry_schedule"}
    assert set(_FACTOR_ENCODERS) == catalog_axes
    cfg_ax = {n for n, (k, _, _) in _FACTOR_ENCODERS.items()
              if k == "cfg"}
    assert cfg_ax == {"samples", "diverse_sampling",
                      "prompt_variants", "enable_self_consistency"}
    # the fallback coincidence the unification relies on
    d = PromptProfile()
    assert all(getattr(d, f) == getattr(DEFAULT_PROFILE, f)
               for f in _FACTOR_ENCODERS
               if _FACTOR_ENCODERS[f][0] == "profile")


def test_rr61_08_apply_and_decode_agree_on_a_full_point():
    """A design point carrying every axis through BOTH real encoders
    — the cfg halves and the profile halves agree (the drift class
    the triple enumeration carried is structurally gone)."""
    from capybase.prompt_profile import (
        ConflictSummaryMode, HistoryFraming, InstructionPosition,
        OutputLayout, ParseRepairMode, RetrySchedule, RuleEmphasis,
        SideOrdering)
    levels = {
        "output_layout": OutputLayout.MARKDOWN_CODE,
        "instruction_position": InstructionPosition.TOP_HEAVY,
        "history_framing": HistoryFraming.NEUTRAL,
        "example_limit": 1,
        "rule_emphasis": RuleEmphasis.FORMATTED,
        "conflict_summary_mode": ConflictSummaryMode.INTENT_ONLY,
        "side_ordering": SideOrdering.BASE_FIRST,
        "parse_repair_mode": ParseRepairMode.STRICT,
        "retry_schedule": RetrySchedule.LIGHT,
        "samples": 3, "diverse_sampling": True,
        "prompt_variants": True, "enable_self_consistency": True,
    }
    base = ModelConfig(model="m")
    point = NS(levels=levels)
    cfg, profile = probes_mod._apply_design_point(base, point)
    kwargs, profile2 = probes_mod._decode_point(point)
    assert cfg.samples == 3 and cfg.diverse_sampling is True
    assert kwargs["samples"] == 3 and kwargs["prompt_variants"] is True
    assert profile == profile2
    assert profile.output_layout is OutputLayout.MARKDOWN_CODE
    assert profile.example_limit == 1
