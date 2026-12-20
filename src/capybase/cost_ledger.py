"""EF+ (S29-255's registration, released now): BUDGET ACCOUNTING
on the evidence fabric — CostRecord{wall time, process launches,
model calls, tokens, bytes scanned, files inspected} from every
expensive mechanism, so policies can see the REMAINING
resolution budget instead of each subsystem inventing its own
timeout.

THE DOCTRINE (the SA21 shadow-first precedent): v1 ACCOUNTS AND
EXPOSES — every charge rides the ONE session journal as a
``cost_recorded`` event (no side channel), the consult API
(``ResolutionBudget``) answers remaining/exhausted from the
ledger, and the offline fold (``fold_costs``) builds the
evaluation table the registration names (PASS rate vs CPU time
vs model calls vs validation time). The budget IS consulted by
policy: M10-7's eligibility gate (``_budget_blocks``) makes mechanisms
ineligible from these totals against the config cap beside the
resolution budget — the flip the v1 doctrine deferred, landed.

THE SEAMS v1 instruments (each an honest boundary, not a
scatter of call sites):
- the ENGINE'S CLIENT (one wrapper covers every model call the
  resolution engine makes — wall from the response's own
  latency_ms when present, else measured; tokens from the
  usage block when the server sent one);
- the TEST GATE (one timed charge per gate run);
- the SEMANTIC PROBES (the four-version differential run:
  wall measured, launches counted from the report — 4 per
  probe by the executor's construction).
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path

#: the journal event (the one session journal, no side channel)
COST_EVENT = "cost_recorded"


@dataclass(frozen=True)
class CostRecord:
    """One mechanism's charge. The registration's fields
    verbatim: wall time, process launches, model calls, tokens,
    bytes scanned, files inspected. ``mechanism`` names the
    spender; ``wall_ms`` is required (a charge without a cost
    is not a charge); the counts default zero and are
    int-validated when present (the P73 store law:
    garbled-not-defaulted)."""

    mechanism: str
    wall_ms: int
    process_launches: int = 0
    model_calls: int = 0
    tokens: int = 0
    bytes_scanned: int = 0
    files_inspected: int = 0

    def to_dict(self) -> dict:
        return dict(asdict(self))

    @classmethod
    def from_dict(cls, d: dict) -> "CostRecord | None":
        if not isinstance(d, dict) or not isinstance(
                d.get("mechanism"), str) \
                or not d.get("mechanism"):
            return None
        try:
            wall = d.get("wall_ms")
            if isinstance(wall, bool) or not isinstance(wall, int):
                return None
            kwargs = {}
            for name in ("process_launches", "model_calls",
                         "tokens", "bytes_scanned",
                         "files_inspected"):
                v = d.get(name, 0)
                if isinstance(v, bool) or not isinstance(v, int):
                    return None
                kwargs[name] = v
            return cls(mechanism=d["mechanism"],
                       wall_ms=wall, **kwargs)
        except (KeyError, TypeError):
            return None


class CostLedger:
    """The session accumulator: every charge emits the journal
    event AND lands in the in-memory totals (the consult reads
    the live accumulator; the fold reads the journal — the two
    agree by construction, one emit path)."""

    def __init__(self, journal) -> None:
        self._journal = journal
        self.records: list[CostRecord] = []

    def charge(self, record: CostRecord, *, step: int | None = None) -> None:
        if not isinstance(record, CostRecord):
            raise ValueError(
                "the ledger charges CostRecords, got "
                f"{type(record).__name__}")
        self.records.append(record)
        # RR17-27: step 0 is a REAL step (the orchestrator's counter
        # starts at 0; every sibling emit in that step carries
        # step_index=0) — `step or None` coerced the first step's
        # charges to None, leaving step-0 cost events invisible to
        # step-grouped folds. Only an ABSENT step is unattributed.
        self._journal.emit(COST_EVENT, record.to_dict(),
                           step_index=step)

    # -- the views (the consult and the report read these) --
    def total_wall_ms(self) -> int:
        return sum(r.wall_ms for r in self.records)

    def totals(self) -> dict:
        return {
            "records": len(self.records),
            "wall_ms": self.total_wall_ms(),
            "process_launches": sum(
                r.process_launches for r in self.records),
            "model_calls": sum(
                r.model_calls for r in self.records),
            "tokens": sum(r.tokens for r in self.records),
            "bytes_scanned": sum(
                r.bytes_scanned for r in self.records),
            "files_inspected": sum(
                r.files_inspected for r in self.records),
        }

    def by_mechanism(self) -> dict:
        out: dict[str, dict] = {}
        for r in self.records:
            row = out.setdefault(r.mechanism, {
                "records": 0, "wall_ms": 0,
                "process_launches": 0, "model_calls": 0,
                "tokens": 0, "bytes_scanned": 0,
                "files_inspected": 0})
            row["records"] += 1
            row["wall_ms"] += r.wall_ms
            row["process_launches"] += r.process_launches
            row["model_calls"] += r.model_calls
            row["tokens"] += r.tokens
            row["bytes_scanned"] += r.bytes_scanned
            row["files_inspected"] += r.files_inspected
        return out


class ResolutionBudget:
    """The policy-facing consult: what remains of the session's
    resolution budget. v1 carries the WALL budget (the
    registration's first dimension); ``None`` (the default)
    means UNBOUNDED — accounting without a ceiling, the honest
    default until a policy is gated to consume it."""

    def __init__(self, *, wall_ms: "int | None" = None,
                 ledger: CostLedger) -> None:
        if wall_ms is not None and (isinstance(wall_ms, bool)
                                    or not isinstance(wall_ms, int)
                                    or wall_ms < 0):
            raise ValueError(
                "the wall budget is non-negative whole "
                "milliseconds or None (unbounded)")
        self.wall_ms = wall_ms
        self._ledger = ledger

    def remaining_wall_ms(self) -> "int | None":
        """None when unbounded; else max(0, total - spent)."""
        if self.wall_ms is None:
            return None
        return max(0, self.wall_ms
                   - self._ledger.total_wall_ms())

    @property
    def exhausted(self) -> bool:
        """True only under a set budget that is spent — an
        unbounded session never exhausts (the honest default:
        accounting is observation, not enforcement)."""
        rem = self.remaining_wall_ms()
        return rem is not None and rem <= 0

    def snapshot(self) -> dict:
        return {
            "wall_budget_ms": self.wall_ms,
            "remaining_wall_ms": self.remaining_wall_ms(),
            "exhausted": self.exhausted,
            "spent": self._ledger.totals(),
        }


class BudgetedClient:
    """The model-call seam: wraps ANY LLMClient (the engine's
    own or a test fake) so every completion charges the ledger
    — wall from the response's ``latency_ms`` when the client
    measured it, else the wrapper's own clock; tokens from the
    usage block when the server sent one (0 is honest: no
    usage, no guessed tokens). A FAILED call charges too
    (RR23-09): the wall it burned and its one attempt land in
    the ledger, then the exception propagates — a budget that
    only sees successes is blind through exactly the outages
    it exists to bound."""

    def __init__(self, inner, ledger: CostLedger) -> None:
        self._inner = inner
        self._ledger = ledger

    def _charge(self, responses, wall_ms: int, calls: int) -> None:
        # RR16-50: charge once per underlying REQUEST. complete_many's
        # responses share ONE raw payload (the API's usage dict is
        # request-scoped: prompt_tokens and completion_tokens are the
        # TOTALS for the whole n-sample request), and each response
        # carries those totals — summing them charged the request
        # N-fold (5 samples x (P+C) for one P+C request), tripping
        # budgets at a fifth of the true spend. Raw identity is the
        # request proxy: shared raw = one request's totals (charged
        # once); distinct raws = distinct requests (each charged) —
        # correct in both adapter worlds; a rawless response charges
        # as its own.
        tokens = 0
        seen_raw: set[int] = set()
        for resp in responses:
            raw = getattr(resp, "raw", None)
            if raw is not None:
                if id(raw) in seen_raw:
                    continue
                seen_raw.add(id(raw))
            p = getattr(resp, "usage_prompt_tokens", None)
            c = getattr(resp, "usage_completion_tokens", None)
            tokens += (p or 0) + (c or 0)
        self._ledger.charge(CostRecord(
            mechanism="model", wall_ms=wall_ms,
            model_calls=calls, tokens=tokens))

    def complete(self, messages, *, model, temperature,
                 max_tokens, json_mode):
        started = time.monotonic()
        resp = None
        try:
            resp = self._inner.complete(
                messages, model=model, temperature=temperature,
                max_tokens=max_tokens, json_mode=json_mode)
            return resp
        finally:
            # RR23-09: the charge must outlive the call's FAILURE —
            # a timed-out request still spent its wall and its
            # attempt, and a budget blind to failed calls reports
            # full headroom through an outage (retry storms). The
            # exception itself propagates untouched; only the
            # accounting is made whole. A resp-less exit charges
            # the wrapper's own clock — no usage block arrived, so
            # tokens stay the honest 0. The charge itself is
            # guarded: the ledger's journal append is an unguarded
            # write, and an OSError raised HERE would REPLACE the
            # model call's own exception (the engine's failure-kind
            # routing would read a ledger fault as the request's
            # categorized failure) — a lost charge must not wear
            # the call's clothes.
            try:
                if resp is not None:
                    latency = getattr(resp, "latency_ms", None)
                    # the client measures in milliseconds as a float
                    # (the transport's timing stamp); a bool is no
                    # measurement, and neither is a negative one
                    measured = (isinstance(latency, (int, float))
                                and not isinstance(latency, bool)
                                and latency >= 0)
                    wall = (int(latency) if measured
                            else int((time.monotonic() - started) * 1000))
                    self._charge([resp], wall, 1)
                else:
                    self._ledger.charge(CostRecord(
                        mechanism="model", wall_ms=int(
                            (time.monotonic() - started) * 1000),
                        model_calls=1))
            except Exception:  # noqa: BLE001 — accounting never
                pass           # outranks the call's own verdict

    def complete_many(self, messages, *, model, temperature,
                      max_tokens, json_mode, n):
        started = time.monotonic()
        resps = None
        try:
            # materialized INSIDE the try: a raising generator is a
            # failed request (charged as one), and the caller keeps
            # receiving the list the pre-fix code always handed back
            resps = list(self._inner.complete_many(
                messages, model=model, temperature=temperature,
                max_tokens=max_tokens, json_mode=json_mode, n=n))
            return resps
        finally:
            wall = int((time.monotonic() - started) * 1000)
            # RR20-43: complete_many is ONE request with n samples — the
            # old len(resps) charged model_calls N-fold (a 5-sample
            # consensus call read as 5 calls), exhausting max_model_calls
            # at a fifth of the true request count. The token side
            # already dedupes by raw identity (RR16-50); the call side
            # now counts distinct raws with the same law (a rawless
            # response is its own call).
            # RR23-09: same law as complete — a FAILED request
            # charges its wall and its ONE attempt (it is still one
            # request), the exception propagating untouched — so the
            # charge body is guarded here too (complete's twin: a
            # ledger fault must not replace the request's own
            # categorized failure).
            try:
                if resps is not None:
                    _seen: set[int] = set()
                    _calls = 0
                    for r in resps:
                        raw = getattr(r, "raw", None)
                        if raw is not None:
                            if id(raw) in _seen:
                                continue
                            _seen.add(id(raw))
                        _calls += 1
                    self._charge(resps, wall, _calls)
                else:
                    self._ledger.charge(CostRecord(
                        mechanism="model", wall_ms=wall,
                        model_calls=1))
            except Exception:  # noqa: BLE001 — accounting never
                pass           # outranks the call's own verdict

    def __getattr__(self, name):
        # a thin pass-through: the wrapper is the client's
        # interface plus the charge, nothing else hidden
        return getattr(self._inner, name)


def fold_costs(roots) -> dict:
    """The offline fold: scan roots for retained session
    journals and total the cost_recorded events (the
    evaluation-table source: PASS rate vs CPU time vs model
    calls, per session and overall). Tolerant per the house
    reader contract: torn lines and wrong-shaped rows are
    COUNTED AND NAMED (unreadable), never a crash, never
    counted toward the totals."""
    sessions: dict[str, dict] = {}
    unreadable = 0
    mech_total: dict[str, dict] = {}
    seen: set = set()
    for root in roots:
        root = Path(root)
        if (root / "journal.jsonl").is_file():
            candidates = [root / "journal.jsonl"]
        elif root.is_file() and root.name == "journal.jsonl":
            # the scan's own law: roots are journal files or
            # directories — a file root is its own journal
            candidates = [root]
        else:
            def _safe_mtime(p: Path) -> float:
                # RR17-28: a journal can vanish between glob and
                # sort (a scratch sweep racing the fold) — the sort
                # key must not crash the fold (the reader's own
                # contract: never a crash); a vanished file sorts
                # oldest and the is_file() gate below drops it.
                try:
                    return p.stat().st_mtime
                except OSError:
                    return 0.0
            candidates = sorted(
                root.glob("**/journal.jsonl"),
                key=_safe_mtime, reverse=True)
        for journal in candidates:
            if not journal.is_file():
                continue          # a non-file journal isn't one
            try:
                # RR17-28: dedup on the CANONICAL directory — the
                # same session reached through a symlink alias or a
                # '..'-spelled root is ONE session, not three (the
                # raw relative spellings over-counted it in the
                # overall totals).
                session_dir = journal.parent.resolve()
            except OSError:
                continue
            if session_dir in seen:
                continue
            seen.add(session_dir)
            # RR37-38: RR18-54's race/permission tolerance (a chmod-000
            # journal crashed `capybase costs` out of the CLI) and the
            # PHYSICAL axis — one U+2028 in a charge's mechanism string
            # tore the record mid-JSON and both halves read unreadable
            try:
                _text = journal.read_text(
                    encoding="utf-8", errors="replace")
            except OSError:
                unreadable += 1
                continue
            for line in _text.split("\n"):
                if not line.strip():
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    unreadable += 1
                    continue
                if not isinstance(ev, dict):
                    unreadable += 1
                    continue
                if ev.get("event_type") != COST_EVENT:
                    continue
                record = CostRecord.from_dict(
                    ev.get("payload") or {})
                if record is None:
                    unreadable += 1
                    continue
                # RR18-52: an event without a top-level session_id
                # (hand-written harness journals, legacy tooling)
                # fell back to "" — every such session collapsed
                # into ONE key and the overall session count read
                # 1 for N sessions. The session DIRECTORY is the
                # natural identity: one journal is one session.
                # RR39-45: the fallback identity is the RESOLVED
                # directory, not its basename — two roots each holding
                # a same-basename session dir (the RR18-52 population:
                # hand-written harness journals without a top-level
                # session_id) merged into one row and the evaluation
                # table's session count read 1 for 2.
                row = sessions.setdefault(
                    str(ev.get("session_id") or session_dir),
                    {"wall_ms": 0, "process_launches": 0,
                     "model_calls": 0, "tokens": 0,
                     "bytes_scanned": 0,
                     "files_inspected": 0, "records": 0})
                row["records"] += 1
                row["wall_ms"] += record.wall_ms
                row["process_launches"] += record.process_launches
                row["model_calls"] += record.model_calls
                row["tokens"] += record.tokens
                row["bytes_scanned"] += record.bytes_scanned
                row["files_inspected"] += record.files_inspected
                mech = mech_total.setdefault(record.mechanism, {
                    "records": 0, "wall_ms": 0,
                    "process_launches": 0, "model_calls": 0,
                    "tokens": 0, "bytes_scanned": 0,
                    "files_inspected": 0})
                mech["records"] += 1
                mech["wall_ms"] += record.wall_ms
                mech["process_launches"] += record.process_launches
                mech["model_calls"] += record.model_calls
                mech["tokens"] += record.tokens
                mech["bytes_scanned"] += record.bytes_scanned
                mech["files_inspected"] += record.files_inspected
    overall = {"sessions": len(sessions)}
    for key in ("records", "wall_ms", "process_launches",
                "model_calls", "tokens", "bytes_scanned",
                "files_inspected"):
        overall[key] = sum(s[key] for s in sessions.values())
    return {"overall": overall, "sessions": sessions,
            "by_mechanism": mech_total,
            "unreadable": unreadable}
