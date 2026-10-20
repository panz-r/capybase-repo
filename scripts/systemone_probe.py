#!/usr/bin/env python3
"""systemone_probe — the Decisions-endpoint compatibility test (M15-1).

Runs a SMALL fixed matrix of decision calls (never generative; ~6 calls,
each bounded) against a provider's systemone section and reports MEASURED
caps: latency by packet size, the NONE-of-the-above semantics, version
handling, and refusal behavior. Read-only: prints a JSON report and a
paste-ready ``caps`` block for the (untracked) provider file. Never
writes anything, never touches a repo.

Usage:
    python scripts/systemone_probe.py [--provider NAME] [--timeout S]
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from capybase.config import SystemOneConfig  # noqa: E402
from capybase.decisions import (  # noqa: E402
    NONE_OF_THE_ABOVE,
    DecisionQuestion,
    SystemOneClient,
)


def _q(text: str, options: list[str], context: list[str] | None = None,
       **kw) -> DecisionQuestion:
    return DecisionQuestion(text=text, options=options,
                            context=context or [], **kw)


def build_matrix(max_packet_chars: int) -> list[tuple[str, DecisionQuestion]]:
    filler = "the quick brown fox jumps over the lazy dog. "
    medium = [filler * 12] * 4            # ~2.2 KB of context
    large = [filler * 60] * 12            # ~6.5 KB — trimmed below budget
    large_budget = max_packet_chars - 400
    large_text = filler * (large_budget // len(filler))
    return [
        ("sanity_known_choice",
         _q("Which option is the integer 2? Answer by option value.",
            ["1", "2", "3"])),
        ("none_semantics",
         _q("Which option is a prime number greater than 100? "
            "If none, choose the none option.",
            ["1", "4", "6"], allow_none=True)),
        ("medium_packet",
         _q("Which context line mentions a fox most often? "
            "Answer by option value.", ["line_0", "line_1"], context=medium)),
        ("large_packet",
         _q("Does the context contain the word 'fox'? Choose yes or no.",
            ["yes", "no"], context=[large_text])),
        ("version_probe",
         DecisionQuestion(text="Sanity: which option is 'a'?",
                          options=["a", "b"], version="dq-probe-nonexistent")),
        ("many_options",
         _q("Which option equals 7?", [str(i) for i in range(16)])),
    ]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--provider", default=None,
                    help="provider config name (default: $CAPYBASE_PROVIDER)")
    ap.add_argument("--timeout", type=float, default=None)
    args = ap.parse_args()

    from capybase.provider_config import resolve_provider
    try:
        resolved = resolve_provider(provider=args.provider)
    except Exception as exc:  # noqa: BLE001 — report, don't crash
        print(f"provider resolution failed: {exc}", file=sys.stderr)
        return 2
    p = resolved.provider
    if not (p.systemone_base_url and p.systemone_model):
        print("provider has no systemone section — capability is OFF; "
              "nothing to probe.", file=sys.stderr)
        return 1

    cfg = SystemOneConfig(
        base_url=p.systemone_base_url, model=p.systemone_model,
        api_key=p.systemone_api_key,
        **({"request_timeout_seconds": args.timeout}
           if args.timeout else {}),
    )
    client = SystemOneClient(cfg)

    rows = []
    for name, q in build_matrix(cfg.max_packet_chars):
        if q.packet_chars() > cfg.max_packet_chars:
            # keep the large probe just under budget (measurement, not a
            # local-refusal test — the offline pins cover that)
            keep = (cfg.max_packet_chars - 600) // max(1, len(q.context) or 1)
            q = DecisionQuestion(
                text=q.text, options=q.options,
                context=[c[:keep] for c in q.context], allow_none=q.allow_none,
                kind=q.kind, version=q.version)
        out = client.ask(q)
        rows.append({
            "probe": name,
            "packet_chars": q.packet_chars(),
            "ok": out.ok,
            "error": out.error,
            "attempts": out.attempts,
            "latency_ms": out.latency_ms,
            "choice": out.answer.choice if out.answer else None,
            "confidence": out.answer.confidence if out.answer else None,
            "expected": {
                "sanity_known_choice": "2",
                "none_semantics": NONE_OF_THE_ABOVE,
                "many_options": "7",
            }.get(name),
        })

    ok_lat = [r["latency_ms"] for r in rows if r["ok"]]
    report = {
        "endpoint_model": cfg.model,
        "ready": client.ready,
        "questions_per_request": 1,
        "matrix": rows,
        "measured": {
            "ok_count": sum(1 for r in rows if r["ok"]),
            "latency_ms_p50": (statistics.median(ok_lat)
                               if ok_lat else None),
            "latency_ms_max": max(ok_lat) if ok_lat else None,
            "max_accepted_packet_chars": max(
                (r["packet_chars"] for r in rows if r["ok"]), default=None),
            "known_answer_correct": next(
                (r["choice"] == r["expected"] for r in rows
                 if r["expected"] is not None), None),
        },
    }
    print(json.dumps(report, indent=1))
    print("\npaste-ready caps block for the provider file's systemone section:")
    caps = {"caps": {
        "measured_on": "2026-10-19",
        "questions_per_request": 1,
        "latency_ms_p50": report["measured"]["latency_ms_p50"],
        "latency_ms_max": report["measured"]["latency_ms_max"],
        "max_packet_chars_observed_ok":
            report["measured"]["max_accepted_packet_chars"],
        "known_answer_correct": report["measured"]["known_answer_correct"],
    }}
    print(json.dumps(caps, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
