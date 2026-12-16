"""Tests for the pluggable language-adapter registry (#5).

The adapter gives language-specific behavior (comment syntax, source extension,
definition patterns, grammar, brace-delimited containers) a single home. These
cover the registry + the two built-in adapters + the NullAdapter fallback, and
that the three formerly-duplicated comment-syntax call sites (verification,
consensus, context_builder) now agree through the adapter.
"""

from __future__ import annotations

from capybase.adapters.language import (
    LanguageAdapterRegistry,
    NullAdapter,
    PythonAdapter,
    RustAdapter,
    adapter_for,
    registry,
)


# ---------------------------------------------------------------------------
# Registry + built-in adapters
# ---------------------------------------------------------------------------


def test_registry_has_python_and_rust():
    assert "python" in registry().supported
    assert "rust" in registry().supported


def test_adapter_for_returns_the_right_adapter():
    assert isinstance(adapter_for("python"), PythonAdapter)
    assert isinstance(adapter_for("rust"), RustAdapter)


def test_adapter_for_unknown_returns_null():
    """Unknown / None languages get the NullAdapter (safe defaults), not None.

    Fix #12 changed this: Go (and the other parser-supported brace languages)
    now have real adapters. Use a genuinely-unrecognized language to exercise
    the NullAdapter fallback."""
    assert isinstance(adapter_for("cobol"), NullAdapter)
    assert isinstance(adapter_for(None), NullAdapter)


def test_python_adapter_shape():
    py = adapter_for("python")
    assert py.comment_prefix == "#"
    assert py.comment_line_prefixes == ("#",)
    assert py.source_extension == ".py"
    assert py.container_has_braces is False
    assert "def {name}" in py.definition_patterns()
    assert "class {name}" in py.definition_patterns()


def test_rust_adapter_shape():
    rust = adapter_for("rust")
    assert rust.comment_prefix == "//"
    # NOTE: ``*`` is intentionally excluded — it matched pointer dereferences
    # (``*p = 5;``) as comment continuation lines. See test_r39_star_prefix_*.
    assert rust.comment_line_prefixes == ("//", "/*", "*/")
    assert rust.source_extension == ".rs"
    assert rust.container_has_braces is True
    assert "fn {name}" in rust.definition_patterns()
    assert "struct {name}" in rust.definition_patterns()


def test_null_adapter_safe_defaults():
    null = adapter_for("text")
    assert null.comment_prefix == "#"
    assert null.definition_patterns() == ()
    assert null.source_extension == ""
    assert null.container_has_braces is False
    assert null.tree_sitter_language() is None


def test_tree_sitter_language_returns_none_after_migration():
    """tree-sitter is deprecated; the abstract parser is the sole backend.

    The method is retained on the Protocol for API compatibility but always
    returns None — no grammar loading, no optional dependency."""
    py = adapter_for("python")
    assert py.tree_sitter_language() is None
    rs = adapter_for("rust")
    assert rs.tree_sitter_language() is None


# ---------------------------------------------------------------------------
# Registration: adding a language is a new adapter, not verifier edits
# ---------------------------------------------------------------------------


def test_register_adds_a_new_language():
    """The registry extension point: a new adapter registers without touching
    the verifier/orchestrator (the #5 win)."""

    # A minimal stand-alone adapter (not inheriting _BaseAdapter) to prove the
    # registry accepts any object conforming to the protocol.
    class GoAdapter:
        name = "go"
        comment_prefix = "//"
        comment_line_prefixes = ("//", "/*")
        source_extension = ".go"
        container_has_braces = True

        def definition_patterns(self):
            return ("func {name}", "type {name}")

        def tree_sitter_language(self):
            return None

    reg = LanguageAdapterRegistry()
    reg.register(GoAdapter())
    assert "go" in reg.supported
    got = reg.get("go")
    assert got.comment_prefix == "//"
    assert got.definition_patterns() == ("func {name}", "type {name}")
    assert got.container_has_braces is True
    # And an unregistered language still falls back to Null.
    assert isinstance(reg.get("python"), NullAdapter)


# ---------------------------------------------------------------------------
# The three formerly-duplicated comment-syntax sites now agree
# ---------------------------------------------------------------------------


def test_consensus_comment_line_uses_adapter():
    """consensus._is_comment_line delegates to the adapter (// for rust)."""
    from capybase.consensus import _is_comment_line
    assert _is_comment_line("# a comment", "python") is True
    assert _is_comment_line("// a comment", "rust") is True
    assert _is_comment_line("*/ end", "rust") is True  # block-comment close
    # A bare ``*``-led line is NOT a comment — it can be a pointer dereference
    # (``*p = 5;``). See test_r39_star_prefix_does_not_drop_rust_deref.
    assert _is_comment_line("* cont", "rust") is False
    assert _is_comment_line("x = 1", "python") is False


def test_context_builder_comment_uses_adapter():
    """context_builder._is_context_comment delegates to the adapter."""
    from capybase.context_builder import _is_context_comment
    assert _is_context_comment("# py", "python") is True
    assert _is_context_comment("*/ end", "rust") is True  # the superset prefix
    assert _is_context_comment("code = 1", "rust") is False


def test_verification_blank_markers_uses_adapter():
    """verification._blank_markers uses the adapter's comment prefix (// for rust
    so the blanked baseline parses; # for python)."""
    from capybase.verification import _blank_markers
    marked = "<<<<<<< H\nx\n=======\ny\n>>>>>>> b\n"
    py = _blank_markers(marked, "python")
    rust = _blank_markers(marked, "rust")
    assert "# conflict-marker" in py
    assert "// conflict-marker" in rust


# ---------------------------------------------------------------------------
# Fix #11 + #12 regression suite — consolidated language map and adapters for
# all parser-supported languages (not just python/rust).
# ---------------------------------------------------------------------------


def test_brace_languages_have_correct_comment_prefix():
    """Fix #12: every parser-supported brace language now has a real adapter
    with comment_prefix '//'. Before this, they all fell through to NullAdapter
    (comment_prefix '#') — wrong for every brace language, which uses '//'.
    That silently broke comment-line detection in consensus/context-building."""
    brace_langs = (
        "rust", "javascript", "typescript", "go", "java",
        "c", "cpp", "csharp", "kotlin", "swift", "scala", "dart",
    )
    for lang in brace_langs:
        a = adapter_for(lang)
        assert a.comment_prefix == "//", (
            f"{lang} comment_prefix is {a.comment_prefix!r}, expected '//'"
        )
        assert a.container_has_braces is True
        # Not the NullAdapter fallback.
        assert not isinstance(a, NullAdapter), f"{lang} fell through to NullAdapter"


def test_go_definition_patterns():
    """Fix #12: the Go adapter's definition patterns find Go declarations
    (func/type/var/const), enabling _find_definition_span symbol search."""
    go = adapter_for("go")
    assert "func {name}" in go.definition_patterns()
    assert "type {name}" in go.definition_patterns()
    assert go.source_extension == ".go"


def test_java_and_cpp_adapters_shape():
    """Fix #12: Java and C++ adapters carry their keyword-specific definition
    patterns (class/void for Java; class/template/void for C++)."""
    java = adapter_for("java")
    assert "class {name}" in java.definition_patterns()
    assert java.source_extension == ".java"
    cpp = adapter_for("cpp")
    assert "class {name}" in cpp.definition_patterns()
    assert cpp.source_extension == ".cpp"


def test_ruby_uses_the_dedicated_adapter():  # RR46-50: renamed — the
    # old name stated the REPEALED law while the body asserted the
    # current one (RR22-25's RubyAdapter)
    """Fix #12 regression guard, EVOLVED by RR22-25: Ruby is NOT in
    the brace-language set (it's Family B, indentation-delimited) —
    that law stands; the guard's own docstring said ruby support
    'would need its own adapter (comment_prefix #, no braces)', and
    RR22-25 delivered exactly that. The brace family must never pick
    it up; the dedicated RubyAdapter owns it."""
    assert not isinstance(adapter_for("ruby"), NullAdapter)
    assert not isinstance(adapter_for("ruby"), type(adapter_for("c")))


def test_language_map_single_source_of_truth():
    """Fix #11: the extractor's map and the parser's map are now the SAME object
    (language.EXTENSION_TO_LANGUAGE), so an extension added in one place is
    recognized everywhere — previously .cc/.kt/.swift were parser-known but
    extractor-unknown, and .rb/.sh/.json were extractor-known but parser-unknown."""
    from capybase.adapters import abstract_parser as ap
    from capybase.adapters.language import EXTENSION_TO_LANGUAGE
    from capybase.conflict_extractor import detect_language

    assert ap._EXT_LANG is EXTENSION_TO_LANGUAGE  # same object
    # Extensions the old extractor map missed but the parser knew:
    assert detect_language("foo.cc") == "cpp"
    assert detect_language("foo.kt") == "kotlin"
    assert detect_language("foo.swift") == "swift"
    assert detect_language("foo.mjs") == "javascript"
    # Extensions the old parser map missed but the extractor knew:
    assert ap._EXT_LANG.get(".rb") == "ruby"
    assert ap._EXT_LANG.get(".toml") == "toml"


def test_all_brace_adapters_deprecated_tree_sitter():
    """Fix #12 regression guard: every newly-registered adapter inherits the
    deprecated tree_sitter_language → None (no grammar loading)."""
    for lang in ("go", "java", "cpp", "typescript", "kotlin"):
        assert adapter_for(lang).tree_sitter_language() is None


# ---------------------------------------------------------------------------
# Fourth-pass: alias languages (js/ts/jsx/tsx/c++/cs) must resolve to a real
# adapter, not NullAdapter. Latent today (extensions map to canonical names),
# but a caller passing the short form directly hit the wrong comment_prefix.
# ---------------------------------------------------------------------------


def test_alias_languages_get_real_adapter_not_null():
    """The 6 language aliases in ``_LANG_FAMILY`` (js, ts, jsx, tsx, c++, cs)
    fell through to NullAdapter (comment_prefix '#', empty definition
    patterns) because the registry only iterated canonical names. A caller
    passing the short form directly got wrong comment-line detection. After
    the fix each alias resolves to a brace-family adapter with comment_prefix
    '//' matching its canonical language."""
    for alias in ("js", "ts", "jsx", "tsx", "c++", "cs"):
        ad = adapter_for(alias)
        assert not isinstance(ad, NullAdapter), (
            f"alias {alias!r} must resolve to a real adapter, not NullAdapter"
        )
        assert ad.comment_prefix == "//", (
            f"alias {alias!r} must use '//' comments (brace language); "
            f"got comment_prefix={ad.comment_prefix!r}"
        )


def test_alias_adapter_matches_canonical_behavior():
    """An alias adapter must behave like its canonical language: same
    comment_prefix and (non-empty) definition patterns. ``js``↔``javascript``,
    ``c++``↔``cpp``, ``cs``↔``csharp``."""
    pairs = [("js", "javascript"), ("ts", "typescript"), ("c++", "cpp"), ("cs", "csharp")]
    for alias, canon in pairs:
        a = adapter_for(alias)
        c = adapter_for(canon)
        assert a.comment_prefix == c.comment_prefix, (
            f"{alias} comment_prefix {a.comment_prefix!r} != {canon} {c.comment_prefix!r}"
        )
        # RR47-17: the old compare was on the BOUND METHODS (degenerate
        # to instance identity through the registry singleton — probed
        # `a.definition_patterns is c.definition_patterns` True); the
        # blueprint was one pair of parens away: CALL them, compare the
        # returned lists, and assert the non-empty half too.
        assert a.definition_patterns() == c.definition_patterns(), (
            f"{alias} definition_patterns != {canon}"
        )
        assert a.definition_patterns(), f"{alias} patterns empty"


# --- H3 regression: multi-modifier method signatures ---


def test_h3_find_definition_span_java_multi_modifier():
    """Java/C#/C++ method signatures often stack modifiers before the name:
    ``public static void foo()``, ``protected abstract int compute()``. The
    definition patterns enumerate single-keyword prefixes (``void {name}``),
    so a modifier stack defeats the ``startswith`` match and the symbol is not
    found — silently breaking cross-file symbol resolution for the most common
    Java/C#/C++ signatures."""
    from capybase.adapters.structural import _find_definition_span
    # Java: public static void foo() — must find foo.
    src = "class C {\n    public static void foo() {\n        return;\n    }\n}\n"
    span = _find_definition_span(src, "foo", "java")
    assert span is not None, "Java 'public static void foo()' must be found"
    assert span[0] == 1, f"foo is on line 1; got span={span}"
    # C#: public static int Compute() — must find Compute.
    src_cs = "class C {\n    public static int Compute() { return 0; }\n}\n"
    span_cs = _find_definition_span(src_cs, "Compute", "csharp")
    assert span_cs is not None, "C# 'public static int Compute()' must be found"
    # C++: virtual void execute() — must find execute.
    src_cpp = "class C {\n    virtual void execute() { }\n}\n"
    span_cpp = _find_definition_span(src_cpp, "execute", "cpp")
    assert span_cpp is not None, "C++ 'virtual void execute()' must be found"
    # Regression: single-modifier signatures still work.
    src_simple = "class C {\n    void bar() { }\n}\n"
    assert _find_definition_span(src_simple, "bar", "java") is not None
    # Regression: non-matching name must NOT falsely match.
    assert _find_definition_span(src, "nonexistent", "java") is None


def test_rr_n27_scoped_type_colon_is_not_an_annotation():
    """RR-N-27: the annotation-colon finder matched ``::`` scope
    separators — ``std::string name;`` matched the ``std::string``
    token, the ``std`` candidate starved the last-identifier
    fallback (which handles scoped types correctly via its own
    ``::`` split), and searching ``std`` FALSE-POSITIVED the line
    as a definition of the path fragment. The discriminator pair,
    pre-fix exactly inverted."""
    from capybase.adapters.structural import _find_definition_span
    src = "class C {\n    std::string name;\n    int plain;\n};\n"
    assert _find_definition_span(src, "name", "cpp") is not None, (
        "the scoped-type field's NAME must be found via the fallback")
    assert _find_definition_span(src, "std", "cpp") is None, (
        "the path fragment is not a definition")
    assert _find_definition_span(src, "plain", "cpp") is not None, (
        "the unscoped regression shape still found")


def test_rr_n27_rust_annotation_still_wins_over_scoped_type():
    """Rust ``name: Type`` shapes keep the annotation branch: the
    annotation colon precedes the scoped type in token order, so
    even ``fmt: std::fmt::Formatter`` resolves the NAME (the
    scoped type never reaches the colon finder first)."""
    from capybase.adapters.structural import _find_definition_span
    src = "struct S {\n    count: u32,\n    fmt: std::fmt::Formatter,\n}\n"
    assert _find_definition_span(src, "count", "rust") is not None
    assert _find_definition_span(src, "fmt", "rust") is not None


def test_rr_n27_rust_use_line_is_never_a_definition():
    """The companion guard: with the ::-excluded predicate, a Rust
    ``use std::fmt;`` line would reach the last-identifier fallback
    and match searches for the imported module name — an import is
    never a definition (``use`` joins C++'s ``using`` in the
    statement keywords; pre-fix the line also false-positived for
    ``std`` via the colon fragment)."""
    from capybase.adapters.structural import _find_definition_span
    src = "use std::fmt;\nstruct S {\n    real: u32,\n}\n"
    assert _find_definition_span(src, "std", "rust") is None
    assert _find_definition_span(src, "fmt", "rust") is None
    assert _find_definition_span(src, "real", "rust") is not None


# --- H3 hardening: fallback must not false-positive on types/calls/Python ---


def test_h3_fallback_no_false_positive_on_param_type():
    """The stacked-modifier fallback must match the DEFINITION IDENTIFIER, not
    just any word on the line. A parameter type, return type, or throws-clause
    name must NOT be found as a definition."""
    from capybase.adapters.structural import _find_definition_span
    # StaticType is a parameter TYPE, not the def name (process is).
    src = "class C {\n    public void process(StaticType x) { }\n}\n"
    assert _find_definition_span(src, "StaticType", "java") is None, (
        "parameter type must not be matched as a definition"
    )
    # Logger is a RETURN TYPE, not the def name (getLogger is).
    src2 = "class C { public static Logger getLogger() { return null; } }\n"
    assert _find_definition_span(src2, "Logger", "java") is None, (
        "return type must not be matched as a definition"
    )
    # The actual def name still works.
    assert _find_definition_span(src, "process", "java") is not None


def test_h3_fallback_not_for_python():
    """The stacked-modifier fallback is for brace languages (Java/C#/C++).
    Python has no stacked modifiers, so it must NOT fire — ``async def foo()``
    is handled by the exact-prefix ``def {name}`` match (async is stripped by
    the parser, and the pattern matches ``def foo``)."""
    from capybase.adapters.structural import _find_definition_span
    # A call named 'foo' after a 'static' token — must NOT match for Python.
    src = "def bar():\n    static = foo()\n"
    assert _find_definition_span(src, "foo", "python") is None, (
        "fallback must not fire for Python (no stacked modifiers)"
    )
    # async def still works via the exact-prefix path.
    src2 = "async def greet():\n    pass\n"
    assert _find_definition_span(src2, "greet", "python") is not None, (
        "async def must be found via the prefix match"
    )


# --- Finding 3 (round 7): H3 hardening regressed typed-field detection ---


def test_r7_h3_typed_field_detection_java_csharp():
    """The H3 hardening's type/field branch stopped AT the type keyword
    (Java patterns only enumerate ``void`` as a type, so ``int`` ended the
    modifier-strip loop) — typed fields/properties like ``private final int
    count`` regressed to false negatives. The old word-search found them.

    A field's name is the LAST identifier before ``=`` / ``;`` / ``{``, not the
    first after the modifier run (which is the type)."""
    from capybase.adapters.structural import _find_definition_span
    cases = [
        ("class C {\n    private final int count = 0;\n}\n", "count", "java"),
        ("class C {\n    public int Count { get; set; }\n}\n", "Count", "csharp"),
        ("class C {\n    String name;\n}\n", "name", "java"),
        ("class C {\n    protected List<Item> items;\n}\n", "items", "csharp"),
    ]
    for src, name, lang in cases:
        span = _find_definition_span(src, name, lang)
        assert span is not None, f"{lang} field/property {name!r} must be found"
    # Negative: a parameter TYPE must still NOT match (the hardening's purpose).
    assert _find_definition_span("class C {\n    public void process(StaticType x) { }\n}\n", "StaticType", "java") is None


# --- B-5 (round 8): H3 gate misses lowercase-primitive fields ---


def test_r8_h3_lowercase_primitive_field():
    r"""A bare primitive-type field (``int count;``, ``long total;``, ``double
    pi;``) has no modifier prefix and a lowercase type — neither in
    decl_keywords nor Capitalized — so the H3 fallback gate rejected it. This
    is the single most common Java/C# field shape. Broaden the gate so the
    type/field branch fires when the line has the ``Type name`` shape (>=2
    identifier tokens before the terminator)."""
    from capybase.adapters.structural import _find_definition_span
    cases = [
        ("class C {\n    int count = 0;\n}\n", "count", "java"),
        ("class C {\n    long total;\n}\n", "total", "java"),
        ("class C {\n    double pi = 3.14;\n}\n", "pi", "csharp"),
        ("class C {\n    boolean flag;\n}\n", "flag", "java"),
    ]
    for src, name, lang in cases:
        span = _find_definition_span(src, name, lang)
        assert span is not None, f"{lang} primitive field {name!r} must be found"
    # False positives still rejected.
    assert _find_definition_span("class C {\n    public void process(StaticType x) { }\n}\n", "StaticType", "java") is None
    assert _find_definition_span("def bar():\n    static = foo()\n", "foo", "python") is None


# --- B-5 hardening (round 9): reject comments + statements ---


def test_r9_h3_no_false_positive_on_comment_or_statement():
    r"""The H3 fallback gate (broadened in round 8 to ``ident_count >= 2``)
    over-matched: a comment line, a ``return X;``, a ``throw new X();``, a
    ``new X();`` all have >= 2 identifier tokens and falsely matched as
    definitions. The gate must reject comment markers and statement keywords."""
    from capybase.adapters.structural import _find_definition_span
    # Comment line mentioning the name BEFORE the real def.
    src = "class C {\n    // remember to update the bar\n    void bar() {}\n}\n"
    span = _find_definition_span(src, "bar", "java")
    # RR46-49: the `is None` leg deleted — a total-rejection outcome
    # passed on the ONLY seat pinning "a def after a comment is still
    # found" (the round-33 F1 regression class); the def IS at line 2
    assert span is not None and span[0] == 2, (
        f"comment line must not match before the real def; got {span}"
    )
    # Statement-keyword lines.
    for label, src, name in [
        ("return", "    return result;", "result"),
        ("throw new", "    throw new Exception();", "Exception"),
        ("new call", "    new Foo();", "Foo"),
        ("assert", "    assert condition;", "condition"),
    ]:
        span = _find_definition_span(src, name, "java")
        assert span is None, f"{label} statement must not match as a definition; got {span}"
    # True positives still work (the gate's purpose).
    assert _find_definition_span("class C {\n    int count = 0;\n}\n", "count", "java") is not None
    assert _find_definition_span("class C {\n    public static void foo() {}\n}\n", "foo", "java") is not None


# --- Finding 2 (round 14): exact-prefix false positives ---


def test_r14_find_definition_span_no_false_positive_prefix():
    r"""The exact-prefix path in _find_definition_span returns immediately on
    startswith(pat) without validating that {name} is the actual definition
    identifier. Two false-positive modes:
    - a return type matching a modifier pattern (public Bar getBar() — Bar is
      the return type, not the def name);
    - a prefix of a longer name (fn compute_other matches search for compute).
    Add a word-boundary check after the prefix match."""
    from capybase.adapters.structural import _find_definition_span
    # Return-type false positive (single-modifier pattern match).
    src = "class C {\n    public Bar getBar() { return new Bar(); }\n}\n"
    assert _find_definition_span(src, "Bar", "java") is None, (
        "return type must not match as a definition (public Bar is a prefix pattern)"
    )
    # Prefix-of-longer-name false positive.
    src2 = "fn compute_other() -> i32 { 2 }\n"
    assert _find_definition_span(src2, "compute", "rust") is None, (
        "prefix of a longer name must not match (fn compute_other != fn compute)"
    )
    # True positives still work.
    assert _find_definition_span("fn compute() -> i32 { 2 }\n", "compute", "rust") is not None
    assert _find_definition_span("class C {\n    public Bar getBar() { }\n}\n", "getBar", "java") is not None


def test_r32_find_definition_span_ignores_string_literals():
    """B-1 (HIGH): a name appearing ONLY inside a string literal was reported as
    a definition (the scan has no string-awareness), producing phantom definitions
    that corrupt cross-file symbol resolution."""
    from capybase.adapters.structural import _find_definition_span
    src = 'fn main() {\n    let s = "fn foo() { not real }";\n    println!("{}", s);\n}\n'
    assert _find_definition_span(src, "foo", "rust") is None, (
        "definition inside a string literal must be ignored"
    )
    # Java/C++ string form.
    src2 = 'class C {\n    String s = "void foo() {}";\n}\n'
    assert _find_definition_span(src2, "foo", "java") is None, (
        "definition inside a Java string literal must be ignored"
    )
    # Python string form.
    src3 = 'x = "def foo(): return 1"\n'
    assert _find_definition_span(src3, "foo", "python") is None, (
        "definition inside a Python string literal must be ignored"
    )


def test_r33_find_definition_span_not_over_rejected_by_body_strings():
    """F1 (HIGH, round-32 regression): the _line_content_is_string guard was too
    broad — it rejected ANY line with a quote before a decl keyword, silently
    missing real one-liner definitions whose body string contains common words
    like 'function', 'void', 'class'. Now uses string-blanking (not a heuristic)."""
    from capybase.adapters.structural import _find_definition_span
    # Real definitions whose body contains strings with decl-like words.
    assert _find_definition_span('def msg(): return "Error in function bar"', "msg", "python") is not None
    assert _find_definition_span('fn foo() -> &str { "hello fn bar()" }', "foo", "rust") is not None
    assert _find_definition_span('public String foo() { return "void bar"; }', "foo", "java") is not None


def test_r33_referenced_symbols_ignores_string_literals():
    """F4 (MEDIUM): referenced_symbols extracted identifiers from inside string
    literals, polluting the dependency-drop check. Now blanks strings first."""
    from capybase.adapters.structural import referenced_symbols
    refs = referenced_symbols('msg = "def foo(): return bar"', "python")
    assert "foo" not in refs, f"identifier inside string extracted; got {refs}"
    assert "bar" not in refs, f"identifier inside string extracted; got {refs}"
    # Real code references must survive.
    refs2 = referenced_symbols("x = compute(real_thing)", "python")
    assert "compute" in refs2
    assert "real_thing" in refs2


def test_r34_referenced_symbols_preserves_fstring_interpolation():
    """F2 (HIGH, round-33 regression): blanking string literals discarded f-string
    interpolation expressions (``f\"{foo()}\"``), silently dropping real runtime
    call references from the dependency set. Now preserves ``{...}`` regions."""
    from capybase.adapters.structural import referenced_symbols
    refs = referenced_symbols('def caller():\n    return f"result={foo()}"\n', "python")
    assert "foo" in refs, f"f-string interpolation reference dropped; got {refs}"
    # The literal text 'result' must NOT be extracted.
    assert "result" not in refs, f"f-string literal text extracted; got {refs}"


def test_r34_relative_import_label_no_double_dot():
    """F4 (MEDIUM): ``from . import a`` produced a garbled label ``..a`` (the
    module ``.`` already ends with a dot). Must be ``.a``."""
    from capybase.adapters.abstract_parser import _extract_import_name
    assert _extract_import_name("from . import a") == ".a", (
        f"double-dot label; got {_extract_import_name('from . import a')!r}"
    )
    assert _extract_import_name("from . import a, b") == ".a, b"
    assert _extract_import_name("from .models import User") == ".models.User"


def test_r35_rust_raw_string_symbols_not_extracted():
    """F4 (MEDIUM): Rust raw strings (r#\"...\"#) with embedded quotes bypassed
    _STRING_LIT_RE blanking, leaking literal-text identifiers into the symbol
    reference set. Now uses the parser's char-scan blanker."""
    from capybase.adapters.structural import referenced_symbols
    src = 'fn caller() { let m = r#""SpuriousSym outside""#; real_call(); }'
    refs = referenced_symbols(src, "rust")
    assert "SpuriousSym" not in refs, f"raw-string content leaked; got {refs}"
    assert "outside" not in refs, f"raw-string content leaked; got {refs}"
    assert "real_call" in refs, f"real call reference lost; got {refs}"


def test_r35_fstring_escaped_braces_not_extracted():
    """F1 (MEDIUM): f-string escaped braces ``{{not_token}}`` are LITERAL text
    (Python emits one ``{``), not interpolation. The identifier must NOT leak."""
    from capybase.adapters.structural import referenced_symbols
    refs = referenced_symbols('x = f"literal {{not_interp_token}}"', "python")
    assert "not_interp_token" not in refs, f"escaped-brace text leaked; got {refs}"


def test_r36_triple_quoted_fstring_interpolation_preserved():
    """A-1 (HIGH, round-35 regression): the char-scan blanker didn't handle
    Python triple-quoted f-strings (\"\"\"...\"\"\"), dropping their interpolations.
    The hybrid regex blanker now handles them."""
    from capybase.adapters.structural import referenced_symbols
    refs = referenced_symbols('x = f"""{foo()}"""', "python")
    assert "foo" in refs, f"triple-quoted f-string interpolation dropped; got {refs}"
    # Multi-line variant
    refs2 = referenced_symbols('x = f"""\n    Hello {name}!\n    Count: {count}\n"""', "python")
    assert "name" in refs2 and "count" in refs2, f"multi-line f-string refs dropped; got {refs2}"


def test_r36_rust_raw_string_not_truncated_in_consensus():
    """A-2 (HIGH): a Rust raw string containing both embedded quotes and // was
    truncated by consensus.normalize's comment-stripping. The raw-string
    pre-blanking now prevents this."""
    from capybase.consensus import normalize
    result = normalize('let s = r#"contains " quote and // mark"#;', "rust")
    assert "// mark" in result, f"raw string truncated at inner //; got {result!r}"


def test_r37_multiline_raw_string_symbols_not_extracted():
    """F1 (HIGH): _RAW_STRING_RE was compiled without re.DOTALL, so multi-line
    raw strings leaked their content (identifiers extracted, // lines dropped
    as comments, false renames). Now handles multi-line raw strings."""
    from capybase.adapters.structural import referenced_symbols
    src = 'let s = r#"x " y\n// not a comment\nmore"#;'
    refs = referenced_symbols(src, "rust")
    assert "not" not in refs and "comment" not in refs and "more" not in refs, (
        f"multi-line raw string content leaked; got {refs}"
    )


def test_r37_fstring_prefix_word_boundary():
    """F2 (HIGH): _blank_text_strings detected f-string prefixes by checking
    only the char before the quote, with no word-boundary guard. Any identifier
    ending in 'f' (self, dict_of) triggered f-string interpolation preservation,
    leaking brace content as phantom symbols."""
    from capybase.adapters.structural import referenced_symbols
    # self"..." should NOT be treated as an f-string.
    refs = referenced_symbols('return self"{user}"', "python")
    assert "user" not in refs, f"identifier-ending-in-f leaked brace content; got {refs}"
    # A real f-string still works.
    refs2 = referenced_symbols('x = f"{real_call()}"', "python")
    assert "real_call" in refs2, f"real f-string interpolation lost; got {refs2}"


# ---------------------------------------------------------------------------
# Round 39 — symbol resolution: comments, rf-strings, definition span
# ---------------------------------------------------------------------------


def test_r39_referenced_symbols_ignores_comment_identifiers():
    """r39 (HIGH): referenced_symbols blanked string literals but NOT comments,
    so identifiers inside ``#``/``//``/``/* */`` comments were extracted as real
    references. A symbol dropped from code but mentioned only in a comment was
    then falsely reported as 'preserved' by the dependency-drop check (a false
    negative masking a real drop), and comment mentions inflated the per-commit
    'uses' set with false dependency edges."""
    from capybase.adapters.structural import referenced_symbols
    # Python line comment.
    assert referenced_symbols("# uses helper_function here", "python") == [], (
        f"comment identifiers extracted (py); got {referenced_symbols('# uses helper_function here', 'python')}"
    )
    # Brace-language line comment.
    refs = referenced_symbols("// uses helper_fn in body", "rust")
    assert "helper_fn" not in refs, f"comment identifiers extracted (rust); got {refs}"
    # Block comment.
    refs = referenced_symbols("/* calls compute(x) */", "rust")
    assert "compute" not in refs, f"block-comment identifiers extracted; got {refs}"
    # Real code references still survive.
    refs = referenced_symbols("x = compute(real_thing)  # note about helper", "python")
    assert "compute" in refs and "real_thing" in refs, f"real refs lost; got {refs}"
    assert "helper" not in refs and "note" not in refs, f"comment refs leaked; got {refs}"


def test_r39_rf_fstring_interpolation_preserved():
    """r39 (MEDIUM): ``rf"..."`` / ``Rf"..."`` / ``RF"..."`` (raw f-strings,
    common for regexes with interpolations) lost their interpolation — the
    f-string prefix detection checked the char before the quote, and for ``rf``
    the immediate preceding char is ``f`` (taken as a lone ``f`` prefix whose
    char-before is ``r``, an identifier → rejected). Now recognizes the 2-char
    ``rf``/``fr`` prefix so interpolation symbols survive."""
    from capybase.adapters.structural import referenced_symbols
    # rf"..." interpolation must survive.
    refs = referenced_symbols('x = rf"val {important_sym}"', "python")
    assert "important_sym" in refs, f"rf-string interpolation lost; got {refs}"
    # The 'rf' prefix token must NOT leak as a bogus reference.
    assert "rf" not in refs, f"rf prefix leaked as a reference; got {refs}"
    # Capital variants too.
    refs = referenced_symbols('x = Rf"val {cap_sym}"', "python")
    assert "cap_sym" in refs, f"Rf interpolation lost; got {refs}"
    # Plain f-string still works (regression).
    assert "ok" in referenced_symbols('x = f"{ok}"', "python")


def test_r39_find_definition_span_fallback_no_false_match_on_call():
    """r39 (MEDIUM): the brace-language fallback in _find_definition_span matched
    a later call on a single-line multi-statement (``let x = 1; random_call()``)
    as a 'definition' of random_call — the paren scan covered the whole line,
    not just the declaration part, and ``let`` wasn't a statement keyword. A
    call is not a definition; must return None."""
    from capybase.adapters.structural import _find_definition_span
    assert _find_definition_span("let x = 1; random_call()", "random_call", "rust") is None, (
        "fallback matched a call as a definition"
    )
    assert _find_definition_span("let a = 1; obj.method_nm()", "method_nm", "rust") is None
    # A genuine definition still matches (regression).
    assert _find_definition_span("fn real_fn() {", "real_fn", "rust") is not None


# ---------------------------------------------------------------------------
# Language catalog — single literal, derived views
# ---------------------------------------------------------------------------


def test_catalog_extension_map_matches_historical_literal():
    """The derived EXTENSION_TO_LANGUAGE must equal the hand-maintained literal
    it replaced — proves the catalog migration didn't drop or re-map an
    extension. If this fails, a LanguageSpec entry's ``extensions`` is wrong.
    The PHP entry left with the language's handling: a ``.php`` path names
    no language. ``.hxx`` joined C++ after the migration: it was a header
    to the catalog's predicate and no language's extension."""
    from capybase.adapters.language import EXTENSION_TO_LANGUAGE
    historical = {
        ".py": "python", ".rb": "ruby",
        ".rs": "rust", ".js": "javascript", ".mjs": "javascript",
        ".cjs": "javascript", ".jsx": "javascript", ".ts": "typescript",
        ".tsx": "typescript", ".go": "go", ".java": "java",
        ".c": "c", ".h": "c", ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp",
        ".hpp": "cpp", ".hh": "cpp", ".hxx": "cpp",
        ".cs": "csharp", ".kt": "kotlin",
        ".kts": "kotlin", ".swift": "swift", ".scala": "scala",
        ".dart": "dart", ".sh": "shell", ".bash": "shell",
        ".json": "json", ".yaml": "yaml", ".yml": "yaml", ".toml": "toml",
        ".md": "markdown",
    }
    assert EXTENSION_TO_LANGUAGE == historical


def test_catalog_alias_divergence_fixed():
    """Regression: ``rs`` and ``golang`` aliases were in string_lexer's
    Family-A set but NOT in abstract_parser's family map, so
    ``detect_family('rs')`` returned None while ``_lang_uses_slash_comments('rs')``
    returned True — the two predicates disagreed. The unified catalog derives
    both views from one literal, so they now agree for every alias."""
    from capybase.adapters import abstract_parser as ap
    from capybase.adapters import string_lexer as sl
    for alias in ("rs", "golang", "c++", "cs", "js", "ts", "jsx", "tsx"):
        family = ap.detect_family(alias)
        assert family == "A", f"detect_family({alias!r}) = {family!r}, expected 'A'"
        assert ap._lang_is_family_a(alias) is True
        assert sl._lang_uses_slash_comments(alias) is True


def test_catalog_invariants_no_collision():
    """The import-time invariant check rejects duplicate language_ids, alias
    collisions, and extension collisions. Re-run the build to confirm it
    succeeds on the current catalog (a malformed edit to _LANGUAGE_CATALOG
    would raise at build time, failing this test)."""
    from capybase.adapters.language import _DerivedViews, _LANGUAGE_CATALOG
    # Must not raise.
    views = _DerivedViews.build(_LANGUAGE_CATALOG)
    assert views.extension_to_language
    assert views.name_or_alias_to_family
    assert views.family_a_langs
    # Every family-A canonical name appears in the Family-A set.
    for spec in _LANGUAGE_CATALOG:
        if spec.family == "A":
            assert spec.language_id in views.family_a_langs


def test_catalog_alias_must_not_be_canonical_name():
    """An alias must not shadow another language's canonical id — that would
    make ``detect_family`` ambiguous. The build rejects this; confirm the
    current catalog is clean."""
    from capybase.adapters.language import _LANGUAGE_CATALOG
    canonical_ids = {s.language_id for s in _LANGUAGE_CATALOG}
    for spec in _LANGUAGE_CATALOG:
        for alias in spec.aliases:
            assert alias not in canonical_ids, (
                f"alias {alias!r} of {spec.language_id!r} collides with a "
                f"canonical language id"
            )


def test_rr18_57_registry_aliases_derive_from_the_catalog():
    """RR18-57 (fails pre-fix): _ALIASES was hand-maintained and
    drifted from the catalog exactly as the module header warns
    against — 'rs' and 'golang' were catalog aliases but not
    registry aliases, and adapter_for('rs') returned NullAdapter
    (comment_prefix '#', container_has_braces False) for a RUST
    unit: # comments blanked into rust sources, rustc rejecting
    the candidate. The derivation makes the drift class
    impossible: every catalog alias resolves."""
    from capybase.adapters.language import (
        _LANGUAGE_CATALOG, adapter_for,
    )
    for spec in _LANGUAGE_CATALOG:
        for alias in spec.aliases:
            a = adapter_for(alias)
            canon = adapter_for(spec.language_id)
            assert a.name == canon.name, (alias, a.name, canon.name)
            assert a.comment_prefix == canon.comment_prefix, alias
    # the two named victims, byte-explicit
    assert adapter_for("rs").name == "rust"
    assert adapter_for("rs").comment_prefix == "//"
    assert adapter_for("golang").name == "go"
    assert adapter_for("golang").container_has_braces is True


def test_rr22_25_ruby_has_a_family_b_adapter():
    """RR22-25 (fails pre-fix): Ruby is Family B (# comments, def...end
    blocks — not a brace language), so the brace-family registration
    loop never carried it and adapter_for('ruby') returned NullAdapter
    with NO definition patterns and NO comment-line knowledge — yet
    detect_language tags .rb units 'ruby' (probed), so comment
    filtering and symbol search were silently blind for Ruby
    conflicts."""
    from capybase.adapters.language import adapter_for, registry
    from capybase.conflict_extractor import detect_language
    assert detect_language("app/services/payment_service.rb") == "ruby"
    a = adapter_for("ruby")
    assert type(a).__name__ == "RubyAdapter"
    assert a.name == "ruby"
    assert a.comment_prefix == "#"
    assert a.comment_line_prefixes == ("#", "=begin")
    assert a.source_extension == ".rb"
    assert a.container_has_braces is False
    # the definition patterns format like every other adapter's
    formatted = [p.format(name="process_payment")
                 for p in a.definition_patterns()]
    assert formatted == [
        "def process_payment", "class process_payment",
        "module process_payment",
    ]
    assert "ruby" in registry().supported
    # control: a genuinely unknown language still gets the NullAdapter
    assert type(adapter_for("cobol")).__name__ == "NullAdapter"


def test_rr26_25_lookup_normalizes_case_space_and_the_py_alias():
    """RR26-25 (fails pre-fix): the registry's lookup was raw —
    "Python"/"RUST"/"C++"/" rust " missed the lowercase registrations
    and silently degraded to NullAdapter ('#' comments, no braces, NO
    definition patterns) for rust/cpp units, and python carried no
    "py" alias while every other multi-letter language had its short
    form (rs/golang/ts/c++/cs). The lookup normalizes (strip + lower)
    before both maps, registrations key canonically, and the extension
    map's keys fold case (both live callers lowercase their inputs —
    the map is its own authority now)."""
    from capybase.adapters.language import (
        EXTENSION_TO_LANGUAGE, RustAdapter, adapter_for,
    )

    # case/space/alias normalization lands the REAL adapters
    assert isinstance(adapter_for("Python").definition_patterns(), tuple)
    assert adapter_for("Python").definition_patterns() != ()
    assert isinstance(adapter_for("py"), type(adapter_for("python")))
    rust = adapter_for("RUST")
    assert isinstance(rust, RustAdapter)
    assert rust.comment_prefix == "//" and rust.container_has_braces
    assert adapter_for(" rust ").comment_prefix == "//"
    assert adapter_for("C++").comment_prefix == "//"
    assert adapter_for("c++").container_has_braces is True
    # unknown/None still degrade to Null (the fallback contract)
    from capybase.adapters.language import NullAdapter
    assert isinstance(adapter_for("klingon"), NullAdapter)
    assert isinstance(adapter_for(None), NullAdapter)
    # the extension map's keys are canonical lowercase
    assert ".PY" not in EXTENSION_TO_LANGUAGE
    assert EXTENSION_TO_LANGUAGE[".py"] == "python"
    assert all(k == k.strip().lower() for k in EXTENSION_TO_LANGUAGE)
    # the registry's registered names are canonical
    from capybase.adapters.language import registry
    assert all(n == n.strip().lower()
               for n in registry()._adapters)
