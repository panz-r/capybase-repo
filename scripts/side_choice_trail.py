"""S30-41 — THE SIDE-CHOICE TRAIL reader: for a flights root, reconstruct
WHICH mechanism made each case's side choice and what evidence it had —
the divergence study's follow-up instrument (the wrong-take class: our
resolution ≈ the side the oracle departed from).

Per case: the journal's side-choice event chain (the portfolio's
coverage gate, the side picks, the asymmetry takeover, the wholesale
floor, the adjudicator's calls, the M12-5c declines, the scaffold
floor), the dispatch tier that scheduled the session, and the FINAL
buffer's relation to both sides (byte equality + the harvest's own
token jaccard — the buffer-level reading of "near-verbatim take").

Usage: python scripts/side_choice_trail.py <flights-root> [results.json]
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent

# the event vocabulary that constitutes a side-choice site
_PICK_EVENTS = (
    "whole_file_portfolio_gate", "side_pick_applied",
    "asymmetry_takeover_gate", "whole_side_repair_adjudication",
    "whole_side_repair_declined", "wholesale_winner_floor",
    "era_vote_recorded", "generated_file_take",
    "tree_absent_deletion_applied", "side_collapse_designed",
    "whole_file_side_declined", "semantic_assurance_floor",
    "routing_dispatch", "repair_side_fallback",
)


def _load_runner():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_trail",
        _ROOT / "scripts" / "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_trail"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    return mod


_R = _load_runner()
_TD = _ROOT / "extracted-testdata" / "realworld"


def _keep(payload: dict) -> dict:
    return {k: payload[k] for k in (
        "side", "ic_per_unit", "sides_source", "skipped", "reason",
        "decision", "via", "mechanism", "outcome", "check", "share",
        "tier", "choice", "provenances", "symbol",
        # the adjudication trail (S30-41b: the abstention's nature —
        # neither/confidence vs unparseable — must be readable without
        # hand-digging the journal)
        "branch", "adjudication", "picked", "compiling_side",
        "passed", "duration_s")
        if k in payload}


def trail_for(flight_dir: Path, case: dict) -> dict:
    events = []
    jp = flight_dir / "journal.jsonl"
    if not jp.exists():
        return {"events": [], "final": None}
    for line in jp.read_text().splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    picks = [e for e in events if e.get("event_type") in _PICK_EVENTS]
    # the final buffer: the session's final/resolved-<sanitized path>;
    # prefer the CASE's conflict file (multi-file cases must not
    # misattribute a sibling's buffer), fall back to the first sorted.
    final = None
    fin_dir = flight_dir / "final"
    if fin_dir.is_dir():
        want = None
        cp = str(case.get("conflict_path") or "")
        if cp:
            want = fin_dir / f"resolved-{cp.replace('/', '__')}"
        if want is not None and want.exists():
            final = want.read_text(errors="replace")
        else:
            for f in sorted(fin_dir.glob("resolved-*")):
                final = f.read_text(errors="replace")
                break
    rel = None
    if final is not None:
        d = _R._token_jaccard
        rel = {
            "bytes": len(final),
            "==current": final == case["current"],
            "==replayed": final == case["replayed"],
            "tok~current": round(d(final, case["current"]), 4),
            "tok~replayed": round(d(final, case["replayed"]), 4),
            "tok~oracle": round(d(final, case["expected_resolved"]), 4),
        }
    return {
        "events": [(e.get("seq"), e.get("event_type"),
                    _keep(e.get("payload") or {})) for e in picks],
        "final": rel,
    }


def main() -> None:
    root = Path(sys.argv[1])
    results = None
    if len(sys.argv) > 2:
        results = {r.get("id"): r for r in json.loads(
            Path(sys.argv[2]).read_text())}
    flights = root / "flights"
    if not flights.is_dir():
        print(f"no flights/ under {root}")
        return
    for case_dir in sorted(flights.iterdir()):
        if not case_dir.is_dir():
            continue
        cid = case_dir.name
        cf = _TD / f"{cid}.json"
        if not cf.exists():
            continue
        case = json.loads(cf.read_text())
        for sess in sorted(case_dir.iterdir()):
            if not sess.is_dir():
                continue
            t = trail_for(sess, case)
            row = (results or {}).get(cid) or {}
            print(f"===== {cid} [{sess.name}]")
            if row:
                print(f"  verdict={row.get('verdict')} "
                      f"sim={row.get('matches_oracle')}")
            for seq, et, pay in t["events"]:
                print(f"  seq{seq:>5} {et:32s} {pay}")
            print(f"  FINAL: {t['final']}")


if __name__ == "__main__":
    main()
