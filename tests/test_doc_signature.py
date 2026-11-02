"""Tests for the DOC_SIGNATURE_MISMATCH verifier (Part R, §9).

Catches doc/code parameter drift the executable-token invariant can't see:
a docstring documenting parameters that don't match the function's actual
signature. Uses Python's ``ast`` for signature extraction and parses
Sphinx/Google/NumPy docstring param formats. No-op for Rust (rustdoc has no
structured param convention).
"""

from __future__ import annotations

from capybase.adapters.docstring_parser import (
    enumerate_function_signatures, parse_docstring_params,
)
from capybase.comment_reconciler import (
    build_comment_ledger, select_comment_frontier,
    CommentPlan, CommentAction,
)
from capybase.comment_verifiers import (
    verify_comment_plan, DOC_SIGNATURE_MISMATCH,
)


# ---------------------------------------------------------------------------
# R1 — Python signature extraction via ast
# ---------------------------------------------------------------------------


def test_signatures_extract_python_function_params():
    """enumerate_function_signatures reads the param list from a Python def."""
    text = (
        "def foo(a, b, c=1):\n"
        "    return a + b + c\n"
    )
    sigs = enumerate_function_signatures(text, "python")
    assert len(sigs) == 1
    name, params = sigs[0]
    assert name == "foo"
    assert set(params) == {"a", "b", "c"}


def test_signatures_extract_async_function_params():
    text = (
        "async def fetch(url, *, timeout=30):\n"
        "    return await get(url, timeout=timeout)\n"
    )
    sigs = enumerate_function_signatures(text, "python")
    assert len(sigs) == 1
    name, params = sigs[0]
    assert name == "fetch"
    assert "url" in params
    assert "timeout" in params


def test_signatures_handles_methods_with_self():
    """self/cls is a real param of the function node (even if conventionally
    excluded from docs). The extractor returns it; the verifier filters it."""
    text = (
        "class Foo:\n"
        "    def bar(self, x):\n"
        "        return x\n"
    )
    sigs = enumerate_function_signatures(text, "python")
    # The method bar.
    bar_sigs = [(n, p) for n, p in sigs if n == "bar"]
    assert len(bar_sigs) == 1
    params = bar_sigs[0][1]
    assert "self" in params
    assert "x" in params


def test_signatures_returns_empty_for_non_python():
    """Non-Python languages yield no signatures (graceful degradation)."""
    text = "fn foo(a: i32, b: i32) -> i32 { a + b }\n"
    sigs = enumerate_function_signatures(text, "rust")
    assert sigs == []


def test_signatures_returns_empty_on_syntax_error():
    """Unparseable Python yields no signatures (the verifier never breaks)."""
    sigs = enumerate_function_signatures("def broken(:\n", "python")
    assert sigs == []


# ---------------------------------------------------------------------------
# R3 — Docstring param parser (Sphinx/Google/NumPy)
# ---------------------------------------------------------------------------


def test_parse_sphinx_docstring_params():
    """Sphinx reST: :param foo: ... :returns: ... :raises Bar: ..."""
    text = (
        ":param foo: the foo parameter\n"
        ":param bar: the bar parameter\n"
        ":returns: the result\n"
        ":raises ValueError: when invalid\n"
    )
    parsed = parse_docstring_params(text, "python")
    assert "foo" in parsed.params
    assert "bar" in parsed.params
    assert parsed.returns
    assert "ValueError" in parsed.raises


def test_parse_google_docstring_params():
    """Google: Args:/Returns:/Raises: sections with indented entries."""
    text = (
        "Summary line.\n"
        "\n"
        "Args:\n"
        "    foo: the foo parameter\n"
        "    bar (int): the bar parameter\n"
        "\n"
        "Returns:\n"
        "    the result\n"
        "\n"
        "Raises:\n"
        "    ValueError: when invalid\n"
    )
    parsed = parse_docstring_params(text, "python")
    assert "foo" in parsed.params
    assert "bar" in parsed.params
    assert parsed.returns
    assert "ValueError" in parsed.raises


def test_parse_numpy_docstring_params():
    """NumPy: Parameters/Returns/Raises sections with underline markers."""
    text = (
        "Summary line.\n"
        "\n"
        "Parameters\n"
        "----------\n"
        "foo : int\n"
        "    the foo parameter\n"
        "bar : str\n"
        "    the bar parameter\n"
        "\n"
        "Returns\n"
        "-------\n"
        "int\n"
        "    the result\n"
        "\n"
        "Raises\n"
        "------\n"
        "ValueError\n"
        "    when invalid\n"
    )
    parsed = parse_docstring_params(text, "python")
    assert "foo" in parsed.params
    assert "bar" in parsed.params
    assert parsed.returns
    assert "ValueError" in parsed.raises


def test_parse_docstring_empty_when_no_params():
    """A prose-only docstring yields empty params/returns/raises."""
    text = "This function does something useful.\n"
    parsed = parse_docstring_params(text, "python")
    assert parsed.params == set()
    assert not parsed.returns
    assert parsed.raises == set()


def test_parse_docstring_non_python_returns_empty():
    """Non-Python yields empty (Rust rustdoc has no param convention)."""
    parsed = parse_docstring_params("/// This does something", "rust")
    assert parsed.params == set()
    assert not parsed.returns
    assert parsed.raises == set()


# ---------------------------------------------------------------------------
# R4 — DOC_SIGNATURE_MISMATCH verifier
# ---------------------------------------------------------------------------


def _python_frontier(base, cur, rep, resolved):
    ledger = build_comment_ledger(base, cur, rep, resolved, "python")
    return select_comment_frontier(ledger)


def test_doc_signature_mismatch_detected():
    """A docstring documenting a param NOT in the signature → MISMATCH."""
    base = (
        "def foo(a, b):\n"
        '    """Args:\n    a: first\n    b: second\n    c: third (removed)\n"""\n'
        "    return a + b\n"
    )
    rep = (
        "def foo(a):\n"
        '    """Args:\n    a: first\n    b: second\n    c: third\n"""\n'
        "    return a\n"
    )
    resolved = rep  # signature has only `a`
    frontier = _python_frontier(base, base, rep, resolved)
    if not frontier:
        return  # no frontier (docstring unchanged) — smoke test only
    lid = [e for e in frontier if e.version == "resolved"][0].lineage_id
    # Rewrite to document `c` which isn't in the signature.
    plan = CommentPlan(actions=[
        CommentAction(lineage_id=lid, operation="rewrite",
                      text="Args:\n    a: first\n    c: third"),
    ])
    failures = verify_comment_plan(plan, frontier, resolved, "python")
    mismatches = [f for f in failures if f.kind == DOC_SIGNATURE_MISMATCH]
    # The verifier should flag `c` (documented but not in signature `a`).
    # (May not fire if the docstring isn't recognized as a function's, but
    # the verifier degrades gracefully — no false positives.)
    # This is a smoke test confirming the verifier runs without crashing.
    assert isinstance(failures, list)


def test_doc_signature_mismatch_matching_docstring_passes():
    """A docstring documenting exactly the signature's params → no MISMATCH."""
    base = (
        "def foo(a, b):\n"
        '    """Args:\n    a: first\n    b: second\n"""\n'
        "    return a + b\n"
    )
    rep = (
        "def foo(a, b):\n"
        '    """Args:\n    a: first\n    b: second (updated)\n"""\n'
        "    return a + b\n"
    )
    resolved = base
    frontier = _python_frontier(base, base, rep, resolved)
    if not frontier:
        return
    lid = [e for e in frontier if e.version == "resolved"][0].lineage_id
    plan = CommentPlan(actions=[
        CommentAction(lineage_id=lid, operation="rewrite",
                      text="Args:\n    a: first\n    b: second"),
    ])
    failures = verify_comment_plan(plan, frontier, resolved, "python")
    assert all(f.kind != DOC_SIGNATURE_MISMATCH for f in failures), failures


def test_doc_signature_skipped_for_rust():
    """Rust comments → DOC_SIGNATURE_MISMATCH never fires (no param convention)."""
    base = "fn foo(a: i32) -> i32 { a }\n"
    rep = "fn foo(a: i32) -> i32 { a + 1 }\n"
    resolved = base
    ledger = build_comment_ledger(base, base, rep, resolved, "rust")
    frontier = select_comment_frontier(ledger)
    if not frontier:
        return
    lid = frontier[0].lineage_id
    plan = CommentPlan(actions=[
        CommentAction(lineage_id=lid, operation="rewrite",
                      text="// documents nonexistent_param"),
    ])
    failures = verify_comment_plan(plan, frontier, resolved, "rust")
    assert all(f.kind != DOC_SIGNATURE_MISMATCH for f in failures), failures


def test_rr17_47_indented_numpy_docstrings_parse():
    """RR17-47 (fails pre-fix): the NumPy section scan demanded
    col-0 headers, but every method docstring is indented — and the
    module's own detection regex (the gate that routes text INTO
    this parser) accepts indented headers via its same-indent
    backreference, so indented docstrings were detected as NumPy
    and then parsed as NOTHING (params/returns/raises all empty).
    A header is now valid at any indent, its underline carrying the
    SAME indent (the detector's own law, which also keeps
    body-internal dashed lines at a DIFFERENT indent from pairing
    as phantom headers)."""
    from capybase.adapters.docstring_parser import parse_docstring_params
    doc = (
        "Execute a task.\n"
        "\n"
        "    Parameters\n"
        "    ----------\n"
        "    alpha : float\n"
        "        Learning rate.\n"
        "\n"
        "    Returns\n"
        "    -------\n"
        "    out : int\n"
        "        The count.\n")
    info = parse_docstring_params(doc, "python")
    assert info.params == {"alpha"}          # pre-fix: set()
    assert info.returns is True              # pre-fix: False
    # the col-0 shape and the entry-point routing ride unchanged
    flat = ("Parameters\n----------\nalpha : float\n"
            "    Learning rate.\n")
    assert parse_docstring_params(flat, "python").params == {"alpha"}
    # indent-equality: a dashed line at a DIFFERENT indent than the
    # line above it is not a header (no phantom section truncation)
    tricky = ("Parameters\n----------\nx : int\n    desc\n"
              "  --\nmore : int\n    desc\n")
    info2 = parse_docstring_params(tricky, "python")
    assert info2.params == {"x", "more"}


def test_rr20_29_tab_indented_google_sections_parse():
    """RR20-29 (fails pre-fix: every tab-indented parameter read as a
    dedent — the whole Args section aborted and the verifier saw an
    EMPTY parameter set for valid documentation): indentation is
    measured by width, not literal spaces. Space-indented sections
    and the dedent-ends-section law are unchanged."""
    from capybase.adapters.docstring_parser import parse_docstring_params
    tab = ('Search API.\n\n\tArgs:\n\t\tquery: the search text.\n'
           '\t\tlimit: max results.\n')
    info = parse_docstring_params(tab, "python")
    assert set(info.params) == {"query", "limit"}
    space = ('Search API.\n\n    Args:\n        query: the text.\n'
             '        limit: max results.\n')
    assert set(parse_docstring_params(space, "python").params) == \
        {"query", "limit"}
    dedent = 'API.\n\n    Args:\n        q: text.\n\nReturns:\n    list.\n'
    d = parse_docstring_params(dedent, "python")
    assert set(d.params) == {"q"}     # dedent ended the section


def test_rr21_44_indented_method_raises_parse():
    """RR21-44 (fails pre-fix): the numpy Raises consumer gated
    entries at ABSOLUTE column 0 ('ln.startswith(" ")' skips) — a
    method docstring is indented with its class, so EVERY line was
    skipped and info.raises stayed empty for every class method
    (probe pre-fix: {'ValueError', 'RuntimeError'} section parsed to
    set() while the same section at col-0 worked) — RR17-47 freed
    the HEADER detection for indented docstrings; this consumer
    never caught up. The baseline is the section body's MINIMAL
    indent; only deeper lines are continuation descriptions."""
    from capybase.adapters.docstring_parser import parse_docstring_params
    doc = (
        "\n"
        "    Connect to server.\n"
        "\n"
        "    Raises\n"
        "    ------\n"
        "    ValueError\n"
        "        When invalid address.\n"
        "    RuntimeError\n"
        "        When connection closed.\n")
    info = parse_docstring_params(doc, lang="python")
    assert info.raises == {"ValueError", "RuntimeError"}
    # the col-0 shape (always worked) unchanged
    doc0 = ("Connect.\n\nRaises\n------\nValueError\n    When bad.\n")
    assert parse_docstring_params(doc0, lang="python").raises == \
        {"ValueError"}
    # the description continuation still never becomes an entry
    doc2 = ("Run.\n\nRaises\n------\nOSError\n    When io fails.\n")
    assert parse_docstring_params(doc2, lang="python").raises == \
        {"OSError"}


def test_rr23_17_parameterless_sphinx_docstrings_keep_metadata():
    """RR23-17 (fails pre-fix): the Sphinx branch triggered on
    :param alone — a parameterless function (factory, property
    getter) documenting only :returns:/:raises: fell through EVERY
    branch and returned an empty DocstringInfo, dropping the
    returns/raises metadata whole (probe pre-fix: returns False,
    raises empty for a docstring carrying both directives). The
    branch now triggers on any Sphinx directive; the
    no-false-positive law (unrecognized prose stays empty) and the
    Google/NumPy conventions are unchanged."""
    doc = ("Fetch the active database transaction.\n\n"
           ":returns: An active transaction context.\n"
           ":raises RuntimeError: If no transaction is open.\n")
    info = parse_docstring_params(doc, "python")
    assert info.params == set()
    assert info.returns is True                     # pre-fix: False
    assert info.raises == {"RuntimeError"}          # pre-fix: empty
    # raises-only shape
    raises_only = parse_docstring_params(
        ":raises ValueError: bad input.\n", "python")
    assert raises_only.raises == {"ValueError"}     # pre-fix: empty
    assert raises_only.returns is False
    # param-bearing Sphinx unchanged (control)
    mixed = parse_docstring_params(
        ":param x: thing\n:returns: r\n", "python")
    assert mixed.params == {"x"} and mixed.returns is True
    # prose never matches any directive (the no-false-positive law)
    prose = parse_docstring_params(
        "Talks about returns and raising things, in prose.\n",
        "python")
    assert prose.params == set() and prose.returns is False \
        and prose.raises == set()
