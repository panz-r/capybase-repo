#!/usr/bin/env python3
"""Counterfactual preservation replay: evaluate the new change-accounting logic
over stored convergence cases WITHOUT model calls or compilation.

Loads each case's stored base/current/replayed + the candidate the model
produced (from the flight artifacts), runs the new
:mod:`capybase.change_accounting` classifier, and predicts whether the new
preservation heuristic would change the outcome.

Produces the aggregate table the external analysis recommended:

    case_id | old_outcome | old_risk_reason | candidate_equals |
    missing_additive | exclusive_choice | deferred_comment |
    new_preservation_result | predicted_outcome

This is the cheap way to measure the aggregate impact of the exclusive-PASS
fix before spending compute on a full re-run.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

_SRC = Path(__file__).resolve().parent.parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from capybase.change_accounting import (
    derive_missing_obligations, derive_deferred_comments,
)


FLIGHTS = Path("/var/tmp/capybase-flights-rust-shadow/flights")
RESULTS = Path("/var/tmp/capybase-live/rust-shadow-results.json")


def _load_json(p):
    with open(p) as f:
        return json.load(f)


def _glob_one(pattern, base):
    matches = sorted(base.glob(pattern))
    return matches[0] if matches else None


def main():
    # RR47-39 (the intake walls the finding named FIRST): the results
    # load, the flight-dir iteration, the per-line journal parse (its
    # sibling census walls the identical read), and the bare id read
    # are walled — a missing/corrupt any-of-them is a NAMED refusal
    # or a counted skip, never a traceback that kills the aggregate.
    try:
        results = _load_json(RESULTS)
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(
            f"results unreadable ({RESULTS}): "
            f"{type(exc).__name__}: {str(exc)[:120]}") from None
    if not isinstance(results, list):
        raise SystemExit(
            f"results unreadable ({RESULTS}): not a list "
            f"({type(results).__name__})")
    # RR47-39 (law-5 count-and-name): five silent skip classes used to
    # drop cases behind an "Aggregate (N convergence cases)" header
    # that mislabeled SURVIVORS as the population — every skip is
    # counted and named now.
    skips: dict[str, int] = {}
    def _skip(cls: str) -> None:
        skips[cls] = skips.get(cls, 0) + 1
    # Find all convergence cases that had preservation_heuristic in their risk reasons.
    rows = []
    for entry in results:
        if not isinstance(entry, dict):
            _skip("non-dict results row")
            continue
        if not (entry.get("escalated") and "convergence" in (entry.get("reason") or "")):
            continue
        case_id = entry.get("id") or ""
        if not case_id:
            _skip("row without id")
            continue
        session_dir = None
        _flight_dir = FLIGHTS / case_id
        if _flight_dir.is_dir():       # RR47-39: iterdir raised on absent
            for sd in _flight_dir.iterdir():
                if (sd / "journal.jsonl").exists():
                    session_dir = sd
                    break
        if not session_dir:
            _skip("no session dir")
            continue
        # Check if preservation_heuristic fired.
        has_pres = False
        # RR41-29 (RF-862): the shared physical-line reader
        from capybase.journal import journal_lines
        for line in (journal_lines(session_dir / "journal.jsonl") or []):
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue      # RR47-39: the sibling census walls this too
            if ev.get("event_type") == "risk_decision":
                if any("preservation_heuristic" in r for r in ev.get("payload", {}).get("reasons", [])):
                    has_pres = True
                    break
        if not has_pres:
            _skip("no preservation_heuristic event")
            continue

        # Load the case data + the model's candidate.
        case_path = Path(f"extracted-testdata/realworld/{case_id}.json")
        if not case_path.exists():
            _skip("case json missing")
            continue
        case = _load_json(case_path)

        # Find the model's first response (the candidate that triggered preservation).
        resp_dir = session_dir / "responses"
        if not resp_dir.is_dir():
            _skip("no responses dir")
            continue
        # RR48-23: the candidate is the BASE response of the first
        # attempt — the writer's convention is {unit}.attempt{N}.txt
        # for the base and .r{seq}.txt for repair rounds (journal.py
        # :173/:183), and the old sorted glob let repair rounds sort
        # BEFORE the base file ('r' < 't', probed), so "the first
        # response" could be another round's
        base_files = sorted(resp_dir.glob("*.attempt1.txt"))
        if not base_files:
            _skip("no base response file")
            continue
        resolved_text = ""
        for bf in base_files:
            try:
                d = _load_json(bf)
                rt = (d.get("resolved_text") or "").strip()
                if rt:
                    resolved_text = rt
                    break
            except Exception:
                continue
        if not resolved_text:
            _skip("no parseable response")
            continue

        # Determine which side was copied.
        cur = (case.get("current") or "").strip()
        rep = (case.get("replayed") or "").strip()
        copied_side = ""
        copied_text = ""
        if resolved_text == cur:
            copied_side = "current"
            copied_text = case.get("current") or ""
        elif resolved_text == rep:
            copied_side = "replayed"
            copied_text = case.get("replayed") or ""
        else:
            # The resolved_text is the HUNK replacement, not the whole file.
            # Try matching against the hunk interiors from marker_original.
            m = case.get("marker_original") or ""
            s = m.find("<<<<<<<")
            if s >= 0:
                mid = m.find("=======", s)
                e = m.find(">>>>>>>", mid) if mid >= 0 else -1
                if mid >= 0 and e >= 0:
                    cur_hunk = m[s + m[s:].find("\n") + 1:mid].strip()
                    rep_hunk = m[mid + m[mid:].find("\n") + 1:e].strip()
                    if resolved_text == cur_hunk:
                        copied_side = "current"
                        copied_text = cur_hunk
                    elif resolved_text == rep_hunk:
                        copied_side = "replayed"
                        copied_text = rep_hunk

        if not copied_side:
            rows.append({
                "case_id": case_id, "candidate_equals": "neither",
                "classification": "UNCLASSIFIED",
            })
            continue

        # Run the new change-accounting.
        base_text = case.get("base") or ""
        missing = derive_missing_obligations(base_text, case.get("current") or "",
                                             case.get("replayed") or "", copied_text)
        deferred = derive_deferred_comments(base_text, case.get("current") or "",
                                            case.get("replayed") or "", copied_text)

        additive = [o for o in missing if not o.exclusive]
        exclusive = [o for o in missing if o.exclusive]

        if not additive and not exclusive:
            pres_result = "CLEAR"
            predicted = "PASS (no obligations)"
        elif not additive and exclusive:
            pres_result = "CHOICE_REQUIRED"
            predicted = "PASS (exclusive choice — auditable)"
        elif additive:
            pres_result = "REPAIR_REQUIRED"
            predicted = "RETRY (additive missing)"
        else:
            pres_result = "UNKNOWN"
            predicted = "ESCALATE"

        rows.append({
            "case_id": case_id,
            "candidate_equals": copied_side,
            "missing_additive": len(additive),
            "exclusive_choice": len(exclusive),
            "deferred_comment": len(deferred),
            "new_preservation_result": pres_result,
            "predicted_outcome": predicted,
        })

    # Print the table.
    print(f"{'case_id':28s} {'copied':8s} {'add':>4s} {'excl':>5s} {'defer':>6s} {'result':18s} {'predicted':35s}")
    print("-" * 115)
    by_result = Counter()
    by_predicted = Counter()
    for r in rows:
        cid = r["case_id"]
        cp = r.get("candidate_equals", "?")
        add = r.get("missing_additive", "?")
        excl = r.get("exclusive_choice", "?")
        defer = r.get("deferred_comment", "?")
        pres = r.get("new_preservation_result", r.get("classification", "?"))
        pred = r.get("predicted_outcome", "?")
        print(f"{cid:28s} {cp:8s} {str(add):>4s} {str(excl):>5s} {str(defer):>6s} {pres:18s} {pred:35s}")
        by_result[pres] += 1
        by_predicted[pred.split(" (")[0]] += 1

    print(f"\n=== Aggregate ({len(rows)} of {len(results)} convergence "
          f"candidates survived; skips: "
          f"{dict(sorted(skips.items())) or 'none'} ===")
    print("By preservation result:")
    for k, v in by_result.most_common():
        print(f"  {k:20s} {v}")
    print("By predicted outcome:")
    for k, v in by_predicted.most_common():
        print(f"  {k:20s} {v}")


if __name__ == "__main__":
    main()
