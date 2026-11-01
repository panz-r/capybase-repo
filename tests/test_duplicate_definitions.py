"""The per-scope duplicate-definition scanner's Python-idiom law.

RR15-43: accessor and overload decorators make same-named defs LEGAL —
@x.setter/@x.deleter carry the getter's name by design, and @overload
stubs repeat the implementation's name. The scanner records only the
undecorated def (the getter, the implementation) and keeps flagging
TRUE duplicates — same-named defs with identical or absent decorators.
"""

from __future__ import annotations

from capybase.verification import _py_duplicate_definitions


def test_rr15_43_property_accessor_family_is_legal():
    src = (
        "class C:\n"
        "    @property\n"
        "    def timeout(self) -> float:\n"
        "        return self._t\n"
        "    @timeout.setter\n"
        "    def timeout(self, val: float) -> None:\n"
        "        self._t = val\n"
        "    @timeout.deleter\n"
        "    def timeout(self) -> None:\n"
        "        del self._t\n"
    )
    assert _py_duplicate_definitions(src) == []


def test_rr15_43_overload_stubs_are_legal():
    src = (
        "from typing import overload\n"
        "\n"
        "class C:\n"
        "    @overload\n"
        "    def process(self, x: int) -> int: ...\n"
        "    @overload\n"
        "    def process(self, x: str) -> str: ...\n"
        "    def process(self, x):\n"
        "        return x\n"
    )
    assert _py_duplicate_definitions(src) == []


def test_rr15_43_true_duplicates_still_flagged():
    # plain module-level duplicate
    assert _py_duplicate_definitions(
        "def f():\n    pass\n\ndef f():\n    pass\n"
    ) == [("function", "f", [1, 4])]
    # same-named methods, no decorators
    assert _py_duplicate_definitions(
        "class C:\n    def m(self):\n        pass\n    def m(self):\n"
        "        pass\n") == [("function", "m", [2, 4])]
    # identical NON-accessor decorators do not launder a duplicate
    assert _py_duplicate_definitions(
        "class C:\n    @staticmethod\n    def m():\n        pass\n"
        "    @staticmethod\n    def m():\n        pass\n"
    ) == [("function", "m", [3, 6])]


def test_rr20_61_python_duplicates_without_braces_flag():
    """RR20-61 (fails pre-fix: python def/class bodies carry no
    braces — the brace test read every python definition as a
    declaration, defs stayed empty, and a both-sides-concatenated
    duplicate file sailed through unflagged): python has no forward
    declarations, every named def/class IS a definition; the C/C++
    declaration+definition pattern keeps the brace test."""
    from capybase.adapters.structural import duplicate_definitions

    src = (
        "def authenticate_token(token):\n"
        "    return check(token)\n"
        "\n"
        "\n"
        "def authenticate_token(token):\n"
        "    return verify(token)\n"
    )
    findings = duplicate_definitions(src, "python")
    assert findings, "the duplicate must flag"
    kind, name, rows = findings[0]
    assert name == "authenticate_token"
    assert rows == [1, 5]
    # single definition still clean
    assert duplicate_definitions(
        "def one():\n    return 1\n", "python") == []
    # C declaration+definition stays legitimate (control)
    csrc = ("int foo(int);\n"
            "int foo(int x) { return x; }\n")
    assert duplicate_definitions(csrc, "c") == []


def test_rr21_55_function_body_reassignment_is_legal():
    """RR21-55 (fails pre-fix): _scan_scope recursed into function
    bodies with variable tracking ON, so ``args = parse(); args =
    enrich(args)`` — idiomatic Python at the top of every parser —
    surfaced as ("variable", "args", [3, 4]) and the verification
    gate rejected perfectly valid resolutions. Local reassignment is
    not a splice artifact; module/class-level duplication (the
    duplicated FEATURE_FLAGS the variable leg exists for) still
    flags, and duplicate DEFS inside a function body still flag."""
    # the victim: reassignment at function top level — legal now
    victim = (
        "def parse_args(argv):\n"
        "    parser = argparse.ArgumentParser()\n"
        "    args = parser.parse_args(argv)\n"
        "    args = enrich_with_config(args)\n"
        "    return args\n"
    )
    assert _py_duplicate_definitions(victim) == []
    # controls (green both sides): module- and class-level duplicates
    assert _py_duplicate_definitions(
        "FEATURE_FLAGS = {'a': 1}\nFEATURE_FLAGS = {'b': 2}\n"
    ) == [("variable", "FEATURE_FLAGS", [1, 2])]
    assert _py_duplicate_definitions(
        "class C:\n    X = 1\n    X = 2\n"
    ) == [("variable", "X", [2, 3])]
    # duplicate nested defs inside a function body still flag
    inner = (
        "def outer():\n"
        "    def helper():\n"
        "        pass\n"
        "    def helper():\n"
        "        pass\n"
        "    return helper\n"
    )
    assert _py_duplicate_definitions(inner) == \
        [("function", "helper", [2, 4])]
    # a class nested INSIDE a function tracks its variables again
    nested = (
        "def outer():\n"
        "    class Reg:\n"
        "        X = 1\n"
        "        X = 2\n"
        "    return Reg\n"
    )
    assert _py_duplicate_definitions(nested) == \
        [("variable", "X", [3, 4])]
