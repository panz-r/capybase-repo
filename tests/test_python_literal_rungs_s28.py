"""S28-365 D2 — the python literal-family rungs, built from the DATA.

The design pass pulled the scikit family's REAL failure texts (26
throttled events): the shapes are the MISMATCHED closer (closing
parenthesis does not match opening square bracket) and the
UNTERMINATED triple-quote — NOT the unmatched-closer message the D2
predecessor awaited (which is why three trials never fired it). The
rungs: one splice at the named position, full re-gate, conservative
declines.
"""

from __future__ import annotations

from capybase.orchestrator import (
    _python_mismatch_closer_fix,
    _python_triple_quote_fix,
)


def test_mismatch_closer_substitutes_the_right_char():
    assert _python_mismatch_closer_fix("a = [1, 2)\n", 1) == "a = [1, 2]\n"


def test_mismatch_closer_scans_the_bracket_stack():
    # the func-closer case: the mismatch is the FIRST ")" (it closes the
    # "["), not the line's rightmost paren
    assert _python_mismatch_closer_fix(
        "x = func([1, 2))\n", 1) == "x = func([1, 2])\n"
    # the one-short case: the substitution alone leaves the line
    # unbalanced — the helper substitutes and the GATE declines it
    # (the conservative doctrine; no insertion guesswork)
    out = _python_mismatch_closer_fix("x = func(a, [b, c)\n", 1)
    assert out == "x = func(a, [b, c]\n"


def test_mismatch_closer_declines_without_a_paren():
    assert _python_mismatch_closer_fix("plain line\n", 1) is None
    assert _python_mismatch_closer_fix("a = [1, 2)\n", 9) is None


def test_mismatch_closer_noop_declines():
    assert _python_mismatch_closer_fix("a = [1, 2]\n", 1) is None


def test_triple_quote_closes_the_nearest_opener():
    text = "x = 1\ns = " + chr(39) * 3 + " literal\ny = 2\n"
    out = _python_triple_quote_fix(text, 3)
    assert out is not None
    # the closer lands at the END of the line before the detection line
    assert out.split("\n")[1].endswith(chr(39) * 3)


def test_triple_quote_prefers_the_last_opener():
    lines = ["a = " + chr(39) * 3 + " first",
             "b = " + chr(34) * 3 + " second",
             "c = 3",
             "d = 4"]
    text = "\n".join(lines)
    out = _python_triple_quote_fix(text, 4)
    assert out is not None
    # the rightmost opener (the triple-DOUBLE on line 2) is the open one
    assert out.split("\n")[2].endswith(chr(34) * 3)


def test_triple_quote_declines_without_an_opener():
    assert _python_triple_quote_fix("x = 1\ny = 2\n", 2) is None
    assert _python_triple_quote_fix("x = 1\n", 1) is None


# ---------------------------------------------------------------------------
# S30-13: the VARIANT form (the sklearn-0005 cross-line investigation)
# ---------------------------------------------------------------------------

def test_closer_variants_inline_flip_first():
    """The in-line mismatch: flip the mismatched closer (the legacy
    behavior) plus the close-pending-before reading, both bounded to the
    named line; the parse decides downstream."""
    from capybase.orchestrator import _python_mismatch_closer_variants
    vs = _python_mismatch_closer_variants("x = func([1, 2))\n", 1)
    assert vs[0] == "x = func([1, 2])\n"          # the flip (legacy)
    assert vs[1] == "x = func([1, 2]))\n"         # close-pending-before
    assert len(vs) == 2


def test_closer_variants_crossline_insert_first():
    """The sklearn-0005 shape: the named line's own tokens balance (the
    '[' lives upstream) — the INSERT-AFTER reading (close the pending
    block after the line's last complete call) comes FIRST; the flip
    second. The old single-variant cross-line branch only flipped, which
    was usually the wrong reading for a multi-line block closed one
    token late."""
    from capybase.orchestrator import _python_mismatch_closer_variants
    text = "y = [\n    f(a, b)\n"
    # line 2: balanced in isolation; the reported closer is its last ")"
    vs = _python_mismatch_closer_variants(text, 2)
    assert vs[0] == "y = [\n    f(a, b)]\n"
    assert vs[1] == "y = [\n    f(a, b]\n"
    assert len(vs) == 2


def test_closer_variants_decline_shapes():
    from capybase.orchestrator import _python_mismatch_closer_variants
    # line out of range / no closer on the line
    assert _python_mismatch_closer_variants("a = [1, 2)\n", 9) == []
    assert _python_mismatch_closer_variants("plain line\n", 1) == []
    # a line with no change (balanced, no parens at all)
    assert _python_mismatch_closer_variants("a = [1, 2]\n", 1) == []


def test_crossline_insert_variant_actually_parses():
    """The end-to-end shape the variant form exists for: a multi-line
    list closed one token late — the INSERT variant parses clean."""
    import ast
    from capybase.orchestrator import _python_mismatch_closer_variants
    text = ("def f():\n"
            "    y = [g(1),\n"
            "         g(2))\n"
            "    return y\n")
    vs = _python_mismatch_closer_variants(text, 3)
    parsed = [v for v in vs if _parses(v)]
    assert parsed, vs
    assert "g(2)]" in parsed[0]


def _parses(text: str) -> bool:
    import ast
    try:
        ast.parse(text)
        return True
    except SyntaxError:
        return False


def test_closer_variants_comment_aware():
    """S30-13b probe finding: the cross-line branch's rfind(")") could
    land INSIDE a trailing comment — both variants edited the comment
    while the pending '[' stayed open. The scan is comment/string-aware
    now: the last REAL closer is the target; a comment-only closer
    declines."""
    from capybase.orchestrator import _python_mismatch_closer_variants
    # the real closer (f(a)')s) is preferred; the comment untouched
    vs = _python_mismatch_closer_variants("y = [\n    f(a)  # note)\n", 2)
    assert vs[0] == "y = [\n    f(a)]  # note)\n"
    assert "# note)" in vs[0]
    # a closer ONLY in a comment: no real target — decline
    assert _python_mismatch_closer_variants(
        "y = [\n    x = 1  # note)\n", 2) == []
    # brackets inside a comment no longer confuse the in-line scan
    vs2 = _python_mismatch_closer_variants("y = func([1, 2)  # ]\n", 1)
    assert vs2[0] == "y = func([1, 2]  # ]\n"


# ---------------------------------------------------------------------------
# S30-14: the LINE-NUMBER TRUST RULE (the buffer scan + the retarget)
# ---------------------------------------------------------------------------

def test_scan_finds_the_true_mismatch_line():
    """The full-buffer scan: the diagnostic's line number belongs to the
    failing candidate's splice, not the assembly under repair — the scan
    is the truth for THIS buffer (string/comment/triple-quote aware;
    unterminated strings and other mismatch families decline)."""
    from capybase.orchestrator import _python_find_mismatched_closer_line as S
    t = ("def f():\n"
         "    y = [g(1),\n"
         "         g(2))\n"
         "    return y\n")
    assert S(t) == (3, 13)
    # blank line where a wrong diagnostic might point
    assert S("a = [\n\n    f(b))\n") == (3, 8)
    # brackets inside triple-quoted prose are string content
    assert S('x = """[)"""\ny = [f(a))\n') == (2, 9)
    # comment content is not code
    assert S("a = [  # )\n    f(b))\n") == (2, 8)
    assert S("a = [f(b)]\n") is None            # balanced
    assert S('a = "unterminated\nb = [f(c))\n') is None  # string arms' territory
    assert S("a = (b}\n") is None               # a different family


def test_beam_retarget_rescues_wrong_named_line(tmp_path):
    """S30-14 end-to-end: the diagnostic names a line that carries no
    paren closer (the sklearn-0005 live shape — a different-buffer line
    number); the scan retargets to the true line and the insert-after
    variant rescues through the gate."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_last_mile_beam_m12 import _orch, _substrate
    from capybase.verification import VerificationFailure
    orch = _orch(tmp_path, "s30-14-retarget")
    broken = "def f(x):\n    y = [g(x),\n         g(x))\n    return y\n"
    good = broken.replace("g(x))", "g(x))]").replace(
        "    y = [g(x),\n         g(x))]", "    y = [g(x),\n         g(x)]")
    substrate = _substrate(
        "a.py", "python", broken, broken, (broken, broken, broken))
    failures = [VerificationFailure(
        validator="syntax", severity="error",
        # the WRONG line (1 — 'def f(x):' has no paren closer)
        message=("SyntaxError: closing parenthesis ')' does not match "
                 "opening parenthesis '[' (at line 1)"),
        detail={})]
    beam = orch._terminal_beam_rescue("a.py", substrate, failures)
    assert beam is not None, "the retarget + variant must rescue"
    evs = orch.journal.read_events()
    kinds = [e.event_type for e in evs]
    assert "mismatch_closer_retargeted" in kinds
    assert "mismatch_closer_applied" in kinds
    ret = next(e.payload for e in evs
               if e.event_type == "mismatch_closer_retargeted")
    assert ret["from_line"] == 1 and ret["to_line"] == 3


def test_beam_rescues_stale_mismatch_diagnostic_on_clean_assembly(
        tmp_path):
    """S30-20 doctrine amendment (THE ASSEMBLY-PASS RESCUE): a mismatch-
    flavored diagnostic against a BALANCED assembly that PARSES (the
    diagnostic came from a different buffer state) — the gate verifies
    the assembly; the stale diagnostic was skeleton noise. The beam
    rescues as-is (the rung's honest no_mismatch_in_assembly decline
    keeps its pin in test_last_mile_beam_m12.py on a non-parsing
    assembly)."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_last_mile_beam_m12 import _orch, _substrate
    from capybase.verification import VerificationFailure
    orch = _orch(tmp_path, "s30-20-stale-mc")
    clean = "def f(x):\n    return [g(x)]\n"
    substrate = _substrate(
        "a.py", "python", clean, clean, (clean, clean, clean))
    failures = [VerificationFailure(
        validator="syntax", severity="error",
        message=("SyntaxError: closing parenthesis ')' does not match "
                 "opening parenthesis '[' (at line 9)"),
        detail={})]
    beam = orch._terminal_beam_rescue("a.py", substrate, failures)
    assert beam is not None
    kinds = [e.event_type for e in orch.journal.read_events()
             if e.event_type in ("terminal_beam_engaged",
                                 "beam_assembly_pass",
                                 "terminal_beam_declined")]
    assert kinds == ["terminal_beam_engaged", "beam_assembly_pass"]
    assert substrate[0][1].resolved_text == clean


# ---------------------------------------------------------------------------
# S30-15: the unterminated-STRING rung (sklearn-0028's family)
# ---------------------------------------------------------------------------

def test_unterminated_string_scan_localizes():
    """The line-number trust rule from the start: the diagnostic's
    detected-at line is the parser's giving-up point; the scan finds the
    OPENER's line in the buffer under repair."""
    from capybase.orchestrator import _python_find_unterminated_string_line as S
    assert S('def f():\n    x = "oops\n    return x\n') == (2, '"')
    # triple-quoted content containing quotes is string content, not
    # openers; the real single-quote unterminated is found
    assert S('a = """safe " content"""\nb = \'lost\n') == (2, "'")
    # an apostrophe inside a comment never opens a string
    assert S('x = 1  # don\'t\n') is None
    assert S('x = "ok"\n') is None


def test_unterminated_string_variants_parse_decided():
    """Close-at-EOL parses the dropped-closer shape; the
    continues-on-next-line reading declines for it (the parse decides)."""
    import ast
    from capybase.orchestrator import (
        _python_find_unterminated_string_line as S,
        _python_unterminated_string_variants as V)
    t = 'def f():\n    x = "oops\n    return x\n'
    line, quote = S(t)
    vs = V(t, line, quote)
    assert len(vs) == 2
    parsed = [v for v in vs if _parses(v)]
    assert parsed and 'x = "oops"' in parsed[0]


def test_beam_string_close_rescues(tmp_path):
    """End-to-end through the terminal beam: the unterminated-string
    family rescues via the close variant, journaled."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_last_mile_beam_m12 import _orch, _substrate
    from capybase.verification import VerificationFailure
    orch = _orch(tmp_path, "s30-15-strclose")
    broken = 'def f(x):\n    y = "oops\n    return y\n'
    substrate = _substrate(
        "a.py", "python", broken, broken, (broken, broken, broken))
    failures = [VerificationFailure(
        validator="syntax", severity="error",
        message=("SyntaxError: unterminated string literal "
                 "(detected at line 3)"),
        detail={})]
    beam = orch._terminal_beam_rescue("a.py", substrate, failures)
    assert beam is not None
    assert 'y = "oops"' in beam[0][1].resolved_text
    kinds = [e.event_type for e in orch.journal.read_events()]
    assert "string_close_applied" in kinds


def test_beam_rescues_stale_string_diagnostic_on_clean_assembly(tmp_path):
    """S30-20 doctrine amendment (THE ASSEMBLY-PASS RESCUE): a string-
    flavored diagnostic against an assembly with no unterminated string
    (the diagnostic came from a different buffer state) and an assembly
    that PARSES — the gate verifies it; the stale per-unit diagnostic was
    skeleton noise. The beam rescues the assembly as-is. The rung's own
    honest decline keeps its pin below on a NON-parsing assembly."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_last_mile_beam_m12 import _orch, _substrate
    from capybase.verification import VerificationFailure
    orch = _orch(tmp_path, "s30-20-stale-str")
    clean = 'def f(x):\n    return "ok"\n'
    substrate = _substrate(
        "a.py", "python", clean, clean, (clean, clean, clean))
    failures = [VerificationFailure(
        validator="syntax", severity="error",
        message=("SyntaxError: unterminated string literal "
                 "(detected at line 1102)"),
        detail={})]
    beam = orch._terminal_beam_rescue("a.py", substrate, failures)
    assert beam is not None
    kinds = [e.event_type for e in orch.journal.read_events()
             if e.event_type in ("terminal_beam_engaged",
                                 "beam_assembly_pass",
                                 "terminal_beam_declined")]
    assert kinds == ["terminal_beam_engaged", "beam_assembly_pass"]
    assert substrate[0][1].resolved_text == clean


def test_string_close_rung_honest_decline_journaled(tmp_path):
    """The surviving leg of the superseded clean-assembly decline: a
    string-flavored diagnostic against an assembly that does NOT parse
    (an unrelated two-expression defect no rung repairs) and carries no
    unterminated string — the rung's honest, journaled decline."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_last_mile_beam_m12 import _orch, _substrate
    from capybase.verification import VerificationFailure
    orch = _orch(tmp_path, "s30-20-strdecl")
    broken = "def f(x):\n    return 'h' i\n"
    substrate = _substrate(
        "a.py", "python", broken, broken, (broken, broken, broken))
    failures = [VerificationFailure(
        validator="syntax", severity="error",
        message=("SyntaxError: unterminated string literal "
                 "(detected at line 1102)"),
        detail={})]
    beam = orch._terminal_beam_rescue("a.py", substrate, failures)
    assert beam is None
    declines = [e.payload for e in orch.journal.read_events()
                if e.event_type == "string_close_declined"]
    assert any(d.get("reason") == "no_unterminated_string_in_assembly"
               for d in declines)
    assert substrate[0][1].resolved_text == broken


def test_unterminated_string_scan_resumes_after_triple_close():
    """S30-15b: the v1 whole-line skip missed a same-line unterminated
    string AFTER a triple closer closed (``x = \"\"\"a\"\"\" + \"oops``);
    the scan resumes mid-line. Spanning triples still pass; a triple
    still open at EOF declines (the pystring arm's family)."""
    from capybase.orchestrator import _python_find_unterminated_string_line as S
    assert S('x = """safe""" + "oops\ny = 1\n') == (1, '"')
    assert S('a = """start\nmiddle\nend"""\nb = 2\n') is None
    assert S('a = """start\nmiddle\n') is None
