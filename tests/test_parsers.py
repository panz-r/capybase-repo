from capybase.adapters.parsers import (
    contains_markers,
    parse_marker_blocks,
    parse_resolution_json,
    splice_all_resolutions,
    splice_resolution,
)
from capybase.adapters.llm_openai import coerce_candidate_dict


def test_parse_single_block():
    text = "header\n<<<<<<< HEAD\ncurrent\n=======\nreplayed\n>>>>>>> branch\nfooter\n"
    blocks = parse_marker_blocks(text)
    assert len(blocks) == 1
    b = blocks[0]
    assert b.current_text == "current"
    assert b.replayed_text == "replayed"
    assert b.span == (1, 5)


def test_parse_multiple_blocks():
    text = (
        "<<<<<<< HEAD\na\n=======\nb\n>>>>>>>\n"
        "middle\n"
        "<<<<<<< HEAD\nc\n=======\nd\n>>>>>>>\n"
    )
    blocks = parse_marker_blocks(text)
    assert len(blocks) == 2
    assert blocks[0].current_text == "a"
    assert blocks[1].replayed_text == "d"


def test_parse_tolerates_colon_form_marker_labels():
    # RR42-35: this body was SHADOWED by a same-named def below (pytest
    # collected only the last) — the `HEAD:branch name` COLON-form opener
    # label lost its only direct test; renamed so both shapes collect.
    text = "<<<<<<< HEAD:branch name\ncur\n=======\nrep\n>>>>>>> commit (summary)\n"
    blocks = parse_marker_blocks(text)
    assert len(blocks) == 1
    assert blocks[0].current_text == "cur"
    assert blocks[0].replayed_text == "rep"


def test_unterminated_raises():
    import pytest

    with pytest.raises(ValueError):
        parse_marker_blocks("<<<<<<< HEAD\ncur\n")
    with pytest.raises(ValueError):
        parse_marker_blocks("<<<<<<< HEAD\ncur\n=======\nrep\n")


def test_contains_markers():
    assert contains_markers("<<<<<<< x\na\n")
    # bare ======= under a code-like line is a divider (the context check
    # in S27-33 treats title-like lines above as RST underlines)
    assert contains_markers("x = 1\n=======\nb\n")
    assert not contains_markers("plain text\n")


def test_contains_markers_ignores_comment_banners():
    """Comment-separator art like ``// =====`` must NOT be flagged as a conflict
    marker. A prior inline check (``"=======" in text``) false-positived on these
    and made the interactive edit loop reject a correctly-resolved file forever.
    Real git conflict markers start at column 0; these are indented/prefixed."""
    banner = (
        "// ===========================================================================\n"
        "pub fn foo() {}\n"
        "// ===========================================================================\n"
        "    // ======================================================================\n"
    )
    assert not contains_markers(banner)
    # But a REAL marker (column 0) IS detected even with art elsewhere.
    assert contains_markers(banner + "=======\nreplayed\n")


# ---------------------------------------------------------------------------
# diff3 / zdiff3 conflict style (the ||||||| base section)
# ---------------------------------------------------------------------------


def test_parse_diff3_style_extracts_base_section():
    """A diff3-style conflict has a ``|||||||`` base section that must be
    separated from the current side — NOT silently appended to it. Without this,
    the base content corrupts the model's input (the original gap that caused
    reproduction failures)."""
    text = (
        "<<<<<<< HEAD\n"
        "fn new() -> Foo { bar() }\n"
        "||||||| merged-base\n"
        "fn new() -> Foo { old() }\n"
        "=======\n"
        "fn new() -> Foo { baz() }\n"
        ">>>>>>> feature\n"
    )
    b = parse_marker_blocks(text)[0]
    assert b.current_text == "fn new() -> Foo { bar() }"
    assert b.base_text == "fn new() -> Foo { old() }"
    assert b.replayed_text == "fn new() -> Foo { baz() }"
    # The base section is NOT mixed into the current side.
    assert "old()" not in b.current_text
    assert "|||||||" not in b.current_text


def test_parse_diff3_labeled_base_marker():
    """The ||||||| line may carry a label (commit/branch) — tolerate it."""
    text = (
        "<<<<<<< HEAD\ncur\n||||||| deadbeef dead commit\nbase\n=======\nrep\n>>>>>>> feat\n"
    )
    b = parse_marker_blocks(text)[0]
    assert b.current_text == "cur"
    assert b.base_text == "base"
    assert b.replayed_text == "rep"


def test_parse_default_style_has_empty_base():
    """The default (merge) style has no ||||||| section → base_text is empty."""
    b = parse_marker_blocks("<<<<<<< HEAD\ncur\n=======\nrep\n>>>>>>> feat\n")[0]
    assert b.base_text == ""


def test_parse_diff3_span_covers_full_block():
    """The block span (start, end) covers all marker lines including |||||||."""
    text = (
        "line0\n<<<<<<< HEAD\ncur\n||||||| base\nbase\n=======\nrep\n>>>>>>> feat\nline10\n"
    )
    b = parse_marker_blocks(text)[0]
    # Lines: 0=line0, 1=<<<<<<<, 2=cur, 3=|||||||, 4=base, 5========, 6=rep, 7=>>>>>>>
    assert b.span == (1, 7)


def test_is_marker_line_public_helper_diff3_aware():
    """The public marker test knows all four markers (incl. diff3's |||||||)
    and tolerates labels + CRLF. This is the ONE canonical test non-parser
    call sites must use — a hand-rolled startswith tuple forgetting |||||||
    was exactly the EXTEND-90 defect (false syntax failures on every
    diff3-materialized case)."""
    from capybase.adapters.parsers import is_marker_line
    assert is_marker_line("<<<<<<< HEAD") == "<<<<<<<"
    assert is_marker_line("||||||| merged-base") == "|||||||"
    assert is_marker_line("||||||| deadbeef dead commit") == "|||||||"
    assert is_marker_line("=======") == "======="
    assert is_marker_line(">>>>>>> feat") == ">>>>>>>"
    assert is_marker_line(">>>>>>> feat\r") == ">>>>>>>"  # CRLF
    assert is_marker_line("x = 1") is None
    assert is_marker_line("  <<<<<<< indented") is None  # column-0 only
    assert is_marker_line("// ====== comment banner") is None


def test_parse_multiple_blocks_diff3_and_default_mixed():
    """A file can mix diff3 and default-style blocks; each parses correctly."""
    text = (
        "<<<<<<< HEAD\nfirst_cur\n=======\nfirst_rep\n>>>>>>> feat\n"
        "middle\n"
        "<<<<<<< HEAD\nsecond_cur\n||||||| base\nsecond_base\n=======\nsecond_rep\n>>>>>>> feat\n"
    )
    blocks = parse_marker_blocks(text)
    assert len(blocks) == 2
    assert blocks[0].base_text == ""
    assert blocks[1].base_text == "second_base"
    assert blocks[1].current_text == "second_cur"


def test_contains_markers_detects_diff3_base_marker():
    """contains_markers must also recognize the ||||||| diff3 base marker."""
    assert contains_markers("||||||| base\nbase_line\n")
    assert contains_markers("<<<<<<<\ncur\n||||||| base\n=======\nrep\n>>>>>>> b\n")


# ---------------------------------------------------------------------------
# CRLF (Windows) line endings
# ---------------------------------------------------------------------------


def test_parse_crlf_strips_carriage_returns():
    """CRLF line endings leave \\r on split('\\n'); the parser must strip them so
    the model input and splice comparisons aren't polluted with \\r."""
    crlf = "<<<<<<< HEAD\r\ncur\r\n=======\r\nrep\r\n>>>>>>> b\r\n"
    b = parse_marker_blocks(crlf)[0]
    assert "\r" not in b.current_text
    assert "\r" not in b.replayed_text
    assert b.current_text == "cur"
    assert b.replayed_text == "rep"


def test_parse_crlf_diff3_strips_carriage_returns():
    """CRLF + diff3: the base section is also clean (no \\r)."""
    crlf = (
        "<<<<<<< HEAD\r\ncur\r\n||||||| base\r\nbase\r\n=======\r\nrep\r\n>>>>>>> b\r\n"
    )
    b = parse_marker_blocks(crlf)[0]
    assert "\r" not in b.base_text
    assert b.base_text == "base"
    assert b.current_text == "cur"


# ---------------------------------------------------------------------------
# Labeled markers (branch names, commit subjects)
# ---------------------------------------------------------------------------


def test_parse_tolerates_marker_labels():
    """<<<<<<< and >>>>>>> lines carry labels (branch/commit) that must be
    tolerated (prefix match), not required to be bare markers."""
    text = (
        "<<<<<<< refs/heads/feature-branch\n"
        "cur\n"
        "=======\n"
        "rep\n"
        ">>>>>>> 1234567 commit subject here\n"
    )
    b = parse_marker_blocks(text)[0]
    assert b.current_text == "cur"
    assert b.replayed_text == "rep"


# ---------------------------------------------------------------------------
# Unterminated / malformed blocks (must raise, not silently corrupt)
# ---------------------------------------------------------------------------


def test_unterminated_no_divider_raises():
    import pytest

    with pytest.raises(ValueError, match="======="):
        parse_marker_blocks("<<<<<<< HEAD\ncur\n")


def test_unterminated_no_closer_raises():
    import pytest

    with pytest.raises(ValueError, match=">>>>>>>"):
        parse_marker_blocks("<<<<<<< HEAD\ncur\n=======\nrep\n")


def test_splice_replaces_block():
    text = "h\n<<<<<<< H\ncur\n=======\nrep\n>>>>>>> b\nf\n"
    out = splice_resolution(text, (1, 5), "merged")
    assert out == "h\nmerged\nf\n"


def test_splice_preserves_outside_lines():
    text = "l1\nl2\n<<<<<<< H\nx\n=======\ny\n>>>>>>> b\nl5\nl6\n"
    out = splice_resolution(text, (2, 6), "z\nzz")
    assert out.startswith("l1\nl2\n")
    assert out.endswith("z\nzz\nl5\nl6\n")


# --- batch splice (multi-unit-per-file) ---


def _two_block_file():
    """A marker-laden file with two conflict blocks separated by context.

    Returns (text, span1, span2) where span1 < span2 (block 1 is higher up).
    """
    text = (
        "top\n"
        "<<<<<<< H\nc1\n=======\nr1\n>>>>>>>\n"
        "mid\n"
        "<<<<<<< H\nc2\n=======\nr2\n>>>>>>>\n"
        "bot\n"
    )
    # lines: 0 top / 1 << / 2 c1 / 3 == / 4 r1 / 5 >> / 6 mid /
    #        7 << / 8 c2 / 9 == / 10 r2 / 11 >> / 12 bot
    return text, (1, 5), (7, 11)


def test_splice_all_two_blocks_both_replaced():
    text, span1, span2 = _two_block_file()
    out = splice_all_resolutions(
        text, [(span1, "A1"), (span2, "A2")]
    )
    # Both resolutions present, markers gone, surrounding context intact.
    assert "A1" in out and "A2" in out
    assert not contains_markers(out)
    assert out.startswith("top\nA1\nmid\n")
    assert out.endswith("\nA2\nbot\n")


def test_splice_all_offset_correct_when_first_resolution_grows():
    """The core regression: block 1's resolution has *more* lines than the
    original block. A naive accumulate loop would then splice block 2 at the
    wrong offset. Reverse-order splicing keeps both correct."""
    text, span1, span2 = _two_block_file()
    # span1 is 5 lines; resolve to 2 lines (shrinks) and check span2 still lands.
    out = splice_all_resolutions(text, [(span1, "short1"), (span2, "short2")])
    lines = out.split("\n")
    # top, short1, mid, short2, bot  (+ trailing "")
    assert lines == ["top", "short1", "mid", "short2", "bot", ""]


def test_splice_all_offset_correct_when_first_resolution_shrinks_a_lot():
    text, span1, span2 = _two_block_file()
    # span1 is 5 lines -> resolve to 1; span2 is 5 lines -> resolve to 1.
    out = splice_all_resolutions(text, [(span1, "X"), (span2, "Y")])
    assert out.split("\n") == ["top", "X", "mid", "Y", "bot", ""]


def test_splice_all_accepts_unsorted_input():
    """Caller may pass spans in any order; we sort internally."""
    text, span1, span2 = _two_block_file()
    a = splice_all_resolutions(text, [(span1, "A"), (span2, "B")])
    b = splice_all_resolutions(text, [(span2, "B"), (span1, "A")])
    assert a == b


def test_splice_all_empty_returns_original():
    text, _, _ = _two_block_file()
    assert splice_all_resolutions(text, []) == text


def test_splice_all_single_block_matches_splice_resolution():
    text, span1, _ = _two_block_file()
    assert splice_all_resolutions(text, [(span1, "ONLY")]) == splice_resolution(
        text, span1, "ONLY"
    )


def test_splice_all_rejects_overlapping_spans():
    import pytest

    text, span1, _ = _two_block_file()
    # span1 is (1,5); craft an overlapping span (4, 6).
    with pytest.raises(ValueError, match="overlapping"):
        splice_all_resolutions(text, [(span1, "A"), ((4, 6), "B")])


def test_splice_all_rejects_out_of_range_span():
    import pytest

    text, _, _ = _two_block_file()  # 13 lines (indices 0..12)
    with pytest.raises(ValueError, match="out of range"):
        splice_all_resolutions(text, [((10, 99), "B")])


# --- JSON resolution parsing (reasoning-model tolerant) ---


def test_parse_resolution_fenced_json():
    raw = "thoughts...\n```json\n{\"resolved_text\": \"x\", \"needs_human\": false}\n```"
    data, warns = parse_resolution_json(raw)
    assert data["resolved_text"] == "x"
    assert warns == []


def test_parse_resolution_pure_json():
    data, _ = parse_resolution_json('{"resolved_text": "y"}')
    assert data["resolved_text"] == "y"


def test_parse_resolution_prose_then_json():
    raw = "user: let me think...\nso the answer is\n{\"resolved_text\": \"z\"}\n"
    data, warns = parse_resolution_json(raw)
    assert data["resolved_text"] == "z"
    # s27-82 (B2): the prose-wrapped object parses via the balanced-object
    # scan BEFORE the whole-response json-repair tier — the old order let
    # json-repair (which accepts nearly anything) return a junk fragment
    # dict and mislabel the response parse_failed.
    assert any("prose-wrapped" in w for w in warns)


def test_parse_resolution_ignores_braces_in_strings():
    # stray f-string braces must not break the brace scanner
    raw = "I'll use f'hi {name}' here.\n{\"resolved_text\": \"done\"}"
    data, _ = parse_resolution_json(raw)
    assert data["resolved_text"] == "done"


def test_parse_resolution_picks_last_object():
    raw = "{\"resolved_text\": \"first\"}\nmore prose\n{\"resolved_text\": \"final\"}"
    data, _ = parse_resolution_json(raw)
    assert data["resolved_text"] == "final"


def test_parse_resolution_no_json_returns_empty():
    data, warns = parse_resolution_json("just prose, no braces here")
    assert data == {}
    # The JSON repair tier may salvage the prose into a non-object (which
    # _as_dict rejects → empty dict); the warning reflects that path. The key
    # assertion is that pure prose yields no usable resolution (empty dict).
    assert warns  # some parse warning was recorded


def test_parse_resolution_multiline_escaped_text():
    payload = '{"resolved_text": "    return \'merged\'\\n    x = 1", "explanation": "ok"}'
    data, warns = parse_resolution_json(payload)
    assert "return" in data["resolved_text"]
    assert warns == []


# ---------------------------------------------------------------------------
# JSON repair (small-model hardening): three-tier fallback + pre-processor
# ---------------------------------------------------------------------------


def test_parse_repair_trailing_comma():
    """Tier 2: a trailing comma is salvaged by json-repair."""
    raw = '{"resolved_text": "x = 1", "needs_human": false,}'
    data, warns = parse_resolution_json(raw)
    assert data["resolved_text"] == "x = 1"
    assert any("salvaged" in w for w in warns)


def test_parse_repair_missing_closing_brace():
    """Tier 2: a truncated JSON object (missing }) is salvaged."""
    raw = '{"resolved_text": "z = 3"'
    data, warns = parse_resolution_json(raw)
    assert data.get("resolved_text") == "z = 3"
    assert any("salvaged" in w for w in warns)


def test_parse_repair_single_quotes():
    """Tier 2: single-quote delimiters are salvaged."""
    raw = "{'resolved_text': 'y = 2', 'needs_human': false}"
    data, warns = parse_resolution_json(raw)
    assert data.get("resolved_text") == "y = 2"


def test_parse_preprocessor_unescaped_quotes_in_code_field():
    """Pre-processor: bare " inside resolved_text is escaped before parsing.

    The confirmed small-model failure: a code snippet with embedded " breaks
    the JSON envelope. The pre-processor escapes the inner quotes.
    """
    raw = '{"resolved_text": "x = "hello"", "needs_human": false}'
    data, warns = parse_resolution_json(raw)
    assert data.get("resolved_text") == 'x = "hello"'


def test_parse_preprocessor_preserves_already_escaped_quotes():
    """Already-escaped \" in code fields are not double-escaped."""
    raw = '{"resolved_text": "x = \\"hello\\"", "needs_human": false}'
    data, _ = parse_resolution_json(raw)
    assert data.get("resolved_text") == 'x = "hello"'


def test_parse_repair_markdown_fence_wrapping():
    """Tier 2: markdown fences around the JSON are handled (fenced extraction + repair)."""
    raw = "Here is the answer:\n```json\n{\"resolved_text\": \"done\"}\n```"
    data, _ = parse_resolution_json(raw)
    assert data.get("resolved_text") == "done"


def test_parse_repair_valid_json_uses_fast_path():
    """Tier 1: valid JSON parses with zero warnings (no repair needed)."""
    raw = '{"resolved_text": "x = 1", "needs_human": false}'
    data, warns = parse_resolution_json(raw)
    assert data["resolved_text"] == "x = 1"
    assert warns == []  # no salvage warning on the happy path


def test_parse_repair_returns_empty_on_garbage():
    """Unrepairable garbage returns empty dict (→ parse_failed → retry)."""
    raw = "completely unparseable garbage with no json structure at all !!!"
    data, _ = parse_resolution_json(raw)
    assert data == {}


def test_coerce_candidate_dict_normalizes_aliases():
    data, _ = coerce_candidate_dict('{"resolved": "r", "confidence": 0.5}')
    assert data["resolved_text"] == "r"
    assert data["self_reported_confidence"] == 0.5


# ---------------------------------------------------------------------------
# Round 41 — malformed conflict markers must raise, not silently absorb
# ---------------------------------------------------------------------------


def test_r41_nested_opener_in_current_side_raises():
    """r41 (MED): a nested ``<<<<<<<`` inside the current side is malformed
    nesting. The docstring promises ``ValueError`` for malformed nesting, but
    the code silently appended it as content. Now raises."""
    text = (
        "<<<<<<< HEAD\n"
        "outer\n"
        "<<<<<<< HEAD\n"  # nested opener — malformed
        "inner\n"
        "=======\n"
        "inner rep\n"
        ">>>>>>> branch\n"
        "=======\n"
        "outer rep\n"
        ">>>>>>> branch"
    )
    import pytest
    with pytest.raises(ValueError, match="nested|malformed|unexpected"):
        parse_marker_blocks(text)


def test_r41_missing_replayed_terminator_in_middle_block_raises():
    """r41 (HIGH): a MIDDLE conflict block missing its ``>>>>>>>`` silently
    absorbed all following content (including subsequent well-formed blocks)
    as its replayed side — the next block's ``>>>>>>>`` was consumed as this
    block's end, and the swallowed block was lost. Now raises on the nested
    opener encountered while collecting the replayed side."""
    text = (
        "<<<<<<< HEAD\n"
        "A1 cur\n"
        "=======\n"
        "A1 rep\n"
        ">>>>>>> end-A\n"
        "between\n"
        "<<<<<<< HEAD\n"
        "B1 cur\n"
        "=======\n"
        "B1 rep\n"  # B's >>>>>>> missing
        "<<<<<<< HEAD\n"  # next block's opener — should trigger raise
        "C1 cur\n"
        "=======\n"
        "C1 rep\n"
        ">>>>>>> end-C\n"
        "trailing"
    )
    import pytest
    with pytest.raises(ValueError):
        parse_marker_blocks(text)


def test_r41_well_formed_multi_block_still_parses():
    """r41 REGRESSION: well-formed multiple sibling blocks must still parse
    correctly (the nested-opener detection must not over-fire on the legitimate
    back-to-back block sequence)."""
    text = (
        "<<<<<<< HEAD\n"
        "A cur\n"
        "=======\n"
        "A rep\n"
        ">>>>>>> end-A\n"
        "between\n"
        "<<<<<<< HEAD\n"
        "B cur\n"
        "=======\n"
        "B rep\n"
        ">>>>>>> end-B"
    )
    blocks = parse_marker_blocks(text)
    assert len(blocks) == 2
    assert blocks[0].current_text == "A cur"
    assert blocks[0].replayed_text == "A rep"
    assert blocks[1].current_text == "B cur"
    assert blocks[1].replayed_text == "B rep"


def test_divider_vs_rst_underline_disambiguation():
    """A pure-'=' run LONGER than 7 is an RST/Markdown section underline,
    not a conflict divider (git markers are exactly 7 chars). The
    scikit-rebase-0008 class: the human oracle's own 32-'=' title
    underline false-positived contains_markers and made every whole-file
    markers check fail regardless of the splice."""
    from capybase.adapters.parsers import _is_marker, contains_markers, parse_marker_blocks
    assert _is_marker("=======") == "======="
    assert _is_marker("========") is None      # 8 pure = -> underline
    assert _is_marker("================================") is None
    assert contains_markers("Title\n==========\n\n- entry one\n") is False
    assert contains_markers("<<<<<<< A\nx\n=======\ny\n>>>>>>> B\n") is True
    # And block PARSING still splits on real 7-char dividers:
    b = parse_marker_blocks("<<<<<<< A\ncur\n=======\nrep\n>>>>>>> B\n")[0]
    assert b.current_text == "cur" and b.replayed_text == "rep"


def test_divider_exact_seven_only():
    """The conflict divider is EXACTLY seven '=' — longer pure runs are
    RST underlines (S27-10) and runs with embedded content are BANNERS
    (duckdb's '==============         STDERR          =============' test
    output separators — S27-28: two sim-1.0 files failed markers=True
    on their own banner lines)."""
    from capybase.adapters.parsers import _is_marker, contains_markers
    assert _is_marker("=======") == "======="
    assert _is_marker("==============         STDERR          =============") is None
    assert _is_marker("================  FAILURES SUMMARY  ================") is None
    assert contains_markers(
        "==============         STDERR          =============\nbody\n") is False
    assert contains_markers("<<<<<<< A\nx\n=======\ny\n>>>>>>> B\n") is True


def test_isolated_exact7_divider_context_check():
    """The 4th marker-FP class (S27-33): an exact-7 '=======' line that is
    an RST underline under a TITLE (scikit's README.rst: 'Install' /
    '=======' at sim 1.0). contains_markers context-checks: a bare exact-7
    divider with a title-like line above (short, no code operators, no
    sentence punctuation) and NO <<<<<<< anywhere is an underline. Code
    above (x = 1, def f():) or a real marker set still flags."""
    from capybase.adapters.parsers import contains_markers
    assert contains_markers("Install\n=======\n\nbody text\n") is False
    assert contains_markers("Section Title\n=======\n") is False
    assert contains_markers("x = 1\n=======\ny") is True
    assert contains_markers("def f():\n=======\n") is True
    assert contains_markers("<<<<<<< A\nx\n=======\ny\n>>>>>>> B\n") is True
    # _is_marker itself stays pure (no context) — the check lives in
    # contains_markers where the file context exists.
    from capybase.adapters.parsers import _is_marker
    assert _is_marker("=======") == "======="


def test_overline_style_exact7():
    """RST overline: '=======' / Title / '=======' (doc/support.rst,
    scikit-0016's sweep find) — the top rule has no title ABOVE, but a
    title-like line BELOW with another exact-7 rule under it."""
    from capybase.adapters.parsers import contains_markers
    assert contains_markers("=======\nSupport\n=======\n\nbody\n") is False
    assert contains_markers("x = 1\n=======\ny") is True


def test_overline_blank_above_wide_under():
    """Overline variant: blank line above the top rule, title below, and a
    WIDE (19-char) underline under the title (doc/developers/contributing.rst
    — the top exact-7 rule flags but the under-rule isn't exact-7, so the
    first overline check missed it). The under-rule is any pure-'=' run >=7."""
    from capybase.adapters.parsers import contains_markers
    assert contains_markers("\n\n=======\nWays to contribute\n==================\n\nx\n") is False
    assert contains_markers("x = 1\n=======\ny") is True


# ---------------------------------------------------------------------------
# RR-F-16: parse_micro_json — the micro-decision parse tolerating the
# think/fence shapes a bare json.loads reads as unparseable (the F-14
# laws, adapted to FINAL responses).
# ---------------------------------------------------------------------------

def test_rr_f16_parse_micro_json_contract():
    from capybase.adapters.parsers import parse_micro_json as P

    # the json_mode happy path
    assert P('{"choice": "current"}') == {"choice": "current"}
    # a CLOSED think block strips; the answer after it parses
    assert P('<think>draft {"choice": "x"}</think>\n{"choice": "replayed"}') \
        == {"choice": "replayed"}
    # a fenced answer IS the answer
    assert P('prose preamble\n```json\n{"verdict": "keep"}\n```') \
        == {"verdict": "keep"}
    # bare JSON after a prose preamble — the LAST balanced object
    assert P('reasoning about {"a": 1} then:\n{"edits": []}') \
        == {"edits": []}
    # a fence whose content is not JSON: no bare-scan fallback (the
    # dicts outside a fence are content)
    assert P('the merge {"choice": "current"} looks like:\n```\ncode\n```') \
        is None
    # an OPEN fence — same law
    assert P('answer:\n```json\n{"choice":') is None
    # a non-dict JSON declines (every micro caller expects an object)
    assert P('["edits"]') is None
    # an UNCLOSED think — the answer never arrived
    assert P('<think>still thinking {"choice"') is None
    # empty/garbage declines
    assert P("") is None and P("no json here") is None


def test_micro_and_fenced_readers_know_the_tilde_fence_grammar():
    """The fence grammar — backtick AND tilde runs (CommonMark §4.5) —
    must gate every fence reader the way the backtick spelling gates
    them. With only the backtick spelling, a still-open ~~~ fence fell
    through the open-fence guard and the bare balanced-object scan
    answered with a CONTENT dict from the prose (the fence-delimited
    law), and _extract_fenced could not read a closed tilde fence at
    all."""
    from capybase.adapters.parsers import _extract_fenced
    from capybase.adapters.parsers import parse_micro_json as P

    # a still-open tilde fence — the backtick open-fence law, tilde spelling:
    # no bare-scan fallback (dicts outside a fence are content)
    assert P('context {"choice": "prose-example"} then:\n~~~json\n{"choice":') \
        is None
    # a CLOSED tilde fence is the answer, like a closed backtick fence
    assert P('prose preamble\n~~~json\n{"verdict": "keep"}\n~~~') \
        == {"verdict": "keep"}
    assert _extract_fenced('~~~json\n{"verdict": "keep"}\n~~~') \
        == '{"verdict": "keep"}'


def test_rr_f16_parse_replacements_accepts_think_wrapped_answer():
    """THE call-site discriminator: a think-wrapped VALID region
    answer parses (pre-fix the bare json.loads raised inside the try
    and the caller declined to None)."""
    from capybase.context_builder import MergeContextBuilder

    resp = ('<think>the right merge keeps region 2 as base</think>\n'
            '{"regions": [{"id": 2, "replacement": "x = 1"}]}')
    assert MergeContextBuilder.parse_replacements(resp) == {2: "x = 1"}


def test_rr4_15_preprocessor_noop_on_valid_json():
    """RR4-15 DISPOSITION FREEZE (FALSE): the pre-processor cannot corrupt
    syntactically valid model JSON. The law: a bare " inside a match's
    inner group implies the input was ALREADY invalid JSON (valid string
    values carry " only escaped, and the protection restores those
    verbatim) — so every substitution on valid input reproduces its
    matched span byte-identically. The report's exact hazard shape —
    an escaped quote directly FOLLOWED BY a comma (where the regex's
    early close fires inside \\",") — is the tightest witness."""
    from capybase.adapters.parsers import _escape_code_quotes
    import json as _json
    doc = _json.dumps(
        {"resolved_text": 'printf("hello", world);', "reason": "r", "n": 1}
    )
    assert '\\"hello\\",' in doc  # the hazard shape is really in there
    assert _escape_code_quotes(doc) == doc
    data, warns = parse_resolution_json(doc)
    assert data["resolved_text"] == 'printf("hello", world);'
    assert warns == []  # strict fast path — no salvage ever needed


def test_rr4_15_no_truncation_repair_salvages():
    """RR4-15's other leg — "truncating the JSON string" — is also false:
    re.sub re-emits every matched span and leaves unmatched text alone,
    so nothing is ever LOST (the report's own case GROWS by one escape
    byte). Already-invalid payloads fall to the repair tier and the full
    content survives end-to-end."""
    from capybase.adapters.parsers import _escape_code_quotes
    raw = '{"code": "printf("hello", world);", "n": 1}'
    out = _escape_code_quotes(raw)
    assert len(out) >= len(raw)            # nothing dropped
    # MOVED LAW (RR40-15): the old escaper closed the field at the
    # call argument's `",` and left the tail verbatim (raw[20:] in
    # out) for json-repair to salvage — which TRUNCATED the code on
    # multi-line shapes (`printf("fmt %d\n", v);\n...` came back
    # 'printf("fmt %d'). The escaper now finds the field's structural
    # closer, so its own output decodes with the full code.
    import json
    assert json.loads(out)["code"] == 'printf("hello", world);'
    data, _ = parse_resolution_json(raw)
    assert data.get("code") == 'printf("hello", world);'


def test_rr4_16_single_span_context_law():
    """RR4-16: splice_resolution is the single-span sibling of RR3-14's
    context law. A trailing-newline resolution spliced MID-file rendered a
    spurious blank (the trailing-"" artifact); a TAIL span's newline is
    the file terminator and must survive; a genuinely blank final line
    above the artifact survives (pop exactly one, never rstrip)."""
    from capybase.adapters.parsers import splice_resolution
    # victim, mid-file: the blank is gone
    assert splice_resolution("l1\nMARK\nl3\n", (1, 1), "a\nb\n") == "l1\na\nb\nl3\n"
    # victim, tail span before the terminator line: exactly one terminator
    assert splice_resolution("l1\nMARK\nl3\n", (2, 2), "x\n") == "l1\nMARK\nx\n"
    # control, span through the terminator: the text's own terminator lives
    assert splice_resolution("l1\nMARK\n", (1, 2), "fixed\n") == "l1\nfixed\n"
    # control, no trailing newline: unchanged
    assert splice_resolution("l1\nMARK\nl3\n", (1, 1), "a\nb") == "l1\na\nb\nl3\n"
    # blank FINAL line above the artifact survives (pop one only)
    assert splice_resolution("l1\nMARK\nl3\n", (1, 1), "a\n\n") == "l1\na\n\nl3\n"


def test_walk_stack_quote_skip_ends_at_the_quoted_span():
    """The docstring's law is "same-line single-quoted spans skipped":
    from an apostrophe the walk skips to the closer or the line end.
    The skip's stop set held one backslash too many — the literal was
    apostrophe + BACKSLASH + letter n, not apostrophe + newline — so the
    skip ended at any n or backslash inside the span AND never at a line
    end, moving the split-tail counts in both directions. Direction (a):
    a bracket inside a same-line quoted span must not read as a use
    (the n in the span is the discriminator — without it both spellings
    agree)."""
    from capybase.adapters.parsers import _walk_stack
    n, over, inner = _walk_stack("a 'x[ny' b")
    assert over is None and inner is None


def test_walk_stack_quote_skip_never_crosses_a_line_end():
    """The skip's second wrong direction (same one-backslash typo): from
    an apostrophe the skip walked on across newlines to the next
    apostrophe, swallowing a bracket on a following line that the
    split-tail pairing needed. The `]` on line 2 must be walked — the
    skip from "it's" ends at the line end."""
    from capybase.adapters.parsers import _walk_stack
    n, over, inner = _walk_stack("it's ok\n]\nso 'x'")
    assert over == (8, "]")


def test_rr15_27_valid_json_never_touched_by_the_escaper():
    """RR15-27 (CRITICAL-flagged — the reported corruption NOT
    REPRODUCIBLE: on VALID JSON every inner quote is already escaped,
    the escaper reassembles the text byte-identical — corpus-verified
    2000/2000 across quote+comma, quote+brace, quote+bracket code
    strings; the report's trace misread the byte adjacency in
    \\"hello, — the comma follows 'o', not a quote). HARDENED with
    the blueprint: STRICT FIRST — a response that already parses
    never meets the regex; the escaper runs only as the repair
    fallback, and its closing pattern never treats an ESCAPED quote
    as the field's closer."""
    import json
    from capybase.adapters.parsers import (
        parse_resolution_json, _escape_code_quotes)
    # valid code-bearing JSON parses untouched, both tiers
    for raw in ('{"resolved_text": "printf(\\"a\\", b);", "reason": "ok"}',
                '{"resolved_text": "x = {\\"k\\": \\"v\\"}", "reason": "ok"}'):
        assert json.loads(raw)                       # genuinely valid
        d, _ = parse_resolution_json(raw)
        assert d["resolved_text"]
    # the escaper's PURPOSE still fires on genuinely broken envelopes
    broken = '{"resolved_text": "x = "hello"", "reason": "ok"}'
    assert _escape_code_quotes(broken) != broken
    d2, _ = parse_resolution_json(broken)
    assert d2.get("resolved_text") == 'x = "hello"'


def test_rr15_27_strict_first_wiring():
    """The wiring freeze: the escaper runs only AFTER both strict
    tiers fail (stash-verifiable leg — the behavior pin above is
    green both sides because the escaper was already a no-op on
    valid JSON)."""
    import inspect
    from capybase.adapters import parsers as P
    src = inspect.getsource(P.parse_resolution_json)
    i_fence = src.find("_try_json(fenced0)")
    i_strict = src.find("_try_json(raw.strip())")
    i_esc = src.find("_escape_code_quotes(raw)")
    assert 0 < i_fence < i_strict < i_esc


def test_rr19_51_with_ranges_renders_the_canonical_splice_lines():
    """RR19-51 (fails pre-fix): splice_all_resolutions_with_ranges
    appended resolutions RAW while promising 'exactly
    splice_all_resolutions' semantics — a trailing-newline resolution
    joined into a SPURIOUS BLANK LINE and its composed span counted the
    split's trailing \"\" as an occupied line, so the composed buffer
    diverged from the canonical splice and every later span rode the
    divergence. Both functions now render through the one shared law
    (_resolved_splice_lines, the RR-F-07/RR3-14 context law)."""
    from capybase.adapters.parsers import (
        splice_all_resolutions, splice_all_resolutions_with_ranges)
    original = "a\nb\nc\nd\n"
    # two hunks; the first resolution carries a trailing newline
    text, entries = splice_all_resolutions_with_ranges(
        original, [((0, 0), "X\n"), ((2, 2), "Y\n")])
    canonical = splice_all_resolutions(
        original, [((0, 0), "X\n"), ((2, 2), "Y\n")])
    assert text == canonical, (repr(text), repr(canonical))
    assert "\n\n" not in text  # no injected blank
    # composed spans track the REAL lines: X at 0, Y after it
    (s0, e0), (s1, e1) = entries[0][1], entries[1][1]
    assert text.split("\n")[s0:e0 + 1] == ["X"]
    assert text.split("\n")[s1:e1 + 1] == ["Y"]
    # the tail span keeps its POSIX terminator (followed=False pops
    # nothing only when nothing follows)
    text2, entries2 = splice_all_resolutions_with_ranges(
        "a\nb\n", [((1, 1), "Z\n")])
    assert text2 == "a\nZ\n"
    assert text2.split("\n")[entries2[0][1][0]:entries2[0][1][1] + 1] == ["Z"]


def test_rr19_52_quote_comma_and_backslash_shapes_salvage_end_to_end():
    """RR19-52 REJECTED (observation-false END-TO-END — the RR4-15
    doctrine): the report read _escape_code_quotes' regex in isolation
    and declared the quote-comma shape 'permanently corrupting' with
    'all repair tiers fail, the valid resolution discarded'. Probes:
    the pre-processor does mis-close on quote+comma, BUT the tiered
    salvage stack recovers the FULL CONTENT end-to-end — the pipeline
    is designed for tiered repair, and the intermediate mis-close is
    inert. The escaped-backslash lookbehind edge (leg 1) is the
    docstring's own disclaimer ('a robust implementation would use a
    stateful parser; this regex is the pragmatic middle ground') and
    recovers the same way. This witness freezes the end-to-end
    guarantee on both shapes."""
    from capybase.adapters.parsers import parse_resolution_json
    code = 'log("event", 123);' + chr(10) + "return 0;"
    raw = '{"resolved_text": "' + code + '", "language": "cpp"}'
    data, warns = parse_resolution_json(raw)
    assert data["resolved_text"] == code
    # a salvage tier no longer fires here (moved law): _try_json's
    # tolerance pass decodes the escaper-verified raw-newline document
    # first-class, where json-repair kept the escaped code's `\"` as
    # literal text and the candidate carried the salvage warning for
    # nothing
    assert warns == []
    # the backslash-before-closer edge recovers the same way (a
    # DOUBLE backslash run at the closer is genuinely ambiguous in
    # malformed JSON — the stateful-parser edge the docstring disclaims)
    code2 = 'x = "C:' + chr(92) + ';"'
    raw2 = '{"resolved_text": "' + code2 + '", "language": "cpp"}'
    data2, _ = parse_resolution_json(raw2)
    assert data2["resolved_text"] == code2
