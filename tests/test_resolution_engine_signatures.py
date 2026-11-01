"""Pins for _extract_signatures' definition grammar.

The signature set feeds block-capture summarization, the classifier's
same-symbol overlap signal, and future_obligations' defined-symbol
check — a form the grammar misses is invisible to all three.
"""

from __future__ import annotations

from capybase.resolution_engine import _extract_signatures


def test_rr20_04_rust_qualifier_grammar():
    """RR20-04 leg 1 (fails pre-fix: every shape extracted NOTHING —
    the grammar tolerated bare `pub` only): async/const/unsafe fn
    qualifiers in any order/count, and pub(crate)/pub(super) visibility
    on fn/struct/enum/trait, now enter the signature set."""
    assert _extract_signatures("async fn poll_socket() {\n}\n") \
        == ["fn: poll_socket"]
    assert _extract_signatures("pub(crate) fn helper() {\n}\n") \
        == ["fn: helper"]
    assert _extract_signatures("pub const unsafe fn raw_ptr() {\n}\n") \
        == ["fn: raw_ptr"]
    assert _extract_signatures("pub(super) struct Config;\n") \
        == ["struct: Config"]
    assert _extract_signatures("pub(crate) enum Mode {\n}\n") \
        == ["enum: Mode"]
    assert _extract_signatures("pub(in crate::net) trait Socket {\n}\n") \
        == ["trait: Socket"]


def test_rr20_04_attribute_stacked_tests():
    """RR20-04 leg 2 (fails pre-fix: the test vanished ENTIRELY — the
    immediate-next-line probe hit the #[should_panic] attribute, and
    the plain loop then missed `async fn`): attribute stacks between
    the test attribute and the fn, with a qualified fn, keep the
    `test:` label (which outranks the plain fn label by order)."""
    src = ("#[tokio::test]\n#[should_panic]\n"
           "async fn test_database_connection() {\n}\n")
    assert _extract_signatures(src) == ["test: test_database_connection"]
    # a plain #[test] over an unqualified fn still works (the old shape)
    assert _extract_signatures("#[test]\nfn checks_out() {\n}\n") \
        == ["test: checks_out"]


def test_rr20_04_grammar_controls_unchanged():
    """Controls: the bare/pub forms, the python family, and
    non-definition lines behave exactly as before the grammar widened."""
    assert _extract_signatures("fn plain() {\n}\npub struct S;\n") \
        == ["fn: plain", "struct: S"]
    assert _extract_signatures("async def py_fn():\n    pass\nclass C:\n    pass\n") \
        == ["def: py_fn", "class: C"]
    # a mere CALL of a qualified fn is not a definition (anchor holds)
    assert _extract_signatures("    let x = poll_socket();\n") == []
