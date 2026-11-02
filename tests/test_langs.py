"""RR26-09: the language registry — canonical predicates, clean
set derivation, and the alias table.
"""



def test_rr26_09_canonical_predicates_and_clean_sets():
    """RR26-09 (probe verbatim: has_structural_tooling('rs') and
    ('Python') returned False — the raw membership check bypassed
    the structural gates for exactly the file-suffix/capitalized
    spellings file-derived inputs carry; is_c_family('C') False;
    any_of(' rust ') polluted the set with the padded raw string
    beside its normalized twins; canonical_language('cc') passed
    'cc' through — the standard .cc C++ suffix never mapped). The
    predicates resolve canonically, the raw spelling rides
    sanitized, and 'cc' maps to cpp."""
    from capybase.langs import (
        any_of, canonical_language, has_structural_tooling,
        is_c_family, is_cpp)

    assert has_structural_tooling("rs")
    assert has_structural_tooling("Python")
    assert has_structural_tooling("  PY ")
    assert not has_structural_tooling("go")
    assert not has_structural_tooling(None)
    assert is_c_family("C")
    assert is_c_family("CPP")
    assert is_cpp("CPP")
    assert is_cpp("c++")
    assert is_cpp("cc")            # the new alias
    assert not is_cpp("c")

    got = any_of(" rust ")
    assert not [x for x in got if x.strip() != x]
    assert got == frozenset({"rust", "rs"})
    assert canonical_language("cc") == "cpp"
