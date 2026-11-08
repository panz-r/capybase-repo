"""Round 41 batch 2 pins (REVIEW-REPORT-29 §2.03/2.04/2.09/2.10/2.11 —
the skeleton family) plus RF-842's twin-parity harness: the same
shared-law inputs driven through BOTH extract_skeletons. Each pin is
RED at HEAD 6aaf37aa (stash-verified) and green after.
"""

from __future__ import annotations

import pytest

from capybase.adapters.c_skeleton import extract_skeleton as c_skel
from capybase.adapters.cpp_skeleton import extract_skeleton as cpp_skel


# ---------------------------------------------------------------------------
# RR41-03 — inline namespace transparency
# ---------------------------------------------------------------------------

def test_rr41_03_inline_namespace_is_transparent():
    """`inline namespace v2 {` failed the first-identifier namespace
    test — the `{` fell to the global classifier, the trailing ident
    minted a phantom global, and the whole body turned opaque (the
    C++17 ABI/versioning idiom; the sole miss in the variant sweep)."""
    text = ('inline namespace v2 { void api_function(int x); '
            'class Widget { void draw(int w); }; } '
            'void after_block(double y);')
    r = cpp_skel(text)
    assert 'api_function(int x)' in r.functions
    assert 'Widget::draw(int w)' in r.functions
    assert 'after_block(double y)' in r.functions
    assert 'v2' not in r.globals
    assert 'Widget' in r.structs
    # controls: the variant sweep that already passed stays passing
    assert 'plain_fn(int a)' in cpp_skel(
        'namespace a { void plain_fn(int a); }').functions
    assert 'ns_fn(int b)' in cpp_skel(
        'namespace x { namespace y { void ns_fn(int b); } }').functions
    assert 'q_fn(int c)' in cpp_skel(
        'namespace a::b { void q_fn(int c); }').functions


# ---------------------------------------------------------------------------
# RR41-04 — raw strings in the shared tokenizer
# ---------------------------------------------------------------------------

def test_rr41_04_odd_quote_raw_string_keeps_the_tail():
    """The tokenizer had no raw-string form: the plain string
    alternative paired the first `"` with the NEXT `"`, and an ODD
    inner-quote count left the closing delimiter's quote opening a
    phantom string that swallowed every declaration after it — the
    survivor function and the tail global erased (the skeleton tier
    was the only C++-aware tier without the form)."""
    victim = ('class ShaderHost { void compile() { '
              'emit(R"(precision " highp)"); } }; '
              'void survivor_after_class(int x); '
              'const char* tail_note = "x";')
    r = cpp_skel(victim)
    assert 'survivor_after_class(int x)' in r.functions, r.functions
    assert 'ShaderHost::compile()' in r.functions
    assert 'tail_note' in r.globals
    # the identical shape with a plain string extracts both (control)
    ctrl = ('class ShaderHost { void compile() { '
            'emit("precision highp"); } }; '
            'void survivor_after_class(int x);')
    assert 'survivor_after_class(int x)' in cpp_skel(ctrl).functions
    # a DELIMITED raw string with quotes, parens, and a quote-adjacent
    # closer inside its content
    d = ('void a() { log(R"x(has ) and " too)x"); } '
         'void b(int z);')
    r2 = cpp_skel(d)
    assert 'a(void)' in r2.functions and 'b(int z)' in r2.functions, \
        r2.functions
    # the u8R prefix form
    r3 = cpp_skel('void a() { log(u8R"(say " hi)"); } void b(int z);')
    assert 'a(void)' in r3.functions and 'b(int z)' in r3.functions, \
        r3.functions


# ---------------------------------------------------------------------------
# RR41-09 — the `=`-initializer law, twin-shared
# ---------------------------------------------------------------------------

def test_rr41_09_designated_initializer_is_a_global_in_both_twins():
    """RR24-79's law lived in the C twin only — the C++ `{` handler
    called _extract_class_name with no `=` check and minted a PHANTOM
    struct where the twin refuses. The shared predicate
    (_designated_initializer_global, RF-842) is consulted by both."""
    text = 'struct point origin = { 0, 0 };'
    rc = c_skel(text)
    rpp = cpp_skel(text)
    for r in (rc, rpp):
        assert r.structs == [], (r.structs, r)
        assert r.globals == ['origin'], (r.globals, r)
    # the C twin's own control stays
    assert c_skel('struct ops my_ops = { 1, 2 };').globals == ['my_ops']
    # a real struct definition with a body still records in both twins
    for r in (c_skel('struct point { int x; int y; };'),
              cpp_skel('struct point { int x; int y; };')):
        assert 'point' in r.structs, r


# ---------------------------------------------------------------------------
# RR41-10 — ALL-CAPS class name with a base class
# ---------------------------------------------------------------------------

def test_rr41_10_caps_class_with_base_is_not_the_macro():
    """The export-macro filter claimed 'a genuinely all-caps class
    name has nothing after it' — false with inheritance: CLOCK was
    filtered as the macro and the class and its members attributed to
    the BASE. The base-clause ':' distinguishes the shapes."""
    r = cpp_skel('class CLOCK : public Base { public: '
                 'void tick(int ms); };')
    assert 'CLOCK' in r.structs, r.structs
    assert 'CLOCK::tick(int ms)' in r.functions, r.functions
    assert 'Base' not in r.structs, r.structs
    # the RR14-29 positive stays: the macro shape has no colon
    m = cpp_skel('class CAPY_API QueryEngine { public: '
                 'void run(int a); };')
    assert 'QueryEngine' in m.structs
    assert 'QueryEngine::run(int a)' in m.functions
    # the no-access-specifier base form carries the colon too
    b = cpp_skel('class TIMER : Clock { public: void tock(int s); };')
    assert 'TIMER' in b.structs and 'TIMER::tock(int s)' in b.functions


# ---------------------------------------------------------------------------
# RR41-11 — nested class bodies
# ---------------------------------------------------------------------------

def test_rr41_11_nested_class_members_surface():
    """Nested class bodies were consumed whole — `Inner` and its
    methods lost everywhere — while the docstring claimed the outer
    scanner handles them ('handled by the outer scanner when the depth
    tracker sees their `{`' — it never did). A paren-free class-headed
    buffer at a member `{` recurses with a qualified name now."""
    r = cpp_skel('class Outer { class Inner { public: '
                 'void inner_method(int q); }; public: '
                 'void outer_method(int w); };')
    assert 'Outer::Inner' in r.structs, r.structs
    assert 'Outer::Inner::inner_method(int q)' in r.functions, \
        r.functions
    assert 'Outer::outer_method(int w)' in r.functions, r.functions
    # an anonymous nested typedef body surfaces its members under the
    # OUTER name ('at minimum record' — there is no name to record)
    t = cpp_skel('class Holder { typedef struct { '
                 'void anon_method(int a); } Alias; '
                 'void holder_method(int b); };')
    assert 'Holder::anon_method(int a)' in t.functions, t.functions
    assert 'Holder::holder_method(int b)' in t.functions, t.functions
    # control: an inline method with a struct RETURN type stays a
    # method (the paren guard), never a nested class
    s = cpp_skel('class Srv { struct Reply make(int x) { '
                 'return Reply(); } void other(int y); };')
    assert 'Srv::make(int x)' in s.functions, s.functions
    assert 'Srv::other(int y)' in s.functions
    assert 'Srv::Reply' not in s.structs


# ---------------------------------------------------------------------------
# RF-842 — the twin-parity harness
# ---------------------------------------------------------------------------

_PARITY_CASES = [
    # (name, source, key, expected) — shared laws both twins must obey
    ("initializer", 'struct cfg cfg_data = { 1, 2 };', "globals",
     ['cfg_data']),
    ("init no struct", 'struct cfg cfg_data = { 1, 2 };', "structs", []),
    ("real struct body", 'struct cfg { int a; int b; };', "structs",
     ['cfg']),
    ("plain function", 'int twice(int v) { return v * 2; }',
     "functions", ['twice(int v)']),
    ("torn initializer",
     'struct ops table = { add_impl, 0 };', "globals", ['table']),
]


@pytest.mark.parametrize("name,src,key,want", _PARITY_CASES)
def test_rf842_twin_parity(name, src, key, want):
    """RF-842's harness: the SAME law inputs through both skeletons —
    the port-asymmetry class (RR37-14's eleven, RR36-11, RR41-09/10/11)
    stops leaking when the parity is executable."""
    rc = getattr(c_skel(src), key)
    rpp = getattr(cpp_skel(src), key)
    assert rc == want, (name, "c", rc)
    assert rpp == want, (name, "cpp", rpp)
