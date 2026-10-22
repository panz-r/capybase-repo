"""S31T4-IMPROVE β3: base-as-delta for the one-side-empty prompt.

FU-1's verdict: 6 of 16 over-window fork rows fit the window under
base-as-delta and ALL six are oracle=deleted. The three-sided embed
carried the base ~twice for this class (the survivor IS the base plus
its edits); rendering the base as a diff against the survivor is
information-lossless by construction. Pins: the shape gates, the
rendering, the smaller-diff fallback, and byte-identity for every
other shape.
"""

from __future__ import annotations

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.resolution_engine import (
    _base_as_delta, _prompt_sides, _prompt_sides_display)


def _unit(cur: str, base: str, rep: str) -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path="f.c", language="c",
        conflict_type="UU", unit_id="f.c:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text="", marker_span=(0, 0),
        structural_metadata={},
    )


def _big_base(n=120, edit=None):
    lines = [f"int line_{i}(void) {{ return {i}; }}" for i in range(n)]
    base = "\n".join(lines) + "\n"
    surv = base
    if edit is not None:
        surv = base.replace(f"return 5;", f"return {edit};")
    return base, surv


def test_one_side_empty_renders_base_as_delta():
    base, surv = _big_base(edit=55)
    cur, got_base, rep = _prompt_sides_display(_unit(surv, base, ""))
    assert rep == ""                            # the empty side stays
    assert got_base.startswith(
        "BASE, rendered as a diff against the CURRENT side")
    assert "-int line_5(void) { return 5; }" in got_base
    assert "+int line_5(void) { return 55; }" in got_base
    assert len(got_base) < len(base)            # the win condition


def test_mirrored_shape_names_the_replayed_side():
    base, surv = _big_base(edit=77)
    cur, got_base, rep = _prompt_sides_display(_unit("", base, surv))
    assert cur == ""
    assert "diff against the REPLAYED side" in got_base


def test_both_sides_nonempty_is_byte_identical():
    base, surv = _big_base(edit=9)
    u = _unit(surv, base, surv)                 # both sides present
    cur, got_base, rep = _prompt_sides_display(u)
    assert got_base == base                     # untouched


def test_the_parsing_layer_never_sees_the_delta():
    """THE REVIEW'S CATCH: _prompt_sides' other callers PARSE the
    sides as code (obligations, common-span factoring) — the delta
    lives at the display wrapper only, and the pure function is
    byte-identical for the empty-side shape."""
    base, surv = _big_base(edit=55)
    cur, got_base, rep = _prompt_sides(_unit(surv, base, ""))
    assert got_base == base                     # pure: full base


def test_small_base_untouched():
    base, surv = "int a;\nint b;\n", "int a;\nint c;\n"
    cur, got_base, rep = _prompt_sides_display(_unit(surv, base, ""))
    assert got_base == base                     # under the 2K gate


def test_fallback_when_diff_not_smaller():
    # a base the diff CANNOT compress (alternating chaos): the full
    # base rides — lossless but pointless shapes fall back
    base = "\n".join(f"l{i} {'x' * 30} {i % 7}" for i in range(80)) + "\n"
    surv = "\n".join(f"l{i} {'y' * 30} {i % 5}" for i in range(80)) + "\n"
    got = _base_as_delta(base, surv, "CURRENT")
    assert got == base                          # the fallback


def test_identical_base_survivor_falls_back():
    """survivor == base: difflib yields an EMPTY diff and the full
    base rides (the fallback) — the embed was never redundant here."""
    base, surv = _big_base()                    # survivor == base
    got = _base_as_delta(base, surv, "CURRENT")
    assert got == base
