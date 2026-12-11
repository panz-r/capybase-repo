"""An insert extracted from an empty base must carry an empty anchor.

_extract_edit_pattern stores _token_category(anchor_tok) beside the
empty anchor token, and _token_category("") answers "WS" — so the
instantiate step saw anchor_seq ["WS"] instead of an empty one and its
documented empty-anchor skip never fired: the degenerate op anchored on
the sibling's first whitespace token and the splice went out (the fast
verify usually declines it — a probe spent). Synthetic donor/sibling
shapes; no real project's text.
"""

from __future__ import annotations

from capybase.edit_patterns import (
    _extract_edit_pattern,
    _instantiate_pattern,
)


def test_empty_base_insert_stores_an_empty_anchor_category():
    # base tokenizes to nothing; the resolved side inserts "{}"
    pat = _extract_edit_pattern("", "{}")
    assert pat is not None and len(pat) == 1
    base_cats, repl_cats, base_raw, op_type = pat[0]
    assert op_type == "insert"
    assert base_raw == ""
    # an empty anchor carries an empty category — not "WS"
    assert base_cats == ""


def test_empty_anchor_op_is_skipped_at_instantiation():
    pat = _extract_edit_pattern("", "{}")
    # a sibling base with a whitespace token must NOT take the splice:
    # the instantiate step's empty-anchor skip fires
    assert _instantiate_pattern(" x", pat) is None
    assert _instantiate_pattern("a b", pat) is None
