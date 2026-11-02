

def test_rr24_16_none_metadata_cannot_reach_the_history_site():
    """RR24-16 DISPOSITIONED OBSERVATION-FALSE (green both sides —
    a freeze, not a fix): the report claimed
    unit.structural_metadata.get('replayed_commit_oid') crashes on
    the None default, silently suppressing the history block. The
    claimed input is UNREACHABLE through the model: the field is
    Field(default_factory=dict) and RR15-16's before-validator
    normalizes an explicit None to {} at construction AND
    model_validate_json (live-probed: constructing with
    structural_metadata=None yields {}) — the same evidence class
    as RR24-12's rejected leg. The blueprint's defensive coalesce
    is dead code on every reachable input (house precedent:
    RR22-46); the freeze pins that a None-constructed unit's
    history context BUILDS (the service is called, the block
    renders), so a future model regression (None escaping the
    validator) fails HERE loudly."""
    from types import SimpleNamespace as NS

    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.context_builder import ResolveContextBuilder

    calls: list = []

    class RecordingHistoryService:
        def for_conflict(self, unit, replayed_commit_oid=None):
            calls.append(replayed_commit_oid)
            return NS(current_replay_commit=NS(subject="fix the thing"),
                      source_commit_index=2, source_commit_count=5,
                      future_touchpoints=[],
                      future_source_commits_touching_region=[],
                      future_source_commits_touching_file=[],
                      recent_target_commits_touching_file=[],
                      series_facts=None)

    unit = ConflictUnit(
        path="config.toml",
        base=ConflictSide(label="BASE", text="a = 1"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="a = 2"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="a = 3"),
        original_worktree_text="x",
        session_id="s", step_index=0, unit_id="u1",
        structural_metadata=None,      # normalized to {} at build
    )
    assert unit.structural_metadata == {}   # the model's own law
    builder = ResolveContextBuilder(
        history_service=RecordingHistoryService())
    ctx = builder._build_history_context(unit)
    assert calls == [None]                  # the service WAS called
    assert "Replaying commit 3/5" in ctx    # the block rendered
