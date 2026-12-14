"""M10-9 (S29-355's registration): THE OFFLINE ROUTING DATASET
— one normalized row per ``mechanism_attempt`` over retained
session journals, with the pre-attempt routing FEATURES and
the post-attempt LABELS kept STRUCTURALLY SEPARATE (the
registration's law: no post-attempt field may appear among
the pre-decision features — a policy trained on the future
is a leak). Deterministic (canonical sort, byte-identical on
rerun); deduped by the layered identity (a real int seq,
else step_index, else the fold's own row counter) — the
journal-copies law; zero repository execution (the journals
are the only input).
"""

from __future__ import annotations

import json
from pathlib import Path

#: the pre-decision features (what a policy MAY condition on)
FEATURE_FIELDS = (
    "mechanism", "fingerprint", "residuals_before",
    "obligations_before", "step", "path",
)
#: the labels (the attempt's result and cost — NEVER features)
LABEL_FIELDS = (
    "outcome", "residuals_after", "obligations_after",
    "wall_ms", "model_calls", "validation_calls",
    "progress_delta", "final_session_result",
)


def safe_mtime(path: Path) -> float:
    """RR23-14: the journal scans order candidates by recency, but
    the filesystem is volatile between the glob and the sort — a
    session directory deleted by a concurrent cleanup takes its
    stat() with it. A vanished file's age is 0.0: it sorts last and
    the is_file() check below skips it, instead of crashing the
    whole fold on FileNotFoundError."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def read_journal_text(path: Path) -> "str | None":
    """RR23-14: the tolerant-reader law for the journal scan — a
    file the OS takes away or refuses between discovery and the
    read (vanished scratch, rotated by a daemon, permissions)
    reads as None and the caller counts it unreadable; the fold
    NEVER crashes on filesystem volatility (its own doctrine,
    already true line-by-line via the unreadable counter)."""
    try:
        return path.read_text(encoding="utf-8",
                              errors="replace")
    except OSError:
        return None


def _final_result(events: list) -> str:
    """The session's final result: escalated if any escalated
    event exists, else completed (session_completed present),
    else unknown (a torn journal)."""
    kinds = {e.get("event_type") for e in events}
    if "escalated" in kinds:
        return "escalated"
    if "session_completed" in kinds:
        return "completed"
    return "unknown"


def fold_routing_dataset(roots) -> dict:
    """Scan roots for retained journals; one row per
    mechanism_attempt, deduped by the layered identity (a real
    int seq, else step_index, else the fold's row counter),
    sorted canonically. Returns {rows, unreadable, sessions}."""
    rows: list = []
    unreadable = 0
    seen_dirs: set = set()
    seen_keys: set = set()
    _anon = 0      # RR23-34: the unkeyable-row counter
    for root in roots:
        root = Path(root)
        if (root / "journal.jsonl").is_file():
            candidates = [root / "journal.jsonl"]
        elif root.is_file() and root.name == "journal.jsonl":
            # the scan's own law: roots are journal files or
            # directories — a file root is its own journal
            candidates = [root]
        else:
            candidates = sorted(
                root.glob("**/journal.jsonl"),
                key=safe_mtime, reverse=True)
        for journal in candidates:
            if not journal.is_file():
                continue
            try:
                # RR17-28's law, as the cost fold keys it: the
                # RESOLVED directory — a session reached through
                # a symlink alias or a '..'-spelled root is ONE
                # journal to this scan, not one per spelling
                session_dir = journal.parent.resolve()
            except OSError:
                continue
            if session_dir in seen_dirs:
                continue
            seen_dirs.add(session_dir)
            events = []
            _text = read_journal_text(journal)
            if _text is None:
                unreadable += 1
                continue
            # RR37-27 (RF-742): the canonical iterator's projection —
            # this loop's own json.loads/isinstance tolerance had
            # drifted from every evidence consumer's (and splitlines()
            # cut at U+2028 in payloads, RR37-24); ONE reader decides
            # what a journal line is
            from capybase.journal import iter_journal_events
            _rows, _bad = iter_journal_events(
                journal, with_seq=True, count_unreadable=True)
            unreadable += _bad
            events = [raw for _sid, _seq, _et, _p, raw in _rows]
            final = _final_result(events)
            # RR18-59: session identity comes from EVERY event's
            # envelope (JournalEvent carries session_id on all lines),
            # with the session DIRECTORY as the fallback — the old
            # session_started state machine left sid="" for journals
            # without a leading session_started (worker pods, rotated
            # or truncated journals), every such session's rows
            # keyed ("", seq) collided, and sessions 2..N were
            # silently dropped from the training corpus.
            fallback_sid = session_dir.name
            for ev in events:
                sid = str(ev.get("session_id") or fallback_sid)
                et = ev.get("event_type", "")
                if et != "mechanism_attempt":
                    continue
                p = ev.get("payload") or {}
                if not isinstance(p, dict):
                    unreadable += 1
                    continue
                seq = ev.get("seq")
                # RR23-34: a missing/non-int seq must not collapse
                # every attempt of the session into (sid, None) —
                # the first row landed and every later one silently
                # VANISHED (probe pre-fix: 3 seq-less attempts → 1
                # row, biasing the corpus toward session-initial
                # attempts). Layered fallback: a real int seq is the
                # identity; else step_index (both copies of a
                # journal carry the same step, so the copies-dedup
                # survives); else a per-fold row counter (each
                # unkeyable attempt is its own row — kept, the
                # module's own tolerance trajectory for worker-pod
                # and truncated journals, vs the strict seq-gate
                # policy_replay holds for its RANK-feeding rows).
                if isinstance(seq, int) and not isinstance(seq, bool):
                    key = (sid, seq)
                else:
                    step = ev.get("step_index")
                    if isinstance(step, int) \
                            and not isinstance(step, bool):
                        key = (sid, "step", step)
                    else:
                        _anon += 1
                        key = (sid, "row", _anon)
                if key in seen_keys:
                    continue      # the journal-copies dedup
                seen_keys.add(key)
                rows.append({
                    "session_id": sid,
                    "seq": seq,
                    "step": ev.get("step_index"),
                    "path": str(ev.get("path") or ""),
                    "mechanism": str(p.get("mechanism") or ""),
                    "fingerprint": str(p.get("fingerprint")
                                       or ""),
                    "residuals_before": p.get(
                        "residuals_before"),
                    "obligations_before": p.get(
                        "obligations_before"),
                    "outcome": str(p.get("outcome") or ""),
                    "residuals_after": p.get("residuals_after"),
                    "obligations_after": p.get(
                        "obligations_after"),
                    "wall_ms": p.get("wall_ms"),
                    "model_calls": p.get("model_calls"),
                    "validation_calls": p.get(
                        "validation_calls"),
                    "progress_delta":
                        (p.get("residuals_before", 0)
                         - p.get("residuals_after", 0)
                         if isinstance(p.get(
                             "residuals_before"), int)
                         and isinstance(p.get(
                             "residuals_after"), int)
                         else None),
                    "final_session_result": final,
                })
    # RR38-09: the sort key COERCES — the RR23-34 fallback
    # deliberately keeps unkeyable rows with their RAW seq (a
    # version-skew "3", a list, None), and `r["seq"] or 0` passed
    # truthy non-ints through, so tuple comparison hit '<' between
    # str and int and crashed the fold out of every consumer
    # (train_snapshot, policy-replay, harvest freeze). Ints only,
    # bools refused; the row's own seq value is untouched.
    rows.sort(key=lambda r: (
        r["session_id"],
        r["seq"] if isinstance(r["seq"], int)
        and not isinstance(r["seq"], bool) else 0))
    return {"rows": rows, "unreadable": unreadable,
            "sessions": len({k[0] for k in seen_keys})}


def render_jsonl(report: dict) -> str:
    """The deterministic serialization: one JSON object per
    line, canonical key order, sorted rows — byte-identical on
    rerun by construction."""
    return "".join(
        json.dumps(r, sort_keys=True,
                   separators=(",", ":")) + "\n"
        for r in report["rows"])
