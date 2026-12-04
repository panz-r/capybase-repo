"""A journal payload that carries an exception names the exception's type.

Thirty-one seats recorded a caught exception as a bare ``str(exc)``. A
bare message turns an AttributeError from a refactor into a plausible
"consult declined". Each seat now goes through ``journal.exc_text``,
which puts the type first and keeps the seat's own limit.

The pin is open over the package: any journal emit whose arguments hold
a bare ``str`` of the exception its handler caught fails it, whatever
seat is added later.
"""

from __future__ import annotations

import ast
from pathlib import Path

from capybase.journal import exc_text

PACKAGE = Path(__file__).resolve().parent.parent / "src" / "capybase"

#: The journal's emit entry points, by the attribute or name they are
#: called through.
EMITS = {"emit", "emit_advisory", "emit_swallowed"}


def _is_emit(call: ast.Call) -> bool:
    fn = call.func
    return ((isinstance(fn, ast.Attribute) and fn.attr in EMITS)
            or (isinstance(fn, ast.Name) and fn.id in EMITS))


def _bare_exception_seats(tree: ast.AST) -> list[int]:
    """Lines where an emit's arguments hold ``str(<the caught exception>)``."""
    # the handler each node sits in, for handlers that bind a name
    handler_of: dict[int, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.name:
            for sub in ast.walk(node):
                handler_of.setdefault(id(sub), node.name)
    seats = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and _is_emit(node)):
            continue
        for arg in list(node.args) + [kw.value for kw in node.keywords]:
            for sub in ast.walk(arg):
                if (isinstance(sub, ast.Call)
                        and isinstance(sub.func, ast.Name)
                        and sub.func.id == "str" and len(sub.args) == 1
                        and isinstance(sub.args[0], ast.Name)
                        and handler_of.get(id(sub)) == sub.args[0].id):
                    seats.append(sub.lineno)
    return seats


def test_no_journal_payload_holds_a_bare_exception_message():
    offenders = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        lines = _bare_exception_seats(ast.parse(path.read_text()))
        if lines:
            offenders[str(path.relative_to(PACKAGE.parent))] = lines
    assert not offenders, (
        f"a journal payload carries str(exc) without its type: {offenders}")


def test_exc_text_is_the_type_then_the_message_within_the_limit():
    assert exc_text(RuntimeError("boom")) == "RuntimeError: boom"
    assert exc_text(ValueError("x" * 500), 40) == ("ValueError: " + "x" * 500)[:40]
    assert len(exc_text(OSError(2, "No such file"), 12)) == 12
