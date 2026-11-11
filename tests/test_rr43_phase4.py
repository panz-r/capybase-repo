"""Round 43 REVIEW-REPORT-31 pins — phase 4 (P1a: RR43-18/19/20/27,
RF-895 — the decl/def rung's classification laws). Each pin is RED at
HEAD (commit after P0c) stash-verified and green after."""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _R():
    from capybase.verification import _decl_def_signature_repair
    return _decl_def_signature_repair


# ---------------------------------------------------------------------------
# RR43-18 — a live call is never the rewrite target
# ---------------------------------------------------------------------------

_CALL_ABOVE_DEF = "\n".join((
    "int main(void) {",
    "  log_name(p->name, 1);",
    "}",
    "",
    "void log_name(long name, int lvl) {",
    "}",
    "",
))


def test_rr43_18_call_above_def_declines():
    """The reviewer's end-to-end: in the classic C layout (caller
    above, definition below, no in-file prototype) the nearest-earlier
    "declaration" WAS the call site — the buffer shipped with the CALL
    REPLACED by the prototype, provenance deterministic_, and gcc
    rc=0 (the implicit-declaration error vanished WITH the call: the
    repair deleted the evidence of its own harm). The rung now
    declines: no file-scope prototype exists."""
    why: list[str] = []
    out = _R()(
        _CALL_ABOVE_DEF,
        "t.c:5:6: error: conflicting types for 'log_name'",
        "c", path="t.c", decline=why)
    assert out is None
    assert why and why[0] == "no_declaration_found"


def test_rr43_18_call_skipped_true_prototype_found():
    """The mixed buffer: a live call INSIDE main and the true stale
    prototype at file scope above it — the prototype is the rewrite
    target (brace depth 0 on the masked buffer), the call line rides
    the output byte-identical."""
    text = "\n".join((
        "void log_name(const char *name, int lvl);",
        "int main(void) {",
        "  log_name(x, 1);",
        "}",
        "void log_name(long name, int lvl) {",
        "}",
        "",
    ))
    out = _R()(
        text, "t.c:5:6: error: conflicting types for 'log_name'",
        "c", path="t.c")
    assert out is not None
    new, info = out
    assert info["decl_line"] == 1  # the prototype, NOT the call at 3
    assert new.split("\n")[2] == "  log_name(x, 1);"  # the call untouched


# ---------------------------------------------------------------------------
# RR43-19 — the anchor is verified to be a definition in THIS file
# ---------------------------------------------------------------------------

_TWO_PROTOTYPES = "\n".join((
    "void log_name(const char *name, int lvl);",
    "void log_name(int a);",
    "",
))


def test_rr43_19_foreign_file_diagnostic_declines():
    """The reviewer's probe: a two-prototype buffer, msgs from
    inc/x.h:3:5 (a DIFFERENT file) — the repair rewrote the .c's line-1
    prototype to the x.h signature with def_line pointing at a
    ;-terminated declaration; gcc rc=0 after (the wrong signature
    ships on the degraded gates). The diagnostic's file must resolve
    to THIS unit."""
    why: list[str] = []
    out = _R()(
        _TWO_PROTOTYPES,
        "inc/x.h:3:5: error: conflicting types for 'log_name'",
        "c", path="main/t.c", decline=why)
    assert out is None
    assert why and why[0] == "foreign_file_diagnostic"
    # suffix resolution still accepts the unit's own file (relative vs
    # absolute spellings)
    why2: list[str] = []
    out2 = _R()(
        _TWO_PROTOTYPES.replace("void log_name(int a);",
                                "void log_name(int a) { }"),
        "/abs/repo/main/t.c:3:5: error: conflicting types for 'log_name'",
        "c", path="main/t.c", decline=why2)
    assert why2 and why2[0] != "foreign_file_diagnostic"


def test_rr43_19_anchor_requires_a_definition():
    """A diagnostic anchored at a ;-terminated PROTOTYPE line (this
    file's own line numbers) is not a definition — the truth direction
    becomes a coin flip exactly on the shapes this rung targets."""
    why: list[str] = []
    out = _R()(
        _TWO_PROTOTYPES,
        "main/t.c:2:6: error: conflicting types for 'log_name'",
        "c", path="main/t.c", decline=why)
    assert out is None
    assert why and why[0] == "anchor_not_definition"


# ---------------------------------------------------------------------------
# RR43-20 — the GNU split definition emits the TYPED prototype
# ---------------------------------------------------------------------------

_GNU_SPLIT = "\n".join((
    "void log_name(const char *name, int lvl);",
    "static void",
    "log_name(long name, int lvl)",
    "{",
    "}",
    "",
))


def test_rr43_20_gnu_split_emits_typed_prototype():
    """With ``static void\\nlog_name(...)`` the return type/storage
    class lived on the previous line and was dropped — the rewritten
    declaration was the bare declarator, implicit-int, linkage prefix
    gone, and BOTH -std=c11 and -std=gnu89 accepted it (output that
    degrades the code the repair claims to fix). The extraction walks
    up to the declaration head."""
    out = _R()(
        _GNU_SPLIT,
        "t.c:3:1: error: conflicting types for 'log_name'",
        "c", path="t.c")
    assert out is not None
    new, info = out
    assert new.split("\n")[0] == (
        "static void log_name(long name, int lvl);")
    assert info["decl_line"] == 1
    # the definition's own lines ride untouched
    assert new.split("\n")[1] == "static void"


# ---------------------------------------------------------------------------
# RR43-27 — comments are not rewrite targets; the tried-mark arms the
# blockdedup gate
# ---------------------------------------------------------------------------

_COMMENT_BETWEEN = "\n".join((
    "void log_name(const char *name, int lvl);",
    "// old sig: log_name(const char *a, int b);",
    "void log_name(long name, int lvl) {",
    "}",
    "",
))


def test_rr43_27_comment_drive_targets_the_true_prototype():
    """A `// old sig: foo(...);` COMMENT between prototype and def is
    lexically a prototype to the raw regex and was the NEAREST match —
    the comment was rewritten into a declaration while the real stale
    prototype survived. The matcher now runs on MASKED text (house law
    8): the comment's content is blank, the TRUE prototype is the
    target, and the comment rides the output byte-identical."""
    out = _R()(
        _COMMENT_BETWEEN,
        "t.c:3:6: error: conflicting types for 'log_name'",
        "c", path="t.c")
    assert out is not None
    new, info = out
    assert info["decl_line"] == 1
    lines = new.split("\n")
    assert lines[1] == "// old sig: log_name(const char *a, int b);"
    assert lines[0] == "void log_name(long name, int lvl);"


def test_rr43_27_multiline_drive_does_not_arm_blockdedup():
    """The beam gating (RF-895): once declsig ENGAGES a failure
    signature (the conflicting-types diagnostic anchored, then a real
    law declined — the ubiquitous multi-line php-src parameter shape),
    the tried-mark fires and blockdedup's seat skips — the destructive
    dedup read exactly this class as a redefinition on 0051 and
    deleted two LIVE bodies. The safety property is now "blockdedup
    cannot fire on the class", not merely "declsig ran first"."""
    src = (REPO / "src" / "capybase" / "orchestrator.py").read_text()
    # the decline path marks tried for the ENGAGED reasons only
    i = src.index('"not_conflict_class", "not_c_family",')
    window = src[i - 800:i + 900]
    assert '_tried.add(f"declsig:{_sig}")' in window
    # the blockdedup seat is gated on the declsig tried-mark (the gate
    # sits between the blockdedup seat's entry check and the emit)
    j = src.index("declsig_owns_signature")
    seat = src[:j]
    k = seat.rindex('if f"declsig:{_sig}" in _tried:')
    assert 'if f"blockdedup:{_sig}" not in _tried:' in seat[k - 200:k]
    assert '_try_identical_block_dedup' in src[j:j + 1200]


def test_rr43_27_rung_diag_channel_names_the_decline():
    """The rung wrapper carries the decline reason out (the journal's
    law — a silent decline is an unattributable band): the multi-line
    parameter shape declines with split_parameter_list, the foreign
    file with foreign_file_diagnostic, and the prefilter classes stay
    distinguishable from engaged declines."""
    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit)
    from capybase.deterministic_rungs import _try_decl_signature_repair

    def _mk_unit(path="t.c", lang="c"):
        S = lambda l, t: ConflictSide(label=l, text=t)
        return ConflictUnit(
            session_id="s", step_index=0, path=path, language=lang,
            unit_id="u1",
            base=S("BASE", "int f() {\n    return 0;\n}\n"),
            current=S("CURRENT_UPSTREAM_SIDE", "int f() {\n    return 1;\n}\n"),
            replayed=S("REPLAYED_COMMIT_SIDE", "int f() {\n    return 2;\n}\n"),
            original_worktree_text=ml_buf, marker_span=None,
            structural_metadata={})

    # the multi-line parameter list (php-src's ubiquitous style): the
    # close paren never lands on the declarator line
    ml_buf = "\n".join((
        "void log_name(const char *name,",
        "                int lvl);",
        "void log_name(long name,",
        "              int lvl) {",
        "}",
        "",
    ))
    unit = _mk_unit()
    cand = CandidateResolution(
        candidate_id="u1:structural", unit_id="u1",
        model_name="d", prompt_version="v",
        resolved_text=ml_buf, provenance="deterministic_test")
    why: list[str] = []
    det = _try_decl_signature_repair(
        [_F("t.c:3:1: error: conflicting types for 'log_name'")],
        ml_buf, [(unit, cand)], 0, diag=why)
    assert det is None
    assert why and why[0] == "split_parameter_list"

    why2: list[str] = []
    _try_decl_signature_repair(
        [_F("x.c:1:1: error: something else entirely")],
        ml_buf, [(unit, cand)], 0, diag=why2)
    assert why2 and why2[0] == "not_conflict_class"


class _F:
    def __init__(self, message):
        self.message = message


def test_rr43_review_anchor_admits_the_cpp_definition_shapes():
    """The review of the P1a landing caught the anchor check
    over-tight: `startswith("{")` on the stripped tail declined three
    LEGAL definition shapes (C++ constructor initializer lists,
    __attribute__ suffixes, trailing `const` specifiers) — the law is
    "a body brace before any ';' in the window", a first-of-{;}
    scan."""
    R = _R()
    def fires(defline):
        text = ("void log_name(const char *n);\n" + defline + "\n{\n}\n")
        return R(text,
                 "t.cpp:2:6: error: conflicting types for 'log_name'",
                 "c++", path="t.cpp") is not None
    assert fires("log_name::log_name(int x) : x_(x) {")   # ctor init list
    assert fires("void log_name(long n) __attribute__((unused)) {")
    assert fires("void log_name(long n) const {")
    assert fires("void log_name(long name, int lvl) {")   # the 0051 shape
    assert not fires("void log_name(int a);")             # prototype
    assert not fires("void log_name(int a) const;")       # const DECL


def test_rr43_review_gnu_walk_never_swallows_preprocessor_lines():
    """The review's second catch: the GNU head walk prepended an
    `#include <stdio.h>` line sitting directly above an implicit-int
    declarator — the rewritten declaration carried the include
    verbatim. A preprocessor line is never a declaration head."""
    R = _R()
    text = ("void log_name(const char *n);\n"
            "#include <stdio.h>\n"
            "log_name(long n)\n"
            "{\n}\n")
    out = R(text, "t.c:3:1: error: conflicting types for 'log_name'",
            "c", path="t.c")
    # either declines (no resolvable head) or the signature carries NO
    # include text — never the swallowed form
    if out is not None:
        assert "#include" not in out[0].split("\n")[0]
        assert "<stdio.h>" not in out[0].split("\n")[0]
