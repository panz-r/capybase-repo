#!/usr/bin/env python3
"""Seed the shared experience store for live eval (embeddings round).

Populates the corpus at $CAPYBASE_MEMORY_DIR/experiences.jsonl with accepted
resolutions matching the live-eval scenarios, so RAG retrieval (repair path,
entity matching) has examples to surface from the first run. Without this, each
scenario starts cold and only accumulates after the orchestrator records its own
outcomes — too late to exercise the retrieval path within a single eval run.

Each seed record is a realistic (base/current/replayed/resolved) triple for one
scenario, marked ``outcome="accepted"`` with a low retry_count (the quality
filter for repair retrieval drops high-retry examples). Run before live_eval:

    .venv/bin/python scripts/seed_memory.py
    CAPYBASE_EMBED=1 .venv/bin/python scripts/live_eval.py

RR55-22: IDEMPOTENT — re-running the recipe REPLACES the prior seed rows
(the ``source="seed"`` manifest) instead of appending beside them (the old
doubling: 4 → 8 → 12 across three runs, rc=0 each, crowding BM25/dense
retrieval with duplicate shapes). Organically-grown rows (any other source)
and torn rows (the store barrier's own jurisdiction) pass through untouched.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from capybase.conflict_model import HistoricalExample
from capybase.memory.store import Experience, ExperienceStore


def _exp(*, summary, path, language, base, current, replayed, resolved,
         retry_count=1, region_kind="function"):
    return Experience(
        example=HistoricalExample(
            summary=summary, base=base, current=current, replayed=replayed,
            resolved=resolved, source="seed",
        ),
        outcome="accepted",
        language=language,
        path=path,
        retry_count=retry_count,
        region_kind=region_kind,
    )


def _strip_prior_seeds(store_path: Path) -> int:
    """RR55-22: drop PRIOR seed rows (``example.source == "seed"``) at
    the LINE level, so re-running the recipe replaces the seeds
    instead of doubling the corpus beside them. Torn rows pass
    through byte-identical (the store's own barrier keeps judging
    them — a seeding run must never silently "repair" a torn corpus
    by rewriting it)."""
    if not store_path.is_file():
        return 0
    kept: list[str] = []
    dropped = 0
    with open(store_path, encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if stripped:
                try:
                    payload = json.loads(stripped)
                    if (isinstance(payload, dict)
                            and isinstance(payload.get("example"), dict)
                            and payload["example"].get("source") == "seed"):
                        dropped += 1
                        continue
                except json.JSONDecodeError:
                    pass  # torn row — preserved verbatim below
            kept.append(line)
    if dropped:
        tmp = store_path.with_suffix(store_path.suffix + ".tmp")
        tmp.write_text("".join(kept), encoding="utf-8")
        tmp.replace(store_path)
    return dropped


def main() -> int:
    seed_dir = Path(os.environ.get("CAPYBASE_MEMORY_DIR", "/var/tmp/capybase-live/memory"))
    seed_dir.mkdir(parents=True, exist_ok=True)
    store_path = seed_dir / "experiences.jsonl"

    # A representative accepted resolution per scenario shape. These mirror the
    # live-eval conflicts so retrieval surfaces a relevant few-shot example.
    seeds: list[Experience] = [
        # py_simple: a value-resolution conflict (return 'hi' vs 'howdy').
        _exp(
            summary="seed:app.py:py_simple", path="app.py", language="python",
            base="def greet():\n    return 'hello'\n",
            current="def greet():\n    return 'hi'\n",
            replayed="def greet():\n    return 'howdy'\n",
            resolved="def greet():\n    return 'hi'\n",
        ),
        # py_multi_unit: distinct additions on both sides (scheduler + reloader,
        # cache + metrics both 'on').
        _exp(
            summary="seed:cfg.py:py_multi_unit", path="cfg.py", language="python",
            base=(
                'ENABLED_SERVICES = ["core", "cli"]\n\n\n'
                'class ServiceConfig:\n    name = "capybase"\n\n\n'
                'FEATURE_FLAGS = {\n    "cache": "off",\n    "metrics": "off",\n}\n'
            ),
            current=(
                'ENABLED_SERVICES = ["core", "cli", "scheduler"]\n\n\n'
                'class ServiceConfig:\n    name = "capybase"\n\n\n'
                'FEATURE_FLAGS = {\n    "cache": "off",\n    "metrics": "on",\n}\n'
            ),
            replayed=(
                'ENABLED_SERVICES = ["core", "cli", "reloader"]\n\n\n'
                'class ServiceConfig:\n    name = "capybase"\n\n\n'
                'FEATURE_FLAGS = {\n    "cache": "on",\n    "metrics": "off",\n}\n'
            ),
            resolved=(
                'ENABLED_SERVICES = ["core", "cli", "scheduler", "reloader"]\n\n\n'
                'class ServiceConfig:\n    name = "capybase"\n\n\n'
                'FEATURE_FLAGS = {\n    "cache": "on",\n    "metrics": "on",\n}\n'
            ),
        ),
        # rust_impl: field + constant additions on both sides.
        _exp(
            summary="seed:config.rs:rust_impl", path="src/config.rs", language="rust",
            base=(
                "pub struct Config {\n    pub name: String,\n    pub max_retries: u32,\n}\n\n"
                "impl Config {\n    pub fn new() -> Self {\n        Config {\n"
                '            name: "capybase".to_string(),\n            max_retries: 3,\n        }\n    }\n\n'
                '    pub fn label(&self) -> String {\n'
                '        format!("{} (retries={})", self.name, self.max_retries)\n    }\n}\n'
            ),
            current=(
                "pub struct Config {\n    pub name: String,\n    pub max_retries: u32,\n}\n\n"
                "impl Config {\n    pub fn new() -> Self {\n        Config {\n"
                '            name: "capybase".to_string(),\n            max_retries: 5,\n        }\n    }\n\n'
                '    pub fn label(&self) -> String {\n'
                '        format!("[{}] retries={}", self.name, self.max_retries)\n    }\n}\n'
            ),
            replayed=(
                "pub struct Config {\n    pub name: String,\n    pub max_retries: u32,\n    pub timeout_ms: u32,\n}\n\n"
                "impl Config {\n    pub fn new() -> Self {\n        Config {\n"
                '            name: "capybase".to_string(),\n            max_retries: 3,\n            timeout_ms: 10000,\n        }\n    }\n\n'
                '    pub fn label(&self) -> String {\n'
                '        format!("{} (retries={}, timeout={})", self.name, self.max_retries, self.timeout_ms)\n    }\n}\n'
            ),
            resolved=(
                "pub struct Config {\n    pub name: String,\n    pub max_retries: u32,\n    pub timeout_ms: u32,\n}\n\n"
                "impl Config {\n    pub fn new() -> Self {\n        Config {\n"
                '            name: "capybase".to_string(),\n            max_retries: 5,\n            timeout_ms: 10000,\n        }\n    }\n\n'
                '    pub fn label(&self) -> String {\n'
                '        format!("[{}] retries={}, timeout={}", self.name, self.max_retries, self.timeout_ms)\n    }\n}\n'
            ),
        ),
        # rust_port_test: a port value conflict (test asserts 9090).
        _exp(
            summary="seed:config.rs:rust_port_test", path="src/config.rs", language="rust",
            base=(
                "pub struct Config {\n    pub port: u16,\n}\n"
                "impl Config {\n    pub fn new() -> Self { Config { port: 8080 } }\n}\n"
            ),
            current=(
                "pub struct Config {\n    pub port: u16,\n}\n"
                "impl Config {\n    pub fn new() -> Self { Config { port: 9090 } }\n}\n"
            ),
            replayed=(
                "pub struct Config {\n    pub port: u16,\n}\n"
                "impl Config {\n    pub fn new() -> Self { Config { port: 7070 } }\n}\n"
            ),
            resolved=(
                "pub struct Config {\n    pub port: u16,\n}\n"
                "impl Config {\n    pub fn new() -> Self { Config { port: 9090 } }\n}\n"
            ),
        ),
    ]

    store = ExperienceStore(store_path)
    # RR55-22: replace prior seeds (the manifest rewrite), then append
    dropped = _strip_prior_seeds(store_path)
    for exp in seeds:
        store.append(exp)
    n_unreadable = store.count_unreadable()
    print(f"Seeded {len(seeds)} accepted resolutions → {store_path} "
          f"(replaced {dropped} prior seed row(s))", flush=True)
    print(f"Corpus now holds {len(store)} experience(s) "
          f"({len(store.accepted())} accepted, "
          f"{n_unreadable} unreadable).", flush=True)
    if n_unreadable:
        # RR55-22: the operator-facing count never hid a torn row
        # again — the store's own barrier skips them; the operator
        # sees the drop and the exit code carries it.
        print(f"{n_unreadable} unreadable row(s) in {store_path} — "
              f"skipped by the store barrier, seeding succeeded; "
              f"inspect the corpus", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
