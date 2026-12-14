"""R33 FOLLOW-UPS — the registered review-pass residues: the union
family's \\x0c/\\u2028 spurious-split axis (REPORT-21 §3.4's RF — the
shared line law) and the family grep gate that keeps it shared.

Victims live-probed pre-fix through the real functions: a form-feed
page separator in a changelog came back as a bare blank line; a
U+2028 inside an entry came back as TWO lines with the character
gone — content-destroying merges certified APPLIED (docs has no
syntax gate; the churn ships as the merge)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from capybase.docs_union import propose_docs_union  # noqa: E402
from capybase.list_union import propose_list_union  # noqa: E402
from capybase.union_text import (  # noqa: E402
    file_eol, file_lines, join_lines,
)

REPO = Path(__file__).resolve().parent.parent

_DOCS_BASE = "What's New\n=========\n\n- one. (1)\n"
_LIST_BASE = "Ann A <a@example.com>\nBob B <b@example.com>\n"


def test_r33fu_1_docs_union_preserves_form_feed_and_u2028():
    """R33FU-1 (fails pre-fix): splitlines' extended axis — \\x0c on
    its own line and \\u2028 inside an entry were SPLIT points, and
    the convention join re-emitted \\n: the page separator shipped as
    a blank line, the entry shipped broken in two, both APPLIED."""
    cur = "What's New\n=========\n\x0c\n- one. (1)\n- cur. (2)\n"
    rep = "What's New\n=========\n\n- one. (1)\n- rep. (3)\n"
    r = propose_docs_union("CHANGELOG.md", _DOCS_BASE, cur, rep)
    assert r.resolved, r.reason
    # the page separator is the line's CONTENT — its own line, intact
    assert "\n\x0c\n" in r.text

    rep2 = (_DOCS_BASE + "- rep. (3) ships\u2028worldwide\n")
    r2 = propose_docs_union("CHANGELOG.md", _DOCS_BASE, cur, rep2)
    assert r2.resolved, r2.reason
    # U+2028 is prose INSIDE the entry — the entry stays ONE line
    assert "- rep. (3) ships\u2028worldwide" in file_lines(r2.text)


def test_r33fu_2_list_union_preserves_whitespace_only_separators():
    """R33FU-2 (fails pre-fix): the same axis at this sibling, PLUS
    the sorted path's render — blank separators were empty-list
    placeholders RENDERED AS "", so even with the split fixed the
    "\\x0c" line's bytes died at emit (whitespace to the run logic,
    content to the file). Separators ride verbatim now."""
    cur = _LIST_BASE + "\x0c\nCara C <c@example.com>\n"
    rep = _LIST_BASE + "Cara C <c@example.com>\nDee D <d@example.com>\n"
    r = propose_list_union("AUTHORS", _LIST_BASE, cur, rep)
    assert r.resolved, r.reason
    assert "\n\x0c\n" in r.text

    # a whitespace-only separator rides verbatim too; a TRUE blank
    # renders "" exactly as before (the control both sides of the fix)
    cur2 = _LIST_BASE + "   \nCara C <c@example.com>\n"
    r2 = propose_list_union("AUTHORS", _LIST_BASE, cur2, rep)
    assert "\n   \n" in r2.text
    cur3 = _LIST_BASE + "\nCara C <c@example.com>\n"
    r3 = propose_list_union("AUTHORS", _LIST_BASE, cur3, rep)
    assert "\n\n" in r3.text and "\x0c" not in r3.text


def test_file_lines_matches_splitlines_on_plain_text():
    """The helper changes NOTHING for files without the exotic
    characters — splitlines-equivalent content lists (the port's
    no-churn control; every existing family pin rides this)."""
    plain = [
        "", "a", "a\n", "a\nb\n", "a\n\nb\n", "\n", "\n\n",
        "a\r\nb\r\n", "x\r\n\r\ny\r\n", "- one. (1)\n- two. (2)\n",
    ]
    for t in plain:
        assert file_lines(t) == t.splitlines(), repr(t)


def test_file_lines_keeps_page_separators_inside_their_lines():
    """The axis itself: \\x0c/\\u2028/\\x0b stay INSIDE lines — an
    FF page separator is its own line's content, U+2028 rides an
    entry; the trailing terminator yields no trailing element."""
    assert file_lines("a\n\x0c\nb\n") == ["a", "\x0c", "b"]
    assert file_lines("- rep. (3) ships\u2028wide\n") == [
        "- rep. (3) ships\u2028wide"]
    assert file_lines("a\x0bb\nc\n") == ["a\x0bb", "c"]


def test_join_round_trips_the_files_own_convention():
    """file_lines + file_eol + join_lines reassemble the file on its
    own convention — the family's round-trip invariant (LF, CRLF,
    and the FF-bearing shapes)."""
    for t in ["a\nb\n", "a\r\nb\r\n", "a\n\x0c\nb\n", "a\n\nb\n",
              "What's New\r\n=====\r\n\r\n- x. (1)\r\n"]:
        eol = file_eol(t)
        assert join_lines(file_lines(t), eol) + (
            eol if t.endswith(("\n", "\r")) else "") == t, repr(t)
    assert file_eol("a\nb\n", "c\nd\n") == "\n"
    assert file_eol("a\nb\n", "c\r\nd\r\n") == "\r\n"


def test_family_line_axis_gate():
    """§3.4's family grep gate: no module hand-rolls the line axis or
    the eol detection. docs/list are PORTED (zero splitlines, zero
    `'"\\r\\n" in '` detectors — file_lines/file_eol/join_lines); the
    rest carry the recorded allowlist of justified sites (keepends
    coordinate walks that round-trip byte-exactly, and content scans
    whose matching is whitespace-normalized — tolerant of a stray
    page separator riding inside a line). Any change to this surface
    must be conscious: extend the table WITH a justification, never
    a bare hand-roll."""
    family = {
        "docs_union.py": 0,
        "list_union.py": 0,
        "import_union.py": 4,   # RR61-01: the dead _replace_line
                                # carried one; deleted with the census
        "manifest_union.py": 6,  # the gate and the splice read one
                                # matcher for a table-scoped array;
                                # its keepends walks (the occurrence
                                # offsets and the context's) remain, and
                                # presence-in-the-table added three of
                                # the same class: the bare-line leg's
                                # text and context walks and the
                                # section map's — each an offset walk
                                # that must agree with the offsets the
                                # scoped matcher computes for the same
                                # text
        # RF-753 (RR38-21): ported to the family axis at allowlist
        # ZERO — the three shapes this module carried are now named
        # so a fourth cannot hide: (1) the keepends byte-offset walk
        # (line_cells now), (2) the destination/header coordinate
        # space (file_lines), (3) the subtree extractor + insertion
        # rebuild (file_lines + file_eol — a CRLF subtree shipped
        # all-LF certified APPLIED before the port).
        "keyed_item_union.py": 0,
        # the other side's walk reads the "\n" axis (the law its own
        # comment and its keyed-item twin state); ported to ZERO
        "named_field_union.py": 0,
        # the other side's walk reads the "\n" axis; one site remains
        "attribute_meta_union.py": 1,
        "deletion_union.py": 1,
        # RR36-04 (RF-724): the patch_map chain shares ONE axis — the
        # plan grid, materialize, residual triples, the partial
        # construction AND its accounting gate (a verifier on the
        # writer's axis certifies the writer's destruction)
        "patch_map/parser.py": 0,
        "patch_map/mapper.py": 0,
        "patch_map/transport.py": 0,
        "patch_map/residual.py": 0,
        "patch_map/partial.py": 0,
    }
    for name, allowed in family.items():
        src = (REPO / "src" / "capybase" / name).read_text()
        code = [l for l in src.splitlines()
                if not l.lstrip().startswith("#")]
        n = sum(l.count(".splitlines(") for l in code)
        assert n == allowed, (
            f"{name}: {n} .splitlines( sites (allowlist {allowed}) — "
            "use union_text.file_lines/join_lines for emit-side line "
            "structure, or extend the allowlist with a justification")
        detectors = [l for l in code if '"\\r\\n" in ' in l]
        assert not detectors, (
            f"{name}: hand-rolled eol detection {detectors} — "
            "union_text.file_eol is the family's single form")


def test_the_newline_axis_split_is_written_once():
    """Three modules outside the union family each split a text on the
    newline and popped the phantom final cell by hand — the re-pose, the
    conflict extractor's homing and the side-take's context read — beside
    the cells grid, which keeps that cell. One helper now: the cells grid
    without its phantom cell, each cell keeping its own carriage return."""
    import inspect

    from capybase import (
        composition_reopen,
        conflict_extractor,
        side_take_reopen,
        union_text,
    )

    newline_lines = union_text.newline_lines
    assert newline_lines("a\nb\n") == ["a", "b"]
    assert newline_lines("a\r\nb\r\n") == ["a\r", "b\r"]    # the \r stays in its cell
    assert newline_lines("a\n\nb") == ["a", "", "b"]        # a mid-file blank line
    assert newline_lines("\n") == [""]
    assert newline_lines("") == [] and newline_lines(None) == []
    # the cells grid's count without its phantom cell
    assert len(union_text.line_cells("a\nb\n")) == len(newline_lines("a\nb\n")) + 1
    for mod in (composition_reopen, conflict_extractor, side_take_reopen):
        src = inspect.getsource(mod)
        assert '[-1] == ""' not in src, mod.__name__
        assert "newline_lines" in src, mod.__name__
