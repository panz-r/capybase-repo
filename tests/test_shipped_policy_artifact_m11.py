"""M11-2 (S30-30): THE SHIPPED POLICY ARTIFACT's identity — pinned.

The artifact is a property of the code: the loader's stamped sha must
be the independent sha256 of the file bytes (the same derivation the
freeze machinery uses — the journal's stamp and the freeze record
agree by construction), the inner snapshot must pass the load shape
check (a shipped artifact that cannot rank degrades AT LOAD, never
silently), and the envelope's identity fields must be present.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from capybase.policy_v1 import (
    SHIPPED_ARTIFACT_PATH,
    load_shipped_snapshot,
)


def test_the_shipped_identity_sha_agrees_independently():
    snap, meta = load_shipped_snapshot()
    assert snap is not None and meta["loaded"] is True
    # the independent derivation (harvest_freeze's hasher's form)
    raw = SHIPPED_ARTIFACT_PATH.read_bytes()
    assert meta["sha"] == hashlib.sha256(raw).hexdigest()
    assert meta["source"] == "shipped"
    assert meta["artifact_version"] == 1
    assert meta["artifact_name"] == "harvest-final-v1"
    assert meta["provenance"]


def test_the_inner_snapshot_passes_the_load_shape_check():
    """A shipped artifact that cannot rank must degrade AT LOAD —
    the S29-374 law applies to the shipped path exactly as to the
    override path."""
    from capybase.orchestrator import Orchestrator
    snap, _meta = load_shipped_snapshot()
    assert snap is not None
    assert Orchestrator._v1_snapshot_ok(snap) is True
    # and it carries the real harvest vocabulary
    assert "source_candidate_portfolio" in snap["mechanisms"]
    assert snap["global"]["solve_rate"] > 0


def test_the_envelope_shape_is_the_registered_one():
    envelope = json.loads(SHIPPED_ARTIFACT_PATH.read_text())
    assert set(envelope) == {"artifact_version", "artifact_name",
                             "provenance", "snapshot"}
    inner = envelope["snapshot"]
    assert set(inner) == {"global", "mechanisms"}
    # the mechanism entries carry what rank touches
    for entry in inner["mechanisms"].values():
        assert isinstance(entry["solve_rate"], float)
        assert isinstance(entry["p90_wall_ms"], (int, float))
