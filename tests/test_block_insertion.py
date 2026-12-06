"""Tests for the deterministic block-insertion editor.

Covers the additive-block convergence pattern: one side added a contiguous
block (macro-gated code, re-exports, doc comments) that the model dropped
by copying the other side. The editor transplants the block at its correct
position, determined by anchor lines.
"""

from __future__ import annotations

import pytest

from capybase.change_accounting import BranchObligation, classify_channel
from capybase.block_insertion import propose_block_insertion
from capybase.import_union import (
    STATUS_APPLIED, STATUS_NOT_APPLICABLE, STATUS_BLOCKED, STATUS_AMBIGUOUS,
)


def _add_ob(line: str) -> BranchObligation:
    """An additive MISSING obligation — a line the candidate lacks."""
    return BranchObligation(
        line=line, channel=classify_channel(line),
        status="MISSING", side="replayed",
        operation="added", exclusive=False,
    )


class TestProposeBlockInsertion:
    """The block-insertion editor's anchor detection + verbatim transplant."""

    def test_canonical_block_insertion(self):
        """A contiguous block added by the dropped side is transplanted between
        its anchor lines (the surviving lines above and below)."""
        # Candidate has lines A and C, missing the block between them.
        resolved = "let a = 1;\nlet c = 3;\n"
        # The dropped side had: A, [block], C
        other_side = "let a = 1;\nlet b = 2;\nlet extra = 99;\nlet c = 3;\n"
        missing = [_add_ob("let b = 2;"), _add_ob("let extra = 99;")]
        r = propose_block_insertion(
            resolved, missing, base_text="let a = 1;\nlet c = 3;\n",
            other_side_text=other_side,
        )
        assert r.status == STATUS_APPLIED
        assert "let b = 2;" in r.text
        assert "let extra = 99;" in r.text
        # The block is between the anchors (a before b before c).
        assert r.text.index("let a") < r.text.index("let b") < r.text.index("let c")

    def test_anchor_not_found_ambiguous(self):
        """When the anchor lines don't survive in the candidate, AMBIGUOUS."""
        resolved = "let x = 1;\n"
        other_side = "let a = 1;\nlet b = 2;\nlet c = 3;\n"
        missing = [_add_ob("let b = 2;")]
        r = propose_block_insertion(
            resolved, missing, base_text="let a = 1;\nlet c = 3;\n",
            other_side_text=other_side,
        )
        assert r.status == STATUS_AMBIGUOUS
        assert r.text == resolved  # untouched

    def test_split_block_ambiguous(self):
        """When the missing lines don't form a contiguous run in the other side,
        AMBIGUOUS (we won't guess positions for a split block)."""
        resolved = "let a = 1;\nlet c = 3;\n"
        other_side = "let a = 1;\nlet b = 2;\nlet c = 3;\nlet d = 4;\n"
        missing = [_add_ob("let b = 2;"), _add_ob("let d = 4;")]  # non-contiguous
        r = propose_block_insertion(
            resolved, missing, base_text="let a = 1;\nlet c = 3;\n",
            other_side_text=other_side,
        )
        assert r.status == STATUS_AMBIGUOUS

    def test_idempotent_reapply(self):
        """Re-running on the edited text is a no-op — lines are already present."""
        resolved = "let a = 1;\nlet c = 3;\n"
        other_side = "let a = 1;\nlet b = 2;\nlet c = 3;\n"
        missing = [_add_ob("let b = 2;")]
        r1 = propose_block_insertion(
            resolved, missing, base_text="let a = 1;\nlet c = 3;\n",
            other_side_text=other_side,
        )
        assert r1.status == STATUS_APPLIED
        r2 = propose_block_insertion(
            r1.text, missing, base_text="let a = 1;\nlet c = 3;\n",
            other_side_text=other_side,
        )
        assert r2.status == STATUS_NOT_APPLICABLE

    def test_ignores_import_lines(self):
        """Import lines are handled by import_union, not block_insertion."""
        resolved = "let a = 1;\nlet c = 3;\n"
        other_side = "let a = 1;\nuse std::sync::Arc;\nlet c = 3;\n"
        missing = [_add_ob("use std::sync::Arc;")]
        r = propose_block_insertion(
            resolved, missing, base_text="let a = 1;\nlet c = 3;\n",
            other_side_text=other_side,
        )
        assert r.status == STATUS_NOT_APPLICABLE

    def test_ignores_exclusive_obligations(self):
        """Exclusive choices go to the model, not block_insertion."""
        resolved = "let a = 1;\nlet c = 3;\n"
        other_side = "let a = 1;\nlet b = 2;\nlet c = 3;\n"
        missing = [BranchObligation(
            line="let b = 2;", channel="executable", status="MISSING",
            side="replayed", operation="added", exclusive=True,
        )]
        r = propose_block_insertion(
            resolved, missing, base_text="let a = 1;\nlet c = 3;\n",
            other_side_text=other_side,
        )
        assert r.status == STATUS_NOT_APPLICABLE

    def test_no_other_side_text(self):
        """Without other-side context, anchors can't be computed → NOT_APPLICABLE."""
        resolved = "let a = 1;\n"
        missing = [_add_ob("let b = 2;")]
        r = propose_block_insertion(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_brace_safe_insertion(self):
        """Inserting a balanced block inside a function preserves braces."""
        resolved = "fn main() {\n    let a = 1;\n    let c = 3;\n}\n"
        other_side = "fn main() {\n    let a = 1;\n    let b = 2;\n    let c = 3;\n}\n"
        missing = [_add_ob("    let b = 2;")]
        r = propose_block_insertion(
            resolved, missing, base_text="fn main() {\n    let a = 1;\n    let c = 3;\n}\n",
            other_side_text=other_side,
        )
        assert r.status == STATUS_APPLIED
        assert "let b" in r.text

    def test_certificate_shape(self):
        resolved = "let a = 1;\nlet c = 3;\n"
        other_side = "let a = 1;\nlet b = 2;\nlet c = 3;\n"
        missing = [_add_ob("let b = 2;")]
        r = propose_block_insertion(
            resolved, missing, base_text="let a = 1;\nlet c = 3;\n",
            other_side_text=other_side,
        )
        assert r.status == STATUS_APPLIED
        cert = r.certificate
        assert cert["primitive"] == "rust.block_insertion/v1"
        assert cert["risk_tier"] == "A"
        assert "before_anchor" in cert["preconditions"]
        assert "after_anchor" in cert["preconditions"]
        assert cert["preconditions"]["brace_balanced"] is True

    def test_ignores_deletion_obligations(self):
        """DROPPED_DELETION obligations are handled by deletion_union."""
        resolved = "let a = 1;\nlet c = 3;\n"
        missing = [BranchObligation(
            line="let a = 1;", channel="executable", status="DROPPED_DELETION",
            side="replayed", operation="removed", exclusive=False,
        )]
        r = propose_block_insertion(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_empty_obligations(self):
        r = propose_block_insertion("fn main(){}", [])
        assert r.status == STATUS_NOT_APPLICABLE

    def test_none_obligations(self):
        r = propose_block_insertion("fn main(){}", None)
        assert r.status == STATUS_NOT_APPLICABLE


# ---------------------------------------------------------------------------
# RR-N-58 — internal blanks/comments are TRANSPARENT gaps (a code line
# still splits); anchors bind to the nearest NON-BLANK line; the
# candidate search handles start-of-hunk blocks (after-anchor only) and
# binds BOTH-anchor matches by NEAREST PAIR, not first occurrence.
# ---------------------------------------------------------------------------

class TestRrN58:

    def test_internal_blank_line_is_transparent(self):
        """An other-side block with idiomatic internal spacing showed a
        [True, False, True] matching pattern and was falsely read as a
        SPLIT block (AMBIGUOUS). Blank gaps are transparent."""
        resolved = "let a = 1;\nlet c = 3;\n"
        other = ("let a = 1;\nlet b = 2;\n\nlet extra = 99;\n"
                 "let c = 3;\n")
        r = propose_block_insertion(
            resolved, [_add_ob("let b = 2;"), _add_ob("let extra = 99;")],
            base_text=resolved, other_side_text=other)
        assert r.status == STATUS_APPLIED
        assert r.text.index("let a") < r.text.index("let b") \
            < r.text.index("let extra") < r.text.index("let c")

    def test_internal_comment_is_transparent(self):
        """An internal comment line likewise (comment-channel lines are
        transparent gaps)."""
        resolved = "let a = 1;\nlet c = 3;\n"
        other = ("let a = 1;\nlet b = 2;\n// note\nlet extra = 99;\n"
                 "let c = 3;\n")
        r = propose_block_insertion(
            resolved, [_add_ob("let b = 2;"), _add_ob("let extra = 99;")],
            base_text=resolved, other_side_text=other)
        assert r.status == STATUS_APPLIED

    def test_block_at_start_of_other_side_inserts_at_top(self):
        """A start-of-hunk block has NO before-anchor — the old search
        had zero handling for the empty before_anchor and every such
        block was systematically AMBIGUOUS. The after-anchor binds and
        the block lands BEFORE it (here: the very top)."""
        resolved = "use x;\n"
        other = "let b = 2;\nlet extra = 99;\nuse x;\n"
        r = propose_block_insertion(
            resolved, [_add_ob("let b = 2;"), _add_ob("let extra = 99;")],
            base_text=resolved, other_side_text=other)
        assert r.status == STATUS_APPLIED
        assert r.text.splitlines()[0] == "let b = 2;"
        assert r.text.splitlines()[-1] == "use x;"

    def test_blank_preceding_block_anchors_on_nearest_nonblank(self):
        """A blank line above the block produced an empty before_anchor
        (AMBIGUOUS); the anchor now walks up to the nearest surviving
        non-blank line."""
        resolved = "let a = 1;\nlet c = 3;\n"
        other = ("let a = 1;\n\nlet b = 2;\nlet extra = 99;\n"
                 "let c = 3;\n")
        r = propose_block_insertion(
            resolved, [_add_ob("let b = 2;"), _add_ob("let extra = 99;")],
            base_text=resolved, other_side_text=other)
        assert r.status == STATUS_APPLIED
        assert r.text.index("let a") < r.text.index("let b")

    def test_repeated_before_anchor_binds_nearest_pair(self):
        """The drift leg: a repeated ``}`` closer with the after-anchor
        far below — the old first-occurrence-plus-anywhere-after search
        inserted after the FIRST closer (before fn b — the wrong
        scope); nearest-pair binding puts the block directly before
        fn tail, matching the other side's structure."""
        cand = ("fn a() {\n    let x;\n}\n\n"
                "fn b() {\n    let z;\n}\n\n"
                "fn tail() {\n    let y;\n}\n")
        other = ("fn a() {\n    let x;\n}\n"
                 "    BLOCK1;\n\n"
                 "fn tail() {\n    let y;\n}\n")
        r = propose_block_insertion(
            cand, [_add_ob("    BLOCK1;")],
            base_text=cand, other_side_text=other)
        assert r.status == STATUS_APPLIED
        lines = r.text.splitlines()
        i = lines.index("    BLOCK1;")
        after = next(l for l in lines[i:] if l.startswith("fn "))
        assert after == "fn tail() {", lines[i - 2:i + 3]

    def test_code_line_between_matches_still_splits(self):
        """The controlling control: a gap carrying a CODE line still
        splits the block (the split-block law unchanged)."""
        resolved = "let a = 1;\nlet c = 3;\n"
        other = ("let a = 1;\nlet b = 2;\nlet z = 9;\nlet extra = 99;\n"
                 "let c = 3;\n")
        r = propose_block_insertion(
            resolved, [_add_ob("let b = 2;"), _add_ob("let extra = 99;")],
            base_text=resolved, other_side_text=other)
        assert r.status == STATUS_AMBIGUOUS


def test_rr10_44_verbatim_block_preserves_drops_and_closers():
    """RR10-44 (fails pre-fix): the inserted block was REASSEMBLED from
    the obligation lines — the channel drops formatting lines (a bare
    '}' vanished, leaving an unbalanced construct) and DEDUPLICATES by
    normalized content (repeated '}' / break; / identical statements
    collapsed to one). The block is the VERBATIM contiguous slice of
    the other side, with trailing brace/blank lines absorbed past the
    last obligation (the closing brace the channel never carried)."""
    resolved = "int a = 1;\nint c = 3;\n"
    other_side = ("int a = 1;\nif (cond) {\n    do_x();\n} else {\n"
                  "    do_y();\n}\nint c = 3;\n")
    missing = [_add_ob("if (cond) {"), _add_ob("    do_x();"),
               _add_ob("} else {"), _add_ob("    do_y();")]
    r = propose_block_insertion(resolved, missing, base_text=resolved,
                                other_side_text=other_side)
    assert r.status == STATUS_APPLIED, r.certificate
    assert r.text == other_side          # byte-identical transplant
    # the dedup leg: repeated case labels ride verbatim
    other2 = "int a = 1;\ncase 1:\ncase 2:\ncase 3:\ncase 4:\n    break;\nint c = 3;\n"
    m2 = [_add_ob("case 1:"), _add_ob("case 2:"), _add_ob("case 3:"),
          _add_ob("case 4:"), _add_ob("    break;")]
    r2 = propose_block_insertion(resolved, m2, base_text=resolved,
                                 other_side_text=other2)
    assert r2.status == STATUS_APPLIED, r2.certificate
    assert r2.text.count("case") == 4


class TestRR16_14:

    def test_no_trailing_newline_does_not_fuse_tokens(self):
        """RR16-14: a candidate lacking its trailing newline left the
        last line bare — splicing the block after it fused the tokens
        ('let c = 3;let z = 9;') and the round-trip presence check
        DECLINED a purely mechanical insertion (probe pre-fix: BLOCKED,
        'lines not present after edit'). The head's last line gains its
        newline first; the insertion applies cleanly."""
        resolved = "let a = 1;\nlet c = 3;"       # no trailing newline
        other = "let a = 1;\nlet c = 3;\nlet z = 9;\n"
        r = propose_block_insertion(
            resolved, [_add_ob("let z = 9;")],
            base_text="let a = 1;\nlet c = 3;",
            other_side_text=other)
        assert r.status == STATUS_APPLIED
        assert r.text.endswith("let c = 3;\nlet z = 9;\n")
        assert "3;let" not in r.text     # no fused token

    def test_midfile_insertion_unchanged(self):
        """Control: newline-complete candidates splice exactly as
        before (the head fix only touches a bare final line)."""
        resolved = "let a = 1;\nlet c = 3;\n"
        other = "let a = 1;\nlet b = 2;\nlet c = 3;\n"
        r = propose_block_insertion(
            resolved, [_add_ob("let b = 2;")],
            base_text="let a = 1;\nlet c = 3;\n",
            other_side_text=other)
        assert r.status == STATUS_APPLIED
        assert r.text == "let a = 1;\nlet b = 2;\nlet c = 3;\n"


def test_rr18_37_trivial_brace_anchor_pairs_decline():
    """RR18-37 (fails pre-fix): nearest-pair binding minimized
    (j - i) with no structural-distinctiveness requirement — when
    BOTH anchors are trivial closers (the rust/c ambient: every
    scope ends in one), a nested ``}\\n}`` adjacency (distance 1)
    beat the true site everywhere: probe pre-fix, an impl-tail
    method insertion (before = fn a's closer, after = the impl's
    closer) landed INSIDE an earlier fn's nested block — balanced
    braces, wrong scope, APPLIED."""
    cand = ("fn outer() {\n    if x {\n    }\n}\n"
            "impl Foo {\n    fn a() {\n    }\n    // trailing note\n}\n")
    other = ("impl Foo {\n    fn a() {\n    }\n"
             "    fn new_method() {\n        BLOCK1;\n    }\n}\n")
    obs = [_add_ob("    fn new_method() {"),
           _add_ob("        BLOCK1;"), _add_ob("    }")]
    r = propose_block_insertion(cand, obs, base_text=cand,
                                other_side_text=other)
    assert r.status == STATUS_AMBIGUOUS
    assert "trivial brace anchors" in (r.certificate or {})["reason"]
    # the single-pair shape stays mechanical: one before-occurrence
    # + one after-occurrence is UNambiguous, nearest-pair is exact
    cand2 = ("impl Foo {\n    fn a() {\n    }\n    // note\n}\n")
    r2 = propose_block_insertion(cand2, obs, base_text=cand2,
                                 other_side_text=other)
    assert r2.status == STATUS_APPLIED
    lines = r2.text.splitlines()
    assert lines.index("    }") < lines.index("    fn new_method() {") \
        < lines.index("}")


def test_rr18_38_brace_mask_uses_the_real_comment_language():
    """RR18-38 (fails pre-fix): the brace gate called
    edit_preserves_balance with NO language — the fallback masked
    with python '#' comment rules, so a `// format!('{}', x)`
    comment's braces counted as active code and a pristine rust/c
    insertion BLOCKED as 'brace imbalance after insertion' (probe
    pre-fix: RR10-44's own canonical shape + one brace-carrying
    comment line inside the block → BLOCKED; the identical shape
    with a plain comment → APPLIED)."""
    resolved = "int a = 1;\nint c = 3;\n"
    other_side = ("int a = 1;\nif (cond) {\n"
                  "    // format!(\"{}\", x) placeholder {\n"
                  "    do_x();\n} else {\n    do_y();\n}\nint c = 3;\n")
    missing = [_add_ob("if (cond) {"), _add_ob("    do_x();"),
               _add_ob("} else {"), _add_ob("    do_y();")]
    r = propose_block_insertion(resolved, missing, base_text=resolved,
                                other_side_text=other_side)
    assert r.status == STATUS_APPLIED, r.certificate
    assert r.text == other_side  # byte-identical transplant
    # a GENUINELY unbalanced block still blocks (the gate's purpose)
    other_bad = "int a = 1;\nif (cond) {\n    do_x();\nint c = 3;\n"
    m2 = [_add_ob("if (cond) {"), _add_ob("    do_x();")]
    r2 = propose_block_insertion(resolved, m2, base_text=resolved,
                                 other_side_text=other_bad)
    assert r2.status == STATUS_BLOCKED


def test_rr21_24_string_braces_do_not_steal_enclosing_closers():
    """RR21-24 (fails pre-fix at the APPLIED corruption): _net_braces
    counted RAW braces — a brace inside a string ('log << "State: {";')
    made the block read brace-deficient and the absorption stole the
    ENCLOSING scope's closer; the stolen pair then sneaks past the
    validity gate whenever the block carries no other brackets to
    poison the raw stack (probe pre-fix: a bracket-free C++ block
    APPLIED with a doubled closer — run() closed early plus the
    stray). The rust println! shape was caught only by the call-parens
    accident ('(' atop the stack when ')' arrives). Masked counts now
    gate the absorption; the RR10-44 brace-deficient absorption (a
    block genuinely missing its own closer) still works."""
    from capybase.change_accounting import BranchObligation, classify_channel
    from capybase.block_insertion import propose_block_insertion

    def ob(line):
        return BranchObligation(
            line=line, channel=classify_channel(line), status="MISSING",
            side="replayed", operation="added", exclusive=False)

    # the victim: bracket-free statements, string brace — probe
    # pre-fix APPLIED with '}' twice
    r = propose_block_insertion(
        "void run() {\n    init_all();\n}\n",
        [ob('    log << "State: {";'), ob("    flush_log();")],
        other_side_text=(
            "void run() {\n    init_all();\n"
            '    log << "State: {";\n    flush_log();\n}\n'),
        language="cpp")
    assert r.status == "APPLIED"
    assert r.text == ("void run() {\n    init_all();\n"
                      '    log << "State: {";\n    flush_log();\n}\n')
    # the rust println! shape (caught pre-fix only by the parens
    # accident) inserts cleanly too
    r2 = propose_block_insertion(
        "fn main() {\n    init();\n}\n",
        [ob('    println!("State: {");'), ob("    dump_state();")],
        other_side_text=(
            "fn main() {\n    init();\n"
            '    println!("State: {");\n    dump_state();\n}\n'))
    assert r2.status == "APPLIED"
    assert r2.text.count("}") == 1
    # control: a GENUINELY brace-deficient block still absorbs its
    # own closer (RR10-44's law)
    r3 = propose_block_insertion(
        "fn main() {\n    init();\n}\n",
        [ob("    if cfg::debug() {"), ob("        dump_state();")],
        other_side_text=(
            "fn main() {\n    init();\n"
            "    if cfg::debug() {\n        dump_state();\n    }\n}\n"))
    assert r3.status == "APPLIED"
    assert "if cfg::debug() {" in r3.text
    assert r3.text.endswith("}\n}\n")     # the absorbed own closer


def test_rr22_13_lookalike_lines_do_not_split_the_real_block():
    """RR22-13 (fails pre-fix — victim returns (None, None)): the
    match window was the GLOBAL first..last over the whole other side,
    so a common idiom line from the missing block (return Ok(());)
    appearing in an UNRELATED function stretched the span across the
    file and the gap walk read the intervening code as a SPLIT block,
    aborting the Tier-A insertion. Matches now partition into
    contiguous runs (transparent gaps only) and the run COVERING all
    missing lines wins — the split-block law and the RR-N-58
    transparent-gap law both unchanged."""
    from capybase.block_insertion import _find_block_in_other, _normalize
    other = [
        "mod init {",
        "    return Ok(());",        # the distant lookalike
        "}",
        "",
        "fn handle_request() {",
        "    if !session.is_valid() {",
        '        log::warn!("Invalid session");',
        "        return Ok(());",
        "    }",
        "}",
    ]
    block = [
        "if !session.is_valid() {",
        '    log::warn!("Invalid session");',
        "    return Ok(());",
        "}",
    ]
    missing = [_normalize(l) for l in block]
    assert _find_block_in_other(other, missing) == (5, 9)
    # a lookalike cluster that covers only PART of the norms never wins
    other_partial = other[:4] + [
        "fn x() {",
        "    return Ok(());",
        "}",
    ]
    assert _find_block_in_other(other_partial, missing) == (None, None)
    # a genuinely SPLIT block still declines (the law)
    split = [
        "fn a() {",
        "    if !session.is_valid() {",
        '        log::warn!("x");',
        "    }",
        "    let x = 1;",
        "        return Ok(());",
        "}",
    ]
    blk = ["if !session.is_valid() {", 'log::warn!("x");',
           "return Ok(());", "}"]
    assert _find_block_in_other(
        split, [_normalize(l) for l in blk]) == (None, None)
    # RR-N-58 control: internal blank + comment stay transparent
    tg = [
        "fn a() {",
        "    if !session.is_valid() {",
        "",
        "    // why",
        '        log::warn!("x");',
        "        return Ok(());",
        "    }",
        "}",
    ]
    r = _find_block_in_other(tg, [_normalize(l) for l in blk])
    assert r is not None and r != (None, None)


def test_rr24_42_transplanted_block_takes_the_candidates_convention():
    """RR24-42 (fails pre-fix): other_lines split WITHOUT endings,
    the join padded every block line with bare "\\n" — a transplant
    into a CRLF candidate shipped 4 CRLF lines + 2 bare LF lines
    (mixed endings, safecrlf rejection). The block and the RR16-14
    head pad both speak the candidate's convention."""
    from collections import namedtuple
    from capybase.block_insertion import propose_block_insertion

    Obligation = namedtuple("Obligation",
                            ["operation", "status", "exclusive", "line"])
    obs = [Obligation("added", "MISSING", False, "    let b = 2;"),
           Obligation("added", "MISSING", False, "    let c = 3;")]

    # victim: CRLF candidate — every line CRLF after the transplant
    res = propose_block_insertion(
        "fn foo() {\r\n    let a = 1;\r\n    let z = 9;\r\n}\r\n",
        obs, base_text="fn foo() {\r\n    let a = 1;\r\n    let z = 9;\r\n}\r\n",
        other_side_text=("fn foo() {\r\n    let a = 1;\r\n    let b = 2;\r\n"
                         "    let c = 3;\r\n    let z = 9;\r\n}\r\n"),
        language="rust")
    assert res.status == "APPLIED"
    lines = res.text.splitlines(keepends=True)
    assert all(l.endswith("\r\n") for l in lines)

    # LF control: byte-identical to today's render
    res2 = propose_block_insertion(
        "fn foo() {\n    let a = 1;\n    let z = 9;\n}\n",
        obs, base_text="fn foo() {\n    let a = 1;\n    let z = 9;\n}\n",
        other_side_text=("fn foo() {\n    let a = 1;\n    let b = 2;\n"
                         "    let c = 3;\n    let z = 9;\n}\n"),
        language="rust")
    assert res2.text == ("fn foo() {\n    let a = 1;\n    let b = 2;\n"
                         "    let c = 3;\n    let z = 9;\n}\n")

    # RR16-14's bare-last-line candidate still splices (LF shape)
    res3 = propose_block_insertion(
        "fn foo() {\n    let a = 1;\n    let z = 9;\n}",
        obs, base_text="fn foo() {\n    let a = 1;\n    let z = 9;\n}\n",
        other_side_text=("fn foo() {\n    let a = 1;\n    let b = 2;\n"
                         "    let c = 3;\n    let z = 9;\n}\n"),
        language="rust")
    assert res3.status == "APPLIED"
    assert res3.text == ("fn foo() {\n    let a = 1;\n    let b = 2;\n"
                         "    let c = 3;\n    let z = 9;\n}")


def test_a_page_separator_inside_a_comment_does_not_shift_the_masked_block():
    """The other side's raw text and its masked copy were split on
    different axes: a form feed inside a comment ends a raw
    ``splitlines()`` line and not a masked one, so the span found on the
    raw axis selected a masked block one line off. The brace count was
    taken over the wrong lines: a block missing its own closer read as
    balanced, the closer was not absorbed, and the insertion was blocked
    for an imbalance the edit never made. Both axes are split on the
    newline alone now, as the union family's are."""
    r = propose_block_insertion(
        "fn main() {\n    init();\n}\n",
        [_add_ob("    if cfg::debug() {"), _add_ob("        dump_state();")],
        base_text="fn main() {\n    init();\n}\n",
        other_side_text=(
            "fn main() {\n    /* page\x0cbreak */\n    init();\n"
            "    if cfg::debug() {\n        dump_state();\n    }\n}\n"))
    assert r.status == "APPLIED", r.certificate
    assert "if cfg::debug() {" in r.text
    assert r.text.endswith("}\n}\n")     # the absorbed own closer
    assert "page\x0cbreak" not in r.text  # the comment is the other side's
