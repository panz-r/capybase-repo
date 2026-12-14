"""Pins for the repair-seed site extractor's coordinate law.

Synthetic diagnostics of the card's shape only — no corpus text.
"""

from capybase.context_builder import SharedBuilderCore
from capybase.cross_unit import _failure_site_lines


class _SynFailure:
    """The failure shape the extractor reads: a .detail dict and a
    .message str."""

    def __init__(self, detail=None, message=""):
        self.detail = detail if isinstance(detail, dict) else {}
        self.message = message


_BOTH = ("mod.c:42:10: error: 'foo' undeclared"
         " (the similar definition at line 45 is a hint)")


def test_seed_extractor_compiler_coordinate_outranks_prose_line():
    # One new_errors entry carrying both forms: the compiler's own
    # coordinate and a prose "line N" hint. The extractor must answer
    # the coordinate's line — the same order the shared parse applies
    # — so the seed and the window cannot split one diagnostic over
    # two lines.
    f = _SynFailure(detail={"new_errors": [_BOTH]},
                    message="1 new error(s): " + _BOTH)
    sites = _failure_site_lines(f)
    assert sites == [(42, _BOTH)]


def test_seed_extractor_agrees_with_the_shared_parse():
    # The law the extractor joins: the shared parse answers the
    # coordinate's line for the same entry, with and without the path.
    assert SharedBuilderCore.parse_failure_line(_BOTH) == 42
    assert SharedBuilderCore.parse_failure_line(_BOTH, path="mod.c") == 42


def test_seed_extractor_prose_line_still_answers_without_a_coordinate():
    # The swap must not refuse the prose arm's legitimate content: an
    # entry with no compiler coordinate still classifies by its
    # "line N".
    text = "see line 45 for the similar definition"
    f = _SynFailure(detail={"new_errors": [text]})
    sites = _failure_site_lines(f)
    assert sites == [(45, text)]
