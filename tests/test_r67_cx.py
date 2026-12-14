"""Pins for the round-67 review fixes owned by batch r67-cx.

One pin per card whose behaviour is observable; cards whose behaviour
tag is "none" are fixed by source inspection and carry no pin.
"""

from __future__ import annotations


def test_is_header_path_folds_the_suffix_case():
    """The extension law folds case where the catalog owns it — the map
    lowercases every key when it is built, so detect_language reads
    ``src/Foo.H`` as a C header — but the header predicate re-spelled
    the suffix test without the fold: ``Foo.H`` was a declaration home
    to the language map and a call site to the repair strategy."""
    from capybase.adapters.language import is_header_path
    from capybase.conflict_extractor import detect_language
    assert is_header_path("src/Foo.H") is True
    assert is_header_path("src/Foo.h") is True
    assert is_header_path("src/Foo.hpp") is True
    assert is_header_path("src/Foo.cpp") is False
    # the catalog's own fold, for the same path
    assert detect_language("src/Foo.H") == "c"
