"""Pins for the repair-prompt region frame, the few-shot truncation closer
and the dropped-chunk warning (the resolution_engine seats worked this
round). Synthetic shapes throughout: nothing here is copied from any
real project's text.

The unresolved-region pin's shape: a first-resolution repair judges the
candidate SPLICED over the unit's marker block, so a compile failure's
line rides the spliced grid while the other regions were parsed on the
original worktree's grid. A candidate longer than its block pushes every
later line down; a failure that lands between the next region's stale
(original) start and its true (spliced) start must not be announced as
damage inside that region.
"""

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
    VerificationFailure,
)
from capybase.config import ModelConfig
from capybase.context_builder import ResolveContextBuilder
from capybase.resolution_engine import (
    ResolutionEngine,
    _truncate_lines,
    build_repair_prompt,
)

_SECTION_HEAD = "### unresolved conflict regions in this file"
_SECTION_TAIL = "say the failure belongs to the unresolved region."


def _unresolved_section(prompt: str) -> str:
    """The text of the unresolved-regions section alone, so assertions
    cannot collide with the same phrases elsewhere in the prompt."""
    assert _SECTION_HEAD in prompt, "no unresolved-regions section"
    body = prompt.split(_SECTION_HEAD, 1)[1]
    return body[:body.index(_SECTION_TAIL) + len(_SECTION_TAIL)]


def _two_block_unit() -> ConflictUnit:
    """This unit's block at 0-based 10-19, a second unresolved block at
    0-based 120-124, filler between — a first resolution (no composed
    worktree text on the unit)."""
    lines = [f"filler {i}" for i in range(10)]
    lines += [
        "<<<<<<< HEAD",
        "    cur_a()",
        "    cur_b()",
        "    cur_c()",
        "    cur_d()",
        "=======",
        "    rep_a()",
        "    rep_b()",
        "    rep_c()",
        ">>>>>>> topic",
    ]  # 0-based 10..19: THIS unit's block
    lines += [f"bridge {i}" for i in range(100)]  # 0-based 20..119
    lines += [
        "<<<<<<< HEAD",
        "    other_cur()",
        "=======",
        "    other_rep()",
        ">>>>>>> topic",
    ]  # 0-based 120..124: the other unresolved region
    lines += ["tail 0"]
    worktree = "\n".join(lines) + "\n"
    return ConflictUnit(
        session_id="s", step_index=1, path="src/mod.py", language="python",
        conflict_type="UU", unit_id="src/mod.py:1:1",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="    cur_a()\n    cur_b()\n"
                                  "    cur_c()\n    cur_d()"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="    rep_a()\n    rep_b()\n    rep_c()"),
        original_worktree_text=worktree, marker_span=(10, 19),
    )


def test_repair_region_spans_read_the_spliced_error_frame():
    """A candidate LONGER than its marker block (40 lines over 10) shifts
    the file's tail down by 30: the other region moves from 0-based 120
    to 150 (printed 151-155). A failure reported at spliced line 130 sits
    BEFORE the region's true start, so the relation sentence must be
    withheld and the region's span must print in the frame the failure
    line speaks."""
    unit = _two_block_unit()
    candidate = CandidateResolution(
        candidate_id="c1", unit_id=unit.unit_id, model_name="m",
        prompt_version="resolve_text_block.v6",
        resolved_text="\n".join(f"    cand_line_{i}()" for i in range(40))
        + "\n",
    )
    failures = [VerificationFailure(
        validator="compile", severity="error",
        message="src/mod.py:130: error: name 'callsite' is not defined "
                "(reported at line 130 of the spliced file)",
        detail={},
    )]
    prompt = build_repair_prompt(
        unit, ResolveContextBuilder().build(unit), candidate, failures,
        attempt=0)
    section = _unresolved_section(prompt)
    # the region's printed span rides the spliced frame the failure
    # line rides (121-125 would name lines the judge never saw)
    assert "lines 151-155" in section
    assert "lines 121-125" not in section
    # a failure line between the stale start and the true start is not
    # told to the model as damage inside the region
    assert "sit at/after line" not in section
    # the region still rides with its side heads
    assert "CURRENT side line 1: other_cur()" in section


def test_truncation_closes_a_tilde_fence_with_tildes():
    """A truncated head that opens a ~~~ fence is closed by a run of the
    SAME fence character. A backtick run does not close a tilde fence:
    appended after a cut ~~~ block, it left the rest of the prompt
    inside the tilde fence with a stray backtick run inside it."""
    head = "~~~rust\nfn a() {}\nfn b() {}\nfn c() {}\nfn d() {}\nfn e() {}"
    out = _truncate_lines(head, max_lines=5)
    # the cut removes the body's tail with the fence still open; the
    # appended closer is the opener's own token, before the "..."
    assert out.endswith("~~~\n...")
    assert "```" not in out
    # the backtick case is untouched (the one the earlier law pinned)
    back = "```rust\nfn a() {}\nfn b() {}\nfn c() {}\nfn d() {}\nfn e() {}"
    assert _truncate_lines(back, max_lines=5).endswith("```\n...")


def _stream_unit() -> ConflictUnit:
    worktree = ("def f():\n<<<<<<< H\n    return 0\n=======\n"
                "    return 9\n>>>>>>> b\n")
    return ConflictUnit(
        session_id="s", step_index=1, path="f.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="def f():\n    pass"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="    return 0"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="    return 9"),
        original_worktree_text=worktree, marker_span=(1, 5),
    )


_DROPPED = {"_accumulated": {"finish_reason": "stop", "dropped_chunks": 2}}


def test_dropped_chunk_warning_rides_every_failure_record():
    """The streaming reader counts corrupt chunks and stamps the count on
    _accumulated; only the accepted arm appended the warning. A corrupt
    stream whose answer comes back empty, truncated, unparseable or
    parsed-empty was journaled with no corruption signal."""
    from types import SimpleNamespace as NS
    eng = ResolutionEngine(ModelConfig(model="fake", max_tokens=2048))
    shapes = [
        # (text, finish_reason, failure_kind the arm answers)
        ("ab", "stop", "empty"),                       # transport-empty arm
        ("def broken(:\n    pass", "length", "truncated"),  # truncated arm
        ("this is not json at all", "stop", "parse_failed"),
        ('{"resolved_text": ""}', "stop", "empty"),    # parsed-empty arm
        # the lone-surrogate refusal: a failure arm inside the
        # construction path, before the accepted arm's append
        ('{"resolved_text": "x\\ud800y"}', "stop", "parse_failed"),
    ]
    for text, fin, kind in shapes:
        cand = eng._candidate_from_response(
            _stream_unit(), "v1", NS(text=text, finish_reason=fin,
                                     raw=dict(_DROPPED),
                                     mean_token_entropy=None))
        assert cand.failure_kind == kind, (text, cand.failure_kind)
        assert any("stream dropped 2 corrupt chunk(s)" in w
                   for w in cand.parse_warnings), (text, cand.parse_warnings)
    # control: the accepted arm already carried it (the law the read's
    # comment states)
    ok = eng._candidate_from_response(
        _stream_unit(), "v1", NS(text='{"resolved_text": "    return 1"}',
                                 finish_reason="stop", raw=dict(_DROPPED),
                                 mean_token_entropy=None))
    assert ok.resolved_text.strip() == "return 1"
    assert any("stream dropped 2 corrupt chunk(s)" in w
               for w in ok.parse_warnings)


def test_dropped_chunk_warning_rides_the_factored_protocol_decline():
    """The factored-resolution protocol's decline is a failure arm too —
    the answer parsed, and violated the @A protocol — and it built its
    failed candidate without the warning: a corrupt stream whose parsed
    answer then violated the protocol journaled no corruption signal."""
    from types import SimpleNamespace as NS
    eng = ResolutionEngine(ModelConfig(model="fake", max_tokens=2048))
    unit = _stream_unit()
    unit.structural_metadata = {
        "_common_span_factoring": {"spans": ["    shared = 0"]}}
    cand = eng._candidate_from_response(
        unit, "resolve_text_block.v6#f",
        NS(text='{"resolved_text": "@A9"}', finish_reason="stop",
           raw=dict(_DROPPED), mean_token_entropy=None))
    assert cand.failure_kind == "parse_failed", cand.failure_kind
    assert any("stream dropped 2 corrupt chunk(s)" in w
               for w in cand.parse_warnings), cand.parse_warnings
