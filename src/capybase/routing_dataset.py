"""M10-9 (S29-355's registration): THE OFFLINE ROUTING DATASET
— one normalized row per ``mechanism_attempt`` over retained
session journals, with the pre-attempt routing FEATURES and
the post-attempt LABELS kept STRUCTURALLY SEPARATE (the
registration's law: no post-attempt field may appear among
the pre-decision features — a policy trained on the future
is a leak). Deterministic (canonical sort, byte-identical on
rerun); deduped by (session_id, seq) — the journal-copies
law; zero repository execution (the journals are the only
input).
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
    mechanism_attempt, deduped by (session_id, seq), sorted
    canonically. Returns {rows, unreadable, sessions}."""
    rows: list = []
    unreadable = 0
    seen_dirs: set = set()
    seen_keys: set = set()
    for root in roots:
        root = Path(root)
        if (root / "journal.jsonl").is_file():
            candidates = [root / "journal.jsonl"]
        else:
            candidates = sorted(
                root.glob("**/journal.jsonl"),
                key=lambda p: p.stat().st_mtime, reverse=True)
        for journal in candidates:
            if not journal.is_file():
                continue
            session_dir = journal.parent
            if session_dir in seen_dirs:
                continue
            seen_dirs.add(session_dir)
            events = []
            for line in journal.read_text(
                    encoding="utf-8",
                    errors="replace").splitlines():
                try:
                    ev = json.loads(line)
                    if isinstance(ev, dict):
                        events.append(ev)
                        continue
                except json.JSONDecodeError:
                    pass
                unreadable += 1
            final = _final_result(events)
            sid = ""
            for ev in events:
                et = ev.get("event_type", "")
                if et == "session_started":
                    sid = str(ev.get("session_id") or "")
                if et != "mechanism_attempt":
                    continue
                p = ev.get("payload") or {}
                if not isinstance(p, dict):
                    unreadable += 1
                    continue
                seq = ev.get("seq")
                key = (sid, seq)
                if key in seen_keys:
                    continue      # the journal-copies dedup
                seen_keys.add(key)
                rows.append({
                    "session_id": sid,
                    "seq": seq,
                    "step": ev.get("step_index"),
                    "path": str(p.get("mechanism") and
                                ev.get("path") or ""),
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
    rows.sort(key=lambda r: (r["session_id"],
                             r["seq"] or 0))
    return {"rows": rows, "unreadable": unreadable,
            "sessions": len({sid for sid, _ in
                             seen_keys})}


def render_jsonl(report: dict) -> str:
    """The deterministic serialization: one JSON object per
    line, canonical key order, sorted rows — byte-identical on
    rerun by construction."""
    return "".join(
        json.dumps(r, sort_keys=True,
                   separators=(",", ":")) + "\n"
        for r in report["rows"])
