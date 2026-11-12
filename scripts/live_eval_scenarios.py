#!/usr/bin/env python3
"""Live evaluation of multi-commit rebase scenarios (sprint-27 corpus format v2).

The scenario corpus (extracted-testdata/rebase-scenarios/, mined by
mine_rebase_scenarios.py) carries: source commits, target tip, merge base,
per-step conflict tuples, and the human merge commit M (the oracle). RR41-19: the orchestrator stage (step 2 below) is UNWIRED since
S30-139 — conflicted scenarios return the named infra terminal
HARNESS_UNWIRED (never a case verdict); re-wiring needs the
construction, the seed computation, and the scoring loop restored
from 2aa43668^ together. The docstring's original narration:

1. A worktree on the scenario's clone at target_tip; branch; rebase
   --onto target base source → stops at the first conflicted commit.
2. Orchestrator.run() resolves the conflict and continues the rebase
   (its own step loop drives subsequent stops).
3. Verdict per conflicted file: the final worktree content vs the human
   merge M's content (token jaccard), marker-free + language gate.
   Scenario PASS = every conflicted file passes.

Usage:
    .venv/bin/python scripts/live_eval_scenarios.py --provider NAME \
        --scenario polars-history-rebase-0003 [--dataset ds] [--list] \
        [--out results.json] [--preserve-flights DIR]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

SCENARIO_DIR = Path(__file__).resolve().parent.parent / "extracted-testdata" / "rebase-scenarios"
CLONES_NEW = Path("/var/tmp/capybase-live/s27-scenarios/external-datasets")
CLONES_REPO = Path(__file__).resolve().parent.parent / "external-datasets"
_SUBDIR = {"tikv": "tikv", "polars": "polars", "cython": "cython",
           "scikit-learn": "scikit-learn", "php": "php-src", "libuv": "libuv",
           "duckdb": "duckdb", "prusaslicer": "prusaslicer"}

# Generator-output basename pattern (S27-57/60; s27-78's seeds module was
# deleted with its mechanism in S30-139 — the flag law — so the pattern
# lives here again, its only remaining consumer). Census: every corpus
# match (12 paths) is oracle-equal-or-inert.
_GEN_OUTPUT = re.compile(
    r"(compiled_grammar|inlined_grammar|\.pb\.cc|\.pb\.h|"
    r"\.generated\.|\.tab\.c|\.yy\.c|"
    r"transform_generated_|_generated\.|generated_)",
    re.IGNORECASE)


def _is_partial(clone: Path) -> bool:
    """True when the clone is blob-filtered (promisor remote configured).

    Scenario runs WALK HISTORY (git log --all, --find-object) — on a
    partial clone every missing blob is an on-demand network fetch, and
    the first orchestrator run hangs for many minutes mid-extraction.
    Full-fetch the clone once (git fetch origin --refetch) before running.
    """
    r = subprocess.run(["git", "-C", str(clone), "config", "--get",
                        "remote.origin.promisor"], capture_output=True, text=True)
    return r.stdout.strip() == "true"


def _clone_for(dataset: str) -> Path | None:
    """RR46-39: single-sourced through the CORPUS registry (the 26-entry
    clone map with the fetch's own extract_subdir values) — the old stem
    rule derived `jsonc`/`fmt` where the fetch mints `json-c`/`fmtlib-fmt`
    (probed: clone None for both → run_scenario crashed into a
    SETUP_FAILED mint; the batch preflight silently skipped the
    auto-prepare). Both roots are consulted, registry order first."""
    import sys as _sys
    from pathlib import Path as _P
    _sp = _P(__file__).resolve().parent.parent / "corpus"
    if str(_sp) not in _sys.path:
        _sys.path.insert(0, str(_sp))
    from rebase_scenario_loader import (
        EXTERNAL_DIR as _CORPUS_EXTERNAL, _GIT_HISTORY_CLONE_SUBDIR)
    subdir = _GIT_HISTORY_CLONE_SUBDIR.get(dataset)
    if subdir:
        for root in (CLONES_REPO, _CORPUS_EXTERNAL, CLONES_NEW):
            c = root / subdir
            if c.exists():
                return c
        return None
    # unregistered id: the legacy stem rule (best-effort)
    stem = dataset.replace("-history", "")
    if stem in _SUBDIR:
        c = CLONES_NEW / _SUBDIR[stem]
        return c if c.exists() else None
    c = CLONES_REPO / stem
    return c if c.exists() else None


def _git(wt: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    # Binary-safe: touched-file diffs can carry non-UTF-8 bytes; decode
    # with replacement so the verdict path never dies on them.
    # RF-937 (RR47-01, the identity-block law): the hermetic shim ships
    # VERBATIM with the identity block, copied from the law-carrying
    # twin (live_eval_realworld._git / corpus/_gitshim). RR46-57's fix
    # copied ONLY the two hermetic keys — and this driver's live
    # `git rebase` at :274 CREATES COMMITS on mined clones that carry
    # no local user config, so with GIT_CONFIG_GLOBAL=/dev/null the
    # rebase starves of committer identity and dies rc 128 ("Committer
    # identity unknown") for every dotfile-identity operator: the
    # clean-rebase mint (SAFE_SKIP, the driver's only honest non-infra
    # outcome) becomes unreachable, every scenario mints
    # HARNESS_UNWIRED, and RR46-56's widened guard exits 1 — the driver
    # bricked into all-infra. Hermeticity without identity is the
    # disease; the twins pair them.
    env = {**__import__("os").environ,
           "GIT_AUTHOR_NAME": "tester", "GIT_COMMITTER_NAME": "tester",
           "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_EMAIL": "t@example.com",
           "GIT_AUTHOR_DATE": "2000-01-01T00:00:00",
           "GIT_COMMITTER_DATE": "2000-01-01T00:00:00",
           "GIT_PAGER": "cat",
           "GIT_CONFIG_GLOBAL": "/dev/null",   # RR46-57: hermetic
           "GIT_CONFIG_NOSYSTEM": "1"}
    r = subprocess.run(["git", "-C", str(wt), *args], capture_output=True,
                       env=env)
    r.stdout = r.stdout.decode("utf-8", "replace")
    r.stderr = r.stderr.decode("utf-8", "replace")
    if check and r.returncode != 0:
        raise RuntimeError(f"git {args[:3]} failed: {r.stderr.strip()[:200]}")
    return r


def _token_jaccard(a: str, b: str) -> float:
    ta, tb = set(a.split()), set(b.split())
    return len(ta & tb) / len(ta | tb) if (ta | tb) else 1.0


def _py_compiles(content: str) -> bool:
    if not content.strip():
        return True
    import ast as _ast
    try:
        _ast.parse(content)
        return True
    except (SyntaxError, ValueError):
        return False


def classify_stop_cascade(results: list, *, escalated: bool) -> int:
    """Flag files still carrying markers on an ESCALATE (s27-61): they were
    never resolved — the replay stopped before their commits replayed, so
    their 0.0 sims measure the STOP, not the resolver. Mutates the detail
    dicts (sets ``stop_cascade``) and returns the count."""
    n = 0
    if escalated:
        for r_ in results:
            if r_.get("ok") is False and r_.get("markers"):
                r_["stop_cascade"] = True
                n += 1
    return n


def _journal_counters(journal_path) -> dict:
    """Cost + mechanism accounting from a session's journal (s27-61).

    One pass over the JSONL (the Journal appends per-event, flushed): the
    number of LLM generations (``candidate_generated``) and the acceptance
    count per mechanism (``candidate_accepted`` payload ``via``). Malformed
    or trailing-partial lines are skipped — counters are advisory.
    """
    out = {"llm_calls": 0, "mechanism_accepts": {}}
    try:
        with open(journal_path, encoding="utf-8") as fh:
            events = []
            for line in fh:
                try:
                    e = json.loads(line)
                except Exception:  # noqa: BLE001 — advisory
                    continue
                events.append(e)
    except OSError:
        return out
    # s27-72 (sixth pass): a whole-file takeover supersedes earlier per-unit
    # accepts — both journaled candidate_accepted events; subtract the
    # superseded candidate ids or every takeover double-counts.
    # s27-73 (seventh pass): scope the subtraction to the STEP — candidate
    # ids are deterministic per (path, span, side) and re-fire in later
    # steps; a journal-global id set would subtract a later step's
    # legitimate accepts.
    superseded: set[tuple] = set()
    for e in events:
        if e.get("event_type") == "outcomes_superseded":
            for cid in (e.get("payload") or {}).get("candidate_ids") or []:
                superseded.add((e.get("step_index"), cid))
    for e in events:
        t = e.get("event_type")
        if t == "candidate_generated":
            out["llm_calls"] += 1
        elif t == "candidate_accepted":
            payload = e.get("payload") or {}
            if (e.get("step_index"),
                    payload.get("candidate_id")) in superseded:
                continue
            via = payload.get("via") or "?"
            out["mechanism_accepts"][via] = (
                out["mechanism_accepts"].get(via, 0) + 1)
    return out


def _stub_path_leaks(cfg, stub_path: str = "scenario.rs") -> list[str]:
    """The s27-50 armor, extracted for testability (s27-73).

    The raw per-case gate MAY materialize the stub path in
    tests.pre_continue/final — run_scenario overwrites exactly those two
    for replays (the s27-50 neutralization). Any OTHER config surface
    carrying the path would execute unneutralized in replays: that is the
    leak this reports. Returns a list of "section.field" names.
    """
    leaks: list[str] = []
    for section in ("tests",):
        obj = getattr(cfg, section, None)
        if obj is None:
            continue
        for fname in getattr(obj, "model_fields", vars(obj)):
            if fname.startswith("_"):
                continue
            try:
                val = str(getattr(obj, fname, "") or "")
            except Exception:  # noqa: BLE001
                continue
            if stub_path in val and fname not in ("pre_continue", "final"):
                leaks.append(f"{section}.{fname}")
    return leaks


def _chain_verdict(escalated: bool, holes: bool, scored: list,
                   n_ok: int, absent: list, kept_in_replay: int) -> str:
    """The per-scenario verdict chain (s27-71: extracted for testability).

    PASS requires all SCORED rows ok (absent rows are excluded by design);
    a scenario whose every row is absent-at-oracle with the replay
    agreeing on every deletion has nothing to score and nothing divergent
    — ALL_ABSENT, not the old fall-through ORACLE_DIVERGENT (a false FAIL
    no resolver quality could avoid)."""
    if escalated:
        return "ESCALATE"
    if holes:
        return "ORACLE_HOLE"
    if scored and n_ok == len(scored):
        return "PASS"
    if n_ok > 0:
        return "PARTIAL"
    if not scored and absent and not kept_in_replay:
        return "ALL_ABSENT"
    return "ORACLE_DIVERGENT"


def run_scenario(sc: dict, client, *, flights_dir: Path | None = None) -> dict:
    # flights_dir is INERT until the orchestrator stage is
    # re-wired (the flights copy died with it); the batch runner
    # keeps passing it
    """Drive one scenario; return the result row."""
    # RR41-19 (the review pass, RF-868's completion): the excision
    # left this function importing what only the dead stage used (the
    # config, engine, marker-check, and realworld-harness imports) —
    # removed with the stage; smoke() and main() carry their own.
    clone = _clone_for(sc["dataset"])
    if clone is not None and _is_partial(clone):
        raise RuntimeError(
            f"{clone} is blob-filtered; full-fetch it first: "
            f"git -C {clone} fetch origin --refetch "
            "(history-walking hangs on on-demand blob fetches)")
    t0 = time.time()
    row = {"id": sc["id"], "dataset": sc["dataset"],
           "steps": len(sc.get("conflict_steps", [])),
           "files": len({s["path"] for s in sc.get("conflict_steps", [])})}
    wt = Path(tempfile.mkdtemp(prefix="capy-scen-"))
    branch = f"capy-scen-{uuid.uuid4().hex[:8]}"
    # Observability line (s27-61): the live journal lives INSIDE this
    # worktree (<wt>/.rebase-agent/sessions/<id>/journal.jsonl) and is only
    # copied to the flights dir AFTER completion — watching the flights dir
    # mid-run shows nothing (the s27-47 forensics trap). The batch runner's
    # watchdog parses this line to bind to the scenario's journal; humans
    # debugging a live run get the path in the log.
    print(f"  worktree={wt}", flush=True)
    try:
        # 1) worktree at target_tip + branch; drive the --onto rebase
        _git(clone, "worktree", "add", "--detach", str(wt), sc["target_tip_oid"])
        _git(wt, "checkout", "-q", "-b", branch)
        r = _git(wt, "rebase", "--onto", sc["target_tip_oid"],
                 sc["merge_base_oid"], sc["source_tip_oid"], check=False)
        if r.returncode == 0:
            row["verdict"] = "SAFE_SKIP"
            # RR46-58: the realworld shape (verdict + terminal_reason) —
            # the verdict-only twin read ACTIONABLE/R4 downstream where
            # the realworld shape reads OTHER_ENVIRONMENT (a third infra
            # vocabulary, closed)
            row["terminal_reason"] = "SAFE_SKIP"
            row["reason"] = "rebase completed cleanly (no conflict)"
            return row
        # 2) RR41-19: THE ORCHESTRATOR STAGE IS UNWIRED. S30-139
        # (2aa43668) deleted the four rejected mechanisms INCLUDING
        # the Orchestrator construction and both _seed_paths
        # computations; the residue — `step = orch.run()` over
        # `orch = None` and the unbound `_seed_paths` — made EVERY
        # conflicted scenario die at the AttributeError, and the
        # harness catch wrote it as an ESCALATE case verdict: the
        # whole tier measured infra death as model escalation, resume
        # keys included, for three weeks. The stage is deleted
        # EXPLICITLY now: a conflicted scenario is a NAMED infra
        # terminal (HARNESS_UNWIRED) that the batch layer excludes
        # from verdict denominators — never a case verdict (RF-868's
        # rule: a mechanism deletion leaves no dangling references,
        # and its failure mode is a NAMED infra outcome). Re-wiring
        # needs the construction, the seed computation, and the
        # scoring loop restored from 2aa43668^ together.
        row["verdict"] = "HARNESS_UNWIRED"
        row["escalated"] = False
        row["terminal_reason"] = "HARNESS_UNWIRED"
        row["reason"] = ("the orchestrator stage is unwired since "
                         "S30-139 — infra outcome, excluded from "
                         "verdict denominators")
        return row
    finally:
        if os.environ.get("CAPYBASE_KEEP_SCENARIO_WORKTREE"):
            # Debug: leave the worktree and log HEAD-vs-worktree for every
            # failed scored file — separates "git dropped it from HEAD"
            # (replay wrong) from "worktree never materialized it"
            # (checkout/index inconsistency).
            print(f"[keep-worktree] {wt}", flush=True)
            for f in row.get("files_detail", []) or []:
                if f.get("ok") is False:
                    path = f["path"]
                    head_e = _git(wt, "cat-file", "-e", f"HEAD:{path}",
                                  check=False).returncode == 0
                    print(f"[keep-worktree] {path} HEAD={head_e} "
                          f"worktree={(wt / path).exists()}", flush=True)
        else:
            # RR41-19: the crash-preservation copy (s27-72's sixth
            # pass) died with the orchestrator stage — nothing runs
            # inside the worktree to preserve
            if clone is None:
                # RR46-65: the clone-None path — `git -C None` failed
                # silently and every such scenario leaked its capy-scen-*
                # mkdtemp worktree (the RR46-39 class); rmtree directly
                import shutil as _sh
                _sh.rmtree(wt, ignore_errors=True)
            else:
                _git(clone, "worktree", "remove", "--force", str(wt),
                     check=False)
                _git(clone, "worktree", "prune", check=False)
                _git(clone, "branch", "-D", branch, check=False)
        row["elapsed"] = round(time.time() - t0, 1)


_PROVIDER_NAME: str | None = None


def select_scenarios(scenario_ids: list[str], dataset: str | None,
                     *, include_inner_merges: bool = False) -> list[dict]:
    """The shared selection: load the corpus, filter by ids/dataset, drop
    oracle-less and (by default) inner-merge scenarios. Used by main() and
    by run_scenario_batch.py (s27-61) so both select identically.
    """
    sel = []
    idset = set(scenario_ids)
    _torn = 0
    for f in sorted(SCENARIO_DIR.glob("*-rebase-*.json")):
        try:
            d = json.loads(f.read_text())
            if not isinstance(d, dict):
                raise TypeError("not a JSON object")
        except Exception as exc:  # noqa: BLE001
            # RR46-40: one torn scenario JSON used to crash EVERY future
            # batch here (while the corpus loader silently skipped the
            # same file — the two consumers disagreed on one corrupt
            # file). Counted and named, never fatal.
            print(f"[select] skipping torn scenario {f.name}: {exc}")
            _torn += 1
            continue
        if idset and d["id"] not in idset:
            continue
        if dataset and d["dataset"] != dataset:
            continue
        if not d.get("merge_oid"):
            continue  # no oracle — can't verdict
        if d.get("inner_merges_in_source", 0) > 0 and not include_inner_merges:
            continue  # linear replay drops inner-merge resolutions (tikv-0001)
        sel.append(d)
    return sel


def smoke() -> list[str]:
    """Config self-test (s27-61 item 7): pure assertions, no git, no
    network. Regression armor for the stub-path-leak class (s27-50:
    _config_for's python branch materialized "python3 -m py_compile
    scenario.rs" from the harness's stub case — latent until a unit hit
    the f1 takeover's verify_file). Returns the list of failures; empty
    means healthy.
    """
    failures = []
    import live_eval_realworld as L
    from types import SimpleNamespace
    # Provider resolution is a LOCAL config read (no network) but requires
    # a configured provider; without one the stub-path assertions are
    # SKIPPED loudly (hermetic test environments have none) and the pattern
    # assertions still run.
    try:
        L._PROVIDER = L.resolve_provider(provider=_PROVIDER_NAME)
        provider_ok = True
    except Exception:
        provider_ok = False
        print("smoke: no provider configured — stub-path assertions SKIPPED")
    if provider_ok:
        # s27-71: the old check overwrote tests.pre_continue/final and then
        # inspected the overwritten values — a pure tautology (the s27-50
        # armor was dead). The REAL contract: the raw per-case gate may
        # materialize the stub path in tests.pre_continue/final (run_scenario
        # overwrites exactly those two for replays — the s27-50
        # neutralization), but the leak must be CONFINED to them — any OTHER
        # surface carrying the stub path would execute unneutralized in
        # replays.
        for lang in ("python", "rust", "c", "cpp"):
            cfg = L._config_for(SimpleNamespace(
                path="scenario.rs", language=lang, marker_original="",
                id="smoke", dataset="smoke-dataset"), has_crate=True)
            for leak in _stub_path_leaks(cfg):
                failures.append(f"{lang}: stub path leaked into {leak}")
            # (The s27-71 rewrite's neutralization-mirror assert was
            # removed s27-72: assign-then-assert is a tautology. The
            # confinement loop above is the armor; run_scenario's own
            # neutralization is pinned by the harness's live behavior.)
    # Generator-output seed pattern (s27-57/60): asserts the PRODUCTION
    # pattern (module-scope _GEN_OUTPUT, hoisted s27-71 — the old inline
    # copy had already diverged back to the dead `/generated_` form).
    # Census note (s27-71): every corpus match is oracle-equal-or-inert,
    # including the hand-written generated-COLUMN feature tests — the
    # bare `generated_` alternative deliberately stays (12/12 benign).
    expect_match = [
        "src/parser/peg/compiled_grammar.cpp",
        "src/parser/peg/transformer/transform_generated_trampoline.cpp",
        "proto/messages.pb.cc",
        "src/parser/peg/inlined_grammar.hpp",
        "src/settings/autogenerated_settings.cpp",
    ]
    expect_no_match = [
        "Cargo.lock",
        "package-lock.json",
        "src/main.cpp",
        "AUTHORS",
    ]
    for p in expect_match:
        if not _GEN_OUTPUT.search(p.rsplit("/", 1)[-1]):
            failures.append(f"generator pattern should match but doesn't: {p}")
    for p in expect_no_match:
        if _GEN_OUTPUT.search(p.rsplit("/", 1)[-1]):
            failures.append(f"generator pattern should NOT match but does: {p}")
    return failures


def main() -> int:
    global _PROVIDER_NAME
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider")
    ap.add_argument("--scenario", help="exact scenario id")
    ap.add_argument("--dataset", help="run all scenarios of a dataset")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--smoke", action="store_true",
                    help="config self-test (no git, no network): asserts no "
                         "stub-path leaks and the seed patterns' shape")
    ap.add_argument("--out", default="/tmp/scenario-results.json")
    ap.add_argument("--preserve-flights")
    ap.add_argument("--include-inner-merges", action="store_true",
                    help="include scenarios whose source range contains merge "
                         "commits — linear replay DROPS their resolutions, so "
                         "the oracle may be unreproducible (tikv-0001 class)")
    ap.add_argument("--prepare", action="store_true",
                    help="one-time full-fetch of the selected datasets' clones")
    args = ap.parse_args()
    _PROVIDER_NAME = args.provider

    scenarios = sorted(SCENARIO_DIR.glob("*-rebase-*.json"))
    if args.list:
        for f in scenarios:
            d = json.loads(f.read_text())
            print(f"{d['id']:40s} steps={len(d['conflict_steps']):3d} "
                  f"files={len({s['path'] for s in d['conflict_steps']}):3d} "
                  f"merge_oid={'Y' if d.get('merge_oid') else 'MISSING'}")
        return 0
    if args.smoke:
        fails = smoke()
        if fails:
            for f_ in fails:
                print(f"SMOKE-FAIL: {f_}")
            return 1
        print("smoke: all config assertions passed")
        return 0
    sel = select_scenarios(
        [args.scenario] if args.scenario else [], args.dataset,
        include_inner_merges=args.include_inner_merges)
    if args.prepare:
        for ds in sorted({d["dataset"] for d in sel}):
            prepare_clone(ds)
        return 0
    if not sel:
        print("no scenarios selected")
        return 1

    from capybase.adapters.llm_openai import OpenAICompatibleClient
    import live_eval_realworld as L
    L._PROVIDER = L.resolve_provider(provider=args.provider)
    # The client's ModelConfig comes from _config_for (provider-resolved:
    # endpoint + calibration) — the same path the realworld harness uses.
    from types import SimpleNamespace
    _probe_case = SimpleNamespace(path="scenario.rs", language="rust",
                                   marker_original="", id="probe")
    cfg0 = L._config_for(_probe_case)
    client = OpenAICompatibleClient(cfg0.model)

    results = []
    for sc in sel:
        print(f"[scenario] {sc['id']} ...", flush=True)
        # s27-82: a single scenario's crash must not discard the sweep's
        # completed rows (the results JSON is written only after the loop).
        # Synthesize an infra row so the run is countable and resumable.
        try:
            row = run_scenario(sc, client, flights_dir=Path(args.preserve_flights) if args.preserve_flights else None)
        except KeyboardInterrupt:
            print(f"[scenario] {sc['id']} interrupted by user", flush=True)
            break
        except Exception as exc:  # noqa: BLE001 — one bad scenario ≠ lost sweep
            print(f"[scenario] {sc['id']} harness error: "
                  f"{type(exc).__name__}: {str(exc)[:160]}", flush=True)
            results.append({"id": sc["id"], "dataset": sc["dataset"],
                            "steps": len(sc.get("conflict_steps", [])),
                            "verdict": "ESCALATE", "escalated": True,
                            "terminal_reason": "SETUP_FAILED",
                            "reason": f"harness error: {exc}"[:200]})
            continue
        results.append(row)
        print(f"  {row.get('verdict')} {row.get('elapsed', '?')}s "
              f"files_ok={row.get('files_ok', '-')} {row.get('reason', '')[:60]}",
              flush=True)
    Path(args.out).write_text(json.dumps(results, indent=2))
    print(f"results -> {args.out}")
    # RR46-56 (drivable since RR47-12): the nothing-measured guard —
    # an all-infra sweep exits 1; the law lives in _exit_code_for.
    return _exit_code_for(results)


def _exit_code_for(results: list) -> int:
    """RR47-12 (RF-936): the nothing-measured exit guard extracted to
    its drivable form. RR46-56 widened the guard to BOTH infra mints
    (the s27-82 catch-mint class); the pin that certified it collapsed
    to an 8-word source fragment — a guard regressing to exactly that
    pair passed. The law driven here: an infra row is ANY row the
    batch layer excludes (the four-name vocabulary, single-source
    candidate for a future fold into harvest_infra); an ALL-infra
    sweep measured NOTHING and exits 1; mixed sweeps note-and-exit 0;
    empty sweeps exit 0."""
    _infra_rows = [r for r in results if r.get("terminal_reason") in (
        "HARNESS_UNWIRED", "SETUP_FAILED", "SAFE_SKIP", "INFRA_LOST")]
    _measured = len(results) - len(_infra_rows)
    if _infra_rows and not _measured:
        print(f"{len(_infra_rows)} scenario(s) infra "
              f"({', '.join(sorted({r.get('terminal_reason') for r in _infra_rows}))})"
              " — nothing measured, exiting 1", file=sys.stderr)
        return 1
    if _infra_rows and _measured:
        print(f"note: {len(_infra_rows)} scenario(s) infra "
              "(excluded from verdict denominators)")
    return 0


def prepare_clone(dataset: str) -> None:
    """One-time: full-fetch a blob-filtered clone and remove the promisor
    config (history-walking scenarios need all blobs locally)."""
    clone = _clone_for(dataset)
    if clone is None or not _is_partial(clone):
        print(f"[prepare] {dataset}: already full")
        return
    print(f"[prepare] {dataset}: full-fetching {clone} (one-time)...")
    subprocess.run(["git", "-C", str(clone), "fetch", "origin", "--refetch",
                    "--no-tags"], check=True, timeout=3600)
    subprocess.run(["git", "-C", str(clone), "config", "--unset",
                    "remote.origin.promisor"], check=False)
    subprocess.run(["git", "-C", str(clone), "config", "--unset",
                    "remote.origin.partialclonefilter"], check=False)
    print(f"[prepare] {dataset}: full clone ready")


if __name__ == "__main__":
    sys.exit(main())
