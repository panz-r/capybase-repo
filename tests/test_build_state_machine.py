"""Session build state tracking — sprint-19 P3, as it SURVIVES S30-240.

protobuf-0067/0071: ~1020 of each case's 1200s budget went to four
sequential cold full-tree builds that could never finish under their
caps — every gate degraded to its tolerant fallback while burning wall
clock. RR43-15 (RF-893): the conditional-retry machinery (one doomed
full build per session, the 2x-cap retry for recoverable kinds) was
REMOVED with S30-240's state machine — its classifier's tests, its
docstring claims, and its orphaned fake-subprocess helpers went with
it. What is LIVE and pinned here: every build probe is journaled
(build_probe through the tracker's event sink) and the sink's failure
never raises (the sprint-18 300s gaps were silent).
"""

from __future__ import annotations

import subprocess
import time
from types import SimpleNamespace

from capybase.verification import (
    BuildStateTracker,
    VerificationEngine,
    ValidationConfig,
)


# ---------------------------------------------------------------------------
# Tracker state machine
# ---------------------------------------------------------------------------



def test_events_flow_through_sink():
    events: list[tuple[str, dict]] = []
    bs = BuildStateTracker(event_sink=lambda e, p: events.append((e, p)))
    bs.record_probe("make -j4", 12.3, "pass", path="src/a.c")
    kinds = [e for e, _ in events]
    assert kinds == ["build_probe"]
    probe = events[0][1]
    assert probe["outcome"] == "pass" and probe["duration_s"] == 12.3


def test_sink_failure_never_raises():
    def boom(event, payload):
        raise RuntimeError("journal down")
    bs = BuildStateTracker(event_sink=boom)
    bs.record_probe("make", 1.0, "pass")  # must not raise


def test_engine_has_tracker_by_default():
    eng = VerificationEngine.default(ValidationConfig())
    assert isinstance(eng.build_state, BuildStateTracker)
    # S30-240: the timeout state machine is gone — no degradation fields
    assert not hasattr(eng.build_state, "note_timeout")
    assert not hasattr(eng.build_state, "full_build_available")
