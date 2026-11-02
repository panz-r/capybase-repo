"""The line-level Myers LCS mapper (P2): the monotonic, injective
source→target line correspondence the anchors are built on.

The classic O(ND) greedy algorithm with per-round V snapshots for the
backtrace. ``max_d`` bounds the edit distance the mapper will walk —
branch-variant files (the corpus's shape) have small D; a pathological
pair raises :class:`DiffBudgetExceeded` and the caller reports the
file as skipped rather than stalling shadow runs. NOT difflib: the
LCS correspondence semantics (each matched line has exactly one
counterpart; maximal match count) are the mpatch primitive's point.
"""

from __future__ import annotations

from array import array

#: The backtrace snapshots' storage cap. Each round snapshots the whole
#: V array (2*(N+M)+1 entries); without a cap a divergent pair at a
#: large max_d measures ~half a GB (probed). The effective budget
#: shrinks to fit — pairs that divergent are hopeless to map anyway.
_SNAPSHOT_BYTE_CAP = 64 * 1024 * 1024


class DiffBudgetExceeded(Exception):
    """The pair's edit distance exceeded ``max_d`` — too divergent to
    map at this budget."""


def map_lines(
    a_lines: list[str], b_lines: list[str], *, max_d: int = 4000,
    key=None,
) -> list[tuple[int, int]]:
    """The LCS correspondence between two line lists, 0-based
    ``(a_index, b_index)`` pairs, sorted ascending, monotonic and
    injective: each matched line in one side has exactly one
    counterpart in the other.

    ``key`` (P2b) optionally remaps each line before comparison — the
    whitespace-tolerant refill passes ``str.strip`` so reindentation
    matches while the returned indices still point at the ORIGINAL
    lines."""
    # RR26-23: the mapper reads its inputs twice (len + the compare
    # walk) and indexes into the snapshots — a lazily-streamed
    # iterable crashed at len(); materialize once at the door. And
    # max_d must be a real non-negative int: True IS an int in Python
    # (isinstance says yes) and silently budgeted the walk at 1 —
    # every normal pair raised DiffBudgetExceeded with the nonsense
    # message "1 of max_d=True".
    if (isinstance(max_d, bool) or not isinstance(max_d, int)
            or max_d < 0):
        raise ValueError(
            f"max_d must be a non-negative int, got {max_d!r}")
    a_lines = list(a_lines)
    b_lines = list(b_lines)
    n, m = len(a_lines), len(b_lines)
    if key is not None:
        a_cmp = [key(line) for line in a_lines]
        b_cmp = [key(line) for line in b_lines]
    else:
        a_cmp, b_cmp = a_lines, b_lines
    vmax = n + m
    if vmax == 0:
        return []
    # array('i'): compact storage, no per-int object overhead; the cap
    # math reads the REAL itemsize rather than assuming 4 bytes, and
    # (RR20-72) so does the INIT — the old bytes(4 * ...) allocation
    # assumed a 4-byte C int: on any ABI where array('i').itemsize is
    # 8, 4*odd can never be a multiple of 8 (2*vmax+1 is odd by
    # construction) and the constructor raised before round 0.
    v = array("i", [0] * (2 * vmax + 1))
    eff_max_d = min(
        max_d,
        max(1, _SNAPSHOT_BYTE_CAP // (v.itemsize * (2 * vmax + 1))))
    snapshots: list[array] = []
    d_final = None
    for d in range(eff_max_d + 1):
        snapshots.append(v[:])  # the state after round d-1
        for k in range(-d, d + 1, 2):
            if (k == -d
                    or (k != d and v[vmax + k - 1] < v[vmax + k + 1])):
                x = v[vmax + k + 1]
            else:
                x = v[vmax + k - 1] + 1
            y = x - k
            while x < n and y < m and a_cmp[x] == b_cmp[y]:
                x += 1
                y += 1
            v[vmax + k] = x
            if x >= n and y >= m:
                d_final = d
                break
        if d_final is not None:
            break
    if d_final is None:
        raise DiffBudgetExceeded(
            f"edit distance exceeded the effective budget "
            f"({eff_max_d} of max_d={max_d}; a={n} lines, b={m} lines)")
    pairs: list[tuple[int, int]] = []
    x, y = n, m
    for d in range(d_final, 0, -1):
        v_d = snapshots[d]
        k = x - y
        if k == -d or (k != d and v_d[vmax + k - 1] < v_d[vmax + k + 1]):
            prev_k = k + 1
        else:
            prev_k = k - 1
        prev_x = v_d[vmax + prev_k]
        prev_y = prev_x - prev_k
        # walk back the diagonal snake (the matched lines), then reverse
        # the one non-diagonal move
        while x > prev_x and y > prev_y:
            pairs.append((x - 1, y - 1))
            x -= 1
            y -= 1
        if x > prev_x:
            x -= 1  # came right: a deletion
        elif y > prev_y:
            y -= 1  # came down: an insertion
    while x > 0 and y > 0:
        pairs.append((x - 1, y - 1))
        x -= 1
        y -= 1
    pairs.reverse()
    return pairs


def map_lines_tolerant(
    a_lines: list[str], b_lines: list[str], *, max_d: int = 4000,
) -> list[tuple[int, int, str]]:
    """P2b: the whitespace-tolerant correspondence — exact matching
    first, then a Myers refill over each unmatched gap comparing
    ``str.strip``-normalized lines (reindentation and trailing-whitespace
    churn match; content changes do not).

    Returns ``(a_index, b_index, kind)`` 0-based, ascending, monotonic
    and injective; kind is ``"exact"`` for pass-1 pairs and ``"ws"``
    for refill pairs — the caller keeps the evidence (which anchors
    were located by normalization) without weakening anything
    downstream: the transport's eligibility still compares BYTES.
    Exact matches always win: pass 2 only ever sees lines pass 1 left
    unmatched."""
    exact = map_lines(a_lines, b_lines, max_d=max_d)
    out: list[tuple[int, int, str]] = [(i, j, "exact") for i, j in exact]
    # The gaps between consecutive exact pairs (and the head/tail edges):
    # refill each independently — the ranges are anchored by exact pairs,
    # so refill matches cannot cross one and monotonicity holds globally.
    bounds: list[tuple[int, int, int, int]] = []  # (a0, a1, b0, b1)
    prev_a = prev_b = -1
    for i, j in exact:
        if i > prev_a + 1 and j > prev_b + 1:
            bounds.append((prev_a + 1, i, prev_b + 1, j))
        prev_a, prev_b = i, j
    if len(a_lines) > prev_a + 1 and len(b_lines) > prev_b + 1:
        bounds.append((prev_a + 1, len(a_lines),
                       prev_b + 1, len(b_lines)))
    for a0, a1, b0, b1 in bounds:
        try:
            refill = map_lines(a_lines[a0:a1], b_lines[b0:b1],
                               max_d=max_d, key=str.strip)
        except DiffBudgetExceeded:
            continue  # the gap is too divergent to refill — exact-only
        out.extend((a0 + i, b0 + j, "ws") for i, j in refill)
    out.sort()
    return out
