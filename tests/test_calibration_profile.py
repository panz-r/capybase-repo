"""Tests for the model profile: round-trip persistence and the runtime overlay.

These cover the "Profile wins" contract without touching a network endpoint:
the profile is plain data, and ``apply_profile`` is a pure config transform.
Probe-side behavior (binary search, capability detection) lives in
``tests/test_probes.py``.
"""

from __future__ import annotations

import json
import warnings
from pathlib import Path

import pytest

from capybase.calibration_profile import (
    PROFILE_KNOBS,
    ModelProfile,
    apply_profile,
    resolve_profile_path,
)

from tests.conftest import real_profile_loader  # noqa: F401


@pytest.fixture(autouse=True)
def _exercise_profile_io(real_profile_loader) -> None:
    """This module tests ModelProfile.load/save directly, so opt back into the
    real loader (the suite-wide conftest fixture otherwise disables it)."""
from capybase.config import ModelConfig


def _profile(**over) -> ModelProfile:
    base = dict(
        model="vibethink",
        max_tokens=16384,
        json_mode=False,
        capture_token_entropy=True,
        generation_timeout_seconds=240,
        context_window=32768,
        samples=3,
        two_pass=True,
        plan_search=False,
        prompt_variants=True,
        diverse_sampling=False,
        enable_self_consistency=True,
        avg_latency_ms=4500.0,
        probed_at="2026-06-26T00:00:00Z",
        capybase_version="0.1.0",
        notes=["raised max_tokens", "server lacks response_format"],
    )
    base.update(over)
    return ModelProfile(**base)


# ---------------------------------------------------------------------------
# Round-trip
# ---------------------------------------------------------------------------




#: A valid prompt section for from_dict inputs (STRICT load requires one).
_PROMPT = {
    "output_layout": "json_v6", "history_framing": "untrusted",
    "instruction_position": "bottom", "outline": "none",
    "example_limit": 2, "rule_emphasis": "plain",
    "conflict_summary_mode": "full", "side_ordering": "current_first",
    "parse_repair_mode": "auto_repair", "retry_schedule": "standard",
}

def test_to_dict_from_dict_roundtrip():
    p = _profile()
    d = p.to_dict()
    assert d["model"] == "vibethink"
    assert d["max_tokens"] == 16384
    assert d["notes"] == ["raised max_tokens", "server lacks response_format"]
    again = ModelProfile.from_dict(d)
    assert again == p


def test_from_dict_tolerates_missing_optional_fields():
    # A minimal/older profile blob still loads with sane defaults for the
    # capability/quality fields — but the prompt section is REQUIRED
    # (STRICT: the profile must be complete).
    import pytest as _pytest
    with _pytest.raises(ValueError, match="no 'prompt' section"):
        ModelProfile.from_dict({"model": "x", "max_tokens": 4096})
    p = ModelProfile.from_dict(
        {"model": "x", "max_tokens": 4096, "prompt": _PROMPT})
    assert p.model == "x"
    assert p.max_tokens == 4096
    assert p.json_mode is True  # default
    assert p.capture_token_entropy is False
    assert p.notes == []
    assert isinstance(p.avg_latency_ms, float)


def test_from_dict_coerces_non_list_notes_to_single_item():
    p = ModelProfile.from_dict(
        {"model": "x", "max_tokens": 1, "notes": "oops", "prompt": _PROMPT})
    assert p.notes == ["oops"]


def test_from_dict_backward_compatible_without_mechanism_fields():
    """An older profile (pre-mechanism-calibration) omits samples/two_pass/etc.
    It must still load, with mechanism fields defaulting to current behavior
    (samples=1, all mechanisms off) — no crash, no behavior change."""
    p = ModelProfile.from_dict(
        {"model": "vibethink", "max_tokens": 4096, "json_mode": True,
         "capture_token_entropy": False, "generation_timeout_seconds": 60,
         "prompt": _PROMPT}
    )
    assert p.max_tokens == 4096
    assert p.samples == 1  # default
    assert p.two_pass is False
    assert p.enable_self_consistency is False


# ---------------------------------------------------------------------------
# Prompt-rendering section (PromptProfileSection)
# ---------------------------------------------------------------------------


def test_prompt_section_missing_is_an_error():
    """STRICT: a profile without a `prompt` key FAILS the load — the
    profile is the required calibration and must be complete."""
    import pytest as _pytest
    with _pytest.raises(ValueError, match="no 'prompt' section"):
        ModelProfile.from_dict({"model": "x", "max_tokens": 4096})


def test_prompt_section_round_trips_non_default_layout():
    """A markdown_code prompt section survives to_dict/from_dict."""
    from capybase.calibration_profile import PromptProfileSection
    from capybase.prompt_profile import OutputLayout, PromptProfile
    p = _profile(prompt=PromptProfileSection(
        profile=PromptProfile(output_layout=OutputLayout.MARKDOWN_CODE)))
    d = p.to_dict()
    assert d["prompt"]["output_layout"] == "markdown_code"
    again = ModelProfile.from_dict(d)
    assert again.prompt.profile.output_layout is OutputLayout.MARKDOWN_CODE
    assert again == p  # __eq__ compares the prompt section


def test_prompt_section_save_load_roundtrip(tmp_path: Path):
    from capybase.calibration_profile import PromptProfileSection
    from capybase.prompt_profile import InstructionPosition, OutputLayout, PromptProfile
    p = _profile(prompt=PromptProfileSection(profile=PromptProfile(
        output_layout=OutputLayout.MARKDOWN_CODE,
        instruction_position=InstructionPosition.TOP_HEAVY,
    )))
    path = tmp_path / "profile.json"
    p.save(path)
    loaded = ModelProfile.load(path)
    assert loaded == p
    assert loaded.prompt.profile.instruction_position is InstructionPosition.TOP_HEAVY


def test_prompt_section_corrupt_value_is_an_error():
    """STRICT: an invalid axis value fails the load with a named message."""
    import pytest as _pytest
    with _pytest.raises(ValueError, match="output_layout.*invalid"):
        ModelProfile.from_dict({
            "model": "x", "max_tokens": 4096,
            "prompt": {"output_layout": "nonsense", "example_limit": 2},
        })


def test_save_load_roundtrip(tmp_path: Path):
    p = _profile()
    path = tmp_path / ".rebase-agent" / "memory" / "model_profile.json"
    p.save(path)
    assert path.is_file()
    loaded = ModelProfile.load(path)
    assert loaded == p


def test_load_returns_none_when_absent(tmp_path: Path):
    assert ModelProfile.load(tmp_path / "nope.json") is None


@pytest.mark.parametrize("bad", ["not json", "{"])
def test_malformed_json_raises_clear_error(tmp_path: Path, bad: str):
    """STRICT: a present-but-malformed profile raises (the entry points
    surface it as a fatal error); only an ABSENT file returns None."""
    import pytest as _pytest
    path = tmp_path / "bad.json"
    path.write_text(bad, encoding="utf-8")
    with _pytest.raises(ValueError, match="not valid JSON"):
        ModelProfile.load(path)


def test_non_object_profile_raises(tmp_path: Path):
    import pytest as _pytest
    path = tmp_path / "bad.json"
    path.write_text("[]", encoding="utf-8")
    with _pytest.raises(ValueError, match="invalid"):
        ModelProfile.load(path)


def test_load_partial_blob_fills_defaults(tmp_path: Path):
    """A valid-but-minimal blob is NOT corrupt — it loads with defaults."""
    path = tmp_path / "minimal.json"
    path.write_text(
        json.dumps({"model": "x", "max_tokens": 4096, "prompt": _PROMPT}),
        encoding="utf-8")
    p = ModelProfile.load(path)
    assert p is not None
    assert p.model == "x"
    assert p.max_tokens == 4096
    assert p.json_mode is True  # filled from default


def test_save_creates_parent_dirs(tmp_path: Path):
    p = _profile()
    path = tmp_path / "a" / "b" / "c" / "profile.json"
    p.save(path)
    assert json.loads(path.read_text(encoding="utf-8"))["model"] == "vibethink"


# ---------------------------------------------------------------------------
# apply_profile — the "Profile wins" overlay
# ---------------------------------------------------------------------------


def test_apply_profile_overlays_tuned_knobs_when_names_match():
    cfg = ModelConfig(model="vibethink")  # defaults: max_tokens=8192, json_mode=True
    new_cfg, overridden = apply_profile(cfg, _profile())
    assert new_cfg.max_tokens == 16384
    assert new_cfg.json_mode is False
    assert new_cfg.capture_token_entropy is True
    assert new_cfg.generation_timeout_seconds == 240
    assert new_cfg.context_window == 32768
    # Mechanism choices overlaid too.
    assert new_cfg.samples == 3
    assert new_cfg.two_pass is True
    assert new_cfg.prompt_variants is True
    assert new_cfg.enable_self_consistency is True
    # The knobs that differ from ModelConfig defaults are overlaid. plan_search
    # and diverse_sampling are False in this profile (matching defaults), so they
    # are NOT in the overridden set — "overridden" means "value changed".
    expected_changed = set(PROFILE_KNOBS) - {"plan_search", "diverse_sampling"}
    assert set(overridden) == expected_changed


def test_apply_profile_preserves_untouched_knobs():
    cfg = ModelConfig(model="vibethink", temperature=0.35, sampling_temperature=0.9)
    new_cfg, overridden = apply_profile(cfg, _profile())
    assert new_cfg.temperature == 0.35  # never a profile knob
    assert new_cfg.sampling_temperature == 0.9  # never a profile knob
    assert "temperature" not in overridden
    assert "sampling_temperature" not in overridden


def test_apply_profile_does_not_mutate_original():
    cfg = ModelConfig(model="vibethink")
    original_max = cfg.max_tokens
    apply_profile(cfg, _profile())
    assert cfg.max_tokens == original_max  # immutable: caller's cfg unchanged


def test_apply_profile_with_none_is_noop():
    cfg = ModelConfig(model="vibethink")
    new_cfg, overridden = apply_profile(cfg, None)
    assert new_cfg is cfg
    assert overridden == []


def test_apply_profile_model_mismatch_is_ignored_and_warns():
    cfg = ModelConfig(model="qwen-coder")
    profile = _profile(model="vibethink")  # for a different model
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        new_cfg, overridden = apply_profile(cfg, profile)
    assert new_cfg.max_tokens == cfg.max_tokens  # unchanged
    assert overridden == []
    # s27-93: the stale advice says `capybase recalibrate` — the command is
    # gone; the honest pointer is `capybase calibrate`.
    assert any("capybase calibrate" in str(w.message) for w in caught)


def test_apply_profile_reports_only_changed_knobs():
    # A profile whose values all equal the config defaults changes nothing.
    cfg = ModelConfig(model="vibethink")
    matching = _profile(
        max_tokens=cfg.max_tokens,
        json_mode=cfg.json_mode,
        capture_token_entropy=cfg.capture_token_entropy,
        generation_timeout_seconds=cfg.generation_timeout_seconds,
        context_window=cfg.context_window,
        samples=cfg.samples,
        two_pass=cfg.two_pass,
        plan_search=cfg.plan_search,
        prompt_variants=cfg.prompt_variants,
        diverse_sampling=cfg.diverse_sampling,
        enable_self_consistency=cfg.enable_self_consistency,
    )
    _, overridden = apply_profile(cfg, matching)
    assert overridden == []


def test_resolve_profile_path_relative_to_repo(tmp_path: Path):
    repo = tmp_path / "repo"
    p = resolve_profile_path(str(repo), ".rebase-agent/memory/model_profile.json")
    assert p == repo / ".rebase-agent" / "memory" / "model_profile.json"


def test_resolve_profile_path_absolute_passthrough(tmp_path: Path):
    abs_path = tmp_path / "abs.json"
    assert resolve_profile_path("/any/repo", str(abs_path)) == abs_path


# ---------------------------------------------------------------------------
# Embeddings-calibration fields (F2): embedding_min_similarity + embedding_calibration
# ---------------------------------------------------------------------------

# A representative calibration envelope as ``calibrate-embeddings`` would write
# it (a subset of EmbeddingCalibration.to_dict); used to exercise persistence.
_CALIBRATION_ENV = {
    "model": "qwen-embed",
    "min_similarity": 0.71,
    "estimates": {"quantile_gap": 0.71, "related_p10": 0.83, "unrelated_p90": 0.40},
    "related": {"count": 8, "min": 0.7, "max": 0.99, "mean": 0.88},
    "unrelated": {"count": 8, "min": 0.05, "max": 0.41, "mean": 0.22},
    "ok": True,
    "probed_at": "2026-06-27T00:00:00+00:00",
    "notes": [],
}


def test_profile_roundtrip_preserves_embedding_fields():
    """The calibrated floor and its calibration envelope survive to_dict/from_dict."""
    p = _profile(embedding_min_similarity=0.71, embedding_calibration=_CALIBRATION_ENV)
    d = p.to_dict()
    assert d["embedding_min_similarity"] == 0.71
    assert d["embedding_calibration"] == _CALIBRATION_ENV
    again = ModelProfile.from_dict(d)
    assert again == p
    assert again.embedding_min_similarity == 0.71
    assert again.embedding_calibration == _CALIBRATION_ENV


def test_profile_embedding_min_similarity_default():
    """Without calibration the profile states no floor: None, which
    overrides nothing. The config's own default stands (the pin below)."""
    p = _profile()
    assert p.embedding_min_similarity is None
    assert p.embedding_calibration == {}
    assert p.problems() == []


def test_profile_fusion_method_roundtrip():
    """The hybrid fusion method round-trips through to_dict/from_dict."""
    p = _profile(fusion_method="dbsf")
    d = p.to_dict()
    assert d["fusion_method"] == "dbsf"
    again = ModelProfile.from_dict(d)
    assert again.fusion_method == "dbsf"
    assert again == p


def test_profile_fusion_method_default_empty():
    """Default fusion_method is "" — the orchestrator reads "" as "rrf" at runtime."""
    p = _profile()
    assert p.fusion_method == ""


def test_from_dict_backward_compatible_without_fusion_method():
    """An older profile (pre-hybrid) omits fusion_method; it loads as "" (→ rrf)."""
    p = ModelProfile.from_dict({"model": "vibethink", "max_tokens": 4096, "prompt": _PROMPT})
    assert p.fusion_method == ""


def test_from_dict_backward_compatible_without_embedding_fields():
    """An older profile (pre-calibrate-embeddings) omits the embedding fields.
    It must still load: no floor stated (None), and the envelope {}."""
    p = ModelProfile.from_dict({"model": "vibethink", "max_tokens": 4096, "prompt": _PROMPT})
    assert p.embedding_min_similarity is None
    assert p.embedding_calibration == {}


def test_from_dict_coerces_non_dict_calibration_to_empty():
    """A corrupt calibration envelope (non-dict) degrades to {} — the profile's
    never-crash-on-load contract."""
    p = ModelProfile.from_dict(
        {"model": "x", "max_tokens": 1, "prompt": _PROMPT,
         "embedding_calibration": ["not", "a", "dict"]}
    )
    assert p.embedding_calibration == {}


def test_to_dict_coerces_non_dict_calibration_to_empty():
    """``to_dict`` defensively coerces a non-dict envelope so the serialized form
    is always a clean dict (a hand-mangled profile object must still serialize)."""
    p = _profile()
    object.__setattr__(p, "embedding_calibration", "oops")  # bypass dataclass typing
    d = p.to_dict()
    assert d["embedding_calibration"] == {}


def test_save_load_preserves_calibration_envelope(tmp_path: Path):
    """The full envelope (nested estimates + distributions) round-trips via JSON."""
    p = _profile(embedding_min_similarity=0.66, embedding_calibration=_CALIBRATION_ENV)
    path = tmp_path / "profile.json"
    p.save(path)
    loaded = ModelProfile.load(path)
    assert loaded is not None
    assert loaded.embedding_min_similarity == 0.66
    assert loaded.embedding_calibration["estimates"]["quantile_gap"] == 0.71
    assert loaded.embedding_calibration["related"]["mean"] == 0.88


# ---------------------------------------------------------------------------
# Profile validation: a partial/hand-edited profile with an invalid load-bearing
# knob is rejected (returns None) so apply_profile can't overlay an unsafe value.
# Regression: from_dict defaulted max_tokens to 0, which would overlay max_tokens=0.
# ---------------------------------------------------------------------------


def _valid_dict(**over) -> dict:
    """A valid profile dict with overrides applied to BOTH the nested sections
    and the flat keys, so an override (e.g. context_window=-1) is honored
    regardless of which form ``from_dict`` prefers."""
    d = _profile().to_dict()
    d.update(over)
    # Mirror flat overrides into the nested sections so the two forms agree
    # (from_dict prefers nested when present; a test override must reach it).
    for section in ("capability", "quality", "retrieval"):
        sec = d.get(section)
        if isinstance(sec, dict):
            for k, v in over.items():
                if k in sec:
                    sec[k] = v
    return d


def test_from_dict_rejects_zero_max_tokens():
    """max_tokens<=0 (the from_dict default when missing) → None, not an unsafe profile."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        p = ModelProfile.from_dict(_valid_dict(max_tokens=0))
    assert p is None


def test_from_dict_rejects_missing_max_tokens():
    """A dict omitting max_tokens entirely (both forms) → defaulted to 0 → rejected."""
    d = _valid_dict()
    # Remove max_tokens from BOTH the flat key and the nested capability section
    # so neither form supplies it (a genuinely-omitted knob defaults to 0).
    d.pop("max_tokens", None)
    cap = d.get("capability")
    if isinstance(cap, dict):
        cap.pop("max_tokens", None)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        p = ModelProfile.from_dict(d)
    assert p is None


def test_from_dict_rejects_zero_samples():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        p = ModelProfile.from_dict(_valid_dict(samples=0))
    assert p is None


def test_from_dict_rejects_zero_generation_timeout():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        p = ModelProfile.from_dict(_valid_dict(generation_timeout_seconds=0))
    assert p is None


def test_from_dict_rejects_negative_context_window():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        p = ModelProfile.from_dict(_valid_dict(context_window=-1))
    assert p is None


def test_from_dict_accepts_valid_profile():
    """A fully-valid profile loads unchanged (sanity check the gate isn't too strict)."""
    p = ModelProfile.from_dict(_valid_dict())
    assert p is not None
    assert p.max_tokens == _profile().max_tokens


def test_load_rejects_invalid_profile_on_disk(tmp_path: Path):
    """RR20-62 EVOLVED: a profile file on disk with an invalid knob
    is FATAL — load's own docstring and the 2026-09-02 strict
    directive promise a raise with the concrete problem; the old pin
    froze the silent-None workaround for exactly the problems()
    sub-shape the directive removes (callers read it as 'no profile
    configured', losing the reason)."""
    import pytest as _pytest
    path = tmp_path / "profile.json"
    path.write_text(json.dumps(_valid_dict(max_tokens=0)))
    with _pytest.raises(ValueError, match="invalid"):
        ModelProfile.load(path)


def test_apply_profile_noops_when_profile_is_none(tmp_path: Path):
    """RR46-86 retitled: the None-profile NO-OP (the apply-side law —
    no file or load is involved here despite the old docstring's
    "end-to-end missing file" claim; the identical call is pinned at
    :264-268 — this seat adds the knob-preservation detail)."""
    from capybase.config import ModelConfig

    cfg = ModelConfig(model="vibethink", max_tokens=8192)
    new_cfg, overridden = apply_profile(cfg, None)
    assert overridden == []  # nothing overlaid
    assert new_cfg.max_tokens == 8192  # TOML value preserved


# ---------------------------------------------------------------------------
# Profile separation (#9): capability/quality/retrieval are independent sections.
# ---------------------------------------------------------------------------


def test_profile_has_three_sections():
    """A profile carries capability, quality, and retrieval as distinct objects."""
    p = _profile()
    from capybase.calibration_profile import (
        CapabilityProfile, QualityProfile, RetrievalProfile,
    )
    assert isinstance(p.capability, CapabilityProfile)
    assert isinstance(p.quality, QualityProfile)
    assert isinstance(p.retrieval, RetrievalProfile)


def test_to_dict_writes_nested_sections_and_flat_keys():
    """The serialized form carries BOTH nested sections and flat keys (backward
    compat for flat-key readers)."""
    d = _profile().to_dict()
    assert "capability" in d and "max_tokens" in d["capability"]
    assert "quality" in d and "samples" in d["quality"]
    assert "retrieval" in d and "embedding_min_similarity" in d["retrieval"]
    # Flat keys still present (legacy readers).
    assert "max_tokens" in d and "samples" in d and "embedding_min_similarity" in d


def test_from_dict_loads_legacy_flat_format():
    """A legacy flat-only dict (no nested sections) still loads — backward compat."""
    p = ModelProfile.from_dict({
        "model": "legacy",
        "max_tokens": 4096, "json_mode": True, "capture_token_entropy": False,
        "generation_timeout_seconds": 60, "samples": 2,
        "embedding_min_similarity": 0.42, "prompt": _PROMPT,
    })
    assert p is not None
    assert p.max_tokens == 4096
    assert p.samples == 2
    assert p.embedding_min_similarity == 0.42


def test_from_dict_prefers_nested_when_both_present():
    """When nested and flat disagree, the nested (canonical) value wins."""
    d = _profile().to_dict()
    d["max_tokens"] = 111  # flat says 111
    d["capability"]["max_tokens"] = 222  # nested says 222
    p = ModelProfile.from_dict(d)
    assert p is not None
    assert p.max_tokens == 222


def test_retrieval_section_validates_on_its_own_knobs():
    """RR57-10 retitle: the body pins the retrieval SECTION's own
    validation — it carries no load-bearing knobs, so a well-formed
    retrieval profile reports no problems. (The old name/docstring
    claimed cross-section independence under an invalid capability
    section — a property unreachable at today's whole-profile
    loader, which rejects on ANY problem; the combined-load leg is
    the future per-section loader's to add.)"""
    from capybase.calibration_profile import RetrievalProfile
    ret = RetrievalProfile(embedding_min_similarity=0.7,
                           embedding_calibration={"threshold": 0.7})
    assert ret.problems() == []  # retrieval has no load-bearing knobs


def test_quality_section_validates_samples_independently():
    from capybase.calibration_profile import QualityProfile
    assert QualityProfile(samples=0).problems() == ["samples=0 (must be >= 1)"]
    assert QualityProfile(samples=3).problems() == []


def test_capability_section_validates_load_bearing_knobs():
    from capybase.calibration_profile import CapabilityProfile
    bad = CapabilityProfile(max_tokens=0, json_mode=True,
                            capture_token_entropy=False,
                            generation_timeout_seconds=60)
    assert any("max_tokens" in p for p in bad.problems())


def test_merging_retrieval_into_a_capability_profile_preserves_capability():
    """The decoupling win (#9): updating only the retrieval section (e.g. a
    calibrate-embeddings re-run) leaves the capability/quality knobs untouched.
    Simulated by constructing from a prior profile's dict with only the
    retrieval section changed."""
    prior = _profile()  # has capability + quality + retrieval
    # A new retrieval calibration (calibrate-embeddings re-run).
    new_ret = {"embedding_min_similarity": 0.99, "embedding_calibration": {"x": 1}, "fusion_method": "dbsf"}
    # The on-disk merge: prior sections + new retrieval.
    d = prior.to_dict()
    d["retrieval"] = new_ret
    d.update(new_ret)  # flat mirror
    merged = ModelProfile.from_dict(d)
    assert merged is not None
    # Capability/quality preserved from prior.
    assert merged.max_tokens == prior.max_tokens
    assert merged.samples == prior.samples
    # Retrieval updated.
    assert merged.embedding_min_similarity == 0.99
    assert merged.fusion_method == "dbsf"


def test_rr20_62_problems_path_is_fatal_through_load(tmp_path: Path):
    """RR20-62 (fails pre-fix: a structurally-valid JSON with
    semantically-invalid values — from_dict's problems() path —
    warned and returned None through load: the caller then failed
    with 'no profile configured', silently losing the reason; the
    directive's fatal-with-reason only covered hard parse errors):
    BOTH invalid shapes raise — missing sections (the hard path) and
    bad values (the problems path); an ABSENT file still returns
    None (the designed absent case)."""
    import pytest

    present_bad = tmp_path / "bad_values.json"
    present_bad.write_text(json.dumps(
        {"model": "m", "prompt": {}, "capability": {"context_tokens": -5},
         "quality": {}, "retrieval": {}}))
    with pytest.raises(ValueError, match="invalid"):
        ModelProfile.load(present_bad)
    missing = tmp_path / "nope.json"
    assert ModelProfile.load(missing) is None


def test_rr25_07_bool_nan_rejection_and_tmp_cleanup(tmp_path, monkeypatch):
    """RR25-07 (probe verbatim: accepted=True, timeout=1 (from
    JSON true), sim=nan, retries=-5, problems=[]) — bool is an
    int subclass (int(True)=1: a true timeout became ONE second),
    NaN escapes every < comparison (all-NaN comparisons are
    False), SafetyProfile.problems() was a no-op while the
    orchestrator overlays its fields DIRECTLY onto PolicyConfig,
    and save() used ONE fixed .tmp sibling (concurrent saves
    collide; a failed write leaked the partial). CALIBRATED
    against the blueprint: embedding_min_similarity 0.0 stays
    LEGAL — the calibrator clamps (max(0.0, min(1.0, gap))) and
    writes exactly 0.0 for a weak overlapping-distributions
    model; the report's strict (0,1) range would reject real
    profiles."""
    import os
    import math

    import pytest as _pytest

    from capybase.calibration_profile import (
        CapabilityProfile, ModelProfile, RetrievalProfile,
        SafetyProfile)
    import warnings as _warnings

    base = {"model": "m1", "prompt": {},
            "capability": {"max_tokens": 4096,
                           "generation_timeout_seconds": 60}}
    # the coercion guards: bool refused by name, NaN refused at intake
    for payload, match in (
        ({"capability": {"generation_timeout_seconds": True}}, "bool"),
        ({"quality": {"samples": True}}, "bool"),
        ({"capability": {"avg_latency_ms": "nan"}}, "finite"),
        ({"retrieval": {"embedding_min_similarity": "nan"}}, "finite"),
    ):
        with _pytest.raises(ValueError, match=match):
            with _warnings.catch_warnings():
                _warnings.simplefilter("ignore")
                ModelProfile.from_dict({**base, **payload})
    # safety: MOVED-LAW (RR38-75/RF-770) — a PRESENT-but-non-finite
    # safety value is now FATAL (the wall's raise no longer lands in
    # the swallow arm; the old pin froze the graceful classification
    # the RR25-07 directive contradicts — the operator believed 0.95
    # was in force while 0.8 was). Absence stays graceful; merely
    # out-of-range values still reach problems().
    with _pytest.raises(ValueError, match="finite"):
        with _warnings.catch_warnings():
            _warnings.simplefilter("ignore")
            ModelProfile.from_dict({**base, "safety": {
                "critic_confidence_escalate_threshold": "nan"}})
    # MOVED AGAIN (the RR38-75 review pass): a JSON true in an INT
    # safety field is the same present-but-corrupt class — the first
    # RR38-75 form re-raised only _float_value's spellings and this
    # pin froze the int field's silent whole-section reset
    with _pytest.raises(ValueError, match="integer"):
        with _warnings.catch_warnings():
            _warnings.simplefilter("ignore")
            ModelProfile.from_dict({**base, "safety": {
                "max_retries_per_unit": True}})
    mp = ModelProfile.from_dict(dict(base))   # absence: graceful
    assert mp.safety.is_default
    # ...while SEMANTICALLY-bad values invalidate through problems()
    assert SafetyProfile(max_retries_per_unit=-5).problems()
    assert SafetyProfile(
        critic_confidence_escalate_threshold=1.5).problems()
    assert SafetyProfile(max_recovery_retries_per_unit=-1).problems()
    assert SafetyProfile().problems() == []
    with _warnings.catch_warnings(record=True) as caught:
        _warnings.simplefilter("always")
        assert ModelProfile.from_dict({**base, "safety": {
            "max_retries_per_unit": -5}}) is None
    assert any("max_retries_per_unit" in str(w.message) for w in caught)
    # direct construction: NaN latency/sim flagged (NaN escapes <
    # comparisons — isfinite is the only net that catches it)
    nan_lat = CapabilityProfile(
        max_tokens=1, json_mode=False, capture_token_entropy=False,
        generation_timeout_seconds=60, avg_latency_ms=float("nan"))
    assert any("avg_latency_ms" in p for p in nan_lat.problems())
    assert RetrievalProfile(embedding_min_similarity=float("nan")).problems()
    assert RetrievalProfile(embedding_min_similarity=1.5).problems()
    # RR55-18 (law moved — this seat's own rationale cited the
    # calibrator writing 0.0 for weak models, the behavior RR35-20's
    # degenerate-overlap refusal REMOVED; no producer path writes 0.0
    # anymore, so the measured-floor domain is (0, 1] and the most
    # permissive value is flagged)
    _flagged = RetrievalProfile(embedding_min_similarity=0.0).problems()
    assert _flagged and "0.0" in _flagged[0], _flagged
    assert RetrievalProfile(embedding_min_similarity=0.35).problems() == []

    # save(): a failed write cleans its pid-tagged partial tmp,
    # and a successful save leaves no .tmp siblings behind
    good = ModelProfile.from_dict(dict(base))
    p = tmp_path / "profile.json"
    # MOVED-LAW PIN (dbb59bd7/R36): the write rides the shared
    # helper's open-handle seam (flush + fsync — Path.write_text is
    # no longer the injection point); the law unchanged — a failed
    # tmp write raises OUT of save, the partial is cleaned, no
    # artifact lands.
    import builtins
    import capybase.atomic_io as aio
    real_open = builtins.open

    class _BoomHandle:
        def __init__(self, fh):
            self._fh = fh

        def write(self, data):
            self._fh.write('{"partial": ')
            raise OSError("ENOSPC: disk full mid-write")

        def __getattr__(self, name):
            return getattr(self._fh, name)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return self._fh.__exit__(*a)

    def failing_open(file, mode="r", *a, **k):
        fh = real_open(file, mode, *a, **k)
        if "w" in mode and f".tmp.{os.getpid()}" in str(file):
            return _BoomHandle(fh)
        return fh

    monkeypatch.setattr(aio, "open", failing_open, raising=False)
    with _pytest.raises(OSError):
        good.save(p)
    assert not p.exists()
    assert list(tmp_path.glob("*.tmp*")) == []
    monkeypatch.undo()          # the healthy-save legs run unpatched
    good.save(p)
    assert list(tmp_path.glob("*.tmp*")) == []
    assert ModelProfile.load(p) is not None
    assert math.isfinite(
        ModelProfile.load(p).capability.generation_timeout_seconds)


def test_the_overlay_reads_every_knob_from_the_profile_by_its_name():
    """The tuple names the knobs a profile may set, and the overlay wrote
    their eleven values out again beside it. A knob added to one and not
    the other raised a KeyError one line later, at the overlay's first
    read. The overlay reads each knob of the tuple from the profile now;
    every name in the tuple is a field of the profile and of the config,
    and each one is really overlaid."""
    import inspect

    from capybase.calibration_profile import (
        PROFILE_KNOBS,
        ModelProfile,
        apply_profile,
    )
    from capybase.config import ModelConfig

    fresh = ModelConfig()
    distinct = {
        "max_tokens": 4096, "json_mode": not fresh.json_mode,
        "capture_token_entropy": not fresh.capture_token_entropy,
        "generation_timeout_seconds": fresh.generation_timeout_seconds + 7,
        "context_window": 9999, "samples": fresh.samples + 3,
        "two_pass": not fresh.two_pass, "plan_search": not fresh.plan_search,
        "prompt_variants": not fresh.prompt_variants,
        "diverse_sampling": not fresh.diverse_sampling,
        "enable_self_consistency": not fresh.enable_self_consistency,
    }
    assert set(distinct) == set(PROFILE_KNOBS)
    # the profile is fit for the config's own model: the name-match gate
    new, overridden = apply_profile(fresh, ModelProfile(fresh.model, **distinct))
    assert all(getattr(new, k) == v for k, v in distinct.items())
    assert set(overridden) == set(PROFILE_KNOBS)
    for k in PROFILE_KNOBS:
        assert k in ModelConfig.model_fields, k
    # the overlay has no second copy of the list
    assert '"max_tokens": profile.max_tokens' not in inspect.getsource(apply_profile)


def test_the_embedding_floor_is_one_number():
    """The floor an embedding match must clear to be shown was 0.35 at seven
    seats: the retriever's own default, the calibration's baseline, the
    config field's default, three in this profile and the calibrate
    command's "was" line. One constant names it, the config's, and the
    others read it: a change at one seat cannot leave the rest behind. The
    profile's three seats carry no floor now: a profile that omits it
    leaves the config's value standing."""
    from capybase.config import (
        DEFAULT_EMBEDDING_MIN_SIMILARITY,
        MemoryConfig,
    )
    from capybase.embeddings_calibration import DEFAULT_MIN_SIMILARITY
    from capybase.memory.retriever import EmbeddingRetriever
    from capybase.calibration_profile import RetrievalProfile
    floor = DEFAULT_EMBEDDING_MIN_SIMILARITY
    assert floor == 0.35
    assert MemoryConfig().embedding_min_similarity == floor
    assert EmbeddingRetriever.MIN_SIMILARITY == floor
    assert DEFAULT_MIN_SIMILARITY == EmbeddingRetriever.MIN_SIMILARITY
    # the profile carries no copy of the default
    assert RetrievalProfile().embedding_min_similarity is None
    assert ModelProfile("x").retrieval.embedding_min_similarity is None
    loaded = ModelProfile.from_dict(
        {"model": "x", "max_tokens": 4096, "prompt": _PROMPT})
    assert loaded.retrieval.embedding_min_similarity is None
    import inspect

    import capybase.calibration_profile as profile_module
    from capybase import cli
    assert "DEFAULT_EMBEDDING_MIN_SIMILARITY" not in inspect.getsource(
        profile_module)
    src = inspect.getsource(cli)
    assert "prev_floor = DEFAULT_EMBEDDING_MIN_SIMILARITY" in src
    assert "prev_floor = 0.35" not in src


def test_a_present_non_object_section_fails_the_load():
    """The four sections read one shape rule. The capability, quality and
    retrieval sections read through `_sec`, which answered the flat-key
    fallback for a section that was present but not an object — so
    `"quality": [2, true, false]` loaded with samples=1 and
    `"retrieval": "garbage"` with no floor, problems() empty — while the
    safety seat raised on the same shape. A present non-object fails the
    load everywhere now; an absent or empty section stays graceful."""
    from capybase.calibration_profile import QualityProfile, RetrievalProfile

    base = {"model": "m1", "prompt": {},
            "capability": {"max_tokens": 4096}}
    for name, bad in (("capability", 7), ("quality", [2, True, False]),
                      ("retrieval", "garbage"), ("safety", "retries")):
        with pytest.raises(ValueError, match=f"'{name}' section is "):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                ModelProfile.from_dict({**base, name: bad})
    # an object section reads its keys; an absent or empty one is default
    loaded = ModelProfile.from_dict(
        {**base, "quality": {"samples": 3}, "retrieval": {},
         "safety": {"max_retries_per_unit": 4}})
    assert loaded.quality.samples == 3
    assert loaded.retrieval == RetrievalProfile()
    assert loaded.safety.max_retries_per_unit == 4
    absent = ModelProfile.from_dict(dict(base))
    assert absent.quality == QualityProfile()
    assert absent.safety.is_default
    # the legacy flat format: no section objects, every key at the top
    flat = ModelProfile.from_dict(
        {"model": "m1", "prompt": {}, "max_tokens": 4096, "samples": 2})
    assert flat.quality.samples == 2
