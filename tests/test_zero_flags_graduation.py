"""THE ZERO-FLAGS LAW (user directive, 2026-11-17): flags exist only
during initial test and trial runs — an accepted mechanism defaults
ON, its own triggers and gates are the when, and the env remains
solely as the demonstrated-pressing-need kill switch (=0, the
S28-253 house pattern). This pin holds the graduation table: the
twelve config-side features graduated on the arc's live evidence,
the one remaining trial flag (churn_evidence_flip — TRIAL-R76, in
flight at graduation time, is its first armed draw), and the
kill-switch shape in the eval script (default "1", opt-out "0").
"""
from capybase.config import Config


GRADUATED = [
    "semantic_investigation",      # 632 events / 364 journals
    "empty_side_decision",         # 182 / 104
    "intent_contradiction_consult",  # 1 / 1 (precise shape)
    "add_add_consult",             # 21 / 21
    "conflict_shape_gate",         # 49 / 38
    "cap_boundary_select",         # 14 / 11
    "stall_frame_decision",        # 55 / 55
    "side_collapse_merge_route",   # 32 declines + 1 taken (both paths)
    "artifact_regeneration",       # 41 + 48
    "context_fault_round",         # 127 / 106
    "hatch_side_share_bar",        # 0 fires in 11 armed trials
    "takeover_union_bar",          # 5 / 5, flag-don't-revert proven
]


def test_graduated_features_default_on():
    feats = Config().features
    for f in GRADUATED:
        assert getattr(feats, f) is True, f


def test_the_last_trial_flag_graduated_with_the_batch():
    """churn_evidence_flip (R75-IC1) graduated after TRIAL-R76's armed
    draw (zero trigger shapes — correct silence, zero harm): the
    zero-flags law holds with NO == "1" trial flag remaining."""
    assert Config().features.churn_evidence_flip is True


def test_eval_kill_switch_shape():
    """The graduated eval armings read ("...", "1") != "0" — default
    on, =0 opts out; no == "1" arming remains anywhere in the eval
    script (zero flags)."""
    import re
    src = open("scripts/live_eval_realworld.py").read()
    for flag in ("CAPYBASE_SEMANTIC_INVESTIGATION",
                 "CAPYBASE_SIDE_COLLAPSE_MERGE",
                 "CAPYBASE_TAKEOVER_UNION_BAR",
                 "CAPYBASE_HATCH_SIDE_SHARE_BAR",
                 "CAPYBASE_SERIES_MATERIALIZATION",
                 "CAPYBASE_CHURN_EVIDENCE_FLIP"):
        assert re.search(
            re.escape(flag) + r'", "1"\) != "0"', src), flag
        assert not re.search(
            re.escape(flag) + r'", ""\) == "1"', src), flag
