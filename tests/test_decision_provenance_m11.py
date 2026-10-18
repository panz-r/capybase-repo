"""M11-4: DECISION PROVENANCE — the folds consume a promoted-posture
journal correctly.

`routing_v1_shadow` is the AUTHORITATIVE DECISION RECORD now (the
event name and the legacy fields preserved — the folds consume them
by name): beside the counterfactual rank it carries the tier, the
DISPATCHED choice, and the doctrine skip. The fold's agreement
accounting gains the third category — the DOCTRINE SKIP (the
rank-first portfolio the conservative doctrine refused; the
dispatched specialist is the decision) — and pre-promotion journals
(without the fields) fall back to the legacy computation."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


def _load_fold():
    spec = importlib.util.spec_from_file_location(
        "harvest_analysis",
        Path(__file__).resolve().parent.parent
        / "scripts" / "harvest_analysis.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["harvest_analysis"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    return mod


_h = _load_fold()


def _promoted_root(tmp_path: Path, shadow_payloads: list[dict]):
    """A minimal promoted-posture journal + results for the fold."""
    # the fold takes the TRIAL root (it appends flights/ itself)
    root = tmp_path / "trial"
    sess = root / "flights" / "case-1" / "s1"
    sess.mkdir(parents=True)
    events = []
    seq = 0
    for pay in shadow_payloads:
        events.append({"seq": seq, "session_id": "s1",
                       "event_type": "routing_v1_shadow",
                       "path": "a.py", "unit_id": "a.py:1:0",
                       "payload": pay})
        seq += 2
    (sess / "journal.jsonl").write_text(
        "\n".join(json.dumps(e) for e in events) + "\n")
    (root / "results.json").write_text(json.dumps([
        {"case_id": "case-1", "session_id": "s1", "verdict": "PASS"}]))
    (root / "v2-snapshot.json").write_text(json.dumps({
        "global": {"solve_rate": 0.5, "p90_wall_ms": 10.0},
        "mechanisms": {
            "docs_union": {"solve_rate": 0.6, "p90_wall_ms": 1.0,
                           "n": 5},
            "source_candidate_portfolio": {
                "solve_rate": 0.76, "p90_wall_ms": 100.0, "n": 6},
        }}))
    return root


def test_the_doctrine_skip_is_a_third_category(tmp_path):
    """A promoted row whose rank-first is the portfolio the doctrine
    refused: the fold counts it as a DOCTRINE SKIP — never a
    disagreement — and the dispatched specialist is recorded as the
    decision."""
    rows = [
        # the doctrine skip: rank-first portfolio, dispatched
        # specialist
        {"running_choice": "docs_union",
         "v1_choice": "source_candidate_portfolio",
         "agree": False,
         "v1_reason": "solve_rate=0.760 n=6",
         "eligible": ["docs_union", "source_candidate_portfolio"],
         "state_key": "k1",
         "tier": "learned", "dispatched": "docs_union",
         "doctrine_skipped": "source_candidate_portfolio"},
        # a true agreement: the rank-first WAS dispatched
        {"running_choice": "docs_union", "v1_choice": "docs_union",
         "agree": True, "v1_reason": "solve_rate=0.600 n=5",
         "eligible": ["docs_union"], "state_key": "k2",
         "tier": "learned", "dispatched": "docs_union",
         "doctrine_skipped": None},
        # a true disagreement (no doctrine involved)
        {"running_choice": "list_union", "v1_choice": "docs_union",
         "agree": False, "v1_reason": "solve_rate=0.600 n=5",
         "eligible": ["docs_union", "list_union"], "state_key": "k3",
         "tier": "v0", "dispatched": "list_union",
         "doctrine_skipped": None},
    ]
    analysis = _h.fold_analysis(_promoted_root(tmp_path, rows))
    gate = analysis["promotion_gate"]
    assert gate["selection_points"] == 3
    assert gate["recorded_agreements"] == 1
    assert gate["doctrine_skips"] == 1
    assert gate["recorded_disagreements"] == 2  # legacy semantics


def test_legacy_journals_fall_back_cleanly(tmp_path):
    """Pre-promotion rows (no provenance fields): the fold computes
    exactly as before — zero doctrine skips, the legacy counts."""
    rows = [
        {"running_choice": "list_union", "v1_choice": "docs_union",
         "agree": False, "v1_reason": "solve_rate=0.600 n=5",
         "eligible": ["docs_union", "list_union"],
         "state_key": "k1"},
    ]
    analysis = _h.fold_analysis(_promoted_root(tmp_path, rows))
    gate = analysis["promotion_gate"]
    assert gate["selection_points"] == 1
    assert gate["doctrine_skips"] == 0
    assert gate["recorded_disagreements"] == 1


def test_the_stale_context_guard(tmp_path):
    """S30-33b: the dispatch context belongs to ITS state — a shadow
    row for a different state (a guard-path unit still carrying the
    previous dispatch; a post-reroute state) reports NO provenance
    rather than a misattribution the fold would count."""
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_adaptive_routing import _stub_reroute_orch
    orch = _stub_reroute_orch()
    orch._v1_snapshot = {"mechanisms": {
        "docs_union": {"solve_rate": 0.6, "p90_wall_ms": 1.0, "n": 5},
        "list_union": {"solve_rate": 0.5, "p90_wall_ms": 1.0, "n": 5},
        "empty_side_fragment": {"solve_rate": 0.5, "p90_wall_ms": 1.0,
                                "n": 5},
        "combination_search": {"solve_rate": 0.5, "p90_wall_ms": 1.0,
                               "n": 5},
    }, "global": {"solve_rate": 0.5, "p90_wall_ms": 1.0}}
    # a dispatch context from a DIFFERENT state
    orch._current_dispatch = {
        "tier": "learned", "choice": "docs_union",
        "doctrine_skipped": "source_candidate_portfolio",
        "state_key": "some-other-state"}
    from tests.test_mechanism_attempt import _StubOrch
    orch.journal = _StubOrch().journal
    orch._v1_shadow(orch.unit, "list_union", "this-state")
    shadow = next(p for e, p, _m in orch.journal.events
                  if e == "routing_v1_shadow")
    # the provenance fields are ABSENT (the guard), the legacy
    # fields intact
    assert shadow["running_choice"] == "list_union"
    assert shadow["v1_choice"] is not None
    assert shadow.get("tier") is None
    assert shadow.get("dispatched") is None
    assert shadow.get("doctrine_skipped") is None


def test_the_shadow_carries_the_provenance(tmp_path):
    """The orchestrator side: the shadow event's payload carries the
    tier, the dispatched choice, and the doctrine skip from the
    dispatch context (a live promoted run)."""
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_adaptive_routing import (
        _authors_repo, _config, _drive, _events)
    repo = _authors_repo(tmp_path, "prov")
    r = _drive(repo, _config(tmp_path))
    assert r.escalated is False
    shadows = [e["payload"] for e in _events(r)
               if e["event_type"] == "routing_v1_shadow"]
    assert shadows
    s = shadows[0]
    # this fixture's config has the portfolio OFF (not eligible) —
    # the no-skip shape: the rank-first specialist dispatched, no
    # doctrine skip (the SKIP shape is pinned by the fold tests'
    # synthetic rows and the live runs' portfolio-enabled posture)
    assert s["tier"] == "learned"
    # S30-137: the shipped default is the eval-trained
    # baseline_v2 — its rank-first on this fixture is
    # combination_search (the retired v1's docs_union was the
    # old pin). The LAW is the provenance shape (the dispatched
    # choice IS the artifact's own v1_choice); the concrete name
    # is pinned beside it for the current artifact.
    assert s["dispatched"] == s["v1_choice"]
    assert s["dispatched"] == "combination_search"
    assert s["doctrine_skipped"] is None
