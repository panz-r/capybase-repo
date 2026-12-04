"""Model/prompt profile application and repair shadows (RF-811): calibration reconstruction, failure-mode categorization inputs, _run_shadows, registry paths.

Moved VERBATIM from orchestrator.py (byte-identical
bodies; the 2,000,000-byte tracked-file cap forced the split).
Extraction only — no behavior, contract, or journaling change.
The names stay re-importable from capybase.orchestrator (the
compatibility surface for the test suite's imports and the
monkeypatch seams that resolve through orchestrator's globals).
A profile's capability flags and safety section are applied on the
provider path (provider_config.apply_to_config), not here.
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
