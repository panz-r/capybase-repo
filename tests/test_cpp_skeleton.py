"""Tests for the C++ skeleton extractor.

Mirrors the C skeleton test suite's coverage: each entity kind, masking
robustness, safe degradation, render dedup/truncation. Adds C++-specific
coverage: namespace transparency, class-body method descent, template prefix
skipping, operator overloads, using declarations.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from capybase.adapters.cpp_skeleton import extract_skeleton  # noqa: E402


# ---------------------------------------------------------------------------
# Namespace transparency
# ---------------------------------------------------------------------------

def test_namespace_functions_surface():
    """Functions inside a namespace are captured (the namespace brace is
    transparent — declarations surface at depth 0)."""
    src = """\
namespace mylib {
int foo(int x);
void bar(void);
}
"""
    sk = extract_skeleton(src)
    names = {f.split("(", 1)[0] for f in sk.functions}
    assert "foo" in names, f"foo missing; got: {names}"
    assert "bar" in names, f"bar missing; got: {names}"


def test_nested_namespace():
    """Nested namespaces are transparent at all levels."""
    src = """\
namespace outer {
namespace inner {
int deep_func(int x);
}
}
"""
    sk = extract_skeleton(src)
    names = {f.split("(", 1)[0] for f in sk.functions}
    assert "deep_func" in names


def test_function_after_namespace():
    """A function definition after a namespace block is still captured (the
    namespace brace skip must not desynchronize the depth tracker)."""
    src = """\
namespace ns {
int inside(void);
}
int after_ns(int y) { return y; }
"""
    sk = extract_skeleton(src)
    names = {f.split("(", 1)[0] for f in sk.functions}
    assert "inside" in names
    assert "after_ns" in names


# ---------------------------------------------------------------------------
# Class body descent + method extraction
# ---------------------------------------------------------------------------

def test_class_name_and_methods():
    """A class definition records the class name AND its method signatures as
    ClassName::MethodName(params)."""
    src = """\
class Widget {
public:
    Widget(int x);
    int getSize() const;
    void resize(int w, int h);
private:
    int width_;
};
"""
    sk = extract_skeleton(src)
    assert "Widget" in sk.structs
    # Methods are qualified with ClassName::.
    sigs = set(sk.functions)
    assert any(s.startswith("Widget::Widget(") for s in sigs), f"ctor missing: {sigs}"
    assert any(s.startswith("Widget::getSize(") for s in sigs), f"getSize missing: {sigs}"
    assert any(s.startswith("Widget::resize(") for s in sigs), f"resize missing: {sigs}"


def test_struct_method_extraction():
    """C++ structs can have methods too."""
    src = """\
struct Point {
    int x, y;
    double distance() const;
    void move(int dx, int dy);
};
"""
    sk = extract_skeleton(src)
    assert "Point" in sk.structs
    assert any("Point::distance(" in f for f in sk.functions)
    assert any("Point::move(" in f for f in sk.functions)


def test_class_inside_namespace():
    """A class inside a namespace: both the class name and its methods are
    captured (namespace transparency + class body descent compose)."""
    src = """\
namespace ui {
class Button {
public:
    void click();
    void render(int x, int y);
};
}
"""
    sk = extract_skeleton(src)
    assert "Button" in sk.structs
    assert any("Button::click(" in f for f in sk.functions)
    assert any("Button::render(" in f for f in sk.functions)


def test_class_fields_skipped():
    """Fields (Type name;) inside a class are NOT captured as functions —
    only methods (which have parens) are."""
    src = """\
class Config {
    int timeout;
    bool verbose;
    void setVerbose(bool v);
};
"""
    sk = extract_skeleton(src)
    # setVerbose is a method; timeout/verbose are fields.
    assert any("Config::setVerbose(" in f for f in sk.functions)
    field_names = {f.split("(", 1)[0] for f in sk.functions}
    assert "timeout" not in field_names
    assert "verbose" not in field_names


# ---------------------------------------------------------------------------
# Template handling
# ---------------------------------------------------------------------------

def test_template_function():
    """template<typename T> prefix is skipped; the function beneath is captured."""
    src = """\
template<typename T>
T maxValue(T a, T b);

template<typename K, typename V>
V lookup(K key);
"""
    sk = extract_skeleton(src)
    names = {f.split("(", 1)[0] for f in sk.functions}
    assert "maxValue" in names
    assert "lookup" in names


def test_template_class():
    """template<typename T> class Foo { ... } — template prefix skipped, class
    name + methods captured."""
    src = """\
template<typename T>
class Container {
public:
    void add(T item);
    T get(int index) const;
};
"""
    sk = extract_skeleton(src)
    assert "Container" in sk.structs
    assert any("Container::add(" in f for f in sk.functions)
    assert any("Container::get(" in f for f in sk.functions)


def test_template_specialization():
    """template<> (explicit specialization) — empty brackets handled."""
    src = """\
template<>
class Container<bool> {
public:
    void setBit(int pos);
};
"""
    sk = extract_skeleton(src)
    # The class name should be captured (Container).
    assert any("Container" in s for s in sk.structs)


# ---------------------------------------------------------------------------
# C/C++ shared features (still work via reused tokenizer)
# ---------------------------------------------------------------------------

def test_includes_and_macros():
    src = """\
#include <iostream>
#include <vector>
#define MAX_SIZE 100
#define MIN(a,b) ((a)<(b)?(a):(b))
int main();
"""
    sk = extract_skeleton(src)
    assert "iostream" in sk.includes
    assert "vector" in sk.includes
    assert "MAX_SIZE" in sk.macros
    assert "MIN(...)" in sk.macros


def test_typedef():
    src = """\
typedef unsigned int uint32;
typedef int (*cmp_fn)(const void *, const void *);
"""
    sk = extract_skeleton(src)
    assert "uint32" in sk.typedefs
    assert "cmp_fn" in sk.typedefs


def test_strings_comments_dont_affect_brace_depth():
    src = """\
int f() {
    // comment with } brace
    char *s = "string with { brace }";
    return 0;
}
int g() { return 1; }
"""
    sk = extract_skeleton(src)
    names = {x.split("(", 1)[0] for x in sk.functions}
    assert "f" in names
    assert "g" in names


def test_extern_c_block():
    src = '''\
#ifndef HEADER_H
#define HEADER_H
#ifdef __cplusplus
extern "C" {
#endif
int api_init(const char *name);
void api_cleanup(void);
#ifdef __cplusplus
}
#endif
#endif
'''
    sk = extract_skeleton(src)
    names = {x.split("(", 1)[0] for x in sk.functions}
    assert "api_init" in names
    assert "api_cleanup" in names


# ---------------------------------------------------------------------------
# Safe degradation
# ---------------------------------------------------------------------------

def test_empty_file():
    sk = extract_skeleton("")
    assert sk.entity_count == 0
    assert sk.render() == ""


def test_malformed_does_not_crash():
    src = "class {{{ ; ; template <<< >>> } } }"
    sk = extract_skeleton(src)
    # Must not crash; result may be partial/empty.
    assert isinstance(sk.structs, list)
    assert isinstance(sk.functions, list)


# ---------------------------------------------------------------------------
# render()
# ---------------------------------------------------------------------------

def test_render_dedup():
    src = """\
#include <iostream>
#include <iostream>
class Foo { public: void bar(); };
class Foo { public: void baz(); };
"""
    sk = extract_skeleton(src)
    out = sk.render(max_tokens=400)
    assert out.count("iostream") == 1
    # Foo appears once in Structs; its methods appear as Foo::bar/Foo::baz
    # in Functions (two distinct methods, correctly kept separate).
    assert "Foo" in out


def test_render_truncates_at_token_budget():
    src = "\n".join(f"int func_{i}();" for i in range(200))
    sk = extract_skeleton(src)
    out = sk.render(max_tokens=60)
    assert "File skeleton" in out
    assert len(out) < 60 * 4 + 80


def test_rr_n37_crlf_macro_shared_tokenizer():
    """RR-N-37's shared-tokenizer leg: cpp_skeleton imports
    c_skeleton's _tokenize, so the CRLF continuation fix covers C++
    too — a multi-line macro ahead of a real function must not wedge
    brace_depth and bury the function."""
    src = (
        "#define SAFE_BLOCK(x) \\\r\n"
        "    do { \\\r\n"
        "        (x) += 1; \\\r\n"
        "    } while (0)\r\n"
        "\r\n"
        "int cpp_later_fn(void) {\r\n"
        "    return 2;\r\n"
        "}\r\n"
    )
    sk = extract_skeleton(src)
    assert "cpp_later_fn" in sk.render(max_tokens=400)


def test_rr14_29_export_macros_never_become_class_names():
    """RR14-29 (fails pre-fix): an export macro between the class
    keyword and the name (class CAPY_API QueryEngine { — the ALL-CAPS
    dllexport/visibility convention) was extracted AS the class name,
    prefixing every member with the macro (CAPY_API::execute()) and
    breaking symbol-churn telemetry and cluster attribution. A
    no-lowercase identifier with a FURTHER identifier after it is the
    macro, never the name; a genuinely all-caps class name (nothing
    after) still binds. The [[...]] attribute shapes already extract
    correctly and are frozen."""
    from capybase.adapters.cpp_skeleton import extract_skeleton
    code = (
        "class [[deprecated]] LegacyParser {\n    void parse();\n};\n"
        "class CAPY_API QueryEngine {\n    void execute();\n};\n"
        "struct [[nodiscard]] StatusCode {\n    int code();\n};\n"
        "struct FOO_EXPORT Widget : public Base {\n    void draw();\n};\n"
        "class LEGACY {\n    void old();\n};\n")
    fns = extract_skeleton(code).functions
    assert fns == ["LegacyParser::parse()", "QueryEngine::execute()",
                   "StatusCode::code()", "Widget::draw()", "LEGACY::old()"]


def test_rr19_46_inline_class_methods_enter_the_skeleton():
    """RR19-46 (fails pre-fix): '{' wiped the member buffer BEFORE
    classification, and _classify_member only ever ran on ';' — but an
    inline method definition's signature buffer ends at its BODY'S '{'
    and no ';' follows its closing '}', so EVERY inline C++ class
    method vanished from the skeleton (header-only libraries reported
    zero member functions). The buffered signature is now classified at
    the body's opening brace; no-paren buffers (fields, nested types)
    fall through _classify_member's own guard, and out-of-line ';'
    declarations are unchanged."""
    from capybase.adapters.cpp_skeleton import extract_skeleton
    src = (
        "class MetricCollector {\n"
        "public:\n"
        "    int count() const { return count_; }\n"
        "    void reset() { count_ = 0; }\n"
        "    bool is_valid() const;\n"      # out-of-line decl
        "    int count_ = 0;\n"             # a field (control)
        "};\n"
        "int standalone() { return 0; }\n"
    )
    skel = extract_skeleton(src)
    fns = [f for f in skel.functions]
    assert any("count(" in f for f in fns), fns
    assert any("reset(" in f for f in fns), fns
    assert any("is_valid(" in f for f in fns), fns   # unchanged path
    assert any("standalone" in f for f in fns), fns
    # the field never enters
    assert not any("count_" == f.split("(")[0].split(" ")[-1].strip()
                   for f in fns if "(" in f), fns


def test_rr21_42_operator_overloads_join_the_skeleton():
    """RR21-42 (fails pre-fix, both legs): the member scanner passed
    j-1 (the operator SYMBOL, never the 'operator' keyword) to
    _is_operator_name — every operator overload was silently ERASED
    from extracted class skeletons (probe pre-fix: only Vector::size
    survived); and the helper's symbol collection — dead code until
    the caller fix reached it — swallowed the parameter '(' of
    single-symbol operators ('operator+' read as 'operator+()').
    The scanner scans back for the 'operator' ident now, and '(' may
    only OPEN a symbol (the call operator)."""
    from capybase.adapters.cpp_skeleton import extract_skeleton
    src = (
        "class Vector {\n"
        "public:\n"
        "    Vector operator+(const Vector& other);\n"
        "    bool operator==(const Vector& other);\n"
        "    bool operator<(const Vector& o);\n"
        "    int& operator[](int i);\n"
        "    void operator()(int x);\n"
        "    Vector operator<<(int n);\n"
        "    void* operator new(size_t s);\n"
        "    int size();\n"
        "};\n")
    fns = list(extract_skeleton(src).functions)
    assert "Vector::operator+(const Vector & other)" in fns
    assert "Vector::operator==(const Vector & other)" in fns
    assert "Vector::operator<(const Vector & o)" in fns
    assert "Vector::operator[](int i)" in fns
    assert "Vector::operator()()" in fns          # the call operator
    assert "Vector::operator<<(int n)" in fns
    assert "Vector::operator new(size_t s)" in fns
    assert "Vector::size()" in fns                # the plain member
    # no 'operator+('-shaped over-collection remains
    assert not any("(" in fn.split("(")[0] for fn in fns)


def test_rr23_26_namespaced_extern_c_is_transparent():
    """RR23-26 (fails pre-fix): the extern "C" detector required
    namespace_depth == 0 — a linkage block inside a namespace (the
    common polyglot-library idiom: ClickHouse, PyTorch, Chromium)
    fell into the regular-brace leg, its contents read as opaque
    body, and the skeleton lost every declaration it held (probe
    pre-fix: a namespaced extern "C" block extracted ZERO
    functions; nested namespaces lost the whole block including
    siblings after it). Linkage blocks are transparent at ANY
    namespace depth; regular function bodies inside namespaces
    stay opaque (control)."""
    code = """
namespace mylib {
    extern "C" {
        int compute_hash(const char* data, int len);
        void initialize_subsystem(int flags);
    }
}
"""
    fns = extract_skeleton(code).functions
    assert len(fns) == 2                      # pre-fix: 0
    assert "compute_hash" in fns[0] and "initialize_subsystem" in fns[1]

    # nested namespaces: the block is transparent AND the parser
    # re-syncs (top-level content after the namespaces survives)
    nested = """
namespace outer {
namespace inner {
    extern "C" {
        int nested_fn(int x);
    }
}
}
int top_level(int y);
"""
    fns2 = extract_skeleton(nested).functions
    assert len(fns2) == 2                     # pre-fix: only top_level
    assert "nested_fn" in fns2[0] and "top_level" in fns2[1]

    # controls: top-level extern unchanged; namespace function
    # BODIES stay opaque (transparency is for linkage blocks only)
    top = extract_skeleton(
        'extern "C" {\n    int plain_c_fn(int z);\n}\n').functions
    assert len(top) == 1 and "plain_c_fn" in top[0]
    body = extract_skeleton("""
namespace n {
    int with_body(int a) {
        return a + 1;
    }
}
""").functions
    assert body == ["with_body(int a)"]


def test_two_linkage_blocks_in_one_namespace():
    """A namespace holding TWO extern "C" blocks keeps BOTH blocks'
    declarations. The closer tested the counters in a fixed order
    (namespace_depth before extern_c_depth) without recording WHICH
    transparent scope had opened, so the first block's ``}`` — taken for
    the namespace's — drained the namespace counter; the second block's
    open gate (extern_c_depth == 0) then failed, the block read as an
    opaque brace, and its declarations left the skeleton (probe pre-fix:
    the two-block namespace yielded one function, the one-block form two)."""
    two = """
namespace a {
    extern "C" {
        int g(int x);
    }
    extern "C" {
        int h(int y);
    }
}
"""
    fns = extract_skeleton(two).functions
    assert fns == ["g(int x)", "h(int y)"], fns

    # control: both declarations in ONE block keep extracting
    one = """
namespace a {
    extern "C" {
        int g(int x);
        int h(int y);
    }
}
"""
    assert extract_skeleton(one).functions == ["g(int x)", "h(int y)"]

    # control: two sequential top-level linkage blocks keep extracting
    seq = (
        'extern "C" {\n    int g(int x);\n}\n'
        'extern "C" {\n    int h(int y);\n}\n'
    )
    assert extract_skeleton(seq).functions == ["g(int x)", "h(int y)"]
