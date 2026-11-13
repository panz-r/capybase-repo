"""R30-F1 — the string-literal repair rung's dead leg, closed.

The round-30 review registered this (live-verified): the c-family
masker swallows an unclosed ``"`` to EOF, so the rung's masked parity
detection structurally could not see the STRING shape (protobuf-0034's
class) — only char literals (which stay visible) repaired. The fix is
the RR30-05 idiom: the lexer reports its EOF string state through an
opt-in out-param (output-identical when unset), and the rung repairs
exactly ONE unclosed one-line quote by appending the closer at the
opening line's end.

Victim pins stash-verified RED pre-fix on the two-file stash
(adapters/string_lexer.py + verification.py); controls green both
sides.
"""
from __future__ import annotations


# ---------------------------------------------------------------- lexer

def test_r30f1_lexer_reports_the_unclosed_string_opener():
    """The opt-in report names (open_line, quote_kind); a legal
    trailing comment at EOF is never reported; the masked OUTPUT is
    byte-identical with and without the report (zero behavior change
    for every existing consumer)."""
    from capybase.adapters.string_lexer import (
        blank_strings_and_comments as B,
    )
    t = ('int main() {\n'
         '    const char *s = "unterminated;\n'
         '    return 0;\n'
         '}\n')
    plain = B(t, "c")
    rep: list = []
    with_report = B(t, "c", unclosed_string_out=rep)
    assert with_report == plain                      # byte-identical
    assert rep == [(1, '"')]
    clean: list = []
    B('int x = 1;\n// trailing comment', "c",
      unclosed_string_out=clean)
    assert clean == []          # a trailing comment is legal, unreported
    rust: list = []
    B('fn f() {\n    let s = "unclosed;\n}\n', "rust",
      unclosed_string_out=rust)
    assert rust == [(1, '"')]


# ---------------------------------------------------------------- rung

def test_r30f1_unterminated_string_repairs():  # RR49-18: dead r=0 param dropped
    """R30-F1 (fails pre-fix): the splice dropped the line-end closer
    of a one-line string — the masked view swallowed everything below
    the opener (zero visible quotes), the parity scan found nothing,
    and the rung declined the exact shape its docstring promises. The
    closer is appended at the OPENING line's end; the content below
    (real code, including an odd-apostrophe comment — the sqlite-0113
    class) rides intact."""
    from capybase.verification import _try_repair_string_literal as R
    victim = ('int main() {\n'
              '    const char *s = "unterminated;\n'
              '    return 0;\n'
              '}\n'
              "// the user's config\n")
    out = R(victim, "c")
    assert out is not None
    lines = out.split("\n")
    assert lines[1] == '    const char *s = "unterminated;"'
    assert lines[2] == "    return 0;"
    assert lines[4] == "// the user's config"


def test_r30f1_unterminated_char_swallow_repairs():
    """R30-F1 leg 2: an unclosed single-quote the masker swallows
    whole (kind 'char' — a non-alpha first char keeps it out of the
    lifetime branch) repairs the same way."""
    from capybase.verification import _try_repair_string_literal as R
    out = R("int x = '1;\nint y = 2;\n", "c")
    assert out is not None and out.split("\n")[0] == "int x = '1;'"


def test_r30f1_char_literal_and_comment_shapes_unchanged():
    """Controls (green both sides): the VISIBLE char-literal class —
    with and without the odd-apostrophe comment (RR30-11's law) —
    keeps repairing exactly as before."""
    from capybase.verification import _try_repair_string_literal as R
    assert R("int main() {\n    char c = 'a;\n    return 0;\n}\n",
             "c") is not None
    assert R("int main() {\n    char c = 'a;\n    return 0;\n}\n"
             "// the user's config\n", "c") is not None


def test_r30f1_two_defects_decline():
    """R30-F1: the one-shot law — two unclosed strings, or an unclosed
    string BESIDE a visible parity break, are two defects: the rung
    declines (never repairs half and ships)."""
    from capybase.verification import _try_repair_string_literal as R
    assert R('int x = "a;\nint y = "b;\n', "c") is None
    assert R("int x = 'a;\nint y = \"b;\n", "c") is None


def test_r30f1_multiline_closer_shapes_decline():
    """R30-F1: triple-quoted (python docstrings) and raw shapes close
    on a LATER line — appending the closer to the opening line would
    corrupt; they decline."""
    from capybase.verification import _try_repair_string_literal as R
    assert R('def f():\n    """unclosed docstring\n    return 1\n',
             "python") is None


def test_r30f1_rust_string_shape_repairs():
    """R30-F1: rust rides the same law (LITERAL_MASK_LANGUAGES)."""
    from capybase.verification import _try_repair_string_literal as R
    out = R('fn f() {\n    let s = "unclosed;\n}\n', "rust")
    assert out is not None
    assert out.split("\n")[1] == '    let s = "unclosed;"'


def test_r30f1_beam_gates_demand_own_bytes(tmp_path, monkeypatch):
    """R30-F1's gate-caught interaction, frozen: verify_file's
    coherence repair passes the broken python string shape WITH the
    coherence_repair_applied feature — a verdict earned by repaired
    text the caller does not carry. The beam's assembly-pass
    pre-check reads the feature and falls through to the rungs (the
    string_close candidate CARRIES the repair) instead of returning
    the defective substrate on the borrowed pass."""
    from pathlib import Path
    # RR49 review pass: syspath_prepend (the RR49-18 edit made the
    # insert absolute but it still LEAKED for the session — the same
    # un-restored-insert disease RR49-09 fixed in r2_landing)
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parent))
    from test_last_mile_beam_m12 import _orch, _substrate
    from capybase.verification import VerificationFailure
    # RR49-17: the test's own tmp_path (the old tempfile.mkdtemp
    # leaked one repo per run)
    orch = _orch(tmp_path, "r30f1-beam")
    broken = 'def f(x):\n    y = "oops\n    return y\n'
    sub = _substrate("a.py", "python", broken, broken,
                     (broken, broken, broken))
    val = orch.verification.verify_file(
        "a.py", "python", broken, [], repo_root=str(orch.git.repo),
        whole_text=broken)
    assert val.passed is True
    assert (val.features or {}).get("coherence_repair_applied") is True
    beam = orch._terminal_beam_rescue(
        "a.py", sub,
        [VerificationFailure(
            validator="syntax", severity="error",
            message=("SyntaxError: unterminated string literal "
                     "(detected at line 3)"), detail={})])
    assert beam is not None
    assert 'y = "oops"' in beam[0][1].resolved_text   # the repair rides
    kinds = [e.event_type for e in orch.journal.read_events()]
    assert "string_close_applied" in kinds
