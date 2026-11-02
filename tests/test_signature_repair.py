

def test_rr24_63_inclusion_stack_lines_never_pollute_extraction():
    """RR24-63 DISPOSITIONED OBSERVATION-FALSE (the report quoted a
    parser that does not exist in the live tree — no
    parse_diagnostic_locations/_LOC_RE; the live _LOCATION_RE
    requires a COLUMN): standard inclusion-stack headers
    ('In file included from x:5:') carry no column and never match
    (probe verbatim: None); the only matching shape — a
    hypothetical column-carrying inclusion line — extracts a
    POLLUTED path ('In file included from src/ast.h') that the
    basename filter refuses; and discarding an INCLUDED header's
    diagnostics when repairing main.cpp is the module's own pinned
    doctrine (the RR comment: the old pathless extraction let an
    include/ header inject its declaration into the src/ file)."""
    from capybase.signature_repair import (
        _LOCATION_RE, extract_signature_gaps)

    # standard inclusion-stack forms never match (no column)
    assert _LOCATION_RE.search("In file included from src/main.cpp:5:") \
        is None
    assert _LOCATION_RE.search("In file included from src/parser.h:12:") \
        is None

    # even a column-carrying inclusion line yields nothing under the
    # target filter (the polluted path fails the basename law)
    msgs = ["In file included from src/ast.h:45:10:",
            "src/ast.h:45:10: error: 'Widget' was not declared in this scope"]
    assert extract_signature_gaps(msgs, target_path="src/main.cpp") == []
    assert extract_signature_gaps(msgs, target_path="src/ast.h") == \
        [("Widget", 45)]
