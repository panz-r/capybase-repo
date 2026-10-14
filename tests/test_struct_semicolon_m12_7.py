"""M12-7 (S30-48): THE ERROR-DRIVEN MEMBER-END RUNG — the missing
struct/class terminating semicolon, the interlocked-parser merge's
signature (duckdb-0063/0093's wall: 'expected ';' after struct
definition' — the brace balancers cannot see it because the braces
ARE balanced). One deterministic insert guided by the error line,
re-verified by the standalone parse; the outer whole-tree gate
re-checks the final buffer."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from capybase.verification import (  # noqa: E402
    _try_repair_struct_semicolon,
)


def _err(line: int, kind: str = "struct") -> str:
    return (f"src/x.hpp:{line}:2: error: expected ';' after "
            f"{kind} definition")


BROKEN = (
    "struct Matcher {\n"
    "    int Match();\n"
    "}\n"          # <- the missing ';'
    "int other() { return 1; }\n")


def test_the_insert_is_error_driven_and_walks_back():
    out = _try_repair_struct_semicolon(BROKEN, _err(4))
    assert out is not None
    assert "};" in out                      # the semicolon landed
    assert out.count(";") == BROKEN.count(";") + 1
    # the error pointing AT the closing-brace line works directly
    out2 = _try_repair_struct_semicolon(BROKEN, _err(3))
    assert out2 is not None and "};" in out2


def test_the_rung_declines_everything_else():
    assert _try_repair_struct_semicolon(BROKEN, "some other error") is None
    assert _try_repair_struct_semicolon(BROKEN, "") is None
    # no closing brace findable
    assert _try_repair_struct_semicolon(
        "int a;\n", _err(1)) is None
    # an error at an ALREADY-terminated definition's line: the walk
    # finds the NEXT bare '}' (line 4's function) — exact behavior
    fixed = BROKEN.replace("}\nint", "};\nint")
    out = _try_repair_struct_semicolon(fixed, _err(4))
    assert out is not None
    assert out == fixed.replace(
        "int other() { return 1; }\n",
        "int other() { return 1; };\n")


def test_the_class_and_enum_shapes_match():
    for kind in ("class", "union", "enum"):
        text = f"{kind} X {{}}\nint y;\n"
        out = _try_repair_struct_semicolon(text, _err(1, kind))
        assert out is not None and "};" in out, kind
