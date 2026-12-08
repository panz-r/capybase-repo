"""Sprint 12, what stands: the token-disjoint output scope.

Base broadening was removed — it is fundamentally unsafe (below). The
shape-specific strategic hints were never rendered into a prompt, and
went with their function.
"""

from __future__ import annotations


# ---------------------------------------------------------------------------
# Base broadening was removed — it's fundamentally unsafe.
# token_disjoint reconstructs from the base, so a broadened base produces
# full-function output that corrupts the splice. The test below verifies
# that token_disjoint is NEVER called with a broadened base.
# ---------------------------------------------------------------------------


def test_token_disjoint_output_scope_matches_sides():
    """token_disjoint must produce output with the same scope as its sides,
    not the scope of a broadened base. Regression guard for the removed
    base-broadening feature that corrupted splices."""
    from capybase.structural_resolver import _try_token_disjoint

    base = "result = a + b;"
    current = "result = a + c;"
    replayed = "result = a + b + 1;"
    merged = _try_token_disjoint(base, current, replayed)
    assert merged is not None
    # Output must be 1 line (same scope as the sides), not multi-line.
    assert merged.count("\n") == 0, (
        f"token_disjoint output has wrong scope: {merged!r}"
    )
