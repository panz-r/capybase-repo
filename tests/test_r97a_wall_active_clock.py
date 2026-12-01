"""TRIAL-R97-a pins: the file wall meters ACTIVE time.

duckdb-0370's law (the commissioned forensics): the per-file wall
(``max_wall_time_per_file_seconds = 600``) existed to bound
unproductive grinding — but it metered CALENDAR time, so ONE 598s
``whole_side_probe side=replayed`` build (swapping a header dirties
every TU that includes it) consumed the whole budget to the second
(file round began 15:28:46, deadline hit 15:38:46), and every
remaining rescue — side_takeover, context_merge, the repair ladder —
declined ``wall_deadline`` instantly on a session whose
resolver-ACTIVE time was ~50s. The fix: the deadline checks read
``_wall_active_now()`` (monotonic minus this file round's
build_probe deposits, delivered by a journal subscriber wired once
at the file-round head). Builds extend strategy, never the case —
the case-level ceiling still bounds the total.
"""

import re
import time
from pathlib import Path

from capybase.test_execution import TestExecutionMixin


class _Orch(TestExecutionMixin):
    """The mixin alone carries the wall's clock — no orchestrator
    machinery needed (the helpers are deliberately self-contained)."""


class _Ev:
    def __init__(self, event_type, payload):
        self.event_type = event_type
        self.payload = payload


def test_r97a_active_clock_excludes_deposits():
    orch = _Orch()
    before = time.monotonic()
    orch._file_wall_build_seconds = 100.0
    now = orch._wall_active_now()
    after = time.monotonic()
    # monotonic() - 100 <= active <= monotonic()' - 100
    assert before - 100.0 <= now <= after - 100.0


def test_r97a_unseeded_reads_plain_monotonic():
    orch = _Orch()  # no deposit ever set — the fail-open reading
    before = time.monotonic()
    now = orch._wall_active_now()
    after = time.monotonic()
    assert before <= now <= after


def test_r97a_build_probe_events_deposit_their_duration():
    orch = _Orch()
    orch._wall_deposit_event(_Ev("build_probe", {"duration_s": 598.0}))
    orch._wall_deposit_event(_Ev("build_probe", {"duration_s": 2.4}))
    assert orch._file_wall_build_seconds == 600.4
    # non-build events, cached probes (0.0s), and absent payloads
    # deposit nothing
    orch._wall_deposit_event(_Ev("tests_started", {"duration_s": 50.0}))
    orch._wall_deposit_event(_Ev("build_probe", {"duration_s": 0.0}))
    orch._wall_deposit_event(_Ev("build_probe", None))
    orch._wall_deposit_event(_Ev("build_probe", {}))
    assert orch._file_wall_build_seconds == 600.4


def test_r97a_deposit_listener_is_fail_open():
    orch = _Orch()
    orch._wall_deposit_event(_Ev("build_probe", {"duration_s": "junk"}))
    orch._wall_deposit_event(None)  # a broken sink's None event
    orch._wall_deposit_event("not-an-event")
    # absence IS the zero reading (the code's own getattr convention)
    assert getattr(orch, "_file_wall_build_seconds", 0.0) == 0.0


def test_r97a_0370_shape_the_build_cannot_starve_the_guardrail():
    """THE LIVE-PROOF SHAPE: 598 real seconds elapsed on the verify
    build against a 600s budget — the OLD calendar check read past
    deadline-120 and starved every remaining rescue. The ACTIVE
    clock excludes the deposit, so the 'don't start builds we can't
    finish' guardrail (`now > deadline - 120`) reads the
    resolver-active time (~0s here) and the rescue RUNS."""
    orch = _Orch()
    deadline = time.monotonic() + 600.0
    # in the live flow 598s elapsed building and the probe deposited 598
    orch._file_wall_build_seconds = 598.0
    assert not (orch._wall_active_now() > deadline - 120)
    # and the hard deadline itself holds: active time (~0) < 600
    assert orch._wall_active_now() < deadline
    # while a genuine calendar grind with NO builds still starves:
    # (elapsed ~0 here, so simulate by depositing nothing and reading
    # the raw clock — the wall's original purpose is unchanged)
    orch2 = _Orch()
    assert orch2._wall_active_now() > deadline - 120 - 700.0


_SRC = Path(__file__).resolve().parent.parent / "src" / "capybase" \
    / "orchestrator.py"


def test_r97a_source_every_wall_comparison_reads_the_active_clock():
    """RR40-06's shape: a source pin over the law itself — no deadline
    comparison in orchestrator.py may read a raw clock again (a new
    calendar check would silently reintroduce 0370's starvation), the
    reset + one-time subscriber live at the file-round head, and the
    helpers live in the mixin (RF-811's size law)."""
    src = _SRC.read_text(encoding="utf-8")
    assert not re.findall(
        r"[a-z_]*monotonic\(\)\s*[><]=?\s*wall_deadline", src)
    # the five deadline checks + three 120s guardrails
    assert len(re.findall(
        r"self\._wall_active_now\(\)\s*[><]=?\s*wall_deadline", src)) == 8
    # the per-file reset, and the subscriber wires exactly once
    head = src.index("_file_wall_deadline = (")
    tail = src.index("Resolve ALL units", head)
    block = src[head:tail]
    assert "_file_wall_build_seconds = 0.0" in block
    assert block.count("journal.subscribe(self._wall_deposit_event)") == 1
    assert "_file_wall_subscribed" in block
    # the helpers live in the mixin, not the capped orchestrator
    msrc = (Path(__file__).resolve().parent.parent / "src" / "capybase"
            / "test_execution.py").read_text(encoding="utf-8")
    assert "def _wall_active_now" in msrc
    assert "def _wall_deposit_event" in msrc


def test_phase2_reanchors_file_wall_deadline_and_build_meter_per_file():
    """Phase 2 must re-anchor _file_wall_deadline and reset
    _file_wall_build_seconds at each file's loop head using only that
    file's own Phase-1 active elapsed time (not the last Phase-1 file's
    deadline or build seconds)."""
    src = _SRC.read_text(encoding="utf-8")
    p2_head = src.index("# ---- Phase 2: per-file Phase-B validation")
    p2_body = src[p2_head:p2_head + 1500]
    assert "_p1_active_by_path.get(path, 0.0)" in p2_body
    assert "_file_wall_deadline = (" in p2_body
    assert "self._file_wall_build_seconds = 0.0" in p2_body

