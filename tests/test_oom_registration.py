"""The harness registers a process the kernel's OOM killer took during a
case.

A kill inside the trial's cgroup used to end the trial's unit, and the
harness with it: no row was written, and the kit around the trial
registered the kill from the kernel's journal. Where the unit keeps
running after a kill the harness survives it — and what the session
measured afterwards (a suite whose server died, a build whose compiler
died) is the kill's doing, not the resolution's. Such a case takes the
infra-lost row every infra-aware consumer keys on: out of the
denominators, into the re-score queue, the kill count on it.
"""

from __future__ import annotations

import time

from tests.test_live_eval import _load_harness


def _case(m, cid="redis-history-0001"):
    return m.Case(id=cid, path="src/a.c", language="c", base="", current="",
                  replayed="", expected_resolved="", marker_original="a\n",
                  dataset="redis-history")


def test_the_kill_count_comes_from_the_cgroup_s_own_events(tmp_path):
    m = _load_harness()
    root = tmp_path / "cgroup"
    (root / "trial.scope").mkdir(parents=True)
    who = tmp_path / "self.cgroup"
    who.write_text("0::/trial.scope\n")
    events = root / "trial.scope" / "memory.events"
    events.write_text("low 0\nhigh 12\nmax 305\noom 2\noom_kill 2\n"
                      "oom_group_kill 1\n")
    assert m._cgroup_oom_kills(who, root) == 3
    events.write_text("low 0\nhigh 12\nmax 305\noom 2\noom_kill 5\n")
    assert m._cgroup_oom_kills(who, root) == 5
    # a v1 hierarchy, another cgroup's events or no file: nothing is claimed
    who.write_text("12:pids 1\n11:memory 2\n")
    assert m._cgroup_oom_kills(who, root) is None
    who.write_text("0::/elsewhere\n")
    assert m._cgroup_oom_kills(who, root) is None
    assert m._cgroup_oom_kills(tmp_path / "absent", root) is None


def test_a_case_the_killer_struck_takes_the_infra_lost_row():
    """The row is the dead-child row's shape — verdict ESCALATE,
    terminal_reason INFRA_LOST, by its own reason's prefix — with the kill
    count on it; what the session did establish about the content rides
    along, and the wall clock is not the session's to shorten."""
    m = _load_harness()
    session = m.CaseResult(id="redis-history-0001", language="c",
                           dataset="redis-history", marker_free=True)
    session.matches_oracle, session.session_id, session.elapsed = 1.0, "abc", 640.0
    lost = m._oom_lost_row(_case(m), session, 2, wall_s=655.5)
    assert lost.verdict == "ESCALATE" and lost.escalated is True
    assert lost.terminal_reason == "INFRA_LOST"
    assert m._classify_terminal_reason(lost.reason) == "INFRA_LOST"
    assert lost.oom_kills == 2
    assert lost.reason.startswith("memory ceiling killed a process of the case")
    assert "2 process" in lost.reason
    assert lost.elapsed == 655.5
    assert (lost.matches_oracle, lost.marker_free, lost.session_id) == (
        1.0, True, "abc")


def test_the_count_is_read_around_each_case(monkeypatch):
    m = _load_harness()
    case = _case(m)

    def _session_row():
        r = m.CaseResult(id=case.id, language="c", dataset="redis-history")
        r.matches_oracle, r.marker_free, r.build_state = 0.97, True, "pass"
        return r

    stamped = []
    monkeypatch.setattr(m, "_cgroup_oom_kills", lambda *a, **k: 3)
    reads = iter((3, 5))
    monkeypatch.setattr(m, "_cgroup_oom_kills", lambda *a, **k: next(reads))
    row = m._with_oom_registration(
        _session_row, case, t0=time.time() - 700, stamp=stamped.append)
    assert row.terminal_reason == "INFRA_LOST" and row.oom_kills == 2
    assert row.elapsed >= 699                       # the case's own wall
    assert stamped and stamped[0].matches_oracle == 0.97   # the session's row first
    # no kill, or a count that could not be read: the session's row stands
    for pair in ((5, 5), (None, None), (4, None), (None, 4)):
        reads = iter(pair)
        monkeypatch.setattr(m, "_cgroup_oom_kills", lambda *a, **k: next(reads))
        stamped.clear()
        row = m._with_oom_registration(
            _session_row, case, t0=time.time(), stamp=stamped.append)
        assert row.terminal_reason == "" and row.build_state == "pass"
        assert row.matches_oracle == 0.97 and len(stamped) == 1


def test_every_case_runs_under_the_registration():
    """The run loop's one choke point — the worker's row, the timeout row,
    the no-result fallback and every repeat all return through it — is
    where the count is read around the case."""
    from pathlib import Path
    m = _load_harness()
    src = Path(m.__file__).read_text()
    i = src.index("def _execute_case() -> CaseResult:")
    body = src[i:src.index("def _verdict_for(", i)]
    assert "_with_oom_registration(" in body
    # the case is handed over as the thing to run, never run beside it
    assert "_execute_case_once()" not in body
