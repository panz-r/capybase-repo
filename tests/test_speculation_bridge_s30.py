"""S30-83: THE JOURNAL NAMESPACING FOR SPECULATION EVENTS — the
M13-12 law's bridge seat: speculative telemetry rides the SESSION
journal under the speculation_ namespace (one prefix — the primary
readers filter it from the authoritative flow), the
SpeculationJournal stays the append-only source of truth with its
closed vocabulary enforced THROUGH the bridge, refs mint from the
journal's own monotone counter, and the sink is best-effort
(telemetry-never-blocks)."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.config import Config
from capybase.escalation_snapshot import (
    BRANCH_ATTEMPTED,
    DISCARDED,
    SPEC_STARTED,
    BridgedSpeculationJournal,
    SpeculationJournal,
)
from capybase.orchestrator import Orchestrator


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


def _orch(tmp_path):
    repo = Path(tempfile.mkdtemp(prefix="s30-83-",
                                 dir=str(tmp_path))) / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "k.txt").write_text("x\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "b")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.journal.store_snapshots = False
    return Orchestrator(cfg, repo=str(repo),
                        resolution_engine=None)


def test_the_bridge_flows_both_ways(tmp_path):
    """Every append reaches the SpeculationJournal (the append-only
    source of truth) AND the sink (the namespaced session ride)."""
    seen = []
    j = BridgedSpeculationJournal("sess-1", seen.append)
    # the journal opens with its minted birth event — once per
    # journal, riding the sink like every event
    assert [e.kind for e in j.events()] == [SPEC_STARTED]
    assert len(seen) == 1 and seen[0].kind == SPEC_STARTED
    ev = j.append(SPEC_STARTED, detail="the recovery loop opens")
    assert j.events()[-1] is ev
    assert seen[-1] is ev
    ref = j.next_ref()
    ev2 = j.append(BRANCH_ATTEMPTED, branch_ref=ref,
                   detail="on-demand generation", resources=1.5)
    assert len(j.events()) == 3
    assert seen[-1] is ev2
    assert seen[-1].namespace == "speculation"


def test_the_closed_vocabulary_holds_through_the_bridge(tmp_path):
    """The subclass validates via super() FIRST — a bad kind raises
    AND never reaches the sink; a branch-attributed kind without
    its branch raises the same way."""
    seen = []
    j = BridgedSpeculationJournal("sess-1", seen.append)
    try:
        j.append("not_a_kind")
        raise AssertionError("must raise")
    except ValueError as exc:
        assert "closed set" in str(exc)
    try:
        j.append(DISCARDED)          # branch-attributed, no ref
        raise AssertionError("must raise")
    except ValueError as exc:
        assert "branch_ref is required" in str(exc)
    # nothing beyond the construction-time birth event leaked
    assert [e.kind for e in seen] == [SPEC_STARTED]


def test_a_crashing_sink_never_blocks(tmp_path):
    """Telemetry-never-blocks at the bridge: the append SUCCEEDS on
    the source of truth even when the sink explodes — and the
    S30-83b hardening: the swallow is COUNTED (sink_failures), so
    diagnostics can see the namespaced ride is incomplete (a
    broken journal cannot journal its own brokenness — the count
    is the observable)."""
    def boom(ev):
        raise RuntimeError("sink boom")
    j = BridgedSpeculationJournal("sess-1", boom)
    # the minted birth event's ride failed too — the swallow is
    # counted from open
    assert j.sink_failures == 1
    ev = j.append(SPEC_STARTED, detail="still appended")
    assert j.events()[-1] is ev
    assert j.sink_failures == 2
    j.append(SPEC_STARTED, detail="and again")
    assert j.sink_failures == 3


def test_the_orchestrator_journal_rides_namespaced(tmp_path):
    """The orchestrator accessor: ONE journal per session, its
    appends emitted on the session journal under the speculation_
    namespace with the full payload — the funnel/jury filter by
    the single prefix."""
    orch = _orch(tmp_path)
    j1 = orch._speculation_journal()
    assert orch._speculation_journal() is j1     # built once
    ref = j1.next_ref()
    assert ref.startswith("refs/capybase/spec/")
    j1.append(SPEC_STARTED, detail="the origin probe")
    j1.append(DISCARDED, branch_ref=ref, detail="cheaper evidence",
              resources=0.75)
    evs = [(e.event_type, e.payload) for e in
           orch.journal.read_events()
           if e.event_type.startswith("speculation_")]
    # the birth event opened the ride (minted once per journal),
    # then the manual start, then the discard
    assert [k for k, _ in evs] == ["speculation_started",
                                   "speculation_started",
                                   "speculation_discarded"]
    assert evs[0][1] == {"branch_ref": "",
                         "detail": "speculation journal opened",
                         "resources": 0.0}
    assert evs[1][1] == {"branch_ref": "",
                         "detail": "the origin probe",
                         "resources": 0.0}
    assert evs[2][1]["branch_ref"] == ref
    assert evs[2][1]["resources"] == 0.75
    # and the charge summary still reads from the source of truth
    assert j1.charge_summary() == {"total": 0.75,
                                   "discarded": 0.75, "events": 3}
    # the plain journal is untouched (the base class still works)
    plain = SpeculationJournal("other")
    plain.append(SPEC_STARTED)
    assert len(plain.events()) == 1


def test_the_journal_opens_with_a_minted_start_event(tmp_path):
    """SPEC_STARTED is one of the four kinds the module registers, yet
    no producer could ever emit it — a journal's first event was
    always branch_attempted, so the started/attempted/counterevidence/
    discarded arc the vocabulary promises could never be read back.
    The bridged journal (the one a session actually has) mints it ONCE,
    at open, riding the sink like every event; appends never mint a
    second one."""
    seen = []
    j = BridgedSpeculationJournal("sess-9", seen.append)
    assert [e.kind for e in j.events()] == [SPEC_STARTED]
    assert len(seen) == 1 and seen[0].kind == SPEC_STARTED
    # once per journal: later appends add events, never another mint
    j.append(BRANCH_ATTEMPTED, branch_ref=j.next_ref())
    assert [e.kind for e in j.events()] == [SPEC_STARTED, BRANCH_ATTEMPTED]
    assert len(seen) == 2
    # the birth event is charged like any event (0.0) and the arc reads
    assert j.charge_summary()["events"] == 2
