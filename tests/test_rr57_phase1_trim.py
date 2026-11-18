"""REVIEW-REPORT-45 / Round 57 — Phase 1, wave 3: the TRIM/REPAIR
TALLY LAW (RR57-64/65/66/67).

- RR57-64: _apply_repair_edits' no-op guard counts per-EDIT, not
  per-warning — a [no-op, real fix] batch kept the fix before the
  fix? NO: the old all("no-op" in w) reverted the applied text and
  escalated a FIXABLE candidate as a stuck loop (applied edits emit
  no warning, so the lone no-op's warning passed the all()).
- RR57-65: _fit_to_budget's primary-trim sum carries nm (the
  near-miss draft) like every other measurement — primary no longer
  survives byte-identical while lower-priority sections drop
  wholesale; the trim record only rides when something WAS trimmed.
- RR57-66: the primary truncation keeps a BALANCED band around the
  conflict — the old plines[:kept] shaved the tail first, losing
  exactly the post-conflict context showing how the merged region is
  consumed.
- RR57-67: _compact_context_text drops a `*` line only after a
  DANGLING `/*` opener — python starred unpacking and C dereference
  continuations are real code, not comment tails."""

from __future__ import annotations

from capybase.resolution_engine import (
    CandidateResolution,
    TokenBudget,
    _apply_repair_edits,
    _compact_context_text,
    _resolve_prompt_parts,
    estimate_tokens,
)
from tests.test_context_fit import _ctx, _unit


def test_rr57_64_mixed_noop_batch_keeps_the_real_fix():
    prev = CandidateResolution(
        candidate_id="p", unit_id="u", model_name="t",
        prompt_version="v", resolved_text="alpha\nbeta\ngamma\ndelta")
    cand = CandidateResolution(
        candidate_id="c", unit_id="u", model_name="t",
        prompt_version="v", resolved_text="")
    cand._repair_edits = [
        {"search": "beta", "replace": "beta"},      # the model's padding
        {"search": "gamma", "replace": "GAMMA"},    # the real fix
    ]
    out = _apply_repair_edits(cand, prev)
    assert "GAMMA" in out.resolved_text
    assert out.failure_kind != "no_op_repair"
    # the all-no-op control still stamps and reverts
    cand2 = CandidateResolution(
        candidate_id="c2", unit_id="u", model_name="t",
        prompt_version="v", resolved_text="")
    cand2._repair_edits = [
        {"search": "beta", "replace": "beta"},
        {"search": "gamma", "replace": "gamma"}]
    out2 = _apply_repair_edits(cand2, prev)
    assert out2.failure_kind == "no_op_repair"
    assert out2.resolved_text == prev.resolved_text


def test_rr57_65_and_66_balanced_band_under_a_near_miss():
    """A 600-line primary under a tight budget with a near-miss draft:
    the band keeps the CONFLICT-CENTERED lines (RR58-03 cured the
    far-edges slice: the old band kept ctx_line_0/599 — the window's
    edges — and dropped the conflict's nearest flanks), and the total
    fits the measured budget (nm rides the sum — the budget seats at
    test_rr40/test_context_fit pin the sum behaviorally; this pin
    holds the band law)."""
    u = _unit()
    u.structural_metadata["sibling_resolutions"] = [
        "def sibling_%d():\n    return %d\n" % (i, i) * 3
        for i in range(40)]
    u.structural_metadata["near_miss_block"] = \
        "def near_miss():\n    return 'nm ' * 40\n"
    budget = TokenBudget(total=3000, reserved_for_completion=256)
    primary = "\n".join(f"ctx_line_{i} = {i}" for i in range(600))
    parts = _resolve_prompt_parts(u, _ctx(primary=primary),
                                  budget=budget)
    data = parts["data"]
    # RR58-03: the far EDGES are the dropped lines, never the kept
    # ones; the kept band centers on the conflict (no marker in this
    # synthetic window → the center fallback).
    assert "ctx_line_0 " not in data and "ctx_line_0=" not in data
    assert "ctx_line_599" not in data
    assert "context above trimmed" in data or \
        "context below trimmed" in data
    total = estimate_tokens(parts["intro"] + parts["data"]
                            + parts["contract"] + parts["rules"]) + 12
    assert total <= budget.available


def test_rr57_67_star_lines_are_code_unless_comment_tails():
    py = "vals = [\n    *base_items,\n    *extra,\n]\n"
    assert "*base_items," in _compact_context_text(py, "python")
    c = "x =\n    *ptr;\n"
    assert "*ptr;" in _compact_context_text(c, "c")
    doc = "/* header comment\n * continues here\n */\nint real;\n"
    d = _compact_context_text(doc, "c")
    assert "continues here" not in d and "int real;" in d
