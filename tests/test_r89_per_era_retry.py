"""TRIAL-R89's commissioned fix — the per-era retry (duckdb-0194's
class; R79's registered toolchain-probe-failure → merge-baseline
retry, now built).

THE CLASS: the leak-free pre-merge baseline's era-mix kills the tree
before the model is ever consulted (the V1_4_5 pocket — 413
both-changed overlays; five members, 330 duckdb draws remaining).
THE FIX: on the all-probes tree_unbuildable verdict, ONE retry with
the MERGE-TREE baseline (the human merge's actual tree — buildable
by construction, its fixups in it), then a fresh probe. The
provenance leak (post-merge sibling content visible to the resolver)
is STAMPED in the materialization diag (per_era_retry +
baseline='merge(per_era_retry)') — never silent. A failed retry sets
per_era_retry_failed on the probe (repeat runs don't re-grind) and
the honest INFRA row stands.

Census pins (the seat is runtime-deep in the eval harness; the live
specimen re-run is the behavioral proof): the retry exists, is
gated on the pre_merge baseline + a crate source, stamps the leak,
and never loops (the failed-retry guard).
"""
import re
from pathlib import Path

_SRC = (Path(__file__).resolve().parents[1]
        / "scripts" / "live_eval_realworld.py").read_text()


def test_the_retry_exists_and_is_scoped():
    """The branch: tree_unbuildable → one merge-baseline rebuild →
    fresh probe; gated on the pre_merge baseline (retrying an
    unarmed case's merge baseline with itself is a no-op) and a
    crate source (no clone, no alternate baseline)."""
    assert "per_era_rematerialize" in _SRC
    assert 'pre_merge_baseline=False' in _SRC
    i = _SRC.index("per_era_rematerialize")
    seg = _SRC[i - 2000:i + 2000]
    # TRIAL-R92: the retry became ONE closure serving both classifier
    # branches — the gate reads != pre_merge now (decline) instead of
    # == pre_merge (attempt)
    assert '"baseline") != "pre_merge"' in seg
    assert "crate_source is None" in seg


def test_the_leak_is_stamped_never_silent():
    """The success path stamps the materialization diag — the row
    carries the leak for every consumer."""
    assert '"per_era_retry": "merge_baseline"' in _SRC
    assert '"merge(per_era_retry)"' in _SRC


def test_a_failed_retry_never_loops():
    """The guard: per_era_retry_failed on the probe dict blocks the
    branch on repeat runs (the INFRA row stands without re-grinding
    the rebuild)."""
    assert _SRC.count('["per_era_retry_failed"] = True') >= 3
    assert 'cached_probe.get("per_era_retry_failed")' in _SRC


def test_the_infra_row_still_stands_when_the_retry_fails():
    """The post-retry tree_unbuildable check preserves R50-EXPERIMENT
    IC-A's honest row — the retry can only rescue, never suppress
    the classification."""
    i = _SRC.index("per_era_retry_failed")
    j = _SRC.rindex("return _mark_tree_unbuildable(")
    assert j > i  # the LAST mark call (post-retry) follows the retry
