"""M11-3: THE DEGRADATION CHAIN, OBSERVABLE END TO END — every fall
distinguishable in the journals; "which tier scheduled this session"
is a QUERY (the routing_dispatch tier labels + the load event's
state), never an inference.

The chain: valid snapshot -> the LEARNED tier dispatches; a broken
override (absent/corrupt/NaN — the S29-374 law: degrade AT LOAD,
journaled) -> V0 dispatches (tier-labeled, the shadow riding); v0's
GENERIC-tier choice (the portfolio) -> the LEGACY order, the
deferral NAMED (mode=legacy_deferred)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_adaptive_routing import (  # noqa: E402
    _authors_repo,
    _config,
    _drive,
    _events,
)


def _tiers(events) -> set:
    """THE QUERY: which tiers scheduled this session (the dispatch
    labels — empty set = the pure legacy world)."""
    return {e["payload"].get("tier") for e in events
            if e["event_type"] == "routing_dispatch"}


def _load(events) -> dict:
    return next(e["payload"] for e in events
                if e["event_type"] == "policy_v1_load")


def test_leg_learned_the_shipped_default(tmp_path):
    """Valid snapshot (the shipped artifact) -> the learned tier; the
    load names the artifact's identity; the dispatch labels the
    tier."""
    repo = _authors_repo(tmp_path, "leg-learned")
    r = _drive(repo, _config(tmp_path))
    assert r.escalated is False
    evs = _events(r)
    load = _load(evs)
    assert load["loaded"] is True and load["source"] == "shipped"
    assert "learned" in _tiers(evs)


def test_leg_v0_the_broken_override(tmp_path):
    """A broken override (absent file) -> the load degrades AT LOAD
    (journaled) -> V0 dispatches, tier-labeled, the shadow riding."""
    repo = _authors_repo(tmp_path, "leg-v0")
    cfg = _config(tmp_path)
    cfg.policy_v1_snapshot = str(tmp_path / "no-such.json")
    r = _drive(repo, cfg)
    assert r.escalated is False
    evs = _events(r)
    load = _load(evs)
    assert load["loaded"] is False and load["source"] == "override"
    assert _tiers(evs) == {"v0"}
    assert any(e["event_type"] == "routing_shadow" for e in evs)
    assert not any(e["event_type"] == "routing_v1_shadow"
                   for e in evs)


def test_leg_v0_the_nan_snapshot(tmp_path):
    """The NaN shape degrades AT LOAD (the S29-374 law) — the same
    v0 chain, the reason journaled."""
    import json
    snap = {"mechanisms": {
        "docs_union": {"n": 6, "solve_rate": float("nan"),
                       "median_wall_ms": 10, "p90_wall_ms": 10},
        "list_union": {"n": 6, "solve_rate": 0.25,
                       "median_wall_ms": 10, "p90_wall_ms": 10},
    }, "global": {"n": 12, "solve_rate": 0.5, "p90_wall_ms": 10}}
    bad = tmp_path / "nan.json"
    bad.write_text(json.dumps(snap), encoding="utf-8")
    repo = _authors_repo(tmp_path, "leg-nan")
    cfg = _config(tmp_path)
    cfg.policy_v1_snapshot = str(bad)
    r = _drive(repo, cfg)
    assert r.escalated is False
    evs = _events(r)
    load = _load(evs)
    assert load["loaded"] is False
    assert load["reason"] == "not a snapshot shape"
    assert _tiers(evs) == {"v0"}


def test_leg_legacy_the_generic_tier_deferral(tmp_path):
    """v0 chooses the GENERIC tier (the portfolio) -> the deferral
    is NAMED (tier=v0, mode=legacy_deferred) and the LEGACY order
    runs (the doctrine: the legacy order IS the tier's
    implementation)."""
    import capybase.policy_v0 as p0
    repo = _authors_repo(tmp_path, "leg-legacy")
    cfg = _config(tmp_path)
    cfg.policy_v1_snapshot = str(tmp_path / "no-such.json")
    real = p0.policy_v0_choose
    p0.policy_v0_choose = (
        lambda f: ("source_portfolio", "forced for the leg"))
    try:
        r = _drive(repo, cfg)
    finally:
        p0.policy_v0_choose = real
    assert r.escalated is False
    evs = _events(r)
    deferred = [e["payload"] for e in evs
                if e["event_type"] == "routing_dispatch"
                and e["payload"].get("mode") == "legacy_deferred"]
    assert deferred and deferred[0]["tier"] == "v0"
    assert deferred[0]["choice"] == "source_portfolio"
    # the legacy order ran — its actual head on this fixture is the
    # reuse family; the point is NO GENERIC JUMP (the portfolio
    # never dispatched a mechanism)
    attempts = [e["payload"]["mechanism"] for e in evs
                if e["event_type"] == "mechanism_attempt"]
    assert attempts and "source_portfolio" not in attempts
