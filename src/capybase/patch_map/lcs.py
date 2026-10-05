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
) -> list[tuple[int, int]]:
    """The LCS correspondence between two line lists, 0-based
    ``(a_index, b_index)`` pairs, sorted ascending, monotonic and
    injective: each matched line in one side has exactly one
    counterpart in the other."""
    n, m = len(a_lines), len(b_lines)
    vmax = n + m
    if vmax == 0:
        return []
    # array('i'): compact storage, no per-int object overhead; the cap
    # math reads the REAL itemsize rather than assuming 4 bytes
    v = array("i", bytes(4 * (2 * vmax + 1)))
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
            while x < n and y < m and a_lines[x] == b_lines[y]:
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
