"""M10-10 (S29-355's registration): POST-SESSION CONTRIBUTION
LABELS — unique_contribution / marginal_contribution /
redundant / no_effect / unknown, derived from the journals'
own evidence (the attempts, the acceptances, the session's
final result), NEVER GUESSED where the counterfactual is
unknowable (the no-guess law: an escalated session's "would
another mechanism have saved it?" is not answerable offline
— those attempts are unknown, not laundered into a claim).

THE RULES (v1, all derivable today):
- unique_contribution: the attempt SOLVED its unit and its
  mechanism IS the unit's final acceptance (the last
  candidate_accepted's via) in a COMPLETED session — it
  actually mattered, not merely "ran in a successful case";
- no_effect: the attempt produced nothing that was used — a
  decline, or a solve whose candidate a later mechanism
  superseded (the unit's final via differs);
- unknown: every attempt in an ESCALATED session (the
  counterfactual is unknowable offline);
- marginal_contribution / redundant: RESERVED — they need
  would-have evidence (M10-13's counterfactual shadows);
  asserting them from schedule alone would be the guess the
  registration forbids.
"""

from __future__ import annotations

import json
from pathlib import Path

UNIQUE = "unique_contribution"
MARGINAL = "marginal_contribution"
REDUNDANT = "redundant"
NO_EFFECT = "no_effect"
UNKNOWN = "unknown"


def _via_matches(via: str, mechanism: str) -> bool:
    """The unit's final acceptance's via names the mechanism —
    exact, OR the LLM family (the model path records under
    plain_llm / history_augmented_llm / ... — the S29-356
    find, applied here before it laundered every model solve
    into no_effect)."""
    if via == mechanism:
        return True
    return mechanism == "llm" and "llm" in via


def label_attempts(attempts: list[dict], acceptances: list[dict],
                   final_result: str) -> list[dict]:
    """Label one session's attempt rows. ``acceptances`` are
    the session's candidate_accepted payloads (in order);
    the unit's FINAL contributor is its last acceptance's
    ``via`` (a later acceptance supersedes earlier ones)."""
    if final_result == "escalated":
        # the no-guess law: the counterfactual is unknowable
        return [{**a, "contribution": UNKNOWN}
                for a in attempts]
    final_via: dict[str, str] = {}
    for acc in acceptances:          # in journal order — the
        # LAST acceptance per unit wins (supersession)
        key = str(acc.get("unit_id") or acc.get("path") or "")
        via = str(acc.get("via") or "")
        if key and via:
            final_via[key] = via
    labeled = []
    for a in attempts:
        unit_key = str(a.get("unit_id") or a.get("path") or "")
        if a.get("outcome") == "solved" and _via_matches(
                final_via.get(unit_key, ""), a.get("mechanism")):
            labeled.append({**a, "contribution": UNIQUE})
        else:
            # a decline produced nothing used; a solve whose
            # unit's final acceptance names another mechanism
            # was superseded — either way, no effect
            labeled.append({**a, "contribution": NO_EFFECT})
    return labeled


def fold_contributions(roots) -> dict:
    """Scan journals; label every mechanism_attempt; return
    {rows, unreadable, sessions} (the tolerant-reader
    doctrine)."""
    rows: list = []
    unreadable = 0
    seen_dirs: set = set()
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
            if journal.parent in seen_dirs:
                continue
            seen_dirs.add(journal.parent)
            attempts, acceptances = [], []
            kinds = set()
            for line in journal.read_text(
                    encoding="utf-8",
                    errors="replace").splitlines():
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    unreadable += 1
                    continue
                if not isinstance(ev, dict):
                    unreadable += 1
                    continue
                et = ev.get("event_type", "")
                kinds.add(et)
                if et == "mechanism_attempt":
                    p = ev.get("payload") or {}
                    attempts.append({**p,
                                     "seq": ev.get("seq"),
                                     "session_id": ev.get(
                                         "session_id"),
                                     "unit_id": ev.get("unit_id"),
                                     "path": ev.get("path")})
                elif et == "candidate_accepted":
                    # THE REVIEW'S FIND: real acceptance payloads
                    # carry NO unit_id/path (they ride the event's
                    # top level) — passing the bare payload keyed
                    # every unit on "" and NOTHING ever labeled
                    # unique from real journals (the pins passed
                    # only via hand-built dicts)
                    acceptances.append({
                        **(ev.get("payload") or {}),
                        "unit_id": ev.get("unit_id"),
                        "path": ev.get("path")})
            final = ("escalated" if "escalated" in kinds
                     else "completed" if "session_completed"
                     in kinds else "unknown")
            if final == "unknown":
                # a torn journal's counterfactual is also
                # unknowable — unknown, never laundered
                rows.extend({**a, "contribution": UNKNOWN}
                            for a in attempts)
            else:
                rows.extend(label_attempts(
                    attempts, acceptances, final))
    return {"rows": rows, "unreadable": unreadable,
            "sessions": len(seen_dirs)}
