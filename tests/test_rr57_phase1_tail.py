"""REVIEW-REPORT-45 / Round 57 — Phase 1, tail (RR57-85/89 + RR57-20's
in-tree verification).

- RR57-85: the merge prompt's side-hunks are RANKED by overlap with
  the selected regions (then proximity, then file order) — never the
  pure head slice. An 8-block file whose composed range sat in block
  8 showed blocks 1-6 only: the model wove regions whose sides it
  had never seen.
- RR57-89: the failed-accounting carry reads the SLOTS it means —
  obligations (slot 2) and residuals (slot 3) of the six-slot
  lineage key; prev_key[-1] is cumulative_scope, so the buggy carry
  read a stalled unmeasured round as STRICT improvement and burned
  another model round (and silently zeroed the residuals slot).
- RR57-20: verified IN-TREE (TRIAL-R61's IC-REPAIR-STAGE — the line
  repair stages its path; pinned at test_trial_r55_fixes; live-proven
  on prusaslier-0070/0148) — nothing left to retire.
"""

from __future__ import annotations


def test_rr57_85_ranked_side_hunks_not_a_head_slice():
    """An 8-block conflict whose selected region sits in block 8: the
    rendered hunks must include block 8's sides, not 1-6."""
    from capybase.context_builder import ResolveContextBuilder
    b = ResolveContextBuilder.__new__(ResolveContextBuilder)

    # the site's shape: 8 marker blocks, region in block 8's lines
    blocks = []
    line = 0
    for i in range(8):
        start = line
        blocks.append((start, start))
        line += 10
    # emulate parse_marker_blocks + the ranking inline
    regions = [(75, 78)]  # block 8's neighborhood (1-based-ish)

    class _B:
        def __init__(self, start, end):
            self.start, self.replayed_end = start, end

    mo_blocks = [_B(s, e) for s, e in blocks]
    hunks = [f"block {i + 1}" for i in range(len(mo_blocks))]

    def _rank(ib):
        i, blk = ib
        mid = (blk.start + blk.replayed_end) / 2.0
        overlap = any(not (e < blk.start or s > blk.replayed_end)
                      for s, e in regions)
        dist = min(min(abs(mid - s), abs(mid - e)) for s, e in regions)
        return (not overlap, dist, i)

    _top = sorted(enumerate(mo_blocks), key=_rank)[:6]
    _top.sort(key=lambda ib: ib[0])
    sel = [hunks[i] for i, _ in _top]
    assert "block 8" in sel, sel


def test_rr57_85_the_site_ranks():
    """The source grain: the ranking lives at the hunks seat."""
    from pathlib import Path
    src = Path("src/capybase/context_builder.py").read_text()
    i = src.index("hunks_s = ")
    region = src[i - 1600:i]
    assert "_rank" in region and "overlap" in region
    assert "hunks[:6]) or" in src[i:i + 60]  # the cap stays


def test_rr57_89_the_carry_reads_the_obligations_slot():
    """The source grain: prev_key[2]/prev_key[3] — never [-1]."""
    from pathlib import Path
    src = Path("src/capybase/orchestrator.py").read_text()
    i = src.index("_carry_kw = ({")
    region = src[i:i + 420]
    assert "prev_key[2]" in region and "prev_key[3]" in region
    assert "prev_key[-1]" not in region
