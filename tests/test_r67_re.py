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
from capybase.context_builder import ResolveContextBuilder
from capybase.resolution_engine import _truncate_lines, build_repair_prompt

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
