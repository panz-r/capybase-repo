"""The repair prompt over a factored unit speaks one answer protocol.

With common-span factoring armed, the resolve prompt shows each side with
its shared runs replaced by `@A1 (6 shared lines elided)` lines, and an
answer is expanded only under the `#f` tag. The repair prompt rendered
those factored sides, embedded the previous attempt — the stored,
post-expansion text — and asked for the complete corrected text under the
same tag: two answer protocols in one prompt. The natural repair, the
corrected full text, carries no reference line; the expansion refused it
as a protocol violation and the round was spent. The repair prompt now
shows the sides in full, as the verifier prompts do, and its tag carries
no `#f`.

The sides in full are not the sides' comments: the repair prompt aims to
fix the code, and it shows the sides with their deferred comments blanked,
exactly as the resolve prompt does.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from capybase.conflict_model import (
    CandidateResolution, ConflictSide, VerificationFailure)
from capybase.config import ModelConfig
from capybase.context_builder import ResolveContextBuilder
from capybase.resolution_engine import ResolutionEngine, _factor_unit_sides

from tests.test_rr39_phase4 import _unit

COMMENT = "# the cache owns this"


def _sides():
    """Twelve runs of eight shared lines with one differing line between
    them — above the factoring's gate (sixty shared lines)."""
    base, cur, rep = [], [], []
    for k in range(12):
        run = [f"    shared_{k}_{j} = {j}" for j in range(8)]
        base += run
        cur += run
        rep += run
        base.append(f"    base_delta_{k} = {k}")
        cur.append(f"    cur_delta_{k} = {k}")
        rep.append(f"    rep_delta_{k} = {k}")
    return "\n".join(base), "\n".join(cur), "\n".join(rep)


def _factored_unit(comment_in_current=False):
    """A unit whose sides share six runs, with the factoring stash armed
    the way the unit loop arms it (from the code sides)."""
    base, cur, rep = _sides()
    if comment_in_current:
        cur = cur.replace("cur_delta_0 = 0", "cur_delta_0 = 0  " + COMMENT)
    unit = _unit(
        path="app.py", language="python",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text="def f():\n    x = 1\n", marker_span=(1, 1))
    factored = _factor_unit_sides(unit)
    assert factored is not None and factored["spans"]
    unit.structural_metadata["_common_span_factoring"] = {
        "spans": factored["spans"],
        "rendered_cur": factored["rendered_cur"],
        "rendered_base": factored["rendered_base"],
        "rendered_rep": factored["rendered_rep"]}
    return unit


def _prev(unit):
    return CandidateResolution(
        candidate_id="c", unit_id=unit.unit_id, model_name="m",
        prompt_version="resolve_text_block.v6#f",
        resolved_text="def f():\n    return 1\n")


def _repair(unit):
    engine = ResolutionEngine(ModelConfig())
    return engine, engine.build_attempt_prompt(
        unit, ResolveContextBuilder().build(unit),
        failures=[VerificationFailure(
            validator="syntax", severity="error", message="boom",
            detail={})],
        prev_candidate=_prev(unit))


def _side_bodies(prompt):
    """The two side bodies as a prompt renders them."""
    head = "CURRENT_UPSTREAM_SIDE body:\n"
    mid = "REPLAYED_COMMIT_SIDE body:\n"
    a = prompt.index(head) + len(head)
    b = prompt.index(mid)
    return prompt[a:b], prompt[b + len(mid):]


def test_the_repair_prompt_shows_the_sides_in_full_under_no_factored_tag():
    _engine, (prompt, pv, _trims) = _repair(_factored_unit())
    cur_body, _rep_body = _side_bodies(prompt)
    assert "@A" not in cur_body and "shared_0_0 = 0" in cur_body
    assert "#f" not in pv and "repair" in pv


def _recovery(unit):
    engine = ResolutionEngine(ModelConfig())
    return engine, engine.build_attempt_prompt(
        unit, ResolveContextBuilder().build(unit),
        failures=[VerificationFailure(
            validator="needs_human", severity="error", message="gave up",
            detail={})],
        prev_candidate=_prev(unit), pending_recovery=True)


def _recovery_side_bodies(prompt):
    """The two side bodies as the recovery prompt renders them (the
    resolve data block's exact-text headers)."""
    head = "CURRENT_UPSTREAM_SIDE body (exact, including leading spaces):\n"
    mid = "REPLAYED_COMMIT_SIDE body (exact, including leading spaces):\n"
    a = prompt.index(head) + len(head)
    b = prompt.index(mid)
    return prompt[a:b], prompt[b + len(mid):]


def test_the_recovery_prompt_shows_the_sides_in_full_under_no_factored_tag():
    """The recovery retry asks for the complete merged text too, and its
    tag carries no `#f` — but it is built from the same parts function as
    the fresh resolve, so the armed stash showed it the factored sides:
    an answer echoing an `@An (...)` line rode `resolved_text` verbatim
    into validation and the splice. It renders the sides in full, as the
    repair twin does."""
    _engine, (prompt, pv, _trims) = _recovery(_factored_unit())
    cur_body, _rep_body = _recovery_side_bodies(prompt)
    assert "@A" not in cur_body and "shared_0_0 = 0" in cur_body
    assert "#f" not in pv and "recovery" in pv


def test_a_repair_without_reference_lines_is_a_candidate():
    """The pin: the natural repair over a factored unit — the corrected
    full text — is accepted by the parse seat."""
    unit = _factored_unit()
    engine, (_prompt, pv, _trims) = _repair(unit)
    answer = "def f():\n    return 2\n"
    cand = engine._candidate_from_response(
        unit, pv, SimpleNamespace(
            text=json.dumps({"resolved_text": answer}), finish_reason="stop",
            raw={}, mean_token_entropy=None))
    assert cand.resolved_text == answer
    assert not unit.structural_metadata.get("_common_span_protocol_failed")


def test_the_repair_prompt_keeps_the_comment_mask():
    """The control on the direction: the sides in full does not mean the
    sides' comments. (The obligations block is another seat, not this
    one's.)"""
    unit = _factored_unit(comment_in_current=True)
    _engine, (prompt, _pv, _trims) = _repair(unit)
    cur_body, _rep_body = _side_bodies(prompt)
    assert "cur_delta_0 = 0" in cur_body
    assert COMMENT not in cur_body


def test_the_resolve_prompt_still_factors():
    """The control: the fresh resolve is unchanged — factored sides, and
    the tag that expands their references."""
    unit = _factored_unit()
    engine = ResolutionEngine(ModelConfig())
    prompt, pv, _trims = engine.build_attempt_prompt(
        unit, ResolveContextBuilder().build(unit))
    assert "@A" in prompt and "#f" in pv
