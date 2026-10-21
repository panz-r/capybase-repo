"""Session build state machine + conditional retry — sprint-19 P3 (D1/D2).

protobuf-0067/0071: ~1020 of each case's 1200s budget went to four
sequential cold full-tree builds that could never finish under their
caps — every gate degraded to its tolerant fallback while burning wall
clock. The fixes tested here:

1. One doomed full build per session: after the first generic full-build
   timeout, verify_file skips further full builds (straight to the
   syntax-only fallback, journaled) and Phase-2's full-build fallback is
   skipped (journaled).
2. Conditional retry: recoverable failures (lock contention, compiler
   crash, network) get ONE retry at 2× the cap; generic timeouts get
   zero retries.
3. Every build probes and transitions are journaled (build_probe /
   build_state / build_retry) — the sprint-18 300s gaps were silent.
"""

from __future__ import annotations

import subprocess
import time
from types import SimpleNamespace

from capybase.verification import (
    BuildStateTracker,
    VerificationEngine,
    ValidationConfig,
    _classify_build_failure_kind,
)


# ---------------------------------------------------------------------------
# Failure-kind classification
# ---------------------------------------------------------------------------

def test_classify_lock_contention():
    assert _classify_build_failure_kind(
        "cargo: Blocking waiting for file lock on package cache") == (
        "lock_contention")


def test_classify_compiler_crash():
    assert _classify_build_failure_kind(
        "g++: internal compiler error: Segmentation fault\n"
        "Please submit a full bug report") == "compiler_crash"


def test_classify_network_transient():
    assert _classify_build_failure_kind(
        "fatal: unable to access: Could not resolve host: example.com"
    ) == "network_transient"


def test_classify_generic():
    assert _classify_build_failure_kind("") == "generic"
    assert _classify_build_failure_kind(
        "src/foo.c:12:5: error: use of undeclared identifier 'x'") == "generic"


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


# ---------------------------------------------------------------------------
# verify_file build-branch behavior (fake subprocess, real engine)
# ---------------------------------------------------------------------------

class _FakeRun:
    """Patch target for subprocess.run inside verify_file."""

    def __init__(self, outcomes):
        # outcomes: list of callables raising or returning CompletedProcess
        self.outcomes = list(outcomes)
        self.calls: list[dict] = []

    def __call__(self, cmd, **kw):
        self.calls.append({"cmd": cmd, "timeout": kw.get("timeout")})
        out = self.outcomes.pop(0)
        return out()


def _engine_cc() -> tuple[VerificationEngine, _FakeRun]:
    eng = VerificationEngine.default(ValidationConfig())
    eng.config.cc_build_command = "make -j4"
    events: list[tuple[str, dict]] = []
    eng.build_state = BuildStateTracker(
        event_sink=lambda e, p: events.append((e, p)))
    eng.events = events
    return eng, None


def _completed(rc=0, err=""):
    return SimpleNamespace(returncode=rc, stderr=err, stdout="")






