"""REVIEW-REPORT-22 Round 34 — Phase 1 pins (the corruption class):
RR34-01 (the relocation grid), 02 (arm-on-outcome latch), 03
(malformed `lines`), 04 (scoped masking), 05 (rust lifetime through
the typed path), 06 (the projection mirrors the applier's masking).
Plus RR34-01b: inject_symbol_declaration's own CRLF reassembly —
found live while fixing the grid (the report's 40 did not carry it).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from capybase.cluster_repair import (  # noqa: E402
    RepairApplication, _rewrite_identifier,
    project_expected_after_rewrites, repair_erases_edits,
)
from capybase.mechanism_repairs import (  # noqa: E402
    StorageClassRelocationMechanism,
)
from capybase.pipeline import RepairContext  # noqa: E402
from capybase.repair_task import (  # noqa: E402
    TYPED_KINDS, TypedTransform, _parse_transform_object,
    _rewrite_scoped, apply_typed_transform,
)
from capybase.verification import (  # noqa: E402
    find_misplaced_declaration, inject_symbol_declaration,
)


class _Fail:
    def __init__(self, msg):
        self.message = msg


class _Unit:
    unit_id = "test.c:1:0"
    language = "c"

    def model_copy(self, **kw):
        u = _Unit()
        u.__dict__.update(kw.get("update", {}))
        return u


def _ctx(buf, msg, path="test.c"):
    c = RepairContext(
        path=path, language="c", step_index=1,
        spliced_buffer=buf, failures=[_Fail(msg)])
    c.unit = _Unit()
    return c


# two bare-\n lines, then CRLF: split("\n") and split("\r\n") grids
# DIVERGE — the finder indexes the former, the old remover popped the
# latter (a 3-line shift: int w(void); popped for int q's index).
_MIXED = (
    "int a(void);\n"
    "int b(void);\n"
    "void outer(void) {\r\n"
    "int q(void);\r\n"
    "int z(void);\r\n"
    "int w(void);\r\n"
    "}\r\n"
)
_MIXED_ERR = "test.c:4:1: error: invalid storage class for function 'q'"


def test_rr34_01_one_grid_mixed_endings():
    """RR34-01 (fails pre-fix): the finder's index lands on the WRONG
    cell of the remover's split("\\r\\n") grid on mixed-ending buffers
    — int w(void); was amputated for int q's index, re-injected at
    file scope, and SHIPPED, while q stayed misplaced."""
    mis = find_misplaced_declaration(_MIXED, _MIXED_ERR)
    assert mis == (3, "int q(void);")
    m = StorageClassRelocationMechanism()
    result = m.engage(_ctx(_MIXED, _MIXED_ERR))
    assert result is not None
    text = result.metadata["candidate"].resolved_text
    # q relocated to file scope (before outer), w still INSIDE outer
    assert text.index("int q(void);") < text.index("void outer(void)")
    assert text.index("int w(void);") > text.index("void outer(void)")
    # and the source's own endings survive the whole chain (the two
    # tool-spliced bare-\n lines stay bare; the five CRLF stay CRLF)
    assert text.count("\r\n") == _MIXED.count("\r\n")
    assert text.count("\n") == _MIXED.count("\n")


def test_rr34_01b_inject_keeps_the_files_own_eol():
    """RR34-01b (fails pre-fix; found live while fixing the grid):
    inject's reassembly rode splitlines() + a bare-LF join — a pure
    CRLF buffer came back whole-file LF (the RR24-41 family law at
    this chain's own emit)."""
    out = inject_symbol_declaration(
        "int a(void);\r\nint main(void) {\r\n}\r\n", "int b(void);", "c")
    assert out is not None
    assert out.count("\r\n") == out.count("\n")
    assert "int b(void);" in out


def test_rr34_02_non_attempt_does_not_consume_the_latch():
    """RR34-02 (fails pre-fix): the one-shot latch armed BEFORE the
    fallible inject — a dedup-declined non-attempt permanently killed
    the rung; the second, genuinely relocatable engagement declined
    at the door forever."""
    m = StorageClassRelocationMechanism()
    # non-attempt: the decl already exists at file scope -> inject's
    # dedup returns None (no edit ever produced)
    buf1 = "int q(void);\r\nvoid outer(void) {\r\nint q(void);\r\n}\r\n"
    assert m.engage(_ctx(buf1, _MIXED_ERR)) is None
    # the evolved buffer: q NOW genuinely relocatable
    buf2 = "void outer(void) {\r\nint q(void);\r\n}\r\n"
    result = m.engage(_ctx(buf2, _MIXED_ERR))
    assert result is not None
    text = result.metadata["candidate"].resolved_text
    assert text.index("int q(void);") < text.index("void outer(void)")


def test_rr34_03_malformed_lines_decline():
    """RR34-03 (fails pre-fix): malformed `lines` coerced to [] ==
    UNSCOPED file-wide rewrite, while the malformed `occurrence` four
    lines below declined — the same proposal's two operands took
    opposite laws. Bools are ints to isinstance; rejected."""
    base = {"kind": "REPLACE_SYMBOL", "file": "a.rs",
            "symbol": "old_fn", "replacement": "new_fn"}
    assert _parse_transform_object(dict(base, lines=[3.0]),
                                   TYPED_KINDS) is None
    assert _parse_transform_object(dict(base, lines=["3"]),
                                   TYPED_KINDS) is None
    assert _parse_transform_object(dict(base, lines=[True]),
                                   TYPED_KINDS) is None
    # well-formed: absent -> no scoping; explicit -> scoped
    assert _parse_transform_object(dict(base),
                                   TYPED_KINDS).lines == ()
    assert _parse_transform_object(dict(base, lines=[2, 3]),
                                   TYPED_KINDS).lines == (2, 3)
    # the occurrence control: garbage still declines the response
    assert _parse_transform_object(dict(base, occurrence="2"),
                                   TYPED_KINDS) is None


def test_rr34_04_scoped_rewrite_masks_strings():
    """RR34-04 (fails pre-fix): the scoped escape hatch substituted on
    RAW lines — string content corrupted on model-scoped lines while
    the unscoped path's own law (RR14-15) masked exactly this."""
    text = 'x = call("send now")\nsend(a);\n'
    out, changed = _rewrite_scoped(text, "send", "deliver", (1, 2))
    assert '"send now"' in out          # the string is content
    assert "deliver(a);" in out         # the code use rewritten
    assert changed == [2]


def test_rr34_05_typed_path_passes_the_rust_language():
    """RR34-05 (fails pre-fix — CALIBRATED: the report's two-quote
    trace self-pairs and rewrites fine; the hiding needs an ODD
    lifetime-quote count, live-probed): the typed REPLACE_SYMBOL path
    omitted language= — a lone 'a masked to end-of-line and the rung
    declined a repair the deterministic sibling performs."""

    class _C:
        file_paths = {"a.rs"}

    class _G:
        def files_defining_in_candidate(self, s):
            return set()

    tt = TypedTransform(kind="REPLACE_SYMBOL", file="a.rs",
                        symbol="stale_fn", replacement="fresh_fn")
    app, reason = apply_typed_transform(
        tt, _C(), _G(), {"a.rs": "fn f(x: &'a str) { stale_fn(x) }\n"})
    assert app is not None, reason
    assert "fresh_fn(x)" in app.new_text


def test_rr34_06_projection_mirrors_the_appliers_masking():
    """RR34-06 (fails pre-fix): the obligation projection rewrote
    `expected` unmasked — an after-text carrying the old name inside
    a string was projected as rewritten, then a CORRECT repair was
    flagged repair_erases_edits against the applier's own output."""
    after = 'banner = "send done"\nsend(x);\n'
    projected = project_expected_after_rewrites(after, [("send",
                                                         "deliver")])
    assert '"send done"' in projected
    assert "deliver(x);" in projected
    # end-to-end: the applier's real output vs the projection
    applied = _rewrite_identifier(after, "send", "deliver")[0]
    app = RepairApplication(
        file="a.py", new_text=applied, mechanism="rename",
        evidence=("t",), changed_lines=(2,), rewrites=(("send",
                                                         "deliver"),))

    class _Edit:
        id = "e1"
        file = "a.py"

    _Edit.after = after
    assert repair_erases_edits(app, [_Edit()]) == []
