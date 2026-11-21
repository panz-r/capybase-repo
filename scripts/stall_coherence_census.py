#!/usr/bin/env python3
"""S31-CENSUS2 (S31-DESIGN2+R's calibration contract): the causal-
repair stall class over the STORED FLIGHTS, OFFLINE — no repos, no
model calls.

For every ``causal_repair_stalled`` event in the preserved flight
journals: pull that step's diagnostics (``causal_authority_override``
/ ``micro_cegis_started`` carry them), parse the missing-symbol errors
(the same ``parse_missing_symbols`` micro-CEGIS uses), and derive the
FOUR-WAY partition over the case's side texts (current-only /
replayed-only / both / neither — name-presence approximation of the
declaration partition; the build's derivation uses
``find_symbol_declaration_lines``). The interlock signature: current-
only AND replayed-only both non-empty.

THE CALIBRATION QUESTION: where the stall's case has a known verdict,
does the ORACLE's resolution equal one side's whole file (the frame
take would have converted it) — measured as line-similarity of
``expected_resolved`` against each side's file — or did the human
genuinely merge (the abstention class)? The wire earns its place iff
the interlock class is real and the partition's self-coherent frame
predicts the oracle's frame.
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter
from pathlib import Path

# RR46-77: overridable + existence-checked (a stale root used to read
# as a healthy "stall events: 0")
FLIGHTS_ROOT = Path(os.environ.get(
    "CAPYBASE_FLIGHTS_ROOT", "/var/tmp/m15abc"))
TESTDATA = Path(__file__).resolve().parent.parent / "extracted-testdata" / "realworld"


def _norm_lines(text: str) -> set:
    return {" ".join(l.split()) for l in (text or "").splitlines()
            if l.strip()}


def _side_sim(a: str, b: str) -> float:
    la, lb = _norm_lines(a), _norm_lines(b)
    if not la or not lb:
        return 0.0
    return len(la & lb) / len(la | lb)



_UNREADABLE: list[str] = []


def _read_events(f: Path) -> list:
    """RR41-26: per-line tolerance with the law-5 counter — the old
    comprehension was all-or-nothing and ONE corrupt line silently
    discarded the whole flight (observed live on the real corpus:
    flightsRR45S/duckdb-history-0114 carries a single unparseable
    line); every skip is counted and named in the report, mirroring
    this file's own results-reader."""
    evs = []
    try:
        with open(f, errors="replace") as fh:
            for lineno, line in enumerate(fh, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    evs.append(json.loads(line))
                except json.JSONDecodeError:
                    # RR47-19 (RR46-77's leg): the marker was hardcoded
                    # ":1" — every unreadable line read as line one
                    _UNREADABLE.append(f"{f.name}:{lineno}")
    except OSError:
        _UNREADABLE.append(str(f))
    return evs


def main() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
    from capybase.verification import parse_missing_symbols

    # verdicts by case, across all preserved results
    verdicts: dict[str, dict] = {}
    for rf in sorted(FLIGHTS_ROOT.glob("results*.json")):
        try:
            for row in json.load(open(rf)):
                verdicts[row.get("id")] = {
                    "verdict": row.get("verdict"),
                    "match": row.get("matches_oracle"),
                }
        except Exception as exc:  # noqa: BLE001
            # RR46-75: named, never a silent blanket-pass — a corrupt
            # results file used to VANISH (the stall row read v=None and
            # no line or field reported it)
            print(f"[results] unreadable {rf.name}: "
                  f"{type(exc).__name__}: {str(exc)[:100]}")

    if not FLIGHTS_ROOT.is_dir():
        raise SystemExit(
            f"FLIGHTS_ROOT {FLIGHTS_ROOT} does not exist — set "
            f"CAPYBASE_FLIGHTS_ROOT (a stale root is not 'zero stalls')")
    journals = sorted(
        FLIGHTS_ROOT.glob("flights*/flights/*/*/journal.jsonl"))
    stalls = []
    _seen_case_step = set()   # RR46-77: per-case dedup (no double-count)
    for f in journals:
        case = f.parts[-3]
        evs = _read_events(f)
        # per step: the stall event + that step's diagnostics
        diag_by_step: dict[int, list[str]] = {}
        stall_steps: list[tuple[int, dict]] = []
        for e in evs:
            et, p = e.get("event_type") or "", e.get("payload") or {}
            step = e.get("step_index")
            if step is None:
                step = 0  # RR46-77: None-step diagnostics join at 0, named
            if et == "micro_cegis_started":
                diag_by_step.setdefault(step, []).extend(
                    p.get("errors") or [])
            elif et == "causal_authority_override":
                diag_by_step.setdefault(step, []).extend(
                    p.get("new_diagnostics") or [])
            elif et == "causal_repair_stalled":
                stall_steps.append((step, p))
        for step, payload in stall_steps:
            _k = (case, step)
            if _k in _seen_case_step:      # RR46-77: per-case dedup
                continue                    # (no double-counted stalls)
            _seen_case_step.add(_k)
            stalls.append({
                "case": case, "step": step, "payload": payload,
                "diagnostics": diag_by_step.get(step, [])[-40:],
            })

    print(f"stall events: {len(stalls)} "
          f"({len({s['case'] for s in stalls})} cases)"
          + (f" [unreadable journal lines: {len(_UNREADABLE)}, "
             f"e.g. {_UNREADABLE[0]}]" if _UNREADABLE else ""))
    rows = []
    for s in stalls:
        case_json = TESTDATA / f"{s['case']}.json"
        sim_cur = sim_rep = None
        if case_json.is_file():
            # RR47-19 (RR46-77's leg): the file's only unwalled reader —
            # a torn case JSON killed the whole census; count-and-name
            # the skip, the row rides without side sims (the RR46-75 law)
            c = None
            try:
                c = json.loads(case_json.read_text(encoding="utf-8"))
                if not isinstance(c, dict):
                    raise ValueError("not a JSON object")
            except (json.JSONDecodeError, OSError, ValueError) as exc:
                print(f"[case-json] unreadable {s['case']}.json: "
                      f"{type(exc).__name__}")
            if c is not None:
                cur = c.get("current") or ""
                rep = c.get("replayed") or ""
                oracle = c.get("expected_resolved") or ""
                sim_cur = _side_sim(oracle, cur)
                sim_rep = _side_sim(oracle, rep)
        # the four-way partition (name-presence approximation)
        syms: list[str] = []
        for ln in s["diagnostics"]:
            syms.extend(parse_missing_symbols(ln, None) or [])
        syms = sorted(set(syms))[:24]
        part = {"current_only": [], "replayed_only": [],
                "both": [], "neither": []}
        if cur is not None and rep is not None:
            for sym in syms:
                in_c, in_r = sym in cur, sym in rep
                if in_c and in_r:
                    part["both"].append(sym)
                elif in_c:
                    part["current_only"].append(sym)
                elif in_r:
                    part["replayed_only"].append(sym)
                else:
                    part["neither"].append(sym)
        interlock = bool(part["current_only"] and part["replayed_only"])
        # the oracle's frame (when known): a side-sim >= 0.9 says the
        # human took that frame wholesale
        oracle_frame = None
        if sim_cur is not None:
            if sim_cur >= 0.9 and sim_cur - sim_rep >= 0.05:
                oracle_frame = "current"
            elif sim_rep >= 0.9 and sim_rep - sim_cur >= 0.05:
                oracle_frame = "replayed"
            elif sim_cur is not None:
                oracle_frame = "merged"
        v = verdicts.get(s["case"]) or {}
        rows.append({
            "case": s["case"], "step": s["step"],
            "verdict": v.get("verdict"), "match": v.get("match"),
            "symbols": len(syms), **{k: len(v2) for k, v2 in part.items()},
            "sample_cur_only": part["current_only"][:4],
            "sample_rep_only": part["replayed_only"][:4],
            "interlock": interlock,
            "oracle_sim_current": round(sim_cur, 3) if sim_cur is not None else None,
            "oracle_sim_replayed": round(sim_rep, 3) if sim_rep is not None else None,
            "oracle_frame": oracle_frame,
            "stall_verdict": s["payload"].get("verdict"),
            "progress": s["payload"].get("progress"),
        })

    inter = [r for r in rows if r["interlock"]]
    print(f"\nINTERLOCK-SIGNED (current-only AND replayed-only): "
          f"{len(inter)}/{len(rows)}")
    for r in rows:
        print(f"{r['case']:24s} s{r['step']} v={str(r['verdict']):8s} "
              f"symbols={r['symbols']:2d} cur_only={r['current_only']:2d} "
              f"rep_only={r['replayed_only']:2d} both={r['both']:2d} "
              f"neither={r['neither']:2d} interlock={r['interlock']!s:5s} "
              f"oracle_cur={r['oracle_sim_current']} "
              f"oracle_rep={r['oracle_sim_replayed']} frame={r['oracle_frame']}")
    if inter:
        # RR46-74: the comparison its comment names, actually computed —
        # the oracle's frame vs the PARTITION'S HEAVIER-MASS SIDE (the
        # frame owning MORE failing-only symbols). The old check counted
        # oracle_frame in {current, replayed} as compatible outright; a
        # literal frame-take on the LIGHTER side misclassified.
        ok = bad = unk = 0
        for r in inter:
            if r["oracle_frame"] is None:
                unk += 1
                continue
            heavy = ("current" if r["current_only"] >= r["replayed_only"]
                     else "replayed")
            if r["oracle_frame"] == "merged":
                bad += 1          # a frame take would NOT have matched
            elif r["oracle_frame"] == heavy:
                ok += 1           # the take is the heavier frame: predicted
            else:
                bad += 1          # frame take on the LIGHTER side
        print(f"\ninterlock cases with known oracle: heavier-frame-"
              f"predicted {ok}, lighter/merged (unpredicted) {bad}, "
              f"unknown {unk}")

    # S31-DESIGN3 T5: the FRAME FORK'S split tabulator — reads the
    # stall_frame_probe / stall_coherence_decision events the v3 fork
    # journals at EVERY armed stall (the design's P2: the machinery is
    # its own census). Reports one-feasible / both / neither and the
    # fork's outcomes.
    forks = []
    for f in journals:
        case = f.parts[-3]
        evs = _read_events(f)
        probes = [e for e in evs
                  if e.get("event_type") == "stall_frame_probe"]
        decs = [e for e in evs
                if e.get("event_type") == "stall_coherence_decision"]
        if probes or decs:
            forks.append({"case": case,
                          "probes": [(p["payload"].get("side"),
                                      p["payload"].get("passed"),
                                      p["payload"].get("duration_s"))
                                     for p in probes],
                          "decisions": [d["payload"] for d in decs]})
    if forks:
        print(f"\nFRAME-FORK armed stalls: {len(forks)}")
        for fk in forks:
            outs = [d.get("outcome") for d in fk["decisions"]]
            print(f"{fk['case']:24s} probes={fk['probes']} "
                  f"outcomes={outs}")
        from collections import Counter as _C
        print("outcome split:",
              dict(_C(d.get("outcome") for fk in forks
                      for d in fk["decisions"])))
    else:
        print("\nFRAME-FORK armed stalls: none recorded yet "
              "(the v3 fork's first live run reports here)")
    # RR47-19 (RR46-77's third leg, caught in the review pass):
    # flag-configured + atomic (the fixed /tmp path was clobber-prone
    # and non-atomic — the fork census got this fix, this twin didn't)
    import os as _os_c
    out = Path(os.environ.get("CAPYBASE_STALL_CENSUS_OUT",
                              "/var/tmp/s31-stall-census.json"))
    _tmp_c = out.with_suffix(".json.tmp")
    _tmp_c.write_text(json.dumps(
        {"stalls": rows, "unreadable_journal_lines": len(_UNREADABLE)},
        indent=1), encoding="utf-8")
    _os_c.replace(_tmp_c, out)
    print(f"rows -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
