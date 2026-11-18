"""RR58-06 + RR58-07 + RR58-16 — the weave anchoring pair and the
in-container paren seat.

RR58-06: `_weave_method` missed clang's quoted form `'G::method'`
(no parameter list — the vocabulary RR57-41 made crash-free); both
name-extraction patterns required a `(`, both arms fell back to the
legacy first-tail, and the wrong-method weave (RR57-43's disease)
stayed alive on exactly that dialect.

RR58-07: the tail binding anchored the FIRST same-name span and
discarded the diagnostic's parameter shape — arms carrying
`f(double)` + `f(int)`, diagnostic `'A::f(int)'`, bound f(double)'s
tail and re-qualified the wrong overload. The binding now carries
the quoted shape and matches it against each span (token compare,
the span's parameter NAME dropped — diagnostics quote nameless
types: `m(Matcher&)` vs the arm's `Matcher &a`).

RR58-16: the in-container `;` emitter lacked the paren guard the
top-level emitter got in RR57-24 — an assignment-with-call's
argument list minted the phantom ('method', 'getHandler') identity.
"""
from types import SimpleNamespace as NS

from capybase.deterministic_rungs import (
    _arm_sig_tail_for, _params_shape_match, _weave_method,
    _weave_method_params)


def test_rr58_06_clang_no_params_wording_names_the_method():
    """clang's 'G::method' (no parens) — the last ::-segment is the
    method; the legacy first-tail fallback (the wrong-method weave)
    no longer engages."""
    msg = ("x.cpp:7:3: error: out-of-line definition of "
           "\u2018G::method\u2019 does not match any in declaration")
    assert _weave_method(msg) == "method"
    assert _weave_method_params(msg) is None


def test_rr58_06_param_wording_still_names_and_shapes():
    """The param-carrying wordings unchanged: name AND shape extract."""
    msg = ("a.cpp:9:1: error: no declaration matches "
           "\u2018A::f(int)\u2019")
    assert _weave_method(msg) == "f"
    assert _weave_method_params(msg) == "int"


def test_rr58_07_overload_shape_selects_the_right_span():
    """THE REPORT'S PROBE: arms with f(double) + f(int), diagnostic
    'A::f(int)' — the int span binds (the double span is skipped),
    and the diagnostic names m2 while the first tail is m1's no
    longer matters for OVERLOADS of the same name."""
    arm = (
        "void f(double d) const { one(d); }\n"
        "void f(int i) { two(i); }\n")
    tail = _arm_sig_tail_for(arm, "f", "int")
    assert tail is not None
    quals, m = tail
    assert quals == ""               # f(int) carries no quals (f(double) does)
    assert "two(i)" in arm[m.start():m.start() + 80]
    # the double overload alone would bind a different tail
    only_double = "void f(double d) const { one(d); }\n"
    assert _arm_sig_tail_for(only_double, "f", "int") is None


def test_rr58_07_nameless_type_quote_matches_named_arm_params():
    """'m(Matcher&)' binds the arm's 'Matcher &a' — the parameter
    NAME is dropped on the span side; overloads differ in TYPE
    tokens and still refuse."""
    assert _params_shape_match("Matcher&", "Matcher &a")
    assert _params_shape_match("int", "int x")
    assert _params_shape_match("unsigned int", "unsigned int n")
    assert not _params_shape_match("int", "double d")
    assert not _params_shape_match("int", "intptr_t *p")
    assert not _params_shape_match("int, char", "int x")


def test_rr58_16_assignment_with_call_is_not_a_method_signature():
    """The phantom-identity minting path: the keywordless method
    fallback on an assignments-with-call buffer (plus the in-container
    `;` seat's paren guard — the top-level emitter's own RR57-24 law).
    The fallback must decline the assignment; the real bodyless
    signature shapes stay live."""
    from capybase.adapters.abstract_parser import _assoc_item_func_name
    assert _assoc_item_func_name(
        "auto h = register_with(getHandler(), other_thing(x))") is None
    assert _assoc_item_func_name(
        "Handler h = make(getHandler(), other(x))") is None
    # the real shapes
    assert _assoc_item_func_name("void setup()") == "setup"
    assert _assoc_item_func_name("virtual double area() const = 0") == "area"
    assert _assoc_item_func_name("fn read(&self) -> u8") == "read"
