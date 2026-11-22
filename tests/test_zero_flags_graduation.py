"""THE ZERO-FLAGS LAW, STRICTER FORM (user directive, 2026-11-22):
fb081396's graduation stopped at default-ON — the deletion half
never happened. THE PURGE completed it: graduation REMOVES the flag
entirely. The nineteen graduated features (the thirteen
fb081396-graduated + the S30-139 always-on set: structural
resolution, combination search, rag, the replay planner, the two
takeover toggles) have NO config fields, NO gate reads, NO env kill
switches, NO toml keys — their own triggers and gates are the when.
llm_critic STAYS a knob (the LLM-cost control — the user's own
boundary line), as does every genuine validation floor and store
toggle. This pin holds the stricter contract: the fields are GONE
and the code carries no off-guard for them.
"""
from capybase.config import Config


PURGED = [
    "semantic_investigation", "empty_side_decision",
    "intent_contradiction_consult", "add_add_consult",
    "conflict_shape_gate", "cap_boundary_select",
    "stall_frame_decision", "side_collapse_merge_route",
    "artifact_regeneration", "context_fault_round",
    "hatch_side_share_bar", "takeover_union_bar",
    "churn_evidence_flip", "structural_resolution",
    "combination_search", "rag", "replay_planner",
    "enable_true_side_asymmetry_takeover",
    "enable_midband_subsumption_takeover",
]


def test_the_purged_fields_are_gone():
    feats = Config().features
    for f in PURGED:
        assert not hasattr(feats, f), f


def test_llm_critic_stays_a_knob():
    """The user's boundary line: llm_critic's opt-out is an LLM-cost
    control, not trial-flag residue — it survives the purge."""
    assert Config().features.llm_critic is True


def test_no_kill_switch_mappings_remain():
    """The env kill-switch shape is gone with the flags: the harness
    maps no CAPYBASE_* switch onto a graduated field."""
    import re
    src = open("scripts/live_eval_realworld.py").read()
    for flag in ("CAPYBASE_SEMANTIC_INVESTIGATION",
                 "CAPYBASE_SIDE_COLLAPSE_MERGE",
                 "CAPYBASE_TAKEOVER_UNION_BAR",
                 "CAPYBASE_HATCH_SIDE_SHARE_BAR",
                 "CAPYBASE_CHURN_EVIDENCE_FLIP",
                 "CAPYBASE_STALL_FRAME_DECISION"):
        assert f'"{flag}"' not in src, flag
