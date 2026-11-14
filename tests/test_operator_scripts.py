"""RR55-21/22 — the operator-tooling wave: audit_request_ordering's
RR30 seats (the torn-line barrier, the empty-fleet refusal, the full
reuse dict, the pathless census) and seed_memory's idempotency (the
RR30 doubling seat) + the unreadable count. Both scripts are
subprocess-driven end-to-end — their contracts are exit codes and
operator-facing reports, not importable APIs."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
_AUDIT = _SCRIPTS / "audit_request_ordering.py"
_SEED = _SCRIPTS / "seed_memory.py"


def _run(script: Path, *args: str, env_extra: dict | None = None):
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, env=env, timeout=120)


def _journal(flights: Path, case: str, sid: str, lines: list[str]):
    d = flights / case / sid
    d.mkdir(parents=True)
    (d / "journal.jsonl").write_text("\n".join(lines) + "\n")


# ---------------------------------------------------------------------------
# RR55-21 — audit_request_ordering: RR30's both halves + the two new seats
# ---------------------------------------------------------------------------

def test_rr55_21_torn_line_is_a_barrier_not_a_crash(tmp_path):
    """RR55-21(a): one torn journal line killed the audit —
    json.JSONDecodeError, rc=1, no partial report; one torn row in
    thousands forfeited the entire audit signal. The barrier counts
    the row, the audit runs to completion, and the exit code carries
    the drop (rc=2 above the tolerated threshold, default 0)."""
    flights = tmp_path / "flights"
    _journal(flights, "case1", "s1", [
        '{"event_type": "structurally_resolved", "path": "a.py", "seq": 1}',
        '{"event_type": "candidate_generated", "path": "a.py", "seq": 2}',
        '{"event_type": "candidate_gen',  # torn — truncated mid-string
    ])
    out = tmp_path / "out.json"
    r = _run(_AUDIT, "--flights", str(flights), "--json-out", str(out))
    assert r.returncode == 2, (r.returncode, r.stdout, r.stderr)
    report = json.loads(out.read_text())
    # the audit RAN — the good rows were audited, the drop is named
    assert report["sessions"] == 1 and report["draws_total"] == 1
    assert report["ordering_violations"] == []
    assert report["unreadable_journal_rows"] == 1
    # the tolerance knob: one known-torn row is operator-tolerable
    r_ok = _run(_AUDIT, "--flights", str(flights),
                "--max-unreadable", "1")
    assert r_ok.returncode == 0, r_ok.stderr


def test_rr55_21_empty_fleet_refuses_to_certify(tmp_path):
    """RR55-21(b): an EMPTY flights dir (or a journal that never
    materialized) read as a fully-compliant fleet — 0 sessions, 0
    draws, 0 violations, rc=0 — the infra-reads-as-verdict disease
    (a mistyped path suffix is indistinguishable from a
    fleet-fully-deterministic verdict). Zero sessions is a refusal."""
    flights = tmp_path / "flights"
    flights.mkdir()
    r = _run(_AUDIT, "--flights", str(flights))
    assert r.returncode == 1, (r.returncode, r.stdout)
    assert "no journals found" in r.stderr
    r_missing = _run(_AUDIT, "--flights", str(tmp_path / "nowhere"))
    assert r_missing.returncode == 1


def test_rr55_21_full_reuse_dict_and_pathless_census(tmp_path):
    """RR55-21's two new seats: (a) ``exact_reuse_failed`` was counted
    but never reported — a degraded memory-matching subsystem read as
    a clean reuse split; the FULL reuse dict ships now. (b) one
    pathless det event whitelisted every pathless model draw via the
    ``__global__`` sentinel (latent: producer drift dropping ``path``
    converts every draw into evidence-free compliance); pathless
    events are a separate census now — never path-scoped evidence."""
    flights = tmp_path / "flights"
    _journal(flights, "case1", "s1", [
        '{"event_type": "build_probe", "seq": 0}',
        '{"event_type": "candidate_generated", "seq": 1}',
        '{"event_type": "candidate_generated", "seq": 2}',
        '{"event_type": "candidate_generated", "path": "x.py", "seq": 3}',
        '{"event_type": "exact_reuse_failed", "path": "x.py", "seq": 4}',
    ])
    out = tmp_path / "out.json"
    r = _run(_AUDIT, "--flights", str(flights), "--json-out", str(out))
    assert r.returncode == 0, (r.stdout, r.stderr)
    report = json.loads(out.read_text())
    # the full reuse dict — the failed-match count is VISIBLE
    assert report["reuse_events"].get("exact_reuse_failed") == 1
    # the pathless census: 1 det event, 2 draws — and no whitelist:
    # the path-scoped draw with no path-scoped evidence is still the
    # one violation
    assert report["pathless_det_events"] == 1
    assert report["pathless_draws"] == 2
    assert len(report["ordering_violations"]) == 1
    assert report["ordering_violations"][0]["path"] == "x.py"


# ---------------------------------------------------------------------------
# RR55-22 — seed_memory: the RR30 doubling seat + the unreadable count
# ---------------------------------------------------------------------------

def test_rr55_22_seeding_is_idempotent(tmp_path):
    """RR55-22: non-idempotent seeding doubled the corpus per run
    (4 → 8 → 12, rc=0 each) while the docstring's 'run before
    live_eval' recipe made doubling the default workflow — crowding
    BM25/dense retrieval with duplicate seed shapes. The manifest
    rewrite replaces prior seed rows (``source == "seed"``);
    organically-grown rows pass through untouched."""
    sys.path.insert(0, str(_SCRIPTS.parent / "src"))
    from capybase.memory.store import ExperienceStore
    mem = tmp_path / "mem"
    env = {"CAPYBASE_MEMORY_DIR": str(mem)}
    counts = []
    for _ in range(3):
        r = _run(_SEED, env_extra=env)
        assert r.returncode == 0, (r.stdout, r.stderr)
        store = ExperienceStore(mem / "experiences.jsonl")
        counts.append(len(store))
    assert counts == [4, 4, 4], counts  # was 4, 8, 12 at the parent

    # an organically-grown row survives re-seeding
    from capybase.conflict_model import HistoricalExample
    from capybase.memory.store import Experience
    store = ExperienceStore(mem / "experiences.jsonl")
    store.append(Experience(
        example=HistoricalExample(
            summary="organic", base="b\n", current="c\n",
            replayed="r\n", resolved="s\n", source="session"),
        outcome="accepted", language="python", path="org.py",
        retry_count=1))
    r = _run(_SEED, env_extra=env)
    assert r.returncode == 0, r.stderr
    assert "replaced 4 prior seed row(s)" in r.stdout
    store = ExperienceStore(mem / "experiences.jsonl")
    assert len(store) == 5, len(store)
    assert any(e.example.summary == "organic" for e in store)


def test_rr55_22_torn_rows_visible_in_the_operator_count(tmp_path):
    """RR55-22's new seat: the operator-facing count never called
    count_unreadable() — a torn row printed as a clean '15
    experience(s) (15 accepted)' while the store's own barrier
    skipped it. The count names the drop and the exit code carries
    it (the seeding itself still succeeds)."""
    mem = tmp_path / "mem"
    mem.mkdir(parents=True)
    with open(mem / "experiences.jsonl", "w") as fh:
        fh.write('{"torn\n')  # a torn row pre-seeding
    r = _run(_SEED, env_extra={"CAPYBASE_MEMORY_DIR": str(mem)})
    assert r.returncode == 3, (r.returncode, r.stdout, r.stderr)
    assert "1 unreadable" in r.stdout
    assert "unreadable" in r.stderr
    # the seeds still landed (4 accepted) — the drop is reported,
    # not fatal to the seeding itself
    sys.path.insert(0, str(_SCRIPTS.parent / "src"))
    from capybase.memory.store import ExperienceStore
    store = ExperienceStore(mem / "experiences.jsonl")
    assert len(store.accepted()) == 4
    assert store.count_unreadable() >= 1
