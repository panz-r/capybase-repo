"""Pins: the diagnostic-file matcher folds case like its sibling path
matchers. The family around it (``_cc_parent_parts``' directory tails,
``_cc_attribution``'s stems, ``find_replacement_line``'s basename) is
case-insensitive on purpose — compilers normalize path case on some
toolchains — and the matcher losing a case-differing spelling as
"foreign" silently forfeits a repair the family would have allowed."""

from __future__ import annotations


def _R():
    from capybase.verification import _decl_def_signature_repair
    return _decl_def_signature_repair


_TWO_PROTOTYPES_PLUS_DEF = "\n".join((
    "void log_name(const char *name, int lvl);",
    "void log_name(int a);",
    "void log_name(long name, int lvl) {",
    "}",
    "",
))


def test_diag_file_matches_folds_case():
    """A diagnostic file spelling that differs from the unit path only
    in letter case resolves to the unit (suffix match, folded), the way
    every sibling path matcher in the module reads paths."""
    from capybase.verification import _diag_file_matches
    assert _diag_file_matches("Src/Net.c", "src/Net.c")
    assert _diag_file_matches("/repo/Src/Net.c", "src/Net.c")
    assert _diag_file_matches("src/Net.c", "Src/NET.c")


def test_case_differing_diag_file_is_not_foreign():
    """The rung shape: gcc (or the harness) reports the unit's own file
    with a case-differing spelling; the matcher must not read that as a
    foreign file and decline the repair before reading the anchor."""
    why: list[str] = []
    out = _R()(
        _TWO_PROTOTYPES_PLUS_DEF,
        "Main/t.c:3:6: error: conflicting types for 'log_name'",
        "c", path="main/t.c", decline=why)
    assert "foreign_file_diagnostic" not in why
    assert out is not None
    new, info = out
    assert info["def_line"] == 3
