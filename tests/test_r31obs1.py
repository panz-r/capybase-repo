"""R31-OBS-1 — the region-abutment modify/delete law at the zealous
walk. Ground truth calibrated against git merge-file itself: a
pure-deletion region of one side TOUCHING a changed region of the
other conflicts under git's alignment on every probed shape; only
SEPARATED edits merge clean. The count-differential adjacency guard
skipped the same-count class and the histogram's block alignment
separated what git overlaps — the walk silently decided a git
conflict."""

from __future__ import annotations

import subprocess
import tempfile
import os

from capybase.structural_resolver import _try_zealous_merge

_L = lambda xs: "".join(x + "\n" for x in xs)
_rng = lambda a, b: [f"b{i}" for i in range(a, b)]


def _git_conflicts(base, cur, rep) -> bool:
    with tempfile.TemporaryDirectory() as td:
        b, c, r = (os.path.join(td, n) for n in "bcr")
        open(b, "w").write(base)
        open(c, "w").write(cur)
        open(r, "w").write(rep)
        p = subprocess.run(
            ["git", "merge-file", "-p", "-L", "c", "-L", "b",
             "-L", "r", c, b, r],
            capture_output=True, text=True)
        return p.returncode > 0


def test_r31obs1_same_count_abutting_delete_declines():
    """R31-OBS-1 (fails pre-fix): the registered shape — current
    rewrites b0..b7 (an interior-deleting shrink) and KEEPS b8,b9 as
    context; replayed deletes the tail [8,10); both sides 8 lines
    (the count-differential guard's exemption). git merge-file says
    CONFLICT; the zealous walk shipped 'c0..c7' and silently decided
    it, dropping the tail lines."""
    base, cur, rep = (
        _L(_rng(0, 10)),
        _L(["c0", "c1", "c2", "c5", "c6", "c7", "b8", "b9"]),
        _L(_rng(0, 8)))
    assert _git_conflicts(base, cur, rep)      # the ground truth
    assert _try_zealous_merge(base, cur, rep) is None


def test_r31obs1_git_agreement_on_the_abutment_family():
    """The calibrated class, each shape against git itself: every
    deletion-touching-change shape declines with git; the separated
    control merges with git."""
    base8 = _L(_rng(0, 8))
    del34 = _L([f"b{i}" for i in range(8) if i not in (3, 4)])
    shapes = {
        "repl-samelen-abut": (
            base8, _L(["c0", "c1", "c2"] + _rng(3, 8)), del34),
        "repl-shrink-abut": (
            base8, _L(["c0", "c2"] + _rng(3, 8)), del34),
        "repl-grow-abut": (
            base8, _L(["c0", "c1", "c1b", "c2"] + _rng(3, 8)), del34),
        "del-then-repl-abut": (
            base8, _L(["b0", "c2", "c3"] + _rng(4, 8)), _L(_rng(2, 8))),
    }
    for name, (b, c, r) in shapes.items():
        assert _git_conflicts(b, c, r), name
        assert _try_zealous_merge(b, c, r) is None, name
    # the SEPARATED control: git merges clean, so does the walk
    sep = (base8, _L(["c0", "c1"] + _rng(2, 8)),
           _L([f"b{i}" for i in range(8) if i not in (5, 6)]))
    assert not _git_conflicts(*sep)
    assert _try_zealous_merge(*sep) is not None


def test_r31obs1_deletion_vs_deletion_stays_mergeable():
    """Controls (green both sides): abutting DELETIONS are not the
    class — an agreed deletion and adjacent one-sided deletions both
    keep today's behavior (agreed drops; adjacent deletions apply)."""
    base8 = _L(_rng(0, 8))
    agreed = (base8, _L(_rng(0, 6)), _L(_rng(0, 6)))
    assert _try_zealous_merge(*agreed) == _L(_rng(0, 6))
    # deletion-vs-deletion at DIFFERENT spans, touching: cur deletes
    # [0,2), rep deletes [2,4) — both deletions, no changed region
    adj = (base8, _L(_rng(2, 8)), _L(_rng(0, 2) + _rng(4, 8)))
    out = _try_zealous_merge(*adj)
    assert out is not None and out == _L(_rng(4, 8)), out
