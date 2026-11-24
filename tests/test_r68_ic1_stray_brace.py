"""R68-IC1 — the stray-brace blindness (TRIAL-R68, duckdb-0094).

The model's accepted merge was 93.7% of the human oracle — the right
shape, the optional_ptr refactor properly merged — carrying ONE
structural typo: a stray '}' two lines into the function. gcc's
diagnostic ("expected unqualified-id before 'if'") points one line
LATE (the if at namespace scope), _classify_ccs_parse_error did not
know the shape, and det_cc — the rung whose own docstring names
exactly this class ("semantically correct but a small structural
defect ... missing }, stray char") — declined. The file-level ladder
then correctly found nothing else (both side-only files don't
compile in the peg tree), and the f1_tier1 takeover shipped current
wholesale: ORACLE_DIVERGENT 0.663 on a merge one brace away.

THE FIX: the late-pointing diagnostics classify as extra_close_brace
(both gcc phrasings), and the repair walks back to the nearest
'}'-only line when gcc did not point at the brace itself — the
shared brace-balance validation declines wrong picks, the caller's
verify loop is the outer safety.

The fixtures below re-create that shape in synthetic code of this
repo's own; none of the case's text is reproduced.
"""
from types import SimpleNamespace as NS

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.deterministic_rungs import _try_deterministic_cc_repair
from capybase.verification import _classify_ccs_parse_error


# a synthetic re-creation of the duckdb-0094 shape, not the case's own
# text: the stray '}' on line 4, gcc's error pointing at line 5 (the
# if at namespace scope)
BROKEN = """namespace ledger {
int LedgerSession::LookupEntry(LedgerCursor &cursor) const {
\tint hits = 0;
}
\tif (cursor.NeedsRefresh()) {
\t\thits = cursor.Rescan();
\t}
\treturn hits;
}
}
"""

FIXED = """namespace ledger {
int LedgerSession::LookupEntry(LedgerCursor &cursor) const {
\tint hits = 0;
\tif (cursor.NeedsRefresh()) {
\t\thits = cursor.Rescan();
\t}
\treturn hits;
}
}
"""

ERR = ("src/ledger/ledger_session.cpp:5:2: error: "
       "expected unqualified-id before 'if'")


def _accepted(text: str):
    # a whole-file unit (marker_span=None): _resolved_buffer takes the
    # accepted resolution's text verbatim — the cleanest direct harness
    unit = ConflictUnit(
        session_id="s", step_index=1, path="m.cpp", language="cpp",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text=text, marker_span=None,
    )
    cand = NS(candidate_id="u:m", model_name="m", resolved_text=text)
    return [(unit, cand)]


def test_r68_ic1_late_pointing_diagnostics_classify():
    """Both gcc phrasings of the closed-scope shape classify as
    extra_close_brace (the classifier returned None before — det_cc
    declined its own error class)."""
    assert _classify_ccs_parse_error(ERR) == "extra_close_brace"
    assert _classify_ccs_parse_error(
        "x.cpp:7:1: error: expected declaration before '}' token"
    ) == "extra_close_brace"
    # the earlier-table law holds: a missing ';' still wins its own
    # category when both diagnostics ride one message
    assert _classify_ccs_parse_error(
        "x.cpp:3:5: error: expected ';' before 'return'"
    ) == "missing_semicolon"


def test_r68_ic1_stray_brace_removed_the_merge_survives():
    """The duckdb-0094 shape (in synthetic text): the repair walks back
    from gcc's late-pointing line, deletes the stray '}', and returns
    the corrected whole-file candidate."""
    out = _try_deterministic_cc_repair(
        [NS(message=ERR)], "original unused for whole-file units",
        _accepted(BROKEN), 0)
    assert out is not None
    unit, cand = out[0]
    assert cand.resolved_text == FIXED
    assert cand.provenance == "deterministic_cc_repair"
    assert "extra_close_brace" in cand.explanation


def test_r68_ic1_glued_leading_brace_the_live_shape():
    """The duckdb-0094 glued form (in synthetic text): the merge ended
    without a newline, so the splice glued the stray '}' to the FRONT
    of the if-line ('}\\tif (...) {'). gcc points one line past THAT;
    the repair removes the leading brace and keeps the statement."""
    broken = ("namespace ledger {\n"
              "int LedgerSession::LookupEntry(LedgerCursor &cursor) const {\n"
              "\tint hits = 0;\n"
              "}\tif (cursor.NeedsRefresh()) {\n"
              "\t\thits = 1;\n"
              "\t}\n"
              "\treturn hits;\n"
              "}\n"
              "}\n")
    # gcc's error lands on the line AFTER the glued one
    err = ("ledger_session.cpp:5:3: error: expected unqualified-id "
           "before 'hits'")
    out = _try_deterministic_cc_repair(
        [NS(message=err)], "", _accepted(broken), 0)
    assert out is not None
    repaired = out[0][1].resolved_text
    assert "}\tif" not in repaired
    assert "\tif (cursor.NeedsRefresh()" in repaired  # statement kept
    assert repaired.count("}") == broken.count("}") - 1


def test_r68_ic1_validator_veto_declines_the_wrong_pick():
    """RR58-37 reframed: line 5 IS a `}`-only line at the pointed
    index — a candidate IS picked (the namespace's legitimate closer
    deleted) and the decline comes from the post-repair BALANCE VETO
    (`{` 2 vs `}` 1 → _braces_balanced False), not the walk-back."""
    broken = ("namespace duckdb {\n"
              "void f()\n"
              "\tint x = 1;\n"
              "\tif (x) { g(); }\n"
              "}\n")
    out = _try_deterministic_cc_repair(
        [NS(message=ERR)], "", _accepted(broken), 0)
    assert out is None


def test_r68_ic1_true_empty_window_declines():
    """RR58-37's missing control: the walk-back's EMPTY-WINDOW path —
    no `}`-bearing line (neither `}`-only nor `}`-leading) anywhere
    in the pointed window (the imbalance is a missing '{') —
    `repaired` stays None and the rung declines by THAT mechanism."""
    broken = ("namespace duckdb {\n"
              "void f()\n"
              "\tint x = 1;\n"
              "\tif (x) g();\n"
              "\tint y = 2;\n")
    assert not any(
        ln.strip() == "}" or ln.startswith("}")
        for ln in broken.split("\n")[1:5])   # the window is empty
    out = _try_deterministic_cc_repair(
        [NS(message=ERR)], "", _accepted(broken), 0)
    assert out is None


def test_r68_ic1_pointed_brace_branch_unchanged():
    """The pre-existing shape holds: gcc pointing AT the brace line
    ('expected identifier or ( before }') still deletes the pointed
    line directly."""
    err = "x.cpp:5:1: error: expected identifier or '(' before '}' token"
    broken = ("namespace n {\n"
              "void f() {\n"
              "\tg();\n"
              "}\n"          # closes f
              "}\n"          # <- the STRAY brace gcc points at (line 5)
              "}\n"          # closes the namespace
              "void h();\n")
    out = _try_deterministic_cc_repair(
        [NS(message=err)], "", _accepted(broken), 0)
    assert out is not None
    assert "}\nvoid h();" in out[0][1].resolved_text
    assert broken.count("}") == out[0][1].resolved_text.count("}") + 1
