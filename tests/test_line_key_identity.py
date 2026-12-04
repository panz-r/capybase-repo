"""The whitespace-normalized line identity is token-preserving everywhere a
counter, an alignment or an anchor takes it for exact identity.

The line key in merge_intent was a fused join, every whitespace run
removed. It equated two lines that differ at a token boundary: ``return x``
with ``returnx``, a function-like macro with the object-like one of the same
name. The deletion-respect swap's warrant, the prune arm's block location,
the block placement's anchors and the side-collapse detector all read that
key, and each counted such a line as one it had found or kept."""

from __future__ import annotations

from capybase.deterministic_rungs import _detect_side_collapse
from capybase.merge_intent import beyond_upstream, find_block_run, _norm_key


def test_runs_collapse_to_one_space_and_token_boundaries_survive():
    assert _norm_key("  return\tx \t;") == "return x ;"
    assert _norm_key("returnx") != _norm_key("return x")
    assert _norm_key("#define X(a)") != _norm_key("#define X (a)")


def test_a_deleted_block_is_not_located_in_another_line_of_the_same_letters():
    """The prune arm prunes a block it located by position. The deleted
    object-like macro is not at the line of the function-like one."""
    assert find_block_run("#define X(a)\n", "#define X (a)\n") is None
    assert find_block_run("#define  X (a)\n", "#define X (a)\n") == (0, 1)


def test_a_line_beyond_upstream_counts_when_it_differs_at_a_token_boundary():
    """The swap's warrant is (0, 0): the buffer is the upstream side plus
    the detected resurrections and nothing else. A line that differs from
    the upstream line at a token boundary is foreign, and the upstream
    line it stands in place of is missing."""
    assert beyond_upstream("#define X (a)\n", "#define X(a)\n", []) == (1, 1)
    assert beyond_upstream("#define  X(a)\n", "#define X(a)\n", []) == (0, 0)


def test_a_replayed_line_is_kept_only_under_the_exact_line_identity():
    """Both sides rewrote the head of a file and the buffer is the current
    side verbatim. Every new line of the replayed side differs from the
    buffer's line of the same index only by a space between two tokens.
    Under the fused key the buffer then held the whole replayed rewrite
    and the collapse went unreported; under the token-preserving key none
    of it survives and the collapse is reported."""
    base = [f"line {i}" for i in range(40)]
    cur = [f"value{i} = {i};" for i in range(25)] + base[25:]
    rep = [f"value {i} = {i};" for i in range(25)] + base[25:]
    det = _detect_side_collapse(
        "\n".join(base), "\n".join(cur), "\n".join(rep), "\n".join(cur))
    assert det is not None, "the buffer is one side verbatim"
    assert det["collapsed_to"] == "current"
    assert det["buffer_in_current"] == 1.0
    assert det["replayed_new_kept"] == 0.0
