"""Model/prompt profile application and repair shadows (RF-811): capability flags, calibration reconstruction, failure-mode categorization inputs, _run_shadows, registry paths.

Moved VERBATIM from orchestrator.py (byte-identical
bodies; the 2,000,000-byte tracked-file cap forced the split).
Extraction only — no behavior, contract, or journaling change.
The names stay re-importable from capybase.orchestrator (the
compatibility surface for the test suite's imports and the
monkeypatch seams that resolve through orchestrator's globals).
"""

from __future__ import annotations

from capybase.config import Config
from capybase.journal import Journal
from pathlib import Path

def _apply_model_profile(config: Config, repo_root: Path, journal: Journal) -> Config:
    """Deprecated shim — the provider path (apply_to_config) is the ONLY
    calibration source (CONSTRAINTS #2/#3). Kept as a no-op so the init
    call site and any external callers stay stable; it never loads a
    profile, never applies one, and never warns. Remove at the next
    interface cleanup.
    """
    return config

def _apply_safety_profile(config: Config, profile: "object") -> Config:
    """Overlay the profile's safety section onto PolicyConfig.

    When the calibrated SafetyProfile is non-default, its retry budgets +
    escalation threshold override the config's [policy] values. This makes
    retry/escalation policy profile-calibrated (per-model) rather than
    config-only. A default section (or a missing one) is a no-op.
    """
    safety = getattr(profile, "safety", None)
    if safety is None or getattr(safety, "is_default", True):
        return config
    updates = {}
    if safety.max_retries_per_unit != 2:
        updates["max_retries_per_unit"] = safety.max_retries_per_unit
    if safety.max_critic_retries_per_unit != 0:
        updates["max_critic_retries_per_unit"] = safety.max_critic_retries_per_unit
    if safety.max_recovery_retries_per_unit != 1:
        updates["max_recovery_retries_per_unit"] = safety.max_recovery_retries_per_unit
    if safety.critic_confidence_escalate_threshold != 0.8:
        updates["critic_confidence_escalate_threshold"] = safety.critic_confidence_escalate_threshold
    if updates:
        config = config.model_copy(update={"policy": config.policy.model_copy(update=updates)})
    return config

def _apply_prompt_profile(profile: "object") -> None:
    """Apply the profile's prompt-rendering section as the active profile.

    Sets the process-wide active prompt profile from the calibrated section, so
    the engine + parser render and parse under the layout/framing/position the
    A/B selected for this model. **Precedence**: an explicit env override
    (``CAPYBASE_PROMPT_LAYOUT`` / ``_HISTORY`` / ``_POSITION`` / ``_OUTLINE``,
    driven by ``live_eval``) wins — when any of those is set we leave the active
    profile alone so the A/B selector stays authoritative. The calibrated
    section applies only in normal (non-eval) runs.
    """
    import os

    # Env override wins: if any prompt-rendering env var is set, the caller
    # (live_eval) owns the active profile and we don't clobber it.
    env_vars = (
        "CAPYBASE_PROMPT_LAYOUT", "CAPYBASE_PROMPT_HISTORY",
        "CAPYBASE_PROMPT_POSITION", "CAPYBASE_PROMPT_OUTLINE",
        "CAPYBASE_PROMPT_EXAMPLES", "CAPYBASE_PROMPT_VARIANT",
    )
    if any(os.environ.get(v, "").strip() for v in env_vars):
        return
    try:
        from capybase.prompt_profile import set_active_profile
        section = getattr(profile, "prompt", None)
        if section is not None and getattr(section, "profile", None) is not None:
            set_active_profile(section.profile)
    except Exception:  # noqa: BLE001 - prompt profile is advisory; never break resolution
        pass

def _apply_profile_capability_flags(config: Config, profile: "object") -> Config:
    """Apply profile capability flags that don't live on ModelConfig.

    Currently: ``enable_embedding_rag`` flips ``config.memory.retriever`` to
    ``"embedding"`` (the orchestrator then builds an EmbeddingRetriever). Only
    honors the flag when the user has the rag feature enabled at all; never
    forces it on.

    The calibrated ``embedding_min_similarity`` (from ``calibrate-embeddings``)
    overrides the config default so the EmbeddingRetriever uses a model-specific
    floor rather than the 0.35 guess. The full ``embedding_calibration`` envelope
    rides along so the retriever can apply the isotonic score transform.
    ``fusion_method`` is threaded for the HybridRetriever.
    """
    if getattr(profile, "enable_embedding_rag", False):
        # graduated (zero-flags purge): rag is unguarded — the profile
        # upgrade applies directly.
        if config.memory.retriever == "lexical":
            config.memory.retriever = "embedding"
    emb_sim = getattr(profile, "embedding_min_similarity", None)
    if emb_sim is not None:
        config.memory.embedding_min_similarity = float(emb_sim)
    emb_cal = getattr(profile, "embedding_calibration", None)
    if emb_cal:  # a non-empty envelope
        config.memory.embedding_calibration = dict(emb_cal)
    fusion = getattr(profile, "fusion_method", None)
    if fusion:
        config.memory.fusion_method = str(fusion)
    return config

def _reconstruct_calibration(config: Config) -> "object | None":
    """Rebuild an EmbeddingCalibration from the config's serialized envelope.

    Returns None when no envelope is stored (so the retriever behaves as before
    calibration). Tolerant of a corrupt/partial envelope — returns None rather
    than crashing, so a bad artifact never breaks retrieval.
    """
    env = config.memory.embedding_calibration
    if not env:
        return None
    try:
        from capybase.embeddings_calibration import EmbeddingCalibration

        return EmbeddingCalibration.from_dict(dict(env))
    except Exception:  # noqa: BLE001 - never break retrieval on a bad envelope
        return None

def _run_shadows(orch, fabric, decision) -> None:
    """EF-J: the live policy shadow — every registered candidate
    runs over the same claims the active policy decided and a
    disagreement journals policy_shadow_difference (observation,
    never a gate; an empty registry costs nothing)."""
    from capybase.policies import run_policy_shadows
    run_policy_shadows(
        fabric, list(decision.input_claims), decision,
        emit=lambda et, payload: orch.journal.emit(
            et, payload, step_index=orch.step))

def _repair_registry_path_for(session_root) -> Path:
    """CX2: the promoted-rule registry's durable location — the
    SESSIONS ROOT by default (the parent of every session dir of the
    repo: per-repo, because the same codebase's recurring migrations
    are the coherent learning unit), or an explicit
    CAPYBASE_REPAIR_REGISTRY path for a SHARED corpus (the harvest
    driver's mechanism for one registry across cases; a shared rule
    still fires only where the relevance gate matches and verify_plan
    judges — sharing PROMOTED rules, never raw experience)."""
    import os

    override = os.environ.get("CAPYBASE_REPAIR_REGISTRY", "")
    if override:
        return Path(override)
    return Path(session_root).parent / "repair_rules.jsonl"
