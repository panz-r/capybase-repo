"""EF+ (S29-255's registration, released): the BUDGET ACCOUNTING
— CostRecord from every expensive mechanism, the session ledger
riding the one journal, the consult (remaining/exhausted), the
model-call wrapper, and the offline fold. v1 ACCOUNTS AND
EXPOSES: no policy consumes the budget (the SA21 shadow-first
precedent).
"""

from __future__ import annotations

import json
from pathlib import Path

from capybase.cost_ledger import (
    BudgetedClient,
    CostLedger,
    CostRecord,
    ResolutionBudget,
    fold_costs,
)


class _Journal:
    """The minimal journal the ledger needs (the emit sink)."""

    def __init__(self):
        self.events = []

    def emit(self, event_type, payload=None, **fields):
        self.events.append((event_type, payload, fields))
        return self.events[-1]


class _FakeClient:
    """The fake model (the gate-parity harness shape)."""

    def __init__(self, *, latency_ms=None, usage=(None, None)):
        self.latency_ms = latency_ms
        self.usage = usage
        self.calls = 0

    def complete(self, messages, *, model, temperature,
                 max_tokens, json_mode):
        from capybase.adapters.llm_openai import LLMResponse
        self.calls += 1
        return LLMResponse(text="{}", latency_ms=self.latency_ms,
                           usage_prompt_tokens=self.usage[0],
                           usage_completion_tokens=self.usage[1])


def test_the_strict_store():
    r = CostRecord(mechanism="model", wall_ms=12,
                   model_calls=1, tokens=90)
    back = CostRecord.from_dict(r.to_dict())
    assert back == r
    # garbled shapes are REFUSED, never defaulted
    assert CostRecord.from_dict({}) is None
    assert CostRecord.from_dict({"mechanism": ""}) is None
    assert CostRecord.from_dict(
        {"mechanism": "m", "wall_ms": "12"}) is None
    assert CostRecord.from_dict(
        {"mechanism": "m", "wall_ms": True}) is None
    assert CostRecord.from_dict(
        {"mechanism": "m", "wall_ms": 1, "tokens": "9"}) is None
    assert CostRecord.from_dict("not a dict") is None


def test_the_ledger_charges_the_journal():
    j = _Journal()
    led = CostLedger(j)
    led.charge(CostRecord(mechanism="test_gate", wall_ms=40,
                          process_launches=1), step=1)
    led.charge(CostRecord(mechanism="model", wall_ms=120,
                          model_calls=2, tokens=800))
    assert [e[0] for e in j.events] == ["cost_recorded"] * 2
    assert j.events[0][2].get("step_index") == 1
    totals = led.totals()
    assert totals["records"] == 2 and totals["wall_ms"] == 160
    assert totals["model_calls"] == 2 and totals["tokens"] == 800
    assert totals["process_launches"] == 1
    by = led.by_mechanism()
    assert set(by) == {"test_gate", "model"}
    assert by["model"]["wall_ms"] == 120
    # the ledger charges records, never garbage
    try:
        led.charge({"mechanism": "x"})
        raised = False
    except ValueError:
        raised = True
    assert raised


def test_the_consult():
    j = _Journal()
    led = CostLedger(j)
    unb = ResolutionBudget(wall_ms=None, ledger=led)
    assert unb.remaining_wall_ms() is None
    assert unb.exhausted is False   # unbounded never exhausts
    led.charge(CostRecord(mechanism="model", wall_ms=1000))
    assert unb.remaining_wall_ms() is None

    bounded = ResolutionBudget(wall_ms=1500, ledger=led)
    assert bounded.remaining_wall_ms() == 500
    assert bounded.exhausted is False
    led.charge(CostRecord(mechanism="test_gate", wall_ms=600))
    assert bounded.remaining_wall_ms() == 0
    assert bounded.exhausted is True
    # the snapshot carries both sides (spent + remaining)
    snap = bounded.snapshot()
    assert snap["wall_budget_ms"] == 1500
    assert snap["remaining_wall_ms"] == 0
    assert snap["spent"]["wall_ms"] == 1600  # overspent, honest
    # a negative or non-int budget is refused
    for bad in (-1, "x", True, 1.5):
        try:
            ResolutionBudget(wall_ms=bad, ledger=led)
            ok = False
        except ValueError:
            ok = True
        assert ok


def test_the_budgeted_client():
    j = _Journal()
    led = CostLedger(j)
    inner = _FakeClient(latency_ms=42, usage=(100, 20))
    wrapped = BudgetedClient(inner, led)
    resp = wrapped.complete([], model="m", temperature=0.0,
                            max_tokens=10, json_mode=True)
    assert resp is not None and inner.calls == 1
    rec = led.records[-1]
    assert rec.mechanism == "model"
    assert rec.wall_ms == 42          # the response's own latency
    assert rec.model_calls == 1
    assert rec.tokens == 120          # prompt + completion
    # no latency on the response -> the wrapper's own clock
    inner2 = _FakeClient(latency_ms=None)
    wrapped2 = BudgetedClient(inner2, CostLedger(j))
    wrapped2.complete([], model="m", temperature=0.0,
                      max_tokens=10, json_mode=True)
    rec2 = j and wrapped2._ledger.records[-1]
    assert rec2.wall_ms >= 0 and rec2.tokens == 0  # honest zero


def test_the_budgeted_client_books_the_client_s_float_latency():
    """The production client measures latency in milliseconds as a
    float. The latency-first wall admitted only an int, so on every
    production call the wrapper's own clock replaced the client's
    measurement (retry sleeps included), where the ledger says it books
    the client's."""
    j = _Journal()
    led = CostLedger(j)
    BudgetedClient(_FakeClient(latency_ms=42.5, usage=(1, 1)), led).complete(
        [], model="m", temperature=0.0, max_tokens=10, json_mode=True)
    assert led.records[-1].wall_ms == 42        # the response's own, in ms

    # a bool is no measurement, and neither is a negative one: the
    # wrapper's clock stands in (an int, and not the bool's 1)
    for not_a_measure in (True, -1.0):
        led2 = CostLedger(j)
        BudgetedClient(_FakeClient(latency_ms=not_a_measure), led2).complete(
            [], model="m", temperature=0.0, max_tokens=10, json_mode=True)
        booked = led2.records[-1].wall_ms
        assert isinstance(booked, int) and booked != 1


def _write_journal(path: Path, rows: list[dict],
                   extra_lines=()):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({
        "seq": i + 1, "session_id": "s1",
        "timestamp": "2026-10-10T00:00:00+00:00",
        "event_type": "cost_recorded", "payload": r})
        for i, r in enumerate(rows)]
    lines.extend(extra_lines)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_the_offline_fold(tmp_path):
    rows = [
        {"mechanism": "model", "wall_ms": 100,
         "model_calls": 1, "tokens": 50},
        {"mechanism": "test_gate", "wall_ms": 200,
         "process_launches": 1},
        {"mechanism": "semantic_probe", "wall_ms": 300,
         "process_launches": 8},
    ]
    _write_journal(tmp_path / "s1" / "journal.jsonl", rows)
    report = fold_costs([tmp_path])
    ov = report["overall"]
    assert ov["sessions"] == 1 and ov["records"] == 3
    assert ov["wall_ms"] == 600
    assert ov["model_calls"] == 1 and ov["tokens"] == 50
    assert ov["process_launches"] == 9
    assert report["by_mechanism"]["model"]["wall_ms"] == 100
    assert report["unreadable"] == 0
    # garbled rows are counted and named, never a crash:
    # a torn line, a non-object line, a wrong-shaped payload
    _write_journal(tmp_path / "s2" / "journal.jsonl", [],
                   extra_lines=["{torn", "[1, 2]",
                                json.dumps({
                                    "event_type":
                                        "cost_recorded",
                                    "payload": {"mechanism":
                                                "m"}})])
    report2 = fold_costs([tmp_path])
    assert report2["unreadable"] == 3
    assert report2["overall"]["records"] == 3  # unchanged
    # an empty root folds clean zeros
    empty = tmp_path / "empty"
    empty.mkdir()
    report3 = fold_costs([empty])
    assert report3["overall"]["sessions"] == 0


def test_the_live_flow_charges(tmp_path):
    """THE LIVE SEAM: a real candidate flow (the gate-parity
    harness shape) journals cost_recorded events from the
    wired sites — the model call (the wrapped fake client),
    the test gate, and the semantic probe — without changing
    the flow's outcome (accounting is observation)."""
    import os
    import sys

    from tests.conftest import git
    from capybase.candidate_ref import run_candidate_rebase
    from capybase.config import Config
    from capybase.resolution_engine import ResolutionEngine

    repo = tmp_path / "live"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("t = 10\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("t = 20\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("t = 30\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T")
    git(repo, "checkout", "-q", "feat")

    from capybase.adapters.llm_openai import LLMResponse

    class _Client:
        def complete(self, messages, *, model, temperature,
                     max_tokens, json_mode):
            return LLMResponse(text=json.dumps(
                {"resolved_text": "t = 20",
                 "explanation": "splice",
                 "self_reported_confidence": 0.8}))

    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    saved = {k: os.environ.get(k) for k in
             ("CAPYBASE_REPLAY_PLANNER",
              "CAPYBASE_PATCH_MAP_TRANSPORT")}
    os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"] = "0"
    os.environ.pop("CAPYBASE_REPLAY_PLANNER", None)
    try:
        report = run_candidate_rebase(
            cfg, repo, "main",
            resolution_engine=ResolutionEngine(
                cfg.model, client=_Client()))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    assert report.escalated is False   # accounting changed nothing

    journal = Path(report.state_path).parent / "session" \
        / "journal.jsonl"
    events = [json.loads(l) for l in
              journal.read_text().splitlines()]
    costs = [e["payload"] for e in events
             if e["event_type"] == "cost_recorded"]
    mechs = {c["mechanism"] for c in costs}
    # all three wired sites charged
    assert "model" in mechs
    assert "test_gate" in mechs
    assert "semantic_probe" in mechs
    model_rows = [c for c in costs if c["mechanism"] == "model"]
    assert model_rows and model_rows[0]["model_calls"] == 1
    probe_rows = [c for c in costs
                  if c["mechanism"] == "semantic_probe"]
    assert probe_rows and probe_rows[0]["process_launches"] >= 4
    # the offline fold reads the same journals back
    folded = fold_costs([journal.parent])
    assert folded["overall"]["records"] == len(costs)
    assert folded["overall"]["model_calls"] \
        == sum(c["model_calls"] for c in costs)


def test_the_cli_dispatch(tmp_path, capsys):
    from capybase.cli import main

    _write_journal(tmp_path / "journal.jsonl", [
        {"mechanism": "model", "wall_ms": 10,
         "model_calls": 1, "tokens": 5}])
    rc = main(["costs", str(tmp_path), "--by-mechanism"])
    assert rc == 0
    out = capsys.readouterr().out
    assert '"wall_ms": 10' in out
    assert '"model"' in out
    assert "unreadable rows: 0" in out


def test_rr16_50_many_samples_charge_once_per_request():
    """RR16-50: the API's usage dict is REQUEST-scoped — prompt and
    completion tokens are the TOTALS for the whole n-sample request —
    and _read_many copies them onto every response; _charge summed
    them per response, charging the request N-fold (probe pre-fix:
    5 x (4000+1000) = 25000 charged for one 5000-token request) and
    tripping budgets at a fifth of the true spend. Raw identity is
    the request proxy: shared raw charged once; distinct raws
    (distinct requests) each charged; a rawless response charges as
    its own."""
    from types import SimpleNamespace as NS
    from capybase.cost_ledger import BudgetedClient, CostLedger

    class J:
        def emit(self, *a, **k):
            pass

    raw = {"usage": {"prompt_tokens": 4000, "completion_tokens": 1000}}
    resps = [NS(text=f"t{i}", raw=raw, usage_prompt_tokens=4000,
                usage_completion_tokens=1000, latency_ms=10)
             for i in range(5)]

    class Inner:
        def complete_many(self, *a, **k):
            return resps

    ledger = CostLedger(J())
    BudgetedClient(Inner(), ledger).complete_many(
        [], model="m", temperature=0.0, max_tokens=10,
        json_mode=False, n=5)
    assert ledger.records[0].tokens == 5000   # pre-fix: 25000
    # RR20-43 EVOLVED: 5 samples over ONE shared raw are ONE request —
    # the call count follows the same raw-identity law as the tokens
    # (the old len(resps)=5 was the N-fold inflation 43 fixes).
    assert ledger.records[0].model_calls == 1

    # distinct raws = distinct requests: each charged its own usage
    r1, r2 = {"u": 1}, {"u": 2}
    resps2 = [NS(text="a", raw=r1, usage_prompt_tokens=100,
                 usage_completion_tokens=10, latency_ms=5),
              NS(text="b", raw=r2, usage_prompt_tokens=200,
                 usage_completion_tokens=20, latency_ms=5)]

    class Inner2:
        def complete_many(self, *a, **k):
            return resps2

    ledger2 = CostLedger(J())
    BudgetedClient(Inner2(), ledger2).complete_many(
        [], model="m", temperature=0.0, max_tokens=10,
        json_mode=False, n=2)
    assert ledger2.records[0].tokens == 330

    # the single-response path is unchanged
    class Inner3:
        def complete(self, *a, **k):
            return NS(text="x", raw={"u": 3},
                      usage_prompt_tokens=50,
                      usage_completion_tokens=5, latency_ms=3)

    ledger3 = CostLedger(J())
    BudgetedClient(Inner3(), ledger3).complete(
        [], model="m", temperature=0.0, max_tokens=10,
        json_mode=False)
    assert ledger3.records[0].tokens == 55


def test_rr17_27_step_zero_is_a_real_step_index():
    """RR17-27 (fails pre-fix): the orchestrator's step counter
    starts at 0, and `step or None` coerced the first step's charge
    to step_index=None — while every sibling emit in the same step
    carried 0 — so step-grouped folds missed all step-0 cost events.
    Step 0 now emits 0; an ABSENT step (the model wrapper's charges,
    which have no step bookkeeping) stays None."""
    j = _Journal()
    led = CostLedger(j)
    led.charge(CostRecord(mechanism="semantic_probe", wall_ms=10,
                          process_launches=4), step=0)
    led.charge(CostRecord(mechanism="model", wall_ms=120,
                          model_calls=1, tokens=10))
    assert j.events[0][2].get("step_index") == 0   # pre-fix: None
    assert j.events[1][2].get("step_index") is None  # absent, not 0


def test_rr17_28_the_fold_survives_a_vanishing_journal(tmp_path):
    """RR17-28 leg 1 (fails pre-fix): a journal deleted between glob
    and sort (a scratch sweep racing the fold) crashed the whole fold
    with FileNotFoundError from the sort key — against the reader's
    own contract ('never a crash'). The vanished file now sorts
    oldest and the is_file() gate drops it; the surviving sessions
    still fold."""
    from unittest.mock import patch
    tmp = tmp_path / "rr1728a"
    live = tmp / "a" / "s1"
    _write_journal(live / "journal.jsonl",
                   [{"mechanism": "model", "wall_ms": 10}])
    doomed = tmp / "b" / "s2"; doomed.mkdir(parents=True)
    (doomed / "journal.jsonl").write_text("{}\n")

    real_glob = Path.glob

    def rigged(self, pattern):
        if pattern.endswith("journal.jsonl"):
            (doomed / "journal.jsonl").unlink()
            return iter([doomed / "journal.jsonl",
                         live / "journal.jsonl"])
        return real_glob(self, pattern)

    with patch.object(Path, "glob", rigged):
        out = fold_costs([tmp])
    assert out["overall"]["records"] == 1
    assert out["overall"]["wall_ms"] == 10


def test_rr17_28_alias_spellings_are_one_session(tmp_path):
    """RR17-28 leg 2 (fails pre-fix): the same session journal
    reached through a symlink alias and a '..'-spelled root was
    TRIPLE-counted in the overall totals (records 3, wall 30 for one
    10ms record) — the seen-set held raw relative spellings. Dedup
    is now on the resolved directory: one session, one count."""
    tmp = tmp_path / "rr1728b"
    sub = tmp / "sub" / "s1"
    _write_journal(sub / "journal.jsonl",
                   [{"mechanism": "model", "wall_ms": 10}])
    (tmp / "sublink").symlink_to(tmp / "sub")
    out = fold_costs([tmp / "sub", tmp / "sublink",
                      tmp / "./sub/../sub"])
    assert out["overall"]["records"] == 1        # pre-fix: 3
    assert out["overall"]["wall_ms"] == 10       # pre-fix: 30


def test_rr18_52_unlabeled_sessions_count_individually(tmp_path):
    """RR18-52 (fails pre-fix): fold_costs keyed unlabeled
    cost_recorded events under "" — N distinct session
    directories with hand-written journals (no top-level
    session_id; the harness/legacy shape — capybase's own
    journal.emit always stamps it) collapsed into ONE session and
    the overall count read 1 for N (probe pre-fix: 3 dirs ->
    sessions=1, key '')."""
    import json

    from capybase.cost_ledger import fold_costs

    for name in ("session_01", "session_02", "session_03"):
        d = tmp_path / name
        d.mkdir()
        (d / "journal.jsonl").write_text(json.dumps({
            "event_type": "cost_recorded",
            "payload": {"mechanism": "llm", "wall_ms": 10,
                        "process_launches": 1, "model_calls": 1,
                        "tokens": 5, "bytes_scanned": 0,
                        "files_inspected": 0},
        }) + "\n")
    rep = fold_costs([tmp_path])
    assert rep["overall"]["sessions"] == 3
    # RR39-45 moved-law carry: the fallback identity is the RESOLVED
    # directory (the basename is not unique across roots), so the
    # keys carry the resolved paths.
    assert set(rep["sessions"]) == {
        str((tmp_path / n).resolve())
        for n in ("session_01", "session_02", "session_03")}
    # an EXPLICIT session_id still wins over the directory name
    d = tmp_path / "session_04"
    d.mkdir()
    (d / "journal.jsonl").write_text(json.dumps({
        "event_type": "cost_recorded", "session_id": "explicit-s",
        "payload": {"mechanism": "llm", "wall_ms": 1,
                    "process_launches": 0, "model_calls": 0,
                    "tokens": 0, "bytes_scanned": 0,
                    "files_inspected": 0},
    }) + "\n")
    rep2 = fold_costs([tmp_path])
    assert rep2["overall"]["sessions"] == 4
    assert "explicit-s" in rep2["sessions"]
    assert "session_04" not in rep2["sessions"]


def test_rr20_43_many_samples_charge_one_call():
    """RR20-43 (fails pre-fix: model_calls charged len(resps)=N for
    ONE n-sample request — a 5-sample consensus call read as 5 calls
    and max_model_calls exhausted at a fifth of the true count): the
    call count follows the same raw-identity law the token side has
    carried since RR16-50 — one shared raw is one request."""
    from capybase.cost_ledger import BudgetedClient, CostLedger

    class J:
        def emit(self, *a, **k):
            pass

    ledger = CostLedger(J())
    inner = type("Inner", (), {})()

    class R:
        def __init__(self):
            self.raw = object()          # ONE shared payload
            self.usage_prompt_tokens = 10
            self.usage_completion_tokens = 5

    shared = R()
    inner.complete_many = staticmethod(
        lambda *a, **kw: [shared] * 5)   # 5 samples, 1 request
    bc = BudgetedClient(inner, ledger)
    bc.complete_many(messages=[], model="m", temperature=0.0,
                     max_tokens=10, json_mode=False, n=5)
    rec = ledger.records[-1]
    assert rec.model_calls == 1          # pre-fix: 5
    assert rec.tokens == 15              # tokens already deduped


def test_rr23_09_failed_calls_still_charge_the_ledger():
    """RR23-09 (fails pre-fix): a model call that RAISES still
    burned its wall and its attempt — complete/complete_many
    charge the failure (wall from the wrapper's own clock, ONE
    model call even under n samples, tokens the honest 0) and
    then propagate the exception untouched, so a budget riding
    the ledger SPENDS through an outage instead of reporting
    full headroom while retry storms burn the clock."""
    import time
    from types import SimpleNamespace as NS

    import pytest

    class Inner:
        def complete(self, *a, **k):
            time.sleep(0.02)
            raise TimeoutError("server hung")
        def complete_many(self, *a, **k):
            time.sleep(0.02)
            raise ConnectionError("reset mid-request")

    ledger = CostLedger(_Journal())
    bc = BudgetedClient(Inner(), ledger)
    with pytest.raises(TimeoutError):
        bc.complete([], model="m", temperature=0.0,
                    max_tokens=10, json_mode=False)
    with pytest.raises(ConnectionError):
        bc.complete_many([], model="m", temperature=0.0,
                         max_tokens=10, json_mode=False, n=5)
    # two failed requests -> two charges: each its own wall, ONE
    # call (complete_many n=5 is still one request), tokens 0
    # (no usage block ever arrived — no guessed tokens)
    assert len(ledger.records) == 2          # pre-fix: 0 charges
    for rec in ledger.records:
        assert rec.mechanism == "model"
        assert rec.model_calls == 1
        assert rec.tokens == 0
        assert rec.wall_ms >= 10             # the burned wall landed
    # THE CONSULT LEG — the report's cascade: through the outage
    # the budget SPENDS (40ms+ charged against a 25ms ceiling)
    budget = ResolutionBudget(wall_ms=25, ledger=ledger)
    assert budget.remaining_wall_ms() == 0   # pre-fix: 25, full
    assert budget.exhausted                  # pre-fix: False

    # the materialization boundary: list() runs INSIDE the try, so
    # a generator torn mid-stream is a FAILED request (charged as
    # one attempt), and the caller never sees the raw iterator
    class TornGen:
        def complete_many(self, *a, **k):
            yield NS(latency_ms=7, usage_prompt_tokens=None,
                     usage_completion_tokens=None, raw=None)
            raise RuntimeError("torn mid-stream")

    led3 = CostLedger(_Journal())
    with pytest.raises(RuntimeError):
        BudgetedClient(TornGen(), led3).complete_many(
            [], model="m", temperature=0.0, max_tokens=10,
            json_mode=False, n=2)
    assert len(led3.records) == 1            # pre-fix: 0
    assert led3.records[0].model_calls == 1

    # success paths unchanged (controls): latency still wins on
    # complete, and complete_many still hands back the list the
    # pre-fix code always materialized
    class GenInner:
        def complete(self, *a, **k):
            return NS(latency_ms=7, usage_prompt_tokens=None,
                      usage_completion_tokens=None, raw=None)
        def complete_many(self, *a, **k):
            yield NS(latency_ms=7, usage_prompt_tokens=None,
                     usage_completion_tokens=None, raw=None)

    led2 = CostLedger(_Journal())
    bc2 = BudgetedClient(GenInner(), led2)
    bc2.complete([], model="m", temperature=0.0, max_tokens=10,
                 json_mode=False)
    assert led2.records[-1].wall_ms == 7     # latency preference
    out = bc2.complete_many([], model="m", temperature=0.0,
                            max_tokens=10, json_mode=False, n=1)
    assert isinstance(out, list)             # caller gets a list
    assert led2.records[-1].model_calls == 1
