"""M12-4 step 1 (S30-40): THE DIVERGENCE-STYLE STUDY's load-bearing
specimens, pinned against case-file drift — the follow-ups built on
them must not find their baseline silently moved.

THE STUDY'S VERDICT (s29's 50-case below-bar band, the metric pair
computed per case): 33/50 would PASS on a correct side-pick alone
(max side token >= 0.90); 19 are near-verbatim WRONG-side takes (ours
== the worse side's token score), 19 lean wrong without being pure
takes, 9 are right-side takes whose side itself sits below the bar
(only real merging closes those), 1 merge-beyond, 2 below-both (the
fragment-bug cases, fixed by M12-5b/c). The wrongness is case-level,
not systematic: the wrong-picks are churn-role- and side-balanced
(13 kept the churn-loser, 7 the winner) — the oracle's supersession
decision is semantic, the adjudication layer's question."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_TESTDATA = _ROOT / "extracted-testdata" / "realworld"


def _load_runner():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_divergence",
        _ROOT / "scripts" / "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_divergence"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    return mod


_R = _load_runner()
_tok = _R._token_jaccard  # the harvest's own numbers — one implementation


def _case(cid: str) -> dict:
    return json.loads((_TESTDATA / f"{cid}.json").read_text())


def test_the_wrong_take_specimen_prusaslicer_0012():
    """The study's sharpest wrong-side take: the oracle IS the
    replayed side (token 1.000 — the human's merge took it verbatim)
    while our recorded resolution sat at 0.289 = the CURRENT side's
    score. A side-choice lever worth up to a PASS on cases like
    this; a formatting/normalization lever worth nothing."""
    d = _case("prusaslicer-history-0012")
    o = d["expected_resolved"]
    assert _tok(o, d["replayed"]) > 0.995
    assert _tok(o, d["current"]) < 0.35


def test_the_right_take_below_bar_specimen_cython_0110():
    """The other pole: our recorded 0.853 EQUALS the best side's score
    (current 0.853; replayed 0.242) — we picked the right side and it
    is still below the bar. Only a genuine both-sides merge closes
    this class; this is the population where minimal-change ranking
    may break ties among merged candidates (the M12-4 step-2
    scope)."""
    d = _case("cython-history-0110")
    o = d["expected_resolved"]
    assert abs(_tok(o, d["current"]) - 0.853) < 0.01
    assert _tok(o, d["replayed"]) < 0.30


def test_the_wrong_take_specimens_are_both_rewrite_shapes():
    """S30-41's fix premise: the reproduced wrong-takes (0012, 0046 —
    deterministic current-only takes, s29 sims reproduced to four
    decimals) land on BOTH-REWRITE shapes (churn_ratio below the
    asymmetry bar, no asymmetry side) — the shape where a one-side
    take drops real work and the subsumption adjudication's question
    is live. The inert-side shapes keep the designed-take exemption
    (the 79-case woven band's protection)."""
    from capybase.merge_intent import (
        FULL_FILE_ASYMMETRY_RATIO,
        full_file_context,
    )
    for cid in ("prusaslicer-history-0012", "tokio-history-0046"):
        d = _case(cid)
        ctx = full_file_context(
            d["base"], d["current"], d["replayed"])
        assert ctx["churn_ratio"] < FULL_FILE_ASYMMETRY_RATIO, cid
        assert ctx.get("asymmetry_side") is None, cid
