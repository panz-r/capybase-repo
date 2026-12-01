"""Round 39 (REVIEW-REPORT-27) Phase 3 — the deterministic-resolver set
(RR39-10/11/12/23/24), per §6.3's roadmap phase 3, ordered by
shipping-severity (the dict rebuild first: it ships executing
corruption).

RR39-10: _rebuild_dict re-derived the dict span with a RAW greedy
DOTALL while RR29-04's masked fix landed in the locator only — a `{`
inside a string literal swallowed the dict line and the merged entries
spliced INTO the string; the report's probe exec'd the corrupt merge
cleanly (d and t both gone) with no model call.

RR39-11: _try_text_additive_union's anchor walk buffered every
replayed line with no match ahead in current as "replayed's addition"
— exactly the lines current DELETED (the additivity gate admits a side
that deleted <= 8 lines with >= 8:1 additions), so deliberate
retractions silently reverted behind rule="text_additive_union".

RR39-12: the file-level lint aggregator omitted the base tokens —
RR29-72's corroboration law bypassed at the one caller that feeds
EVERY unit: five semantic `-> true` edits fabricated the
("TRUE","true") transform and _try_file_level_lint rewrote untouched
`#define TRUE 1` lines.

RR39-23: _try_directive_union hoisted ALL shared directives to the
lowest anchor even when both sides agreed on several anchors — the
relocation class RR29-17 documented ("compiling on lucky orders so
validation never caught it").

RR39-24: _try_disjoint_merge/_try_zealous_merge split with
.splitlines() and rejoined with LF — a CRLF region silently changed
endings (the file's own _try_partial_disjoint_merge uses split("\\n")
and preserves \\r).
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.structural_resolver import (
    _try_dict_union,
    _try_directive_union,
    _try_disjoint_merge,
    _try_text_additive_union,
    _try_zealous_merge,
    detect_file_level_lint_transforms,
)


# ---------------------------------------------------------------------------
# RR39-10 — the rebuilder rides the locator's masked offsets
# ---------------------------------------------------------------------------

def test_rr39_10_dict_rebuild_preserves_brace_strings():
    """A `{` in a preceding string literal must not relocate the rebuild
    span: the dict line merges IN PLACE and both string variables
    survive. Pre-fix the dict line was swallowed into the string (the
    report's exec probe: d and t both gone)."""
    base = 's = "{"\nd = {a: 1}\nt = "}"'
    cur = 's = "{"\nd = {a: 1, b: 2}\nt = "}"'
    rep = 's = "{"\nd = {a: 1, c: 3}\nt = "}"'
    out = _try_dict_union(base, cur, rep)
    assert out == 's = "{"\nd = {a: 1, b: 2, c: 3}\nt = "}"', (
        "pre-fix: the raw greedy DOTALL rebuilt inside the string")


def test_rr39_10_plain_dict_merge_control():
    """Control (green both sides): the plain no-string shape keeps
    today's merge."""
    out = _try_dict_union("d = {a: 1}",
                          "d = {a: 1, b: 2}", "d = {a: 1, c: 3}")
    assert out == "d = {a: 1, b: 2, c: 3}"


# ---------------------------------------------------------------------------
# RR39-11 — the anchor walk consults the base
# ---------------------------------------------------------------------------

def _tadd(path, base, cur, rep, hunk_cur, hunk_base, hunk_rep):
    unit = SimpleNamespace(
        path=path,
        base=SimpleNamespace(text=base),
        current=SimpleNamespace(text=hunk_cur),
        replayed=SimpleNamespace(text=hunk_rep),
        structural_metadata={"whole_file_sides": {
            "base": base, "current": cur, "replayed": rep}},
    )
    return _try_text_additive_union(unit, hunk_cur, hunk_base, hunk_rep)


def test_rr39_11_current_deleted_lines_stay_deleted():
    """A CHANGELOG whose current side added 40 entries and retracted 5
    old notes (40 >= 8*5, 5 <= 8: the gate admits the shape) while
    replayed also added an entry: the union must keep both sides'
    additions and NEVER resurrect the retracted notes."""
    notes = "".join(f"- retracted{i}\n" for i in range(1, 6))
    base_f = "# Changelog\n" + notes + "tail\n"
    cur_f = ("# Changelog\n"
             + "".join(f"- new{i}\n" for i in range(40)) + "tail\n")
    rep_f = "# Changelog\n" + notes + "- rep_entry\ntail\n"
    hunk_cur = "".join(f"- new{i}\n" for i in range(40))
    hunk_base = notes + "tail\n"
    hunk_rep = notes + "- rep_entry\ntail\n"
    out = _tadd("CHANGELOG.md", base_f, cur_f, rep_f,
                hunk_cur, hunk_base, hunk_rep)
    assert out is not None, "the additive merge itself must still fire"
    assert "retracted" not in out, (
        "a base line current deleted is never re-anchorable "
        "(pre-fix: resurrected at the output tail)")
    assert "- new0" in out and "- new39" in out and "- rep_entry" in out


def test_text_additive_union_declines_one_sided_prose_change():
    """A one-sided prose addition (only one side added) must decline
    _try_text_additive_union so Rule 3 (one_sided_change) handles it."""
    base_f = "# Notes\n- old\n"
    cur_f = "# Notes\n- old\n- added\n"
    assert _tadd("NOTES.md", base_f, cur_f, base_f,
                 cur_f, base_f, base_f) is None


def test_rr39_11_both_sides_append_still_unions_control():
    """Control (green both sides, the sprint-17 WS2b shape): both sides
    appending distinct bullets still unions — the retraction guard only
    drops base lines whose count current REDUCED."""
    out = _tadd("README.md", "- A\n", "- A\n- B\n", "- A\n- C\n",
                "- A\n- B\n", "- A\n", "- A\n- C\n")
    assert out == "- A\n- B\n- C\n"


# ---------------------------------------------------------------------------
# RR39-12 — the aggregator joins RR29-72's corroboration law
# ---------------------------------------------------------------------------

def _lint_unit(bt, ct):
    return SimpleNamespace(refined_sides=None,
                           base=SimpleNamespace(text=bt),
                           current=SimpleNamespace(text=ct),
                           replayed=SimpleNamespace(text=bt))


def test_rr39_12_semantic_edits_fabricate_no_file_level_transform():
    """Five units whose only real edits are semantic (`flagN = 1` →
    `flagN = true`) must NOT promote ("TRUE","true") to the file-level
    set — pre-fix the aggregator matched the replacement alone, the
    fabricated transform rewrote untouched `#define TRUE 1` lines as
    `#define true 1` (ill-formed C++)."""
    units = [_lint_unit(f"flag{i} = 1", f"flag{i} = true")
             for i in range(5)]
    assert detect_file_level_lint_transforms(units) == []


def test_rr39_12_five_real_lint_edits_promote_control():
    """Control (green both sides): five REAL TRUE→true edits still
    promote the transform (the base span corroborates)."""
    units = [_lint_unit(f"flag{i} = TRUE", f"flag{i} = true")
             for i in range(5)]
    assert detect_file_level_lint_transforms(units) == [("TRUE", "true")]


# ---------------------------------------------------------------------------
# RR39-23 — per-anchor directive emission
# ---------------------------------------------------------------------------

def _dunit(base, cur, rep):
    return SimpleNamespace(language="c", refined_sides=None,
                           base=SimpleNamespace(text=base),
                           current=SimpleNamespace(text=cur),
                           replayed=SimpleNamespace(text=rep))


def test_rr39_23_two_anchor_agreement_preserves_both_positions():
    """Both sides add b.h after line 0 AND uses_foo.h after the
    `#define FOO 1` it consumes: each directive lands at its own agreed
    anchor. Pre-fix every shared directive hoisted to min_anchor —
    uses_foo.h BEFORE the define (the RR29-17 relocation class,
    compiling on lucky orders)."""
    base = "#include <a.h>\n#define FOO 1\nint q(void);\nvoid f(void);\n"
    cur = ("#include <a.h>\n#include <b.h>\n#define FOO 1\n"
           "int q(void);\n#include <uses_foo.h>\nvoid f(void);\n")
    out = _try_directive_union(_dunit(base, cur, cur))
    assert out == ("#include <a.h>\n#include <b.h>\n#define FOO 1\n"
                   "int q(void);\n#include <uses_foo.h>\nvoid f(void);\n"), (
        "pre-fix: uses_foo.h hoisted to the min anchor, before the "
        "#define it consumes")


def test_rr39_23_single_anchor_emission_unchanged_control():
    """Control (green both sides): the common case — both added after
    the same base #include — reproduces the single-block emission."""
    base = "#include <a.h>\nint q(void);\n"
    cur = "#include <a.h>\n#include <b.h>\nint q(void);\n"
    out = _try_directive_union(_dunit(base, cur, cur))
    assert out == "#include <a.h>\n#include <b.h>\nint q(void);\n"


# ---------------------------------------------------------------------------
# RR39-24 — the disjoint/zealous merge keeps CRLF
# ---------------------------------------------------------------------------

def test_rr39_24_disjoint_merge_keeps_crlf():
    """CRLF sides through the disjoint rule: the merged region keeps
    CRLF byte-exact (pre-fix: 'A\\nb\\nC' — every ending silently
    rewritten to LF, diff noise in the spliced file)."""
    out = _try_disjoint_merge(
        "A\r\nB1\r\nC\r\nD1\r\n", "A\r\nB2\r\nC\r\nD1\r\n",
        "A\r\nB1\r\nC\r\nD2\r\n")
    assert out == "A\r\nB2\r\nC\r\nD2\r\n"


def test_rr39_24_zealous_merge_keeps_crlf():
    out = _try_zealous_merge(
        "A\r\nB1\r\nC\r\n", "A\r\nB2\r\nC\r\n", "A\r\nB2\r\nC\r\n")
    assert out == "A\r\nB2\r\nC\r\n"
    # no-trailing-newline CRLF stays unrestored and CR-preserving (a
    # single side's terminator intent is ambiguous — the RR16-55 law)
    assert _try_zealous_merge("A\r\nB1", "A\r\nB2", "A\r\nB2") == "A\r\nB2"


def test_rr39_24_lf_shapes_unchanged_control():
    """Control (green both sides): LF sides keep today's exact output."""
    assert _try_disjoint_merge(
        "A\nB1\nC\nD1\n", "A\nB2\nC\nD1\n",
        "A\nB1\nC\nD2\n") == "A\nB2\nC\nD2\n"
    assert _try_zealous_merge(
        "A\nB1\nC\n", "A\nB2\nC\n", "A\nB2\nC\n") == "A\nB2\nC\n"
    assert _try_zealous_merge("A\nB1", "A\nB2", "A\nB2") == "A\nB2"
