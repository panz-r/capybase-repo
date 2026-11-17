"""R65-IC2 — SALVAGE-IF-COMPLETE (the TRIAL-R65 libuv-0018 post-mortem).

A finish_reason=length reply whose "resolved_text" value CLOSED itself
is salvaged instead of discarded whole: the live draw's attempt 1 held
a merge one line off the 0.964-oracle take and the envelope law threw
it away because the cut landed LATER, in the current_side_intent tail.
The salvaged candidate rides the ordinary construction path (the
metadata votes absent, the RR57-46 skip law; the salvage note on
parse_warnings; finish_reason stays honest). Everything that did NOT
close — a value cut mid-string, an empty value, an invalid escape, a
reply with no resolved_text key at all — keeps the truncated retry law
untouched, and json-repair is never consulted (this law refuses to
guess a close)."""
from types import SimpleNamespace as NS
import json

from capybase.resolution_engine import ResolutionEngine


def _eng() -> ResolutionEngine:
    eng = ResolutionEngine.__new__(ResolutionEngine)
    eng.config = NS(model="m")
    return eng


def _unit() -> NS:
    return NS(unit_id="u1", structural_metadata={})


MERGE = "TEST_IMPL(osx_select_many_fds) {\n  int r;\n  return 0;\n}\n"


def _cut(body: str) -> NS:
    return NS(text=body, finish_reason="length", raw={},
              mean_token_entropy=None)


def test_r65_ic2_attempt1_shape_closed_value_salvaged():
    """The libuv-0018 attempt-1 shape: merge_analysis first, the
    resolved_text value CLOSES (its own escaping ends the literal), the
    cut lands in the current_side_intent tail mid-string. The merge is
    salvaged — not a truncated failure — with the honest finish_reason
    and the salvage note on parse_warnings."""
    body = ('{\n  "merge_analysis": "Both sides changed the setup.",\n'
            '  "resolved_text": ' + json.dumps(MERGE) + ',\n'
            '  "current_side_intent": ["Initialize TCP handles", '
            '"Run the event loop until the')
    cand = _eng()._candidate_from_response(_unit(), "v1", _cut(body))
    assert cand.resolved_text == MERGE
    assert cand.failure_kind != "truncated"
    assert cand.finish_reason == "length"
    # the metadata votes are ABSENT, not inverted or fabricated
    assert cand.needs_human is False
    assert cand.current_side_intent == []
    assert any("salvage" in w for w in cand.parse_warnings)


def test_r65_ic2_attempt0_shape_cut_mid_value_keeps_retry_law():
    """The attempt-0 shape: the cut landed INSIDE the value — nothing
    closed itself, the truncated retry law (and the R65-IC1 boost it
    arms) keeps the reply."""
    body = ('{\n  "merge_analysis": "m",\n  "resolved_text": "'
            + MERGE[:24].replace("\n", "\\n"))  # unterminated literal
    cand = _eng()._candidate_from_response(_unit(), "v1", _cut(body))
    assert cand.failure_kind == "truncated"
    assert cand.resolved_text == ""
    assert cand.needs_human is True  # the failed-candidate law, unchanged


def test_r65_ic2_empty_closed_value_not_salvaged():
    """A value that closes EMPTY is not a merge — the parsed-empty
    disease does not ride the salvage in through the side door."""
    body = ('{"merge_analysis": "m", "resolved_text": "", '
            '"current_side_intent": ["still cut')
    cand = _eng()._candidate_from_response(_unit(), "v1", _cut(body))
    assert cand.failure_kind == "truncated"


def test_r65_ic2_invalid_escape_not_salvaged():
    """A value whose literal closes but whose body is not valid JSON
    escaping (`\\x` is no JSON escape) re-parses to ValueError — the
    salvage refuses it, the retry law keeps the reply."""
    body = '{"resolved_text": "line\\x1 b", "needs_human": fal'
    cand = _eng()._candidate_from_response(_unit(), "v1", _cut(body))
    assert cand.failure_kind == "truncated"


def test_r65_ic2_fence_shape_without_resolved_text_not_salvaged():
    """The attempt-2 flight shape: the merge lived in a ```c fence and
    the JSON block after it never reached a resolved_text key — no
    closed value exists, the discard stands (tight scope, by design)."""
    body = ('```c\nTEST_IMPL(x) { return 0; }\n```\n\n```json\n'
            '{\n  "merge_analysis": "combined the sides",\n'
            '  "preserved_current')
    cand = _eng()._candidate_from_response(_unit(), "v1", _cut(body))
    assert cand.failure_kind == "truncated"


def test_r65_ic2_stop_reply_never_touches_salvage():
    """Control: finish_reason=stop rides the ordinary parse (a complete
    JSON is unaffected by the new branch); the salvage is scoped to the
    length-cut alone."""
    resp = NS(text=json.dumps({"resolved_text": MERGE}),
              finish_reason="stop", raw={}, mean_token_entropy=None)
    cand = _eng()._candidate_from_response(_unit(), "v1", resp)
    assert cand.resolved_text == MERGE
    assert not any("salvage" in w for w in cand.parse_warnings)


def test_r65_ic2_raw_echo_inside_a_value_not_salvaged():
    """REVIEW follow-up: a JSON-escaped echo (\\\"resolved_text\\\")
    can never match (the backslash breaks the key pattern), but a
    length-cut reply can carry RAW quotes inside another field's
    broken value — the member-position anchor ({ or , before the key)
    declines that echo instead of salvaging its junk, and the
    truncated retry law keeps the reply."""
    body = ('{"merge_analysis": "fill in "resolved_text": "junk()" '
            'as shown", "resolved_text": "REAL();')
    cand = _eng()._candidate_from_response(_unit(), "v1", _cut(body))
    assert cand.failure_kind == "truncated"
    assert cand.resolved_text == ""
