"""Tests for context canonicalization, window budget, Phase-2 critic
structural participation, and JSON null resolved_text handling."""
from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
from capybase.context_builder import SharedBuilderCore, canonicalize_context


def test_canonicalize_context_keeps_multiline_string_and_drops_following_comment():
    """canonicalize_context must use line-preserving blank_strings so a
    multi-line docstring does not shift line indices, drop docstring lines,
    or preserve comments below it."""
    src = (
        "a = 1\n"
        '"""\n'
        "l1\n"
        "# inside docstring\n"
        "l2\n"
        '"""\n'
        "# real comment\n"
        "b = 2\n"
    )
    out = canonicalize_context(src, language="python")
    assert "l1" in out
    assert "# inside docstring" in out
    assert "l2" in out
    assert "# real comment" not in out
    assert "b = 2" in out
