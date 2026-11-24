"""R69-IC1 — the rustc missing-semicolon blindness (TRIAL-R69,
polars-0010, ESCALATE at sim 0.82).

The model's merge (drawn twice, identical) failed on ONE missing
token: a `use` import line without its ';' — rustc's phrasing
("error: expected `;`, found keyword `use` (--> /tmp/x.rs:10:20)").
Three seats were blind: the classifier strips quotes but not
BACKTICKS (so the existing "expected ;" pattern never matched), the
line parser knows only gcc's prefix form (not rustc's trailing
arrow), and det_cc is C-family-gated. The R68-IC1 class, Rust
edition — the same one-token repair, now reaching rust for the
missing_semicolon category alone (brace/paren classes stay C-only,
their validators are C-shaped).
"""
from types import SimpleNamespace as NS

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.deterministic_rungs import _try_deterministic_cc_repair
from capybase.verification import _classify_ccs_parse_error, _parse_cc_error_line

# the live message, verbatim shape
RUSTC_ERR = ("error: expected `;`, found keyword `use` "
             "(--> /tmp/tmprs9f.rs:10:20)")

# the live merge's shape, minimized onto other imports: line 7 lacks its
# ';' — a blank line and a terminated import stand between it and the
# keyword rustc's arrow names three lines below
BROKEN = """use std::num::NonZeroU32;
use std::fmt::Display as Show;

use itertools::Itertools;
use thiserror::Error;
use tracing::warn;
use uuid::Uuid

use chrono::{DateTime, Utc};
use smallvec::SmallVec;
"""

FIXED = BROKEN.replace("use uuid::Uuid\n", "use uuid::Uuid;\n")


def _accepted(text: str, language: str = "rust"):
    unit = ConflictUnit(
        session_id="s", step_index=1, path="a.rs", language=language,
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text=text, marker_span=None,
    )
    cand = NS(candidate_id="u:m", model_name="m", resolved_text=text)
    return [(unit, cand)]


def test_r69_ic1_rustc_phrasing_classifies():
    """Backtick stripping lets the EXISTING "expected ;" pattern match
    rustc's phrasing; the gcc forms are unaffected."""
    assert _classify_ccs_parse_error(RUSTC_ERR) == "missing_semicolon"
    assert _classify_ccs_parse_error(
        "x.cpp:3:5: error: expected ';' before 'return'"
    ) == "missing_semicolon"


def test_r69_ic1_arrow_location_parses():
    """rustc's trailing-arrow location parses to the 1-based line; the
    gcc prefix form still parses."""
    assert _parse_cc_error_line(RUSTC_ERR) == 10
    assert _parse_cc_error_line("a.cpp:23:9: error: bad") == 23


def test_r69_ic1_rust_missing_semicolon_repairs():
    """The live shape: a rust unit whose merge lacks one ';' gets the
    one-token insertion (the previous non-; line gains it), returned
    as a deterministic_cc_repair whole-file candidate."""
    out = _try_deterministic_cc_repair(
        [NS(message=RUSTC_ERR)], "", _accepted(BROKEN), 0)
    assert out is not None
    unit, cand = out[0]
    assert cand.resolved_text == FIXED
    assert cand.provenance == "deterministic_cc_repair"
    assert "missing_semicolon" in cand.explanation


def test_r69_ic1_rust_brace_categories_stay_c_only():
    """The language law: rust admits missing_semicolon ALONE — a brace
    category on a rust unit still declines (those validators are
    C-shaped)."""
    err = "error: expected unqualified-id before (--> /tmp/x.rs:9:1)"
    assert _classify_ccs_parse_error(err) == "extra_close_brace"
    out = _try_deterministic_cc_repair(
        [NS(message=err)], "", _accepted(BROKEN), 0)
    assert out is None
