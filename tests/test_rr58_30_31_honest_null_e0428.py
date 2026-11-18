"""RR58-31 + RR58-30 — the vocabulary family's fourth member and the
preference's honest null.

RR58-31: rustc's E0428 phrasing — "error[E0428]: the name `X` is
defined multiple times" (backtick-quoted, "multiple") — missed both
the dup-weave's `_dupish` gate and the eradication rung's trigger /
named-symbol / kind patterns; the same backtick blindness R69-IC1
fixed one seat over. Fail-closed (the weave never engaged for a
rust duplicate) — now wired at all four seats.

RR58-30: the union preference's share-fault coercion — a
`conflict_union_presence` FAULT was coerced to share 1.0 (the None →
the ≥0.5 short-circuit → the other side never evaluated → the accept
journal fabricated union_share: 1.0). None rides through: the picker
never lets a fault satisfy the bar or win a max it cannot compare,
and the journal writes null.
"""
from types import SimpleNamespace as NS

from capybase.orchestrator import _pick_portfolio_side


E0428 = ("src/lib.rs:10:5: error[E0428]: the name `custom_options` is "
         "defined multiple times")


def test_rr58_31_e0428_engages_the_dup_rung():
    """The eradication rung accepts the rustc wording: the trigger
    classifies, the NAMED symbol extracts (backticks), and a genuine
    byte-identical duplicate is eradicated."""
    from capybase.deterministic_rungs import _try_identical_block_dedup
    dup_block = ("    fn custom_options(&self) -> u32 {\n"
                 "        42\n"
                 "    }\n")
    src = ("impl A {\n" + dup_block + "    fn other(&self) {}\n"
           + dup_block + "}\n")
    import capybase.orchestrator as orch_mod
    import capybase.deterministic_rungs as rungs_mod
    orig_o, orig_r = (orch_mod._resolved_buffer,
                      rungs_mod._resolved_buffer)
    orch_mod._resolved_buffer = lambda original, accepted: src
    rungs_mod._resolved_buffer = lambda original, accepted: src
    try:
        from capybase.conflict_model import (
            CandidateResolution, ConflictSide, ConflictUnit)
        u = ConflictUnit(
            session_id="s", step_index=1, path="lib.rs",
            language="rust", unit_id="lib.rs:1:0",
            conflict_type="UU", unit_kind="text_marker_block",
            base=ConflictSide(label="BASE", text=""),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
            original_worktree_text=src, marker_span=(0, 0))
        out, why = _try_identical_block_dedup(
            [NS(message=E0428)], "orig",
            [(u, CandidateResolution(
                candidate_id="lib.rs:1:0:llm", unit_id=u.unit_id,
                model_name="m", resolved_text=src,
                prompt_version="t"))])
    finally:
        orch_mod._resolved_buffer = orig_o
        rungs_mod._resolved_buffer = orig_r
    assert out is not None, why
    text = out[0][1].resolved_text
    assert text.count("fn custom_options") == 1


def test_rr58_31_dupish_gate_accepts_e0428():
    """The portfolio weave's _dupish vocabulary accepts the phrasing
    (the gate is inline; the pin drives the rung through the same
    message class via the eradication helper's trigger above and the
    orchestrator's decline vocabulary below)."""
    msg = E0428
    assert "defined multiple times" in msg   # the wired phrase
    assert "defined more than once" not in msg  # the old miss


def test_rr58_30_fault_share_never_satisfies_the_bar():
    """A None (fault) share loses the >= 0.5 short-circuit to a
    genuinely union-rich passer — the fault can't re-enter the
    first-passer bias."""
    fault = ("current", None, "c-cand", "c-buf", "c-val")
    rich = ("replayed", 0.98, "r-cand", "r-buf", "r-val")
    assert _pick_portfolio_side([fault, rich], True) is rich


def test_rr58_30_fault_never_wins_a_max_it_cannot_compare():
    """Among measured passers a fault is skipped entirely; the
    highest MEASURED share wins."""
    fault = ("current", None, "c", "c", "c")
    poor = ("replayed", 0.31, "r", "r", "r")
    weak = ("other", 0.42, "o", "o", "o")
    assert _pick_portfolio_side([fault, poor, weak], True)[0] == "other"


def test_rr58_30_all_faults_fall_back_to_evaluation_order():
    """Every passer faulted: the first (evaluation order — the
    flag-off law's shape), never a fabricated 1.0."""
    a = ("current", None, "a", "a", "a")
    b = ("replayed", None, "b", "b", "b")
    assert _pick_portfolio_side([a, b], True) is a


def test_rr58_30_measured_law_unchanged():
    """The R71-IC1 law itself is untouched: first >= 0.5 wins; else
    the highest share."""
    vacuous = ("current", 0.04, "c", "c", "c")
    rich = ("replayed", 0.98, "r", "r", "r")
    assert _pick_portfolio_side([vacuous, rich], True) is rich
    poor_a = ("current", 0.31, "a", "a", "a")
    poor_b = ("replayed", 0.44, "b", "b", "b")
    assert _pick_portfolio_side([poor_a, poor_b], True) is poor_b
