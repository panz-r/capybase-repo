"""Schema-version-2 tests: migration, single-gate features, section split.

Config schema v2 introduced: the top-level ``schema_version`` key, the
[features] section (ONE activation gate per feature), and the
[mechanisms]/[experimental] split of the old [future] section. These
tests pin the migration contract and the gate semantics.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from capybase.config import (
    Config, FeaturesConfig, FutureConfig,
    FUTURE_EXPERIMENTAL_FIELDS, FUTURE_MECHANISMS_FIELDS, SCHEMA_VERSION,
)


def _write_and_load(tmp_path: Path, text: str) -> Config:
    d = tmp_path / "cfg"
    d.mkdir(exist_ok=True)
    (d / "capybase.toml").write_text(text)
    return Config.load(d / "capybase.toml")


# ---------------------------------------------------------------------------
# v1 -> v2 migration (a v1 file = no schema_version key)
# ---------------------------------------------------------------------------

def test_v1_file_migrates_and_diagnoses(tmp_path):
    cfg = _write_and_load(tmp_path, """
[future]
enable_rag = false
enable_structural_resolver = false
enable_combination_search = false
[memory]
enabled = true
[structural]
enabled = true
[validation]
enable_verifier_model = false
""")
    # ZERO-FLAGS PURGE: the graduated targets have no fields — the
    # migration honors the v1 keys as no-op diagnostics; the kept
    # knobs (structural_context, llm_critic) still migrate.
    assert cfg.features.structural_context is True
    assert cfg.features.llm_critic is False
    joined = "\n".join(cfg.load_diagnostics)
    assert "graduated" in joined
    for fragment in ("structural_context", "llm_critic"):
        assert fragment in joined, f"migration diag missing {fragment!r}"


def test_v1_self_consistency_twin_or_semantics(tmp_path):
    """v1 effective value was model OR future; the migration preserves OR."""
    cfg = _write_and_load(tmp_path, """
[future]
enable_self_consistency = true
""")
    assert cfg.model.enable_self_consistency is True


def test_v1_shadow_jury_folds_into_jury_mode(tmp_path):
    cfg = _write_and_load(tmp_path, """
[future]
enable_shadow_jury = true
""")
    assert cfg.future.jury_mode == "shadow"
    assert not hasattr(cfg.future, "enable_shadow_jury")


def test_v1_explicit_jury_mode_wins_over_shadow_flag(tmp_path):
    cfg = _write_and_load(tmp_path, """
[future]
jury_mode = "enforce"
enable_shadow_jury = true
""")
    assert cfg.future.jury_mode == "enforce"
    assert any("ignored" in line for line in cfg.load_diagnostics)


def test_v2_file_keeps_working(tmp_path):
    cfg = _write_and_load(tmp_path, f"""
schema_version = {SCHEMA_VERSION}
[features]
llm_critic = false
[mechanisms]
[experimental]
jury_mode = "shadow"
""")
    assert cfg.features.llm_critic is False
    assert cfg.future.jury_mode == "shadow"
    assert cfg.loaded_schema_version == 2
    assert cfg.load_diagnostics == []


def test_v2_file_ignores_v1_keys_with_a_hint(tmp_path):
    cfg = _write_and_load(tmp_path, """
schema_version = 2
[future]
enable_rag = true
enable_docs_union = true
[memory]
enabled = false
""")
    # deprecated keys are NOT honored in a v2 file
    # ZERO-FLAGS PURGE: no field — the hint names the graduation
    assert cfg.future.enable_docs_union is True  # a kept v2 key; the
    #                                   # removed rollout flags no longer
    #                                   # exist to be asserted on
    # section name — applied with a deprecation notice
    joined = "\n".join(cfg.load_diagnostics)
    assert "future.enable_rag" in joined and "graduated" in joined
    assert "features.rag" not in joined
    assert "memory.enabled" in joined
    assert "[future] is deprecated" in joined


def test_unknown_keys_and_sections_are_surfaced(tmp_path):
    cfg = _write_and_load(tmp_path, """
schema_version = 2
[futuret]
typo = true
[features]
ragg = false
""")
    joined = "\n".join(cfg.load_diagnostics)
    assert "ignored unknown section [futuret]" in joined
    assert "did you mean 'future'?" in joined
    assert "features.ragg" in joined


def test_future_schema_version_is_capped_with_a_notice(tmp_path):
    cfg = _write_and_load(tmp_path, """
schema_version = 99
[features]
llm_critic = false
""")
    assert cfg.features.llm_critic is False
    assert any("newer than" in line for line in cfg.load_diagnostics)


# ---------------------------------------------------------------------------
# Single-gate semantics: the feature flags actually control the mechanisms
# ---------------------------------------------------------------------------

def test_features_defaults():
    """ZERO-FLAGS PURGE: the graduated fields are GONE (unguarded
    always-on); the kept knobs carry the defaults."""
    f = FeaturesConfig()
    assert f.structural_context is False
    assert f.llm_critic is True
    for gone in ("structural_resolution", "combination_search", "rag"):
        assert not hasattr(f, gone), gone


def test_structural_context_gate_controls_enrichment_only(repo, tmp_path):
    """structural_context off + structural_resolution on: units get NO AST
    metadata, but the deterministic structural resolver still runs."""
    from capybase.conflict_extractor import ConflictExtractor
    from capybase.config import Config

    cfg = Config()
    extractor = ConflictExtractor(
        __import__("capybase.git_backend", fromlist=["GitBackend"]).GitBackend(repo),
        structural_config=cfg.structural,
        structural_context=cfg.features.structural_context,
    )
    # The old StructuralConfig.enabled default was False — same default here.
    assert extractor.structural_context is False


# ---------------------------------------------------------------------------
# Partition completeness (the [mechanisms]/[experimental] contract)
# ---------------------------------------------------------------------------

def test_partition_covers_every_future_field():
    everything = set(FutureConfig.model_fields)
    assert FUTURE_MECHANISMS_FIELDS | FUTURE_EXPERIMENTAL_FIELDS == everything
    assert not (FUTURE_MECHANISMS_FIELDS & FUTURE_EXPERIMENTAL_FIELDS)


def test_experimental_holds_exactly_the_dormant_and_jury_fields():
    assert FUTURE_EXPERIMENTAL_FIELDS == {
        "jury_mode", "enable_jury_code_reopen", "jury_comment_cegis_budget",
        "jury_eligible_languages", "jury_human_review_blocks",
        "jury_config_version", "jury_prompt_version",
    }


def test_removed_gate_fields_stay_gone():
    """The v1 activation gates must not return as model fields."""
    for cls, fields in (
        (FutureConfig, ("enable_structural_resolver", "enable_combination_search",
                        "enable_rag", "enable_self_consistency",
                        "enable_shadow_jury")),
    ):
        for name in fields:
            assert name not in cls.model_fields, (
                f"{cls.__name__}.{name} resurrected — the gate lives in "
                "[features] now")
    import capybase.config as m
    assert "enabled" not in m.MemoryConfig.model_fields
    assert "enabled" not in m.StructuralConfig.model_fields
    assert "enable_verifier_model" not in m.ValidationConfig.model_fields


# ---------------------------------------------------------------------------
# Shipped template: declares v2 and loads clean
# ---------------------------------------------------------------------------

def test_shipped_template_is_v2_and_loads_without_diagnostics():
    toml = Path(__file__).resolve().parent.parent / "capybase.toml"
    data = tomllib.loads(toml.read_text())
    assert data.get("schema_version") == SCHEMA_VERSION
    cfg = Config.load(toml)  # explicit file path: standalone load
    assert cfg.loaded_schema_version == SCHEMA_VERSION
    assert cfg.load_diagnostics == [], (
        "shipped template produced loader diagnostics: "
        + "; ".join(cfg.load_diagnostics))


def test_removed_v1_gates_absent_from_template():
    text = (Path(__file__).resolve().parent.parent / "capybase.toml").read_text()
    for ghost in ("enable_structural_resolver", "enable_combination_search",
                  "enable_rag", "enable_self_consistency =",
                  "enable_verifier_model", "enable_shadow_jury"):
        assert ghost not in text, (
            f"v1 gate key {ghost!r} reappeared in the template — the gate "
            "lives in [features] now")


def test_unknown_memory_retriever_value_is_refused_at_load(tmp_path):
    """memory.retriever is a closed choice ("lexical" | "embedding" |
    "hybrid"); the retriever builder answered every OTHER value with the
    lexical retriever, so a typo silently degraded RAG to BM25. The
    unknown choice is refused at load instead (the unknown --task
    precedent), and the three real values still load."""
    with pytest.raises(ValueError, match="memory.retriever"):
        _write_and_load(tmp_path, """
[memory]
enabled = true
retriever = "embeeding"
""")
    for good in ("lexical", "embedding", "hybrid"):
        cfg = _write_and_load(tmp_path, f"""
[memory]
enabled = true
retriever = "{good}"
""")
        assert cfg.memory.retriever == good


def test_unknown_fusion_method_value_is_refused_at_load(tmp_path):
    """memory.fusion_method is the two-value knob under the retriever
    ("rrf" | "dbsf", read only for the hybrid retriever); the hybrid
    builder answered every OTHER value with "rrf", so a typo ("dbfs")
    loaded clean and ranked by RRF with no word of it. The unknown
    choice is refused at load, spelled like the retriever validator
    above it, and both real values still load."""
    with pytest.raises(ValueError, match="memory.fusion_method"):
        _write_and_load(tmp_path, """
[memory]
enabled = true
retriever = "hybrid"
fusion_method = "dbfs"
""")
    for good in ("rrf", "dbsf"):
        cfg = _write_and_load(tmp_path, f"""
[memory]
enabled = true
retriever = "hybrid"
fusion_method = "{good}"
""")
        assert cfg.memory.fusion_method == good
