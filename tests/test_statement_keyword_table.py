"""The statement-keyword table has one spelling.

The prefix dedup's statement test and the same-head wrapper check read
one table. They read two copies of it, ten lines apart: a keyword added
to one and not the other would have split them silently.
"""

from __future__ import annotations

from capybase import edit_patterns
from capybase.edit_patterns import _is_statement_line, _statement_head


def test_every_table_member_is_a_statement_line():
    for kw in edit_patterns._STATEMENT_KEYWORDS:
        assert _is_statement_line(kw + "thing"), kw
        assert _statement_head(kw + "thing"), kw


def test_the_statement_test_reads_the_table(monkeypatch):
    """A keyword the table gains is one both readers answer."""
    monkeypatch.setattr(edit_patterns, "_STATEMENT_KEYWORDS", ("zork ",))
    assert _is_statement_line("zork x")
    assert not _is_statement_line("fn x")
    assert _statement_head("zork x") == "zork "
    assert _statement_head("fn x") == ""


def test_the_table_keeps_its_members():
    """The twenty-nine the two copies held when they were made one."""
    assert len(edit_patterns._STATEMENT_KEYWORDS) == 29
    assert "pub use" in edit_patterns._STATEMENT_KEYWORDS
    assert "template " in edit_patterns._STATEMENT_KEYWORDS
