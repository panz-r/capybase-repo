"""R35 REVIEW PASS — the landing's own fixes re-reviewed.

Two defects the landing left (both live-probed before fixing, pins
stash-verified red pre-fix):

* R35RP-1 (exact_reuse): RR35-28's fix strictified the LANGUAGE gate
  only — the region-kind and path gates kept the truthy-skip shape
  the finding's own text names ("the trust conditions are strict
  (all required)").
* R35RP-2 (semantic_enforcement): RR35-39's bar wall landed at
  tier-a's seats only — the sibling `semantic-enforcement` command
  shares the unvalidated float intake, and its polarity makes the
  poisoned shape sharp: a negative --min-shadowed dissolved the
  corpus bar so an ANECDOTAL dirty corpus (3 rows, levels present)
  flipped ENFORCE (pre-fix, probed); the rate_bar leg is
  verdict-neutral there (the not-levels belt) but the wall makes
  the recorded bars honest and closes the round-trip.
"""

from __future__ import annotations

from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src" / "capybase"


def _exp_record(language, region_kind, path, resolved="same added line"):
    from capybase.memory.store import Experience
    from capybase.memory.shape import conflict_shape_hash
    from capybase.conflict_model import HistoricalExample
    return Experience(
        example=HistoricalExample(
            summary="seeded", base="x = 1", current="added line",
            replayed=resolved, resolved=resolved),
        outcome="accepted", language=language, path=path,
        region_kind=region_kind,
        conflict_shape=conflict_shape_hash(
            base="x = 1", current="added line",
            replayed="same added line"),
        validator_features={"introduced_diagnostics": 0})


def test_r35rp1_region_and_path_gates_require_both_sides(tmp_path):
    """R35RP-1 (fails pre-fix): the region-kind and path gates kept
    the truthy-skip shape — a record with an empty region_kind (or
    path) matched any query, the docstring's 'strict (all
    required)' violated at two of the three gates the finding
    names."""
    from capybase.exact_reuse import find_exact_reuse
    from capybase.memory.store import ExperienceStore
    from tests.test_exact_reuse_guard import _unit
    unit = _unit("added line", "same added line")
    store = ExperienceStore(tmp_path / "ex.jsonl")
    store.append(_exp_record("python", "", "a.py"))   # no region
    got = find_exact_reuse(unit=unit, store=store, language="python",
                           region_kind="text_marker_block",
                           path="a.py")
    assert got is None or not got.resolved_text
    assert got is not None and "region kind unknown on a side" in \
        " ".join(got.near_misses)
    # the path gate: a record without a path
    store2 = ExperienceStore(tmp_path / "ex2.jsonl")
    store2.append(_exp_record("python", "text_marker_block", ""))
    got2 = find_exact_reuse(unit=unit, store=store2, language="python",
                            region_kind="text_marker_block",
                            path="a.py")
    assert got2 is not None and "path unknown on a side" in \
        " ".join(got2.near_misses)
    # control: both sides present and equal still matches
    store3 = ExperienceStore(tmp_path / "ex3.jsonl")
    store3.append(_exp_record("python", "text_marker_block", "a.py"))
    got3 = find_exact_reuse(unit=unit, store=store3, language="python",
                            region_kind="text_marker_block",
                            path="a.py")
    assert got3 is not None and got3.resolved_text == "same added line"


def test_r35rp2_enforcement_bars_never_flip_on_garbage():
    """R35RP-2 (fails pre-fix): a negative --min-shadowed dissolved
    the corpus bar — 3 dirty rows (levels present) flipped ENFORCE
    on an anecdote (probed red: 'enforce' pre-fix, 'not_now'
    post-fix). The walls map garbage bars to the documented
    defaults; the round-trip closes."""
    from capybase.semantic_enforcement import (
        MIN_SHADOWED, RATE_BAR, EnforcementDecision,
        consider_enforcement,
    )
    from capybase.semantic_shadow import ShadowVerdict

    def rows(n):
        return [ShadowVerdict(
            subject=f"b{i}", normal_accepted=False,
            would_accept=False, would_reject=True,
            silent_wrong_merge=True, levels_run=(1,))
            for i in range(n)]

    # THE poisoned shape: an anecdote + a garbage corpus bar
    d = consider_enforcement(rows(3), min_shadowed=-3)
    assert d.decision == "not_now"          # pre-fix: enforce
    assert d.min_shadowed == MIN_SHADOWED   # the wall's echo
    # the rate_bar legs (verdict-neutral behind the not-levels
    # belt, but the recorded bar must be honest, never nan)
    d2 = consider_enforcement(rows(3), rate_bar=float("nan"))
    assert d2.rate_bar == RATE_BAR
    d3 = consider_enforcement(rows(3), rate_bar=-1.0)
    assert d3.rate_bar == RATE_BAR
    # the round-trip: a stored NaN bar / negative min loads clean
    rec = EnforcementDecision.from_dict({
        "decision": "not_now", "shadowed": 5, "min_shadowed": -3,
        "rate_bar": float("nan")})
    assert rec.rate_bar == RATE_BAR and rec.min_shadowed == MIN_SHADOWED
    # control: the honest flip still flips (a real corpus, real rungs)
    clean = [ShadowVerdict(subject=f"c{i}", normal_accepted=True,
                           would_accept=True, would_reject=False,
                           silent_wrong_merge=False)
             for i in range(40)]
    assert consider_enforcement(rows(3) + clean).decision == "enforce"


def test_r35rp2_the_cli_names_the_refusal():
    """R35RP-2: the sibling command's CLI refuses mis-typed bars by
    name before any work (source-form — the tier-a seat's twin)."""
    src = (SRC / "cli.py").read_text(encoding="utf-8")
    i = src.index('if args.command == "semantic-enforcement"')
    seg = src[i:]
    assert "flip gate refuses to run vacuous" in seg
    assert "--min-shadowed must be a" in seg
