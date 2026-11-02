"""Tests for the C skeleton extractor and its prompt integration.

The skeleton extractor is a lightweight depth-tracking scanner that yields
top-level entity names (includes, macros, typedefs, structs, functions,
globals) without building a full parser. These tests cover:

- Core extraction (each entity kind)
- Masking (strings/comments don't fool the brace/paren counter)
- Macro robustness (function-like macros, line continuations)
- Safe degradation (X-macros, unbalanced braces)
- render() dedup + token budget truncation
- Prompt integration: the skeleton block appears for oversized C files only
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from capybase.adapters.c_skeleton import extract_skeleton  # noqa: E402


# ---------------------------------------------------------------------------
# Core extraction
# ---------------------------------------------------------------------------

def test_includes_and_basic_entities():
    src = """\
#include <stdio.h>
#include "sqliteInt.h"
#define SQLITE_OK 0
#define SQLITE_ERROR 1
typedef unsigned int u32;
int sqlite3BtreeOpen(const char *z, sqlite3 **pp);
int sqlite3Step(Vdbe *p) { return 0; }
int sqlite3_os_type;
"""
    sk = extract_skeleton(src)
    assert sk.includes == ["stdio.h", "sqliteInt.h"]
    assert sk.macros == ["SQLITE_OK", "SQLITE_ERROR"]
    assert sk.typedefs == ["u32"]
    # Function defined with a body is still captured by name.
    assert any(f.startswith("sqlite3BtreeOpen(") for f in sk.functions)
    assert any(f.startswith("sqlite3Step(") for f in sk.functions)
    assert "sqlite3_os_type" in sk.globals


def test_struct_union_enum_tags():
    src = """\
struct Btree { int x; };
union Tagged { int i; float f; };
enum Color { RED, GREEN, BLUE };
"""
    sk = extract_skeleton(src)
    assert "Btree" in sk.structs
    assert "Tagged" in sk.structs
    assert "Color" in sk.structs


def test_function_pointer_typedef_classified_as_typedef():
    """Function-pointer typedefs (typedef T (*name)(...);) must be classified
    as typedefs, not functions. The name is inside the (*name) group, which
    the scanner doesn't accumulate in the buffer — detect from raw tokens."""
    src = """\
typedef int (*compare_fn)(const void *, const void *);
typedef void (*callback_t)(int event, void *data);
typedef struct sqlite3 sqlite3;
"""
    sk = extract_skeleton(src)
    assert "compare_fn" in sk.typedefs, f"compare_fn missing; got {sk.typedefs}"
    assert "callback_t" in sk.typedefs, f"callback_t missing; got {sk.typedefs}"
    assert "sqlite3" in sk.typedefs
    # Must NOT be classified as functions.
    func_names = {f.split("(", 1)[0] for f in sk.functions}
    assert "compare_fn" not in func_names
    assert "callback_t" not in func_names


def test_function_like_macro_recorded():
    src = """\
#define MAX(a,b) ((a)>(b)?(a):(b))
#define UNUSED(x) (void)(x)
"""
    sk = extract_skeleton(src)
    # Function-like macros should keep the parens so the model sees they
    # take arguments.
    assert "MAX(...)" in sk.macros
    assert "UNUSED(...)" in sk.macros


# ---------------------------------------------------------------------------
# Masking & robustness
# ---------------------------------------------------------------------------

def test_strings_and_comments_dont_affect_brace_depth():
    src = """\
int f(void) {
    /* comment with } brace */
    char *s = "string with { brace } and ( paren )";
    int n = strlen(s);
    return n;
}
int g(void) { return 1; }
"""
    sk = extract_skeleton(src)
    # If the comment/string masking failed, the first } in the comment or
    # string would prematurely close f()'s body and g() would be swallowed
    # into f()'s body. Both must be captured.
    names = {f.split("(", 1)[0] for f in sk.functions}
    assert "f" in names
    assert "g" in names


def test_extern_c_block_does_not_swallow_declarations():
    """C headers wrap their API in `extern "C" { ... }` for C++ interop.
    The `{` opens a brace that would normally swallow ALL function declarations
    inside (the scanner enters brace_depth=1 and skips everything). The
    extractor must detect this pattern and skip the brace so declarations
    inside are scanned at depth 0."""
    src = '''\
#ifndef HEADER_H
#define HEADER_H

#ifdef __cplusplus
extern "C" {
#endif

int foo_init(const char *name);
void foo_cleanup(void);
extern struct Foo *foo_create(int type);

#ifdef __cplusplus
}
#endif

#endif
'''
    sk = extract_skeleton(src)
    # All three function declarations inside extern "C" must be captured.
    names = {f.split("(", 1)[0] for f in sk.functions}
    assert "foo_init" in names, f"foo_init missing; got: {names}"
    assert "foo_cleanup" in names, f"foo_cleanup missing; got: {names}"
    assert "foo_create" in names, f"foo_create missing; got: {names}"


def test_extern_c_does_not_break_normal_function_definitions():
    """A function definition (with body) after an extern "C" block should
    still be classified correctly — the extern-C brace skip must not
    desynchronize the depth tracker for subsequent real braces."""
    src = '''\
extern "C" {

int api_func(int x);

}

static int helper(int y) {
    return y + 1;
}
'''
    sk = extract_skeleton(src)
    names = {f.split("(", 1)[0] for f in sk.functions}
    assert "api_func" in names
    assert "helper" in names


def test_line_continuation_joined():
    src = """\
#define LONG_MACRO(x) \\
    do { \\
        (x) *= 2; \\
    } while (0)
int after_macro(void);
"""
    sk = extract_skeleton(src)
    assert "LONG_MACRO(...)" in sk.macros
    assert any(f.startswith("after_macro(") for f in sk.functions)


def test_x_macro_does_not_crash():
    # X-macros deliberately produce unbalanced-looking token streams. The
    # extractor must not crash and should still extract what it can.
    src = """\
#define X(a, b) a##_INIT = b,
struct Config {
    int X(A, 1)
    int X(B, 2)
    int X(C, 3)
};
#undef X
int main(void);
"""
    sk = extract_skeleton(src)
    # Must terminate without raising; main() should be caught.
    assert any(f.startswith("main(") for f in sk.functions)


def test_empty_file():
    sk = extract_skeleton("")
    assert sk.entity_count == 0
    assert sk.render() == ""


# ---------------------------------------------------------------------------
# render()
# ---------------------------------------------------------------------------

def test_render_dedup():
    src = """\
#include <stdio.h>
#include <stdio.h>
#include <stdio.h>
#define FOO 1
#define FOO 2
int a(void);
int a(int);
"""
    sk = extract_skeleton(src)
    out = sk.render(max_tokens=400)
    # stdio.h collapsed to a single occurrence.
    assert out.count("stdio.h") == 1
    # FOO collapsed to one macro entry.
    assert out.count("FOO") == 1
    # Two distinct a(...) signatures survive (dedup is on name-before-paren
    # but both are rendered because we keep the first occurrence — wait,
    # actually the dedup key is name-before-paren, so a(void) and a(int)
    # collapse. This is the intended behavior: we report a is defined, not
    # every signature. Assert exactly one a(...) line.
    assert out.count("a(") == 1


def test_render_truncates_at_token_budget():
    src = "\n".join(
        f"int func_{i}(void) {{ return {i}; }}" for i in range(200)
    )
    sk = extract_skeleton(src)
    out = sk.render(max_tokens=60)  # very tight budget
    # The functions line should hit the char ceiling and stop, then the
    # renderer should not add a Globals line (budget exhausted).
    assert "File skeleton" in out
    # Roughly bounded by the token budget (4 chars/token * 60 + some slack).
    assert len(out) < 60 * 4 + 80


# ---------------------------------------------------------------------------
# Prompt integration
# ---------------------------------------------------------------------------

def test_skeleton_appears_in_prompt_for_oversized_c_file():
    """When the base is oversized and the language is C, the prompt should
    include the file skeleton block."""
    from capybase.resolution_engine import _fit_to_budget

    # Build a ConflictUnit stand-in with the minimum attributes the
    # skeleton path touches. _fit_to_budget reads unit.language,
    # unit.original_worktree_text, unit.base.text, and
    # unit.structural_metadata.
    class _FakeBase:
        text = ""

    class _FakeUnit:
        language = "c"
        original_worktree_text = (
            "#include <stdio.h>\n"
            "#define SQLITE_OK 0\n"
            "int sqlite3BtreeOpen(const char *z, sqlite3 **pp);\n"
            "int sqlite3_os_type;\n"
        ) * 400  # well over _SIDES_MAX_CHARS
        base = _FakeBase()
        structural_metadata: dict = {}

    out = _fit_to_budget(
        budget=None,
        intro="",
        contract="",
        rules="",
        sides_text="",
        structural_anchor="",
        siblings_block="",
        deps="",
        few_shot="",
        primary_text="",
        unit=_FakeUnit(),  # type: ignore[arg-type]
    )
    # 11-tuple (S28-138 added the commit_intent slot): the skeleton block
    # is still last.
    assert len(out) == 11
    skeleton_block = out[-1]
    assert "File skeleton" in skeleton_block
    assert "SQLITE_OK" in skeleton_block
    assert "sqlite3BtreeOpen" in skeleton_block


def test_skeleton_absent_for_small_files():
    """Small files (under _SIDES_MAX_CHARS) should not trigger the skeleton
    even if the language is C."""
    from capybase.resolution_engine import _fit_to_budget

    class _FakeBase:
        text = ""

    class _FakeUnit:
        language = "c"
        original_worktree_text = "int main(void) { return 0; }\n"  # tiny
        base = _FakeBase()
        structural_metadata: dict = {}

    out = _fit_to_budget(
        budget=None,
        intro="",
        contract="",
        rules="",
        sides_text="",
        structural_anchor="",
        siblings_block="",
        deps="",
        few_shot="",
        primary_text="",
        unit=_FakeUnit(),  # type: ignore[arg-type]
    )
    skeleton_block = out[-1]
    assert skeleton_block == ""


def test_skeleton_absent_for_non_c_languages():
    """Python / Rust files should not trigger the C skeleton extractor."""
    from capybase.resolution_engine import _fit_to_budget

    class _FakeBase:
        text = ""

    class _FakeUnit:
        language = "python"
        original_worktree_text = "x = 1\n" * 5000
        base = _FakeBase()
        structural_metadata: dict = {}

    out = _fit_to_budget(
        budget=None,
        intro="",
        contract="",
        rules="",
        sides_text="",
        structural_anchor="",
        siblings_block="",
        deps="",
        few_shot="",
        primary_text="",
        unit=_FakeUnit(),  # type: ignore[arg-type]
    )
    assert out[-1] == ""


def test_fnptr_typedef_name_shared_helper_semantics():
    """The shared (*name) function-pointer scan (EXTEND-94 clone lift).
    Pins the subtle consume-on-match semantics: a found name consumes the
    declaration EVEN when already recorded (no simple-typedef fall-through),
    and a declaration without a fnptr group returns None (caller falls
    through to the alias path). Both C and C++ classify buffers route here."""
    from capybase.adapters.c_skeleton import _fnptr_typedef_name, _tokenize

    toks = _tokenize("typedef int (*cb_t)(int, char **);")
    # buf shape the classify buffers pass: (token, raw_index) tuples
    buf = [(t, i) for i, t in enumerate(toks)]
    assert _fnptr_typedef_name(toks, buf) == "cb_t"

    toks2 = _tokenize("typedef unsigned long size_t;")
    buf2 = [(t, i) for i, t in enumerate(toks2)]
    assert _fnptr_typedef_name(toks2, buf2) is None

    # Bare-token buffer entries (no raw indices) can't bound the scan range:
    # the original inline code's `else 0` collapses the window to a degenerate
    # range — preserved verbatim by the lift (no crash, no match). Real callers
    # always pass (token, raw_index) tuples.
    assert _fnptr_typedef_name(toks, list(toks)) is None
    assert _fnptr_typedef_name(toks, []) is None


# ---------------------------------------------------------------------------
# RR-N-37: the CRLF line-continuation stripper
# ---------------------------------------------------------------------------

_CRLF_MACRO = (
    "#define SAFE_BLOCK(x) \\\n"
    "    do { \\\n"
    "        (x) += 1; \\\n"
    "    } while (0)\n"
    "\n"
    "int later_fn(void) {\n"
    "    return 2;\n"
    "}\n"
)


def test_rr_n37_crlf_multiline_macro_does_not_wedge_depth():
    """RR-N-37: the continuation stripper's \\\n regex could not match
    CRLF's \\\r\\n — the multi-line macro's braces leaked into the
    top-level stream, brace_depth wedged > 0, and every declaration
    AFTER the macro silently vanished from the skeleton."""
    crlf = _CRLF_MACRO.replace("\n", "\r\n")
    sk = extract_skeleton(crlf)
    assert sk.functions == ["later_fn(void)"], sk.functions
    assert any("SAFE_BLOCK" in m for m in sk.macros)


def test_rr_n37_lf_regression_unchanged():
    """The identical file with LF endings — unchanged behavior (the
    stripper's original convention)."""
    sk = extract_skeleton(_CRLF_MACRO)
    assert sk.functions == ["later_fn(void)"], sk.functions
    assert any("SAFE_BLOCK" in m for m in sk.macros)


def test_rr_n37_bare_cr_convention():
    """The third newline convention (bare \\r) joins the same way."""
    cr = _CRLF_MACRO.replace("\n", "\r")
    sk = extract_skeleton(cr)
    assert sk.functions == ["later_fn(void)"], sk.functions


def test_rr14_30_forward_declarations_are_not_globals():
    """RR14-30 (fails pre-fix): the forward-declaration branch noted
    "don't record (too noisy)" but had NO return — the buffer fell
    through to the global-variable detector and every forward-
    declared TYPE TAG (struct epoll_event;, union semun;) was
    cataloged as a global variable, feeding the model false variable
    inventory. The return fires when the tag is the LAST identifier;
    a struct-typed global (struct config_t cfg;) still falls through
    and records cfg."""
    from capybase.adapters.c_skeleton import extract_skeleton
    code = ("struct epoll_event;\nunion semun;\nenum engine_state;\n"
            "int real_global;\nstruct config_t cfg;\nvoid fn() {}\n")
    sk = extract_skeleton(code)
    assert sk.globals == ["real_global", "cfg"]


def test_rr17_48_structs_and_functions_get_the_budget_first():
    """RR17-48 leg 2 (fails pre-fix): the Includes-first category
    order let a long include list eat the whole char budget — the
    renderer stopped at Includes and the prompt received zero
    struct/function information for the file it was resolving.
    The budget priority is now resolution-relevant-first:
    Structs/Enums, Functions, Types, Globals, then Macros/Includes.
    (Leg 1 — 'overload erasure' — is the pinned stance, not a
    defect: the skeleton reports a name EXISTS, its first-seen
    signature, per test_render_dedup's own law; the code comment
    that claimed the opposite is corrected.)"""
    src = "\n".join(
        f"#include <header{i:03d}.h>" for i in range(40))
    src += "\nstruct Config { int a; };\nvoid render(void);\n"
    sk = extract_skeleton(src)
    out = sk.render(max_tokens=120)   # the includes alone exceed this
    assert "render" in out            # the function survived
    assert "Config" in out            # the struct survived
    assert "header" not in out        # the includes took the remainder
    # the dedup stance rides unchanged (one name, first signature)
    sk2 = extract_skeleton(
        "int a(void);\nint a(int);\n")
    assert sk2.render(max_tokens=400).count("a(") == 1


def test_rr21_43_attribute_specifiers_never_become_functions():
    """RR21-43 (fails pre-fix): __attribute__ / __declspec are not
    keywords to the C scanner, so their parenthesized specifiers
    were recorded as FUNCTIONS and the 'return after first match'
    law dropped the REAL declaration that follows (probe pre-fix:
    'int __attribute__((noinline)) calculate_hash(const char *str);'
    yielded ['__attribute__((noinline))'] — calculate_hash erased).
    The specifiers join the control keywords and their paren groups
    count toward depth (the contents never rescan at depth 0)."""
    from capybase.adapters.c_skeleton import extract_skeleton
    out = extract_skeleton(
        "int __attribute__((noinline)) calculate_hash(const char *str);\n")
    assert list(out.functions) == ["calculate_hash(const char * str)"]
    out2 = extract_skeleton(
        'int __attribute__((visibility("default"))) export_func(void);\n')
    assert list(out2.functions) == ["export_func(void)"]
    out3 = extract_skeleton(
        "__declspec(dllexport) int lib_init(void);\n")
    assert list(out3.functions) == ["lib_init(void)"]
    # controls: the plain prototype and the control-keyword body
    assert list(extract_skeleton(
        "int plain_func(int a);\n").functions) == ["plain_func(int a)"]
    assert list(extract_skeleton(
        "void run(void) { if (x) return; }\n").functions) == ["run(void)"]


def test_rr24_79_initializer_and_typedef_struct_classification():
    """RR24-79 (fails pre-fix on all three legs): (1) a typedef
    struct's '{' terminator made the simple-alias extraction append
    the struct TAG to typedefs ('Foo' beside the alias 'Bar'); (2)
    a struct-typed global with a brace initializer
    (struct ops my_ops = {…}) recorded 'ops' as a struct DEFINITION
    and dropped the variable; (3) a global initialized by a call
    (int g_val = init_val(42);) recorded the CALLEE as a function
    and dropped the variable. An '=' before the terminator means
    initializer: the declared name (last ident before '=') is the
    global; the tag belongs to structs only."""
    from capybase.adapters.c_skeleton import extract_skeleton

    sk = extract_skeleton(
        "typedef struct Foo { int a; } Bar;\n"
        "static const struct ops my_ops = { .a = 1 };\n"
        "int g_val = init_val(42);\n"
        "struct real { int b; };\n"
        "int plain_fn(int x) { return x; }\n")
    assert sk.typedefs == ["Bar"]            # the tag no longer pollutes
    assert sk.structs == ["Foo", "real"]     # 'ops' is not a definition
    assert "my_ops" in sk.globals and "g_val" in sk.globals
    assert "init_val" not in sk.functions
    assert sk.functions == ["plain_fn(int x)"]
