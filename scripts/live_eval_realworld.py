#!/usr/bin/env python3
"""Live-model evaluation harness for the realworld conflict corpus.

Drives the capybase Orchestrator with a REAL OpenAICompatibleClient against
the configured local model, on the genuine git merge conflicts under
extracted-testdata/realworld/. Each case is materialized as a real git repo
with the conflict markers on disk, then `orch.run()` resolves it end-to-end
(extraction → resolution → file write → test gate) — the authentic system path.

NOT part of the hermetic test suite — makes real network calls. The endpoint
is NEVER hardcoded in this file. Resolve it with a provider config — the
canonical mechanism (JSON under ~/.config/capybase/providers/, outside the
repo; `capybase provider list` shows what's configured):

    .venv/bin/python scripts/live_eval_realworld.py --provider <name> ...

Explicit per-field overrides: --base-url / --model / --api-key / --profile
flags, or the CAPYBASE_BASE_URL / CAPYBASE_MODEL / CAPYBASE_API_KEY /
CAPYBASE_PROFILE env vars. A run without a calibration profile is an ERROR —
profiles are expensive and never auto-created or substituted.

Verdict per case:
  PASS       — orch.run() did not escalate; resolved file is marker-free,
               brace-balanced, AND sim >= PASS_THRESHOLD (matches the oracle
               closely).
  WORKING    — marker-free, compiles/builds, but sim below the PASS bar AND
               the output preserves both sides' changes (>= 0.5 of each
               side's changed-line content). A correct, functioning merge
               that legitimately differs from the repo-derived oracle: the
               human resolution dropped one side's working code for reasons
               outside the merge inputs (project direction, planning), which
               no content signal carries. Distinct near-success outcome —
               good for the system, not identical to history.
  NEAR_MATCH — marker-free and brace-balanced, sim 0.80–PASS_THRESHOLD, and
               NOT both-sides-preserving. The resolution is defensible but
               imperfect — investigate before trusting.
  ESCALATE   — orch.run() escalated (human required). The SAFE outcome.
  ORACLE_DIVERGENT — marker/brace failure OR sim < 0.80 without the
               preservation property (genuinely different from the oracle).
  GATE_UNAVAILABLE — content the build/validation gate rejected where the
               ORACLE itself fails the same gate (oracle_builds=False,
               probed post-hoc while the materialized tree still exists):
               sim >= 0.95 for any verdict, >= 0.80 for escalations
               (S28-144 — the escalation cannot implicate the merge). The
               gate cannot distinguish the resolver's
               output from the human resolution — the case measures the
               sandbox, not the resolver (protobuf-0055/0065, fmt-0003,
               tokio-0110 classes). Distinct from PASS: not counted as a
               resolution success.

IMPORTANT — VALIDATION GAP for Rust:
  The temp repo has NO Cargo.toml, so cargo check/test never runs. The
  orchestrator falls back to standalone rustc (with E0432/E0433 suppressed)
  or silent-pass. The harness's post-check for Rust is brace-balance only.
  So PASS/NEAR_MATCH for Rust means "marker-free + braces balanced + high
  oracle similarity" — NOT "compiles in the real crate." Python cases DO
  get py_compile. This gap is intentional (cheap standalone Rust checks are
  undecidable without the full crate), but it means sim score is the primary
  quality signal for Rust.

The human merge (expected_resolved) is the oracle; we report token-Jaccard
similarity to it as a QUALITY signal (real-world merges have multiple valid
forms, so we don't hard-fail on inequality).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import resource as _res_ceiling
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from capybase.process_hygiene import scratch_dir  # noqa: E402
from capybase.adapters.llm_openai import OpenAICompatibleClient  # noqa: E402
from capybase.config import Config  # noqa: E402
from capybase.numeric import finite_float  # noqa: E402
from capybase.memory_floor import (  # noqa: E402
    available_memory_gb,
    memory_floor_gb,
)
from capybase.orchestrator import Orchestrator  # noqa: E402
from capybase.process_hygiene import (  # noqa: E402
    CLASSIFIER_PREFIX,
    SCRATCH_PREFIXES,
    WORKTREE_PREFIX,
    worktree_root,
    worktree_roots,
)
from capybase.provider_config import (  # noqa: E402
    ProviderError,
    ResolvedProvider,
    apply_to_config,
    resolve_provider,
)
from capybase.resolution_engine import ResolutionEngine  # noqa: E402
from corpus._realworld_build import (  # noqa: E402
    C_BUILD_COMMANDS,
    C_BUILD_TARGET_COMMANDS,
    C_PREPARE_COMMANDS,
    C_TEST_COMMANDS,
    C_TEST_OK,
    C_TEST_TIMEOUT,
    cargo_check_command,
    clamp_build_jobs,
    family_registration,
    harness_jobs,
    resolve_c_build,
    suite_verdict,
)
from capybase.verification import (  # noqa: E402
    _ccache_enabled,
    _ccache_env,
    _run_shell_tree,
)
from capybase.whole_file_sides import FRAGMENT_GUARD_FLOOR  # noqa: E402
from capybase.worktree_content import worktree_content_sha  # noqa: E402

TESTDATA = Path(__file__).resolve().parent.parent / "extracted-testdata" / "realworld"

# The UNBUILDABLE register (2026-11-19, the user's directive: cases whose
# materialized tree cannot build carry no capability signal and are excluded
# from evals). corpus/UNBUILDABLE.md is TRACKED (the corpus data itself is
# gitignored — the register cannot live beside the cases); its fenced
# ``` block is the machine-readable id list. A missing register file is
# NOT an error (a fresh checkout before any judgment) — the skip set is
# simply empty then.
_UNBUILDABLE_REGISTER = (
    Path(__file__).resolve().parent.parent / "corpus" / "UNBUILDABLE.md")
_UNBUILDABLE_IDS: set[str] | None = None


def _unbuildable_ids() -> set[str]:
    """The register's id set, read once per process. The fenced block
    keeps the marking greppable by the fresh-written trial selection
    scripts too (the /var/tmp EXCLUSIONS.txt mirror is scratch)."""
    global _UNBUILDABLE_IDS
    if _UNBUILDABLE_IDS is None:
        ids: set[str] = set()
        try:
            text = _UNBUILDABLE_REGISTER.read_text(encoding="utf-8")
            in_block = False
            for line in text.splitlines():
                if line.strip() == "```":
                    in_block = not in_block
                    continue
                if in_block:
                    tok = line.strip()
                    if tok and not tok.startswith("#"):
                        ids.add(tok)
        except OSError:
            pass
        _UNBUILDABLE_IDS = ids
    return _UNBUILDABLE_IDS



def _model_involvement_split(total_calls, session_events):
    """S29-153/T11's split, extracted (RR49-15): comment-involved iff
    either comment event exists (the pass's SUCCESS emit
    comment_model_call joined its failure twin); resolution-involved
    iff any model call happened outside the comment pass — None when
    the client reports no call count (an unknown, never a verdict)."""
    comment_calls = sum(
        1 for e in session_events
        if getattr(e, "event_type", "") in
        ("comment_model_call", "comment_model_call_failed"))
    return (comment_calls > 0,
            None if total_calls is None
            else total_calls > comment_calls)


# S30-127: THE CORPUS STAMP's module state (set once at startup
# by init_corpus_stamping; empty until then)
_CORPUS_STAMP = ""
_CASE_FINGERPRINTS: dict = {}

#: The verdict rule a trial's rows are graded under (2026-11-25). One results
#: file holds the rows of one trial graded under one rule; a run refuses to
#: append to a file whose rows carry another. Change this whenever the rule
#: that decides a verdict changes, so rows graded under the old rule are
#: never resumed or counted beside rows graded under the new one.
VERDICT_LAW = "resolved+built+registered-suite-passed/2026-11-25"

#: The trial this run belongs to (set once at startup by main): every row
#: this run writes carries it.
_TRIAL_ID = ""


def _new_trial_id() -> str:
    import uuid as _uuid
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{_uuid.uuid4().hex[:8]}"


def _results_file_refusal(out: Path, resuming: bool) -> str:
    """Why this run may not use ``out`` as its results file, or "".

    A results file that holds rows belongs to the trial that wrote it. A
    run may append to it only when resuming (``--skip-existing``) and every
    row was written under this program's verdict rule and carries one trial
    id. A run never overwrites a file that holds rows.
    """
    if not out.exists() or out.stat().st_size == 0:
        return ""
    try:
        rows = json.loads(out.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 — unreadable is a refusal
        return (f"{out} exists and cannot be read as a results file "
                f"({type(exc).__name__}). A new trial needs a new --out.")
    if not isinstance(rows, list):
        return (f"{out} exists and is not a results file this program "
                f"wrote. A new trial needs a new --out.")
    if not rows:
        return ""
    if not rows:
        return ""
    if not all(isinstance(r, dict) for r in rows):
        return (f"{out} exists and is not a results file this program "
                f"wrote. A new trial needs a new --out.")
    if not resuming:
        return (f"{out} already holds {len(rows)} result row(s) and will "
                f"not be overwritten. A new trial needs a new --out; to "
                f"resume the trial that wrote it, pass --skip-existing.")
    laws = sorted({str(r.get("verdict_law")) for r in rows})
    if laws != [VERDICT_LAW]:
        return (f"{out} holds rows graded under another verdict rule "
                f"({', '.join(laws)}; this program grades under "
                f"{VERDICT_LAW}). They are neither resumed nor counted "
                f"beside this run's. A new trial needs a new --out.")
    trials = {str(r.get("trial_id")) for r in rows}
    if len(trials) != 1 or "" in trials:
        return (f"{out} holds rows of more than one trial. One results "
                f"file holds one trial; a new trial needs a new --out.")
    return ""


def _flights_dir_trial(flights_dir: Path) -> dict:
    """The trial stamp a flights directory carries (trial.json), or {}."""
    try:
        stamp = json.loads(
            (flights_dir / "trial.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — absent or unreadable is no stamp
        return {}
    return stamp if isinstance(stamp, dict) else {}


def _flights_dir_refusal(flights_dir: Path, trial_id: str) -> str:
    """Why this run may not use ``flights_dir``, or "".

    A flights directory belongs to one trial. A directory that already
    holds flights must carry this trial's stamp (trial.json): another
    trial's flights, or flights from before stamps existed, are never
    mixed into this run.
    """
    held = flights_dir / "flights"
    holds_flights = held.is_dir() and any(held.iterdir())
    stamp_path = flights_dir / "trial.json"
    if not stamp_path.exists():
        if holds_flights:
            return (f"{flights_dir} already holds flights and carries no "
                    f"trial stamp. A new trial needs a new "
                    f"--preserve-flights directory.")
        return ""
    stamp = _flights_dir_trial(flights_dir)
    if (stamp.get("trial_id") != trial_id
            or stamp.get("verdict_law") != VERDICT_LAW):
        return (f"{flights_dir} belongs to another trial "
                f"({stamp.get('trial_id') or 'an unstamped directory'}, "
                f"written for {stamp.get('out') or 'another results file'}). "
                f"A new trial needs a new --preserve-flights directory.")
    return ""


def _admit_launch(out: Path, flights_dir: "Path | None", resuming: bool,
                  trial_id: str = "") -> "tuple[str, str, list[dict]]":
    """Whether this run may write ``out`` and ``flights_dir``, and under
    which trial id: ``(trial_id, "", rows)``, or ``("", why, [])``.

    ``resuming`` is ``--skip-existing``: the run continues the trial that
    wrote ``out`` and may load its rows (``rows``, returned so the caller
    reads the file once). ``trial_id`` is ``--trial-id``, when named.

    The trial id is the one the results rows already carry; else the one
    the flights directory's stamp carries for this results file; else the
    named one; else a fresh id. A named id that contradicts the rows or
    the stamp is a refusal: it is another launch's name for this trial.
    """
    why = _results_file_refusal(out, resuming)
    if why:
        return "", why, []
    rows: list[dict] = []
    if resuming and out.exists() and out.stat().st_size:
        rows = json.loads(out.read_text(encoding="utf-8"))
    own = str(rows[0].get("trial_id")) if rows else ""
    if own and trial_id and own != trial_id:
        return "", (f"{out} holds the rows of trial {own}; this launch "
                    f"named trial {trial_id}. Resume with that trial's "
                    f"own id, or start a new trial on a new --out."), []
    if not own and resuming and flights_dir is not None:
        # A relaunch of a trial that died before writing its first row:
        # the flights directory's stamp names the trial.
        _stamp = _flights_dir_trial(flights_dir)
        if (_stamp.get("out") == str(out)
                and _stamp.get("verdict_law") == VERDICT_LAW
                and _stamp.get("trial_id")):
            own = str(_stamp["trial_id"])
            if trial_id and own != trial_id:
                return "", (f"{flights_dir} holds the flights of trial "
                            f"{own}; this launch named trial {trial_id}. "
                            f"Resume with that trial's own id, or start a "
                            f"new trial on a new --preserve-flights "
                            f"directory."), []
    if not own:
        own = trial_id or _new_trial_id()
    if flights_dir is not None:
        why = _flights_dir_refusal(flights_dir, own)
        if why:
            return "", why, []
    return own, "", rows


def _era_memo_path_for(out: Path) -> Path:
    """Where this run's probe memo lives: beside its results file, so it is
    the trial's own. A case child's results file is a temporary one, so its
    parent hands it the trial's own memo path (``CAPYBASE_ERA_MEMO``)."""
    handed = os.environ.get("CAPYBASE_ERA_MEMO")
    return Path(handed) if handed else out.with_suffix(".era_memo.json")


def _stamp_flights(flights_dir: Path, trial_id: str, out: Path) -> None:
    """Mark ``flights_dir`` as trial ``trial_id``'s, results in ``out``.

    A case child leaves its parent's stamp alone: the child re-enters
    main() with the parent's directory and a temporary results file, and
    the stamp must keep naming the trial's real one.
    """
    if os.environ.get("CAPYBASE_CASE_CHILD") == "1":
        return
    (flights_dir / "trial.json").write_text(json.dumps({
        "trial_id": trial_id, "verdict_law": VERDICT_LAW,
        "out": str(out)}, indent=1), encoding="utf-8")


def init_corpus_stamping(corpus_dir=None) -> str:
    """S30-127: build the corpus manifest at RUN START and hold
    the stamp + per-case fingerprints. FAIL-FAST: a corrupt case
    file is the NAMED REFUSAL here (corpus_manifest's law), not
    a discovery at analysis time after a 30-hour run. Returns
    the stamp."""
    global _CORPUS_STAMP, _CASE_FINGERPRINTS
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from corpus_manifest import (
        build_corpus_manifest, manifest_stamp)
    m = build_corpus_manifest(
        corpus_dir or TESTDATA, "v2")
    _CORPUS_STAMP = manifest_stamp(m)
    _CASE_FINGERPRINTS = {
        c["id"]: c["fingerprint"] for c in m["cases"]}
    return _CORPUS_STAMP


def _stamp_row(res) -> None:
    """S30-127: stamp one results row (the manifest + the case's
    content fingerprint) at its call sites — the four in-process
    constructions. RR51-31's code half: the S31-A1 no-result
    fallback (the _execute_case_once tail) is stamped too — its row
    rode the child->parent rehydrate with empty manifest/fingerprint
    and the fingerprint-keyed harvest joins silently dropped those
    cases.

    R-e-REVIEW: the prepare-loop class marker rides EVERY trial row here
    — the choke point. The landing's first cut stamped only the classify
    dict (_classify_case's rec), a DIFFERENT artifact from the CaseResult
    rows the trial census reads; the php shapes would have stayed
    invisible exactly where the registration wanted them readable.

    VALIDATION-RUN REVIEW: prepare_loop does NOT belong here. This stamp
    runs at CONSTRUCTION, when its facts (manifest, fingerprint) are
    final — but loop_killed lands in _PREPARE_DIAG only DURING execution,
    so a construction-time read was frozen at False (the php-0014
    validation run: the wall fired, the log printed it, the row said
    False — the census channel blind). _stamp_prepare_loop, called by
    the _execute_case wrapper after the row exists, owns that field.
    """
    res.corpus_manifest = _CORPUS_STAMP
    res.case_fingerprint = _CASE_FINGERPRINTS.get(res.id, "")
    res.trial_id = _TRIAL_ID
    res.verdict_law = VERDICT_LAW
    return res


def _stamp_prepare_loop(res) -> None:
    """R-e: the prepare-loop census marker, read POST-execution — the
    only time _PREPARE_DIAG's loop_killed entry can exist (the prepare
    step writes it while run_case runs, i.e. after any construction-site
    stamp; see _stamp_row's note)."""
    res.prepare_loop = bool(
        _PREPARE_DIAG.get(res.id, {}).get("loop_killed"))
    return res

#: Minimum oracle similarity for PASS. Configurable via env var for
#: autonomous operation (where a compiling merge that preserves both
#: sides' intent is a success even below 0.95). Default 0.90.
PASS_THRESHOLD = float(os.environ.get("CAPYBASE_PASS_THRESHOLD", "0.90"))

# The configure/prepare step that must run ONCE before the in-loop ``make`` gate,
# because the production TestRunner uses shlex.split (no shell ``&&``). Re-running
# configure in _materialize_conflict (after git archive extracts the tree) means
# the in-loop pre_continue is a single ``make`` command. Empty = no prepare needed
# (redis ships a ready Makefile). Add entries as new C repos enter the corpus.
#
# IMPORTANT: json-c and other C repos changed build systems across their history
# (older commits used autotools/configure.ac, newer use cmake). The per-dataset
# default in C_PREPARE_COMMANDS is the PREFERRED prepare for the majority commit;
# the era-aware resolver (corpus._realworld_build.resolve_c_build) probes the
# extracted tree and adapts (cmake → autotools fallback) per case, injecting
# per-dataset era CFLAGS + include flags (C_DATASET_CFLAGS /
# dataset_include_flags — also in corpus._realworld_build). The era headers
# (DATASET_INCLUDE_PREFIX, in corpus._realworld_build) are extracted EAGERLY
# here by _ensure_dataset_includes (a network fetch that cannot live in the
# corpus suite); the corpus side reads the prefix passively.


#: Sprint-26 A5 (era recovery): the validated rust dep patches. Old tokio
#: trees pin security-framework "^0.2" — ALL crates.io 0.2.x versions are
#: yanked; the git-tag pin restores resolution (verified: vendor 169 crates,
#: offline build rc=0 with --cap-lints warn for the 2019 rustdoc-attribute
#: drift). Per-dataset because the pins differ by era.
RUST_DEP_PATCHES: dict[str, list[str]] = {
    "tokio-history": [
        '[patch.crates-io]\n'
        'security-framework = { git = '
        '"https://github.com/kornelski/rust-security-framework", tag = "v0.2.2" }\n',
    ],
    # sea-orm sub-item: the git tag's workspace carries sea-query-derive
    # while crates.io also supplies it via other deps — unify on ONE
    # source or `cargo vendor` dies on the duplicate (validated E2E).
    # The sea-query entry (A6) redirects the `^0.17.1` trees to the tag
    # that carries FromValueTuple; cargo IGNORES the patch wherever the
    # tag's semver doesn't satisfy a tree's own requirement, so older
    # (^0.11-0.16) and newer (^0.21+) eras are untouched by it.
    "sea-orm-history": [
        '[patch.crates-io]\n'
        'sea-query = { git = '
        '"https://github.com/SeaQL/sea-query.git", tag = "0.18.2" }\n'
        'sea-query-derive = { git = '
        '"https://github.com/SeaQL/sea-query.git", tag = "0.18.2" }\n',
    ],
}

#: Sprint-26 A5 (sea-orm sub-item): dep-LINE rewrites — the era trees carry
#: `sea-query = { version = "^0.18.0", git = ".../sea-query.git", ... }`;
#: the git source's default branch now serves 1.0.2 and resolution dies.
#: Pinning the git dep to the era's LAST 0.18.x tag restores resolution —
#: 0.18.2 specifically: 0.18.0 lacks Expr::as_enum which the trees call
#: (E0599 ×3 on 0007). cargo vendor then includes the pinned tree. Textual
#: replace on Cargo.toml: a tree without the fragment (later-era cases)
#: is a no-op. VERIFIED E2E on sea-orm-0007's merge_sha tree: 349 crates
#: vendored, offline build rc=0 (2.4s incremental, --cap-lints warn).
RUST_DEP_REWRITES: dict[str, list[tuple[str, str]]] = {
    "sea-orm-history": [
        (
            'sea-query.git", features',
            'sea-query.git", tag = "0.18.2", features',
        ),
        # A6: the `^0.17.1` trees (0015-0019, merges of 2021-10-12/13)
        # import sea_query::FromValueTuple, which NO 0.17.x ever shipped
        # (trait added 2021-10-12, first in 0.18.0). The version bump is
        # REQUIRED alongside the patch: cargo silently ignores
        # version-incompatible [patch.crates-io] entries ("was not used
        # in the crate graph"), so the patch alone redirects nothing.
        # Validated offline: with rewrite+patch, the b582d3aac and
        # 7bc647709 trees cargo check rc=0 (0017-0019 recover); the
        # 5339696da tree stays broken in active_model.rs (0015/0016 are
        # intrinsic — dependency-independent errors).
        (
            'sea-query = { version = "^0.17.1", features',
            'sea-query = { version = "0.18.2", features',
        ),
        # A7: `sqlite-bind-decimals` was deleted upstream (post-s26;
        # sea-orm-0002's s26 PASS no longer reproduces). The branch is
        # PR #480, merged to master as 890e22c (2022-10-17, the same
        # day as 0003's merge) — pin the rev. Validated offline: 0003's
        # tree (duplicate-key fixed) checks rc=0 with this rewrite.
        (
            'branch = "sqlite-bind-decimals"',
            'rev = "890e22c39b86a5f1ee65fb1e454270b813da505e"',
        ),
        # A8: 0029's tree expects a SIBLING sea-query checkout
        # (path dep) the isolated worktree never materializes. Dropping
        # the path lets crates.io resolve; ^0.11 lacks IntoCondition
        # (the unshipped-API class again) — 0.12.0 has it. Validated
        # offline: rc=0.
        (
            'sea-query = { path = "../sea-query", version = "^0.11" }',
            'sea-query = { version = "0.12.0" }',
        ),
    ],
}

#: Crates the vendoring holds to one release, resolved only downward.
#: Upstream sea-orm commits no Cargo.lock, so each of its trees resolves
#: from the crates.io index on the day of the run, and every crate in the
#: graph takes the newest release its requirement admits. tokio 1.55.0
#: requires parking_lot 0.13, and that generation (parking_lot 0.13.0,
#: parking_lot_core 0.10.0, lock_api 0.5.0) declares rustc 1.95: on a host
#: whose rustc is older the gate refuses every leg with "is not supported
#: by the following packages", and the family reads era-dead with its own
#: code untouched. The resolver cannot pick around it — the requirement is
#: tokio's own, and its rust-version-aware preference still locks the
#: crate — so tokio is held to the newest release that still takes
#: parking_lot 0.12 (1.54.2). A lock the tree itself commits is kept.
RUST_DEP_PINS: dict[str, dict[str, str]] = {
    "sea-orm-history": {"tokio": "1.54.2"},
}


def _merge_patch_entries(toml_text: str, patch_entries: list[str]) -> str:
    """Add patch entries to the manifest keeping ONE [patch.crates-io].

    Appending a second `[patch.crates-io]` table to a tree that already
    has one is a duplicate-key cargo error for every probe and rerun
    alike — sea-orm-0003's recorded `error: duplicate key` era-dead was
    exactly this. Entries whose package name the section already pins
    are SKIPPED (a second `sea-query = ...` key is the same error one
    level down; and the tree's own pin is there deliberately).
    """
    header = "[patch.crates-io]"

    def _key(entry: str) -> str:
        return entry.split("=", 1)[0].strip()

    lines = toml_text.splitlines(keepends=True)
    for i, ln in enumerate(lines):
        if ln.strip() == header:
            j = i + 1
            while j < len(lines) and not lines[j].lstrip().startswith("["):
                j += 1
            existing = {_key(l) for l in lines[i + 1:j] if "=" in l}
            fresh = [e for e in patch_entries if _key(e) not in existing]
            addition = "".join(e + "\n" for e in fresh)
            return "".join(lines[:j]) + addition + "".join(lines[j:])
    return (toml_text.rstrip("\n") + "\n\n" + header + "\n"
            + "".join(e + "\n" for e in patch_entries))


def _release_tuple(version: str) -> tuple[int, int, int] | None:
    """A plain release (`1`, `1.54`, `1.54.2`), or None for any other
    version text: a pre-release, a branch head's version."""
    m = re.fullmatch(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", version)
    if not m:
        return None
    return tuple(int(g or 0) for g in m.groups())


def _pin_rust_deps(repo: Path,
                   pins: dict[str, str]) -> dict[str, tuple[str, str]]:
    """Hold the resolved versions of ``pins`` ({crate: release}), downward
    only; returns the steps taken, {crate: (was, now)}.

    A tree with no lockfile gets one from the resolver — what vendoring
    would have resolved anyway, only now in hand to edit. A crate is
    stepped down when its version in the lock is above its pin; a crate
    at or below it is left alone. A step the resolver refuses (nothing
    satisfies the graph under the pin) is skipped and the vendoring goes
    on with the lock as it is. Best-effort: no step, no change.
    """
    if not pins:
        return {}
    import subprocess as _sp
    import tomllib as _toml
    lock = repo / "Cargo.lock"
    if not lock.exists():
        r = _sp.run(["cargo", "generate-lockfile"], cwd=str(repo),
                    capture_output=True, text=True, timeout=600)
        if r.returncode != 0 or not lock.exists():
            return {}
    try:
        have: dict[str, set[str]] = {}
        for pkg in _toml.loads(lock.read_text(encoding="utf-8"))["package"]:
            have.setdefault(pkg["name"], set()).add(pkg["version"])
    except Exception:  # noqa: BLE001 — the pin is best-effort
        return {}
    steps: dict[str, tuple[str, str]] = {}
    for name, want in pins.items():
        ceiling = _release_tuple(want)
        if ceiling is None:
            continue
        for cur in sorted(have.get(name, ())):
            was = _release_tuple(cur)
            if was is None or was <= ceiling:
                continue
            r = _sp.run(
                ["cargo", "update", "-p", f"{name}@{cur}", "--precise", want],
                cwd=str(repo), capture_output=True, text=True, timeout=600)
            if r.returncode == 0:
                steps[name] = (cur, want)
    return steps


def _vendor_rust_deps(repo: Path, dataset: str) -> bool:
    """Patch yanked/broken deps, hold the pinned crates, cargo vendor, and
    wire the offline config.

    Returns True when a vendor/ dir was created (the gate then builds
    offline via the source replacement). Best-effort: any failure leaves
    the tree as-is (the case fails the gate and classifies era honestly).
    """
    patches = RUST_DEP_PATCHES.get(dataset)
    rewrites = RUST_DEP_REWRITES.get(dataset)
    if not patches and not rewrites:
        return False
    pins = RUST_DEP_PINS.get(dataset) or {}
    ct = repo / "Cargo.toml"
    if not ct.exists() or (repo / "vendor").is_dir():
        return False
    import subprocess as _sp

    def _revert(_orig_toml, _lock, _orig_lock) -> None:
        # REVERT every vendoring side effect: a poisoned Cargo.toml
        # (patch section or tag pin the tree's own deps can't resolve
        # with) breaks cargo for ALL THREE era probes identically — a
        # false toolchain-dead that stole 13 s24-PASS tokio cases
        # (0001-0013: their era's lockfile can't vendor with the
        # security-framework pin; the leftover patch then failed every
        # probe's cargo check). Restore the manifest + lockfile and drop
        # any partial vendor dir; the case then runs on its materialized
        # state.
        ct.write_bytes(_orig_toml)
        if _orig_lock is not None:
            _lock.write_bytes(_orig_lock)
        elif _lock.exists():
            _lock.unlink()
        import shutil as _shutil
        _shutil.rmtree(repo / "vendor", ignore_errors=True)

    try:
        _orig_toml = ct.read_bytes()
        _lock = repo / "Cargo.lock"
        _orig_lock = _lock.read_bytes() if _lock.exists() else None
        if rewrites:
            _text = ct.read_text(encoding="utf-8")
            for _old, _new in rewrites:
                _text = _text.replace(_old, _new)
            ct.write_text(_text, encoding="utf-8")
        if patches:
            # each patch block is '[patch.crates-io]\n<entry>...' — keep
            # just the entries; the section header is (re)created once.
            entries = [ln.strip() for blk in patches
                       for ln in blk.splitlines()
                       if ln.strip() and ln.strip() != "[patch.crates-io]"]
            ct.write_text(
                _merge_patch_entries(
                    ct.read_text(encoding="utf-8"), entries),
                encoding="utf-8")
        for _name, (_was, _now) in _pin_rust_deps(repo, pins).items():
            print(f"  [vendor] {dataset}: {_name} {_was} held to {_now} "
                  f"(RUST_DEP_PINS)", flush=True)
        v = _sp.run(
            ["cargo", "vendor", "vendor"],
            cwd=str(repo), capture_output=True, text=True, timeout=600)
        if v.returncode != 0 or not (repo / "vendor").is_dir():
            _revert(_orig_toml, _lock, _orig_lock)
            return False
        # The config cargo prints verbatim; write it ourselves (stable form).
        (repo / ".cargo").mkdir(exist_ok=True)
        (repo / ".cargo" / "config.toml").write_text(
            "[source.crates-io]\n"
            'replace-with = "vendored-sources"\n\n'
            "[source.vendored-sources]\n"
            'directory = "vendor"\n')
        return True
    except Exception:  # noqa: BLE001 — vendoring is best-effort
        # The exception path (vendor timeout, unexpected error) used to
        # return WITHOUT restoring — the rewritten/patched manifest then
        # failed every era probe identically (the duplicate-key class).
        # Restore here too; restore failures degrade to best-effort.
        try:
            _revert(_orig_toml, _lock, _orig_lock)
        except Exception:  # noqa: BLE001
            pass
        return False


def cargo_cache_home() -> Path:
    """Where the harness keeps its cargo registry cache when ``CARGO_HOME``
    names none: under the user's cache directory.

    The cache is not scratch. It lived under /var/tmp, where systemd deletes
    every file that was not accessed for 30 days, one at a time, and leaves
    cargo's ``.cargo-ok`` marker in place, so cargo trusts a directory whose
    sources are gone. On 2026-11-25 that had removed files from 626 extracted
    crates of that cache and left 655 without a source, and each cargo build
    that needed one of them failed before it started.
    """
    base = os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")
    return Path(base) / "capybase-cargo-cache"


def _retarget_tcl_config() -> None:
    """Point the extracted ``tclConfig.sh`` files at the extracted trees.

    They carry the build machine's paths. The header spec and the library
    spec were retargeted when the tree was first extracted; the stub library's
    spec was not, and a prefix extracted before this ran still names the
    system directory. sqlite's ``tool/buildtclext.tcl`` links through that
    spec, so its Tcl extension did not build (the pristine tree of
    sqlite-history-0001, 2026-11-25). Runs on every start and changes a file
    only while it still carries a system path.
    """
    from corpus._realworld_build import DATASET_INCLUDE_PREFIX
    root = DATASET_INCLUDE_PREFIX / "tcl-lib"
    if not root.is_dir():
        return
    for cfg in sorted(root.rglob("tclConfig.sh")):
        try:
            text = cfg.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        retargeted = text.replace(
            "TCL_INCLUDE_SPEC='-I/usr/include/tcl8.6'",
            f"TCL_INCLUDE_SPEC='-I{DATASET_INCLUDE_PREFIX / 'tcl8.6'}'")
        retargeted = retargeted.replace(
            "TCL_LIB_SPEC='-L/usr/lib/x86_64-linux-gnu -ltcl8.6'",
            f"TCL_LIB_SPEC='-L{cfg.parent} -ltcl8.6'")
        # the stub library sits one directory above the real config's own
        retargeted = retargeted.replace(
            "TCL_STUB_LIB_SPEC='-L/usr/lib/x86_64-linux-gnu -ltclstub8.6'",
            f"TCL_STUB_LIB_SPEC='-L{cfg.parent.parent} -ltclstub8.6'")
        # the first retargeting of the include spec dropped its closing
        # quote; a config written that way gets it back
        retargeted = re.sub(
            r"(TCL_(?:INCLUDE|LIB|STUB_LIB)_SPEC='-[^'\n]*)\n", r"\1'\n",
            retargeted)
        if retargeted == text:
            continue
        try:
            cfg.write_text(retargeted, encoding="utf-8")
        except OSError:  # noqa: BLE001 — best-effort; cases degrade to era
            pass


def _era_includes_complete(prefix: Path) -> bool:
    """Whether the extracted tree holds what is read from it: the header
    directory, the stub library and a ``tclConfig.sh`` whose paths are this
    prefix's.

    The extractor used to trust a prefix for as long as its directory
    existed, and a download cut short left such a directory for good. Under
    the cache directory nothing clears it, so an incomplete tree has to be
    told from a whole one; so does one carried over from another prefix,
    whose config still names that one.
    """
    if not (prefix / "tcl8.6" / "tcl.h").is_file():
        return False
    if not list(prefix.glob("tcl-lib/usr/lib/*/libtclstub8.6.a")):
        return False
    config = _tcl_config_sh(prefix / "tcl-lib")
    if not config or not Path(config).is_file():
        return False
    return f"-I{prefix / 'tcl8.6'}" in Path(config).read_text(
        encoding="utf-8", errors="replace")


def _ensure_dataset_includes() -> None:
    """Extract the era headers (tcl8.6-dev) unless the tree is whole.

    Runs once per process (called eagerly at startup so the corpus-side
    passive ``dataset_include_flags`` finds the prefix for every case).
    Best-effort: on any failure the prefix stays as it is and the prepare
    simply omits the -I flags (the tcl cases then fail the gate and
    classify era honestly, as before); the next start tries again.
    """
    _retarget_tcl_config()
    from corpus._realworld_build import DATASET_INCLUDE_PREFIX
    if _era_includes_complete(DATASET_INCLUDE_PREFIX):
        return
    try:
        import subprocess as _sp
        import tempfile
        with tempfile.TemporaryDirectory(dir=scratch_dir()) as td:
            _sp.run(
                ["apt-get", "download", "tcl8.6-dev"],
                cwd=td, check=True, capture_output=True, timeout=120)
            deb = next(Path(td).glob("tcl8.6-dev*.deb"))
            # what an incomplete tree left is replaced, not added to
            for part in ("tcl-lib", "tcl8.6"):
                shutil.rmtree(DATASET_INCLUDE_PREFIX / part, ignore_errors=True)
            DATASET_INCLUDE_PREFIX.mkdir(parents=True, exist_ok=True)
            # Extract the header tree AND the dev lib tree (tclConfig.sh +
            # libtcl8.6.so live under usr/lib — the OUTPUT-TEST build of
            # sqlite's testfixture needs both; D9-s27).
            _sp.run(
                ["dpkg-deb", "-x", str(deb), str(DATASET_INCLUDE_PREFIX / "tcl-lib")],
                check=True, capture_output=True, timeout=120)
            src = DATASET_INCLUDE_PREFIX / "tcl-lib" / "usr" / "include" / "tcl8.6"
            if src.is_dir():
                _sp.run(
                    ["cp", "-r", str(src), str(DATASET_INCLUDE_PREFIX / "tcl8.6")],
                    check=True, capture_output=True, timeout=60)
        # D9 (s27): tclConfig.sh bakes the BUILD MACHINE's paths
        # (TCL_INCLUDE_SPEC=/usr/include/tcl8.6, which lacks tcl.h here).
        # Point the specs at the extracted trees so sqlite's testfixture
        # builds: VERIFIED end-to-end (testfixture rc=0, quicktest rc=0 on
        # an oracle-resolved tree).
        _retarget_tcl_config()
    except Exception:  # noqa: BLE001 — best-effort; cases degrade to era
        pass

# The extracted tclConfig.sh path (sqlite's output-test build needs it).
def _tcl_config_sh(root: Path | None = None) -> str:
    """Tcl's real ``tclConfig.sh`` under the extracted dev tree ``root``,
    or under the prefix when no root is given.

    The Debian package puts a two-line wrapper beside the real file. The
    wrapper only sources the real one through a system path. sqlite's
    ``tool/buildtclext.tcl`` reads the stub library's flags from the file's
    own text, so on the wrapper it fails ("can't read LIBSTUB": the tree
    of sqlite-history-0001, 2026-11-25). The file that defines
    ``TCL_STUB_LIB_SPEC`` is the real one.
    """
    if root is None:
        from corpus._realworld_build import DATASET_INCLUDE_PREFIX
        root = DATASET_INCLUDE_PREFIX / "tcl-lib"
    hits = sorted(root.rglob("tclConfig.sh")) if root.is_dir() else []
    real = [
        hit for hit in hits
        if "TCL_STUB_LIB_SPEC=" in hit.read_text(encoding="utf-8",
                                                 errors="replace")]
    picked = (real or hits or [None])[0]
    return str(picked) if picked is not None else ""

# Per-case build-command cache: populated by _materialize_conflict after it
# probes the extracted tree's build system. _config_for reads from here so the
# in-loop build gate matches whatever prepare actually ran. Keyed by case.id.
_DETECTED_BUILD_CMD: dict[str, str] = {}
# S28-363: per-case prepare diagnostics (cmd, timed_out, rc, stderr_tail) —
# the classifier's prepare_failed rows carry these forward so timeout vs
# configure-error vs env-absent stays distinguishable.
_PREPARE_DIAG: dict[str, dict] = {}

#: FU-RR45R-e / the registered prepare-phase verdict class+budget: the
#: SOFT WALL for the unbounded S30-240 prepare chain. The doctrine stays
#: (a hard cap at 180s/300s POISONED legit long chains — clickhouse's
#: cold cmake >180s, php's buildconf+configure >300s); this ceiling sits
#: 2.5-3x above every RECORDED legit chain and far below the diseased
#: class (php-0014/0045/0094: the era's configure RE-EXEC loop, 2298s+
#: to the case wall, model never consulted). On the wall: the prepare
#: is killed, the S30-240 gate fallback runs the session with the
#: per-unit syntax gate, and the row carries the loop_killed marker —
#: the class becomes census-readable and the case is TRIED instead of
#: dying pre-session. Env-overridable (the PASS_THRESHOLD precedent).
_PREPARE_SOFT_WALL = int(
    os.environ.get("CAPYBASE_PREPARE_SOFT_WALL", "900"))

#: R34-F2: the toolchain-era probe's walls. php-0102/0129 burned their
#: ENTIRE case wall inside the probe (2287s/2289s, phase=toolchain_probe,
#: no session, no model call): _run_shell_tree ran the gate with
#: timeout=None, re-entering the same configure re-exec chain the
#: prepare soft wall had just loop-killed. Per-RUN wall (one pristine
#: side's incremental build is minutes on a warm tree at most) plus a
#: per-PHASE wall across the three sides; a wall breach degrades to the
#: existing per-side rc=None error path (toolchain_dead stays False, the
#: case runs normally). Env-overridable (the PREPARE_SOFT_WALL
#: precedent).
_TOOLCHAIN_PROBE_RUN_WALL = int(
    os.environ.get("CAPYBASE_TOOLCHAIN_PROBE_RUN_WALL", "600"))
_TOOLCHAIN_PROBE_PHASE_WALL = int(
    os.environ.get("CAPYBASE_TOOLCHAIN_PROBE_PHASE_WALL", "900"))
_REBASE_DIAG: dict[str, dict] = {}
# Sprint-20 S20.2: toolchain-era preflight cache (case_id -> probe dict,
# None when no usable gate). Populated on the first run of a case; the
# majority repeats reuse it (pristine sides and the oracle are identical
# across repeats — re-probing would only burn build time).
_TOOLCHAIN_PROBE_CACHE: dict[str, dict | None] = {}

# S28-191(1): the oracle probe is iteration-invariant per case too
# (expected_resolved never changes) — pilot4's duckdb repeats burned
# 3x300s on three IDENTICAL failing probes. Same pattern as the
# toolchain cache: first probe memoized, repeats read the memo.
_ORACLE_PROBE_CACHE: dict[str, bool | None] = {}

# S28-191(3)/S28-192(c): a C tree build that TIMED OUT marks the tree's
# gate undecidable for this cold environment — later builds for the
# same case (the oracle probe's inner build) skip the second 300s burn
# (the content cannot be discriminated by a build that never finishes).
_C_BUILD_TIMED_OUT: set[str] = set()

# S28-225 (the S28-217 follow-up): the harness's build verdicts carry no
# OUTPUT on the row — the fmt-0003 slice contradiction (one slice's
# runner build PASS on the tree, the next slice's 0.6s FAIL) cannot be
# attributed without the failing TU / cmake state. The last failing
# build's output head lands here per case and rides the row.
_LAST_C_BUILD_DIAG: dict[str, str] = {}
# TRIAL-R43 IC1: WHY the last _c_builds call read a FAILED build as a pass
# ("link_only" | "sibling_only"), per case; absent after an rc-0 build.
# An excused pass is evidence the conflict TU compiled at best — never
# that the build passed: duckdb-0052's undefined references were the
# side fallback's DELETED definitions, and 0130/0127's builds died in the
# parser unity before the conflict TU, the sibling errors excused.
_C_BUILD_EXCUSE: dict[str, str] = {}
# The per-file target that had no rule in this tree, per case, when the
# build stood in as the gate (_c_builds): the row names it.
_C_BUILD_FALLBACK: dict[str, str] = {}

# S28-239.2/240.1 (queue item 2) + S28-367 graduation: KEEP-THE-BEST
# promotion. At the scoring tail, a kept row
# whose best repeat beats it (by verdict rank, or sim within the rank)
# copies that repeat's outcome fields over its own — the repeats are
# already paid, so the promotion is zero-request, and the harvest's
# per-case rows stop understating the system (trial15: 4/15 rows kept a
# worse verdict than an existing repeat). The demoted record rides the
# row's repeat_flips field.
# S28-239.2/240.1 + S28-367: KEEP-THE-BEST promotion — GRADUATED
# (default ON; CAPYBASE_KEEP_BEST=0 opts out). The live promotions:
# 0127/nlohmann (t40), duckdb-0001 (t46).
_KEEP_BEST_REPEATS = os.environ.get("CAPYBASE_KEEP_BEST", "1") != "0"

# S28-244 (queue item 10): the UNVERIFIED relabel (STILL FLAG-GATED,
# default OFF — the 2026-11-17 graduation deliberately EXCLUDED it:
# verdict-label semantics are the user's registered policy territory
# (the oracle-dead label family), and the relabel never fired in 11
# armed trials) — escalated + oracle-undecidable (None) + sim >= 0.80
# reads UNVERIFIED, completing S28-192.
_UNVERIFIED_RELABEL = os.environ.get(
    "CAPYBASE_UNVERIFIED_RELABEL", "") == "1"

# S28-253: build-what-you-ship's fresh-gate read (same pilot flag as the
# session-side probe) — escalated + the HARNESS build passes + marker-
# free + sim >= PASS reads PASS.
# S28-253 + S28-367 graduated (default ON; CAPYBASE_SHIP_GATE_PROBE=0
# opts out): the fresh-gate READ — the verdict-chain door that
# converts escalated rows the harness build passes.
_SHIP_GATE_READ = os.environ.get("CAPYBASE_SHIP_GATE_PROBE", "1") != "0"

# TRIAL-R82 (duckdb-0452): the sibling-era oracle-grade door (default
# ON; CAPYBASE_ERA_CONTEXT_ORACLE_GRADE=0 opts out) — the union bar's
# escalation converts to GATE_UNAVAILABLE when the orchestrator's
# era-context marker rides the reason (the opposite side MEASURED
# unbuildable) and the content is oracle-grade (marker-free,
# matches >= 0.95): the union question was unjudgeable by
# construction and the landed content matches the human resolution
# (at 0452 the oracle itself is 98.7% the replayed side).
_ERA_CONTEXT_ORACLE_GRADE = os.environ.get(
    "CAPYBASE_ERA_CONTEXT_ORACLE_GRADE", "1") != "0"

# S28-243.2 (queue item 6): the era-header pre-screen (pilot-gated,
# default OFF; CAPYBASE_ERA_PRESCREEN=1) — setup-time GU for cases whose
# oracle references tree-absent APIs (the duckdb near-oracle class).
# S28-367 graduated (default ON; CAPYBASE_ERA_PRESCREEN=0 opts out):
# the era GU classification + the memo (293s -> 5s on repeats).
_ERA_PRESCREEN = os.environ.get("CAPYBASE_ERA_PRESCREEN", "1") != "0"


@dataclass
class Case:
    id: str
    path: str
    language: str
    base: str
    current: str
    replayed: str
    expected_resolved: str
    marker_original: str
    dataset: str = ""
    conflict_path: str = ""
    merge_sha: str = ""
    source_url: str = ""
    # The family's registered verification, resolved when the case loads
    # (corpus/_realworld_build.family_registration): the test-suite command,
    # the line its output must carry to prove a green run, and its budget.
    # All empty when the family has no registered suite; a resolution of
    # such a case can never be graded PASS.
    test_command: str = ""
    test_ok: str = ""
    test_timeout: int = 0


class _NoConflictError(Exception):
    """The git rebase didn't produce a conflict for this case (the three versions
    don't conflict at git's merge level). The harness skips it as a non-conflict."""


#: Provenance prefixes marking an LLM-involved accepted candidate:
#: authored by the model (``plain_llm``/``history_augmented_llm`` —
#: hybrid suffixes like ``plain_llm+import_union`` count: deterministic
#: closure finished an LLM candidate), DECIDED by the model
#: (``block_capture``: keep/delete is an LLM call even though the splice
#: is mechanical), or model-repaired from build feedback
#: (``micro_patch_repair`` — CEGIS-shaped by construction).
_LLM_PROV_PREFIXES = (
    "plain_llm", "history_augmented_llm", "block_capture",
    "micro_patch_repair",
)


def classify_resolution_bucket(outcomes) -> tuple[str, dict]:
    """Who produced the accepted candidates (the results histogram).

    Bucket rule (case level, total order — every accepted case lands in
    exactly one bucket):

    - ``deterministic`` — accepted units exist and NONE is LLM-authored
      (zero model calls for the case).
    - ``llm_one_shot``  — some accepted unit is LLM-authored and no unit
      needed more than one LLM attempt.
    - ``llm_cegis``     — some unit accepted an LLM candidate only after
      >=2 LLM attempts (the model saw a validated failure and re-solved
      — the CEGIS loop). Best-of-N sampling within one round appends a
      single attempt, so it stays one-shot.

    Unresolved/escalated units are ignored (escalations are the verdict
    columns' job). Returns ``(bucket, provenance_mix)``; the mix counts
    per-unit accepted-provenance strings (hybrids included) for the
    histogram's finer rows. ``""`` when nothing was accepted.
    """
    mix: dict = {}
    llm_units = 0
    cegis_units = 0
    for o in outcomes or []:
        if getattr(o, "superseded", False):
            continue  # s27-63: a whole-file swap replaced this resolution
        acc = getattr(o, "accepted", None)
        if acc is None:
            continue
        prov = (getattr(acc, "provenance", "") or "")
        mix[prov] = mix.get(prov, 0) + 1
        if not prov.startswith(_LLM_PROV_PREFIXES):
            continue
        llm_units += 1
        llm_attempts = sum(
            1 for c in (getattr(o, "attempts", None) or [])
            if (getattr(c, "provenance", "") or "").startswith(
                _LLM_PROV_PREFIXES))
        if llm_attempts > 1:
            cegis_units += 1
    if llm_units == 0:
        return ("deterministic" if mix else ""), mix
    return ("llm_cegis" if cegis_units else "llm_one_shot"), mix


class _CallCountingClient:
    """Wraps the LLM client and counts every model call — the README llm
    column's whole-process measure (CaseResult.model_involved). The three
    surfaces cover every call site: candidate generation and decision
    prompts (complete/raw_complete), batch draws (complete_many).
    Everything else delegates to the wrapped client."""

    def __init__(self, inner):
        self._inner = inner
        self.calls = 0

    def complete(self, *args, **kwargs):
        self.calls += 1
        return self._inner.complete(*args, **kwargs)

    def complete_many(self, *args, **kwargs):
        self.calls += 1
        return self._inner.complete_many(*args, **kwargs)

    def raw_complete(self, *args, **kwargs):
        self.calls += 1
        return self._inner.raw_complete(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._inner, name)


@dataclass
class CaseResult:
    id: str
    language: str
    dataset: str
    # S30-127: THE CORPUS STAMP (S30-9's contract) — every row
    # carries the corpus manifest stamp and its case's content
    # fingerprint (the paired-intersection join verifies case
    # identity by fingerprint, closing the id-stability trust
    # boundary). Defaults "" — rows from a pre-stamp run (resume)
    # carry no stamp, visibly.
    corpus_manifest: str = ""
    case_fingerprint: str = ""
    escalated: bool = False
    # S28-161: None = the check never ran (exception paths, harness
    # crashes). The verdict chain MUST distinguish that from a failed
    # check — 17 s28 rows at sim >= 0.95 (8 at 1.000) were labeled
    # ORACLE_DIVERGENT because unchecked content read as failed checks.
    marker_free: bool | None = None
    compiles: bool | None = None
    # S28-290: what the compiles evidence IS (brace|py_compile|c_build|ra_check)
    compiles_scope: str | None = None
    # TRIAL-R43 IC1: the runner build's excuse when compiles=True came from
    # a FAILED build ("link_only" | "sibling_only"); None for an rc-0 pass
    compiles_excused: str | None = None
    matches_oracle: float = 0.0
    # Sprint-20 S20.11: control-flow skeleton similarity to the oracle
    # (EVAL ONLY — never a gate). High with low matches_oracle flags an
    # idiomatic rewrite candidate.
    skeleton_similarity: float = 0.0
    elapsed: float = 0.0
    reason: str = ""
    verdict: str = ""  # PASS | WORKING | NEAR_MATCH | ORACLE_DIVERGENT | ESCALATE | ESCALATE_TOOLCHAIN | GATE_UNAVAILABLE | CASE_TIMEOUT
    # R-e: the era's configure RE-EXEC loop was killed at the prepare
    # soft wall (CAPYBASE_PREPARE_SOFT_WALL) — the case is then era-dead
    # at setup, its session never run. The census class
    # marker (environmental, distinct from resolver failures); stamped
    # post-execution by the _execute_case wrapper (_stamp_prepare_loop).
    prepare_loop: bool = False
    # CASE_TIMEOUT (S30-241): the single user-set case budget expired —
    # distinct from GATE_UNAVAILABLE (a gate could not decide) and from
    # ESCALATE (the engine gave up inside the budget) in every counter
    compiles_cargo: bool | None = None  # None when cargo didn't run
    terminal_reason: str = ""  # disjoint escalation classification
    # RR43-26 (RF-896): the isolation ceiling's named degradation —
    # "" (the ceiling applied), "skipped:hard_as_limit=N" (the parent's
    # own hard RLIMIT_AS forbids it — isolation still contains crashes,
    # the row names the degraded posture), "skipped:getrlimit
    # unavailable".
    isolation_ceiling: str = ""
    # Processes the kernel's OOM killer took from the trial's cgroup while
    # the case ran (0 where it took none, or the count could not be read):
    # a case it struck takes the infra-lost row, never a verdict.
    oom_kills: int = 0
    conflict_region_count: int = 0  # number of <<<<<<< regions (for timeout classification)
    # Side-preservation fractions (the WORKING classification): share of each
    # side's changed-line content the resolved output preserves — added/
    # changed lines present in the output, deleted lines absent. None when
    # not measurable (empty output, or a side with no changes vs base).
    loser_preservation: float | None = None
    winner_preservation: float | None = None
    # M12-5b: the scaffold share — the resolved output's preservation
    # of the file's UNDISPUTED scaffold (the conflicted buffer's lines
    # outside every hunk; capybase.merge_intent.scaffold_presence —
    # the one judge both sides speak). None when the scaffold is too
    # small to judge (whole-file conflicts). EVAL stamp + the WORKING
    # guard's floor: the WORKING judge's deleted-line semantics count
    # absence as preservation, so an EMPTY buffer reads as a perfect
    # merge on deletion-heavy churn (php-0148's s29 row — 0.909/0.500
    # from literal emptiness); the scaffold share is the structural
    # counter-evidence.
    scaffold_share: float | None = None
    #: S30-243: the PRE-redesign whole-file share — diagnostic twin of
    #: scaffold_share (the gating number is the WINDOWED share), for
    #: comparability across the redesign; never a gate
    scaffold_share_full: float | None = None
    # S31-D2 (S30-243's registered closer, the RECORDED half): the
    # conflict-region CONTENT the scaffold guard never measured — the
    # side-union presence (recall: how much of the two sides' contested
    # content the resolution kept) and the alien-excess share (among the
    # non-scaffold output lines, how much comes from neither side).
    # Production-legal inputs (the marker file's own sides — never the
    # oracle); RECORDED, never gating — the bar is a user decision on
    # the calibration table.
    conflict_union_presence: float | None = None
    conflict_excess_share: float | None = None
    # S28-167: order-sensitive secondary metrics vs the oracle (EVAL ONLY
    # — never a gate). The token-Jaccard sim is order-blind — identical
    # token multisets score 1.0 in ANY line order — so a scrambled merge
    # of the oracle's lines would PASS identically to a real one. 14 s28
    # PASS rows at sim >= 0.99 carry oracle line-presence 0.017-0.889
    # (legitimate regenerations, but the PASS class is unauditable for
    # order defects without these). oracle_line_presence: multiset share
    # of the oracle's lines the output contains; oracle_order_score:
    # difflib matching-block coverage of the longer line sequence (an
    # order-sensitive LCS-grade ratio; difflib under-approximates the
    # true LCS, which only deepens a reorder signal). None = not
    # measurable (empty text, or past the monster-file guard — S28-164).
    oracle_line_presence: float | None = None
    oracle_order_score: float | None = None
    # TRIAL-R39 (E): C/C++ definition-identity agreement with the oracle
    # (EVAL ONLY — see _structure_match; low on a no-build PASS = the
    # false-PASS audit population).
    structure_match: float | None = None
    # S28-146: the runner's TEXTUAL checks (brace balance / markers /
    # python compile) are inapplicable when the ORACLE fails the same
    # check on the same file — the verdict then follows sim instead of
    # reading oracle-class content as ORACLE_DIVERGENT (17 s28 rows at
    # sim >= 0.95, 8 at 1.000, were the victims).
    oracle_check_inapplicable: bool = False
    # S28-144(2): oracle-equivalence (eval-only flag): marker-free
    # content at sim >= 0.99 with oracle_builds False — the oracle cannot
    # build in this environment, so identity with it is PASS-equivalent
    # even without a working gate. The verdict vocabulary stays
    # GATE_UNAVAILABLE; the recount counts the flag in the dual view.
    oracle_equivalent: bool = False
    # The verdict law's evidence (2026-11-25; _verdict_law). chain_verdict is
    # the diagnostic chain's label before the law applied.
    chain_verdict: str = ""
    # The trial this row belongs to and the verdict rule it was graded under
    # (VERDICT_LAW). One results file holds one trial under one rule; a run
    # refuses to append to any other.
    trial_id: str = ""
    verdict_law: str = ""
    # The gate the SHIPPED content faced: "pass" (a real build, compile check
    # or lint succeeded), "fail", "unavailable" (no command, or it could not
    # finish — see build_cause), "none" (nothing was shipped, or the family
    # has no compile step).
    build_state: str = ""
    build_cause: str = ""
    # The PRISTINE tree — the human's resolution in the conflict's place —
    # under the same build gate and the same registered suite: True | False |
    # None (not run, or it could not decide).
    baseline_build: bool | None = None
    baseline_tests: bool | None = None
    # The family has a registered test-suite command.
    test_registered: bool = False
    # Why the row is ERA_DEAD.
    era_cause: str = ""
    # The prepare step's own diagnosis when it left no usable build system
    # (command, rc, whether it timed out, the tail of its output).
    prepare_diag: dict = None
    # S28-170: cross-session stability (the repeat protocol's evidence).
    # stability: "stable" | "unstable" across a repeated case's runs
    # ("single-run" when no repeats ran); best_repeat_verdict/sim: the
    # BEST outcome any repeat achieved — rows whose best beats the kept
    # verdict form the repeat-flip queue, the corpus's cheapest re-score
    # population (the passing candidates already sit in the flights).
    stability: str = ""
    best_repeat_verdict: str = ""
    best_repeat_sim: float | None = None
    # S28-239.2/240.1 (queue item 2): keep-the-best's demoted record —
    # when the promotion promoted an already-paid best repeat over the
    # kept row, the kept row's (verdict, sim, reason, session_id) rides
    # here so the demotion stays auditable in the results JSON.
    repeat_flips: list = None
    # S28-170(1): the engine's acceptance_trust proposed FOR REVIEW on
    # "compile evidence missing" AND a gate build timed out — the
    # escalation is an environment artifact (the tree could not be
    # judged), the S28-161 UNVERIFIED class at the runner level.
    compile_evidence_missing: bool = False
    # S28-173(3): the engine's post-splice check found accepted units
    # preserving under the bar of the loser side's changes (eval-only;
    # sub-bands the NEAR_MATCH class — 0.875-with-0.31-loser-pres is a
    # different story from 0.875-with-0.9).
    splice_loser_dropped: bool = False
    # S28-176(a): terminal gcc diagnostics, attributed (eval-only). The
    # batch-19 finding: 11 of the 19 near-oracle REPAIR_FAILUREs died on
    # file-level errors in the include/type-visibility HEAD region the
    # conflict units occupy — per-unit repair cannot fix what the unit
    # itself damaged. terminal_error_line is the last gcc diagnostic's
    # line; failure_head_region flags the head shape.
    terminal_error_line: int | None = None
    failure_head_region: bool = False
    # S28-171(1): the harness's OWN builds, site-tagged — the session
    # journal cannot see them. Entries {site, outcome, duration_s};
    # sites: toolchain_probe, runner_c_build, oracle_probe, and (S30-4b)
    # pre_continue_gate — the orchestrator's pre-continue build, lifted
    # from the session journal because the harness cannot wrap it.
    harness_builds: list = None
    # S30-4a/4c: a gate (whole-file build or causal) ABSTAINED on an
    # infrastructure signature at least once this session (era-pinned
    # libtool × host autotools and siblings) — the session journaled
    # gate_infra_abstain with the verbatim reason (site distinguishes
    # which gate). Never a resolver failure by itself; the next paired
    # comparison splits this environmental class from the results file
    # alone.
    gate_infra_abstain: bool = False
    gate_infra_signatures: list = None
    # S28-194: the engine's own acceptance trust on the row — the
    # libuv-0089 finding: a PASS can be a tier-B PROPOSE_FOR_REVIEW
    # over a FAILED gate, and the harvest could not see the
    # distribution. Last acceptance_trust event wins.
    acceptance_tier: str | None = None
    acceptance_decision: str | None = None
    # S28-232 (the S28-228 ship-gate census): escalated C/CPP rows where
    # the session NEVER recorded a passing build probe after the last
    # candidate_accepted — the acceptance shipped content whose
    # buildability nothing in-session proved. Pure journal computation.
    ship_gate_unproven: bool = False
    # S29-109: the final-buffer preservation pins — the sha256 of the
    # EXACT text matches_oracle scored (the post-hoc analysis contract:
    # the divergence study could reconstruct only 13 of 50 rows because
    # the validations store resolved_text on repair-rung fires alone).
    # The buffer itself lands in the session's final/resolved-<path>.
    resolved_sha256: str = ""
    resolved_bytes: int = 0
    # S29-122: the yanked-requirement relax's rounds on this case's
    # materialization (the classify path carried them; the resolution
    # rows now do too — the merged table must see which trees the pass
    # rewired). None when the pass did not run or did nothing.
    dep_relax_rounds: list = None
    # C-0A2 slice 2: the materialization mode this case ran under —
    # {"mode": series_context|legacy_flattened, "reason",
    # "series_length"} from _MATERIALIZATION_DIAG. None when the
    # series adoption is unarmed (the legacy behavior exactly; the
    # S30-9 harvest contract's series-context row field reads this).
    materialization: dict = None
    # TRIAL-R41 fix 13 (comment corrected by RR42-39): the file's
    # non-blank lines the shipped content and the oracle differ on
    # (whole-file difflib — an identity claim is whole-file; divergence
    # OUTSIDE the region refuses identity too), normalized by the case's
    # conflict-region size and capped at 1.0 (a share). None when no
    # content or no complete region. The oracle-identity doors require
    # it small: whole-file token similarity hides a region-size
    # divergence in a big file (sqlite-0080: sim 0.992 over 129 KB — a
    # ~100-line revert of the conflict region).
    region_divergence: float = None
    # TRIAL-R41 fix 13: compile errors in the conflict file that the
    # harness build of the shipped content raised and the oracle's own
    # build did not (basename|message keys). None when not measured (no
    # failed C build, or the oracle's errors are unknown).
    merge_introduced_errors: list = None
    # TRIAL-R41-FORENSICS fix 14: the submodule population when a
    # FAILED prepare called for it — {trigger, rounds, populated,
    # declined, left_alone, paths, declines, left, nested_unreadable,
    # marker_unwritten, skipped_members, rebuilt_ok, wall_s, tripwire}
    # (submodule_content.populate_rounds).
    # None when nothing ran (the disarmed flag, a passing prepare, no
    # demand, or no declared submodules).
    submodules: dict = None
    # S29-149/T7: the gate-less marker-strip substitution count (0 when
    # the fallback did not run — no residual regions, or the flag off).
    marker_strip_regions: int = 0
    # S29-153/T11: the model_involved split — resolution draws vs the
    # comment-reconciliation pass (the flag conflated them; 629 of the
    # 789 "model-involved deterministic-bucket" rows were comment-only).
    # None when the run predates the instrumentation.
    model_resolution_involved: bool | None = None
    model_comment_involved: bool | None = None
    # FR2a flight recorder: the orchestrator's session_id (the per-case artifact
    # root under .rebase-agent/sessions/<session_id>/). Populated when
    # --preserve-flights copies the session dir out; None otherwise. The flight
    # manifest maps case_id → session_id → artifacts for replay.
    session_id: str = ""
    # Mechanism reporting (the results histogram): the case-level bucket
    # for WHO produced the accepted candidates (deterministic |
    # llm_one_shot | llm_cegis; "" when nothing was accepted), plus the
    # raw per-unit accepted-provenance counter for the histogram's finer
    # rows (hybrids like plain_llm+import_union included).
    resolution_bucket: str = ""
    # The README llm column's source of truth (2026-09-18): True when ANY
    # model call happened during THIS run's whole resolution process —
    # candidates, repairs, adjudication ballots, comment reconciliation.
    # The complement (False) is provably solvable without model access.
    # Distinct from resolution_bucket (landed-LLM-text), which undercounts
    # 147 vs 958 on the s28 corpus. None = the row predates the flag
    # (the recount tool then falls back to the flight journals).
    model_involved: bool | None = None
    provenance_mix: dict = field(default_factory=dict)
    # Variance-aware evaluation (--repeat-nonpass): all verdicts observed
    # across the repeat runs for this case, in order (first run first).
    # Empty when the case passed first try or repeats are off. The stored
    # record is the first run whose verdict equals the majority.
    repeat_verdicts: list = None
    # WS1c oracle-build-check: does expected_resolved pass the SAME build
    # gate the merge faced (C: the tree build; rust-with-crate: the cargo
    # new-error delta vs the one-side-blanked baseline)? None when no gate
    # ran or the probe was undecidable. True + sim >= 0.95 + a gate-rejected
    # verdict => GATE_UNAVAILABLE: the case measures the sandbox, not the
    # resolver. Probed only for cases heading to a non-clean verdict.
    oracle_builds: bool | None = None
    # S28-110: cross-revision API drift (attribution-only). True when an
    # escalated merge references members absent from the CURRENT tree but
    # present in the REPLAYED tree — the conflict is under-scoped and no
    # in-case mechanism can fix it. None = not probed / no drift.
    api_drift: bool | None = None
    api_drift_evidence: str | None = None
    # Sprint-25 decision 1: the project's own tests run on the resolver's
    # output tree (post-hoc, divergent band only). True → the WORKING
    # verdict regardless of preservation (tests pass = un-gameable merge
    # value: capybase never writes tests). None = no command / couldn't run.
    output_tests: bool | None = None
    # S29-163: the ran-None rows were undiagnosable — the test output
    # was pattern-checked and dropped. The tail rides the row.
    output_tests_detail: str = ""
    # The session's own run of the registered suite (the gate's second
    # stage): the outcome of its last gate — pass, fail, timeout or
    # undecided — or empty when the session gated no content. Each run
    # is in harness_builds under the site session_suite_gate.
    session_suite: str = ""
    # Sprint-20 S20.2: toolchain-era preflight — both pristine sides AND
    # the oracle fail the real gate with identical compile-error
    # signatures (un-passable under this toolchain; the tokio-0109
    # class). toolchain_probe carries the per-side rc/signature audit.
    toolchain_dead: bool = False
    toolchain_probe: dict = None
    # FU-PH15-2: "" (default — the oracle probe's failure is content-
    # caused, GU's honest discriminator) or "side_shared" (a pristine
    # side reproduces the oracle's errors; oracle_builds read None and
    # the GU doors closed) or "excused_sibling_only" (R50-EXPERIMENT
    # IC-B: the oracle's gate FAILED but the sibling_only excuse passed
    # it — not evidence the tree builds, so oracle_builds read None).
    oracle_probe_cause: str = ""
    # S28-243.2 (queue item 6): the era-header pre-screen's door — the
    # conflict file's TU needs APIs absent from the tree AND the oracle's
    # own text uses them, so the pass criterion is unachievable in-place;
    # classified at setup, before any model budget.
    era_header_dead: bool = False
    # S28-267: the gate-divergence suspect (eval-only) — the session's
    # LAST in-session build_probe FAILED the content while the HARNESS's
    # own build PASSED it (fmt-0003/libuv-0089's S28-217 shapes). Sizes
    # the session-vs-harness divergence per class; feeds the future
    # suspicion scoring.
    # FU-SEATS-TRIAL-1/2 (the detector v2): the LAST-probe heuristic
    # missed BOTH live divergences (protobuf-0059/duckdb-0111 — the
    # tail's warm stall-frame probes PASS after the mid-loop gate
    # failures, masking them); the v2 detector keys on the decisive
    # evidence — an EQUAL-FINGERPRINT pre_continue_gate fail against
    # the runner build's pass (with the legacy last-probe shape as a
    # fallback arm).
    gate_divergence_suspect: bool = False
    # R51-IC2: the stall-frame fork's coherence verdict, lifted from
    # the session journal ("" when the fork never ran). The
    # neither_feasible outcome is merge-independent evidence — BOTH
    # pristine frames fail the gate identically — consumed by the
    # verdict chain's stall-frame evidence door.
    stall_frame_outcome: str = ""
    # FU-SEATS-TRIAL-2: the vacuous-pass census fields — a sub-150ms
    # PASS on a case with failing gates rebuilt nothing (make's
    # nothing-to-retry shape); such a pass is NOT build evidence.
    runner_vacuous_pass: bool = False
    oracle_probe_vacuous: bool = False
    # FU-SEATS-TRIAL-1: a compiler-authority escalation whose content
    # the SAME fingerprint passed in the scoring build — the blame is
    # UNPROVEN (the reason carries the note; the verdict class is
    # unchanged — GATE_UNAVAILABLE still requires a real oracle
    # failure, never a vacuous pass).
    content_blame_unproven: bool = False


def _engine_session_completed(flights_dir, case_id, live_root=None) -> bool:
    """S28-137: has this case's newest session ACCEPTED a candidate?

    Checks two locations (True on either): the flight copy under
    ``flights_dir`` (written after orch.run() returns — the post-run shape)
    and, when ``live_root`` is given, the LIVE session journal under the
    case's temp repo (``<repo>/.rebase-agent/sessions/<sid>/journal.jsonl``,
    incrementally appended during the run — the mid-run shape). The live
    journal is what makes the grace fire on the dominant measured shape:
    acceptance lands early (0062: 48s into the session) and the wall dies
    during the engine's own build-probe/test phases, minutes before
    session_completed. A session still mid-CEGIS has no acceptance and
    returns False (legacy timeout, unchanged). Best-effort: any missing or
    unreadable artifact is skipped.
    """
    journal_paths = []
    if flights_dir is not None:
        # Newest flight journal ONLY: --preserve-flights accumulates session
        # dirs across repeats, and an older session's acceptance must not
        # vouch for a current run that is still looping.
        flights = sorted(
            Path(flights_dir).glob(f"flights/{case_id}/*/journal.jsonl"),
            key=lambda p: p.stat().st_mtime)
        if flights:
            journal_paths.append(flights[-1])
    if live_root is not None:
        # Live journals are per-attempt (each attempt gets its own temp repo),
        # so scanning them all is safe; first acceptance wins.
        journal_paths.extend(
            sorted(Path(live_root).glob(
                "*/.rebase-agent/sessions/*/journal.jsonl"),
                key=lambda p: p.stat().st_mtime))
    for jp in journal_paths:
        events = _journal_events_tolerant(jp)
        if not events:
            continue
        if any(e.get("event_type") == "candidate_accepted" for e in events):
            return True
    return False


def _journal_events_tolerant(jp) -> "list[dict] | None":
    """RR43-35 (RF-900): the grace-gate journal seats' shared loader.
    One torn line (a worker mid-write partial tail, a torn multi-byte
    tail) costs ONE event, never the WHOLE journal: the all-or-nothing
    comprehension these seats used discarded every event on a single
    torn line, so an accepted case read "no completion signal" and the
    S28-137 grace flipped on one fragment. None = unreadable (the
    caller folds the journal as absent, the historical shape).

    RR44-14 (RF-900's completion): the canonical reader's SHAPE LAW —
    ``json.loads`` + ``isinstance(dict)`` — applied here. The
    hand-rolled per-line loads caught decode errors but not VALID-JSON
    NON-OBJECT lines: a ``null`` line parsed fine and raised
    AttributeError at the consumers' ``.get`` (the wall check, main
    thread). A full reroute through ``iter_journal_events`` was tried
    and REVERTED: the iterator narrows the event shape (payload-keyed
    projection) while these seats consume RAW envelope dicts — the
    payload-less envelopes of the grace fixtures are legal journals;
    the shape law is the completion, not the re-plumb."""
    from capybase.journal import journal_lines
    lines = journal_lines(jp)
    if lines is None:
        return None
    events: list[dict] = []
    for line in lines:
        try:
            d = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(d, dict):
            continue  # the canonical shape law: non-objects skip
        events.append(d)
    return events


def _post_accept_activity(journal_paths) -> str:
    """S30-154a: what is the engine DOING after its last acceptance?

    "scoring" — only deterministic work (builds/tests) follows the
    last candidate_accepted: the S28-137 grace's premise holds and
    the extension buys deterministic scoring. "repair" — MODEL
    activity follows the accept (duckdb-0063: a 61-call causal-
    repair spin; the grace bought 600 more seconds of it on the
    false deterministic premise). Best-effort: unreadable journals
    read "scoring" (the historical behavior).
    """
    _model_markers = (
        "candidate_generated", "causal_repair_model_rung",
        "comment_model_call",
    )
    for jp in journal_paths:
        events = _journal_events_tolerant(jp)
        if not events:
            continue
        last_accept = max(
            (i for i, e in enumerate(events)
             if e.get("event_type") == "candidate_accepted"),
            default=-1)
        if last_accept < 0:
            continue
        for e in events[last_accept + 1:]:
            et = e.get("event_type")
            if et in _model_markers:
                return "repair"
            if et == "cost_recorded" and (
                    (e.get("payload") or {}).get("model_calls") or 0) > 0:
                return "repair"
    return "scoring"


def _ship_gate_unproven_census(events) -> bool:
    """RR45-05 (RF-878, the no-inline-reimplementation law): the S28-232
    ship-gate census, EXTRACTED from the scoring tail so the test suite
    drives the PRODUCTION census (the old test re-derived the scoring
    inline — max/any/the language gate in the test body — and the only
    production contact was attribute semantics: any regression in this
    logic left the local re-derivation untouched and green). True when
    the row shipped unproven: a build_probe PASS never follows the last
    candidate_accepted (the fmt-0003 pattern — acceptance at seq 29 on
    a red last probe, then strangers' probes dominated the escalation
    reason). Callers gate on language + escalated BEFORE calling; None
    last-acceptance leaves the flag untouched (returns False — the
    census has no opinion, the row keeps its default)."""
    _last_accept_seq = max(
        (getattr(e, "seq", -1) for e in events
         if getattr(e, "event_type", None) == "candidate_accepted"),
        default=None)
    if _last_accept_seq is None:
        return False
    _proved_after = any(
        getattr(e, "event_type", None) == "build_probe"
        and (getattr(e, "payload", None) or {}).get("outcome") == "pass"
        and getattr(e, "seq", -1) > _last_accept_seq
        for e in events)
    return not _proved_after


#: RR45-01 (RF-914, the structured-outcome mint-consume law): the
#: INFRA_LOST mints' stable reason prefixes — the classifier knows the
#: vocabulary BY THE MINT'S OWN PREFIX (the producer-consumer identity
#: law, RF-903's: a law enforced at the consumer is written against
#: the producer's shapes). _mark_tree_unbuildable's row REACHES the
#: run loop's re-derivation (the isolated-child branch continues
#: before it; the IC-A return does not) and read OTHER → ESCALATE →
#: the real-conflict denominator — the R50-EXPERIMENT arm's purpose
#: defeated on its own motivating shape.
_INFRA_LOST_REASON_PREFIXES = (
    "tree unbuildable by construction",      # _mark_tree_unbuildable
    "case child died before writing a result",  # _infra_lost_row (belt)
    "memory ceiling killed a process of the case",  # _oom_lost_row
)

#: RR47-18 (RF-938's rider): the SETUP_FAILED reason prefixes, minted
#: BESIDE the classifier that owns them — harvest_analysis's hand-copied
#: snapshot had already DRIFTED (the copy demanded "harness error:"
#: WITH colon where the mint matches the colon-less form too: a
#: colon-less reason minted SETUP_FAILED here but read ACTIONABLE
#: there). Imported, never re-copied.
_SETUP_FAILED_REASON_PREFIXES = (
    "setup failed",
    "orch raised",
    "harness error",
)

#: RR47-18 (the second hand-copied snapshot): the era-classifier's
#: infrastructure CLS names — harvest_analysis matched this tuple
#: by hand; minted beside _classify_case's own `rec["class"]` sites
#: and imported by the consumer.
_CLASSIFIER_INFRA_CLASSES = (
    "setup_failed",     # materialization failed (harness defect)
    "no_tree",          # no-registry datasets materialize treeless
    "prepare_failed",   # configure never completed — gate unprobeable
    "no_gate",          # python / crateless rust / no build command
    "cargo_infra",      # rust dep-resolution infrastructure markers
)


def _classify_terminal_reason(
    reason: str, *, elapsed_s: float | None = None,
    budget_s: float | None = None,
) -> str:
    """Classify an escalation reason into a disjoint terminal category.

    S28-202: TIMEOUT_* classes require TIMEOUT EVIDENCE — a
    timeout/wall substring in the reason, or elapsed within ~10% of the
    case budget. The zenodo class carried 69-428s against a 1200s
    budget: ordinary escalations wearing a timeout label; without the
    evidence requirement the class lies about what stopped the run.
    Evidence-less TIMEOUT_* matches fall through to the generic
    escalation classes.

    Returns one of:
      SAFE_STOP           — safety guard caught a real danger (resurrection)
      SAFE_SKIP           — no real conflict (git resolved cleanly)
      OVERSIZED           — oversized guard fired (file too large for model)
      MODEL_EMPTY         — model returned empty (not oversized)
      MODEL_NEEDS_HUMAN   — model self-reported needs_human
      TIMEOUT_CONVERGENCE — CEGIS loop failed to converge (no-progress / wall-time)
      VALIDATION_EXHAUSTED — unit unresolved: candidates repeatedly failed
        validation (capability/repair, not budget)
      TIMEOUT_THROUGHPUT  — per-case timeout on a many-region file (>20 units)
      TIMEOUT_CAPABILITY  — per-case timeout on a small file (model can't solve it)
      TIMEOUT_AFTER_ACCEPT — per-case timeout AFTER the engine accepted and
        completed its session (scoring builds blew the wall; S28-137)
      REPAIR_FAILURE      — whole-file repair couldn't resolve a unit
      TOOLCHAIN_ERA       — preflight: sides+oracle all fail the gate identically
      SETUP_FAILED        — infrastructure/setup failure (not a resolver outcome)
      OTHER               — uncategorized
    """
    r = (reason or "").lower()
    # RR45-01 (RF-914): the INFRA_LOST vocabulary arm — FIRST, ahead of
    # every prose arm (the prefixes are unambiguous mint markers).
    if r.startswith(_INFRA_LOST_REASON_PREFIXES):
        return "INFRA_LOST"
    # S28-202: the timeout-evidence gate for every TIMEOUT_* decision
    # below — explicit wall language, or the run actually approached
    # the budget. Computed once; None (no elapsed recorded) keeps the
    # reason-substring path as the only evidence source.
    _timeout_evident = (
        "timeout" in r or "timed out" in r or "wall" in r
        or (elapsed_s is not None and budget_s
            and elapsed_s >= 0.9 * float(budget_s)))
    # Sprint-20 S20.2: the preflight classification (un-passable case, not
    # a resolver outcome).
    if "toolchain-era" in r:
        return "TOOLCHAIN_ERA"
    # Safety stops (true-positive catches) — highest priority classification.
    if "resurrection" in r:
        return "SAFE_STOP"
    # Safety skips (not real conflicts).
    if "no conflict" in r or "skipped (no conflict)" in r:
        return "SAFE_SKIP"
    # s27-extend-27 + s27-72: infrastructure/setup failures (git lock
    # errors, materializer exceptions) and harness-level crashes ("orch
    # raised: ...", "harness error: ...") are NOT resolver outcomes —
    # clickhouse-0003 sat in the ESCALATE column for weeks on a
    # git-lock write failure; classified distinctly so summaries stop
    # counting infra as capability.
    if r.startswith(_SETUP_FAILED_REASON_PREFIXES):
        return "SETUP_FAILED"
    if "too large" in r or "oversized" in r:
        return "OVERSIZED"
    # S28-137: the engine ACCEPTED and completed its session — the wall died
    # in post-resolution scoring (cold c/oracle builds), not in the CEGIS
    # loop. A completed resolution mislabeled as a capability timeout
    # overstated regressions (duckdb-0062/0106 vs s28).
    if (("post-resolution scoring exceeded the wall" in r
           or "post-resolution repair exceeded the wall" in r)
          and _timeout_evident):
        return "TIMEOUT_AFTER_ACCEPT"
    if "case timeout" in r:
        return "TIMEOUT_CASE"
    if ("wall-time" in r or "wall_time" in r) and _timeout_evident:
        return "TIMEOUT_CONVERGENCE"
    if "no hard-failure progress" in r and _timeout_evident:
        return "TIMEOUT_CONVERGENCE"
    if "needs_human" in r:
        return "MODEL_NEEDS_HUMAN"
    if "empty resolution" in r or "empty res" in r:
        return "MODEL_EMPTY"
    if "whole-file" in r or "whole_file" in r:
        return "REPAIR_FAILURE"
    # S28-202: an evidence-less convergence/no-progress exit is the
    # CEGIS loop exhausting its ROUNDS on failing validation — the
    # generic capability/repair class, not a timeout that never
    # happened (the zenodo class: 69-428s against a 1200s budget).
    if ("convergence" in r or "no hard-failure progress" in r) \
            and not _timeout_evident:
        return "VALIDATION_EXHAUSTED"
    if "convergence" in r and _timeout_evident:
        return "TIMEOUT_CONVERGENCE"
    if "could not resolve" in r:
        if "error:" in r or "syntax" in r or "delimiter" in r:
            return "VALIDATION_EXHAUSTED"
        return "MODEL_EMPTY"
    return "OTHER"


def load_cases(
    *,
    limit: int | None = None,
    lang: str | None = None,
    case_ids: list[str] | None = None,
    dropped_ids: list[str] | None = None,
) -> list[Case]:
    """Load realworld conflict cases from extracted-testdata.

    ``case_ids`` (when given) selects a subset by exact id match — used by the
    ``--case`` flag for targeted single-case reruns (e.g. verifying a fix
    against one case in seconds rather than a full 5-hour run).

    ``dropped_ids`` (when a list is passed) receives the ids of cases the
    size guard excluded (the >1M guard since the S28-99 re-baseline —
    RR51-14), so the caller can surface a subset-run warning
    (the shard-4 first-launch incident: 80/167 ran while exit=0 looked
    complete)."""
    from capybase.orchestrator import _LOCKFILE_TAKEOVER_NAMES as _LOCK_NAMES
    cases: list[Case] = []
    for f in sorted(TESTDATA.glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        required = ("base", "current", "replayed", "expected_resolved", "marker_original")
        if not all(k in d for k in required):
            continue
        # The UNBUILDABLE register (2026-11-19): excluded from evals by
        # harness law, not just selection convention (the trial-selection
        # scripts subtract the register; this is the belt that survives
        # script drift). The register itself documents each case's
        # evidence. An EXPLICIT --case request for a registered id is a
        # loud refusal, never a silent skip — exit=0 while a requested
        # case silently didn't run is the shard-4 subset-run hazard.
        _unb = _unbuildable_ids()
        if _unb and (d.get("id", f.stem) in _unb or f.stem in _unb):
            if case_ids and (d.get("id", f.stem) in case_ids
                             or f.stem in case_ids):
                print(
                    f"REFUSED: {d.get('id', f.stem)} is on the UNBUILDABLE "
                    f"register ({_UNBUILDABLE_REGISTER}) — excluded from "
                    f"evals by the 2026-11-19 directive; see the register "
                    f"for the per-case evidence.",
                    file=sys.stderr)
                raise SystemExit(2)
            continue
        c = Case(
            id=d.get("id", f.stem),
            # Use the ACTUAL conflict_path from the dataset (includes the real
            # file extension like CHANGELOG.md, Cargo.toml, etc.) instead of the
            # synthetic conflict_NNNN.rs. This lets the orchestrator's
            # detect_language correctly classify the file — 49 of 175 cases had
            # mismatched extensions (CHANGELOG.md tagged as "rust", Cargo.toml
            # tagged as "rust", etc.) causing the structural parser to fail and
            # the prose value-resolution rule to decline.
            path=d.get("conflict_path") or d.get("path", f"{f.stem}.rs"),
            language=d.get("language", "rust"),
            base=d["base"], current=d["current"], replayed=d["replayed"],
            expected_resolved=d["expected_resolved"],
            marker_original=d["marker_original"],
            dataset=d.get("dataset", ""),
            conflict_path=d.get("conflict_path", ""),
            merge_sha=d.get("merge_sha", ""),
            source_url=d.get("source_url", ""),
        )
        _reg = family_registration(c.dataset)
        if _reg is not None:
            c.test_command = _reg["test"]
            c.test_ok = _reg["test_ok"]
            c.test_timeout = _reg["test_timeout"]
        if lang and c.language != lang:
            continue
        # --case selection: exact-id allowlist for targeted reruns. Applied
        # before the size guard so a selected case is never silently dropped.
        if case_ids and c.id not in case_ids:
            continue
        # Skip pathologically huge conflicts (>1M chars). S28-99 re-baseline,
        # measured on the s28 full corpus (guard bypassed): the 48K-1M range
        # runs at corpus-parity (48-128K: 90.6% PASS, 128-256K: 88.7%,
        # 256-512K: 86.2%, 512K-1M: 80.0%) — context trimming + the in-window
        # essential-token guard handle those. The collapse is >1M (25% PASS:
        # both harness MemoryErrors and the in-window OVERSIZED class), which
        # is this guard's proper territory. CAPYBASE_SKIP_SIZE_GUARD=1 still
        # lifts it entirely for exploratory runs.
        # Lockfile exemption (sprint-20 S20.5): a Cargo.lock case never builds
        # an LLM prompt — the lockfile takeover resolves the whole file
        # deterministically pre-cascade — so the window-size rationale doesn't
        # apply (both corpus Cargo.lock cases are >48K marker files that were
        # silently unloadable). If the takeover declines at runtime, the
        # oversized-prompt guard still protects the per-unit path.
        _is_lockfile = ((c.path or "").rsplit("/", 1)[-1].lower()
                        in _LOCK_NAMES)
        _skip_guard = os.environ.get("CAPYBASE_SKIP_SIZE_GUARD", "") == "1"
        if (not _skip_guard and not _is_lockfile
                and len(c.marker_original) > 1024 * 1024):
            if dropped_ids is not None:
                dropped_ids.append(c.id)
            continue
        cases.append(c)
        if limit and len(cases) >= limit:
            break
    return cases


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["GIT_AUTHOR_NAME"] = env["GIT_COMMITTER_NAME"] = "tester"
    env["GIT_AUTHOR_EMAIL"] = env["GIT_COMMITTER_EMAIL"] = "t@example.com"
    env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = "2000-01-01T00:00:00"
    env["GIT_PAGER"] = "cat"
    # s27-74: hermetic against global git config (diff3 marker styles,
    # rebase.backend, gpgsign) — same rationale as corpus/_gitshim.
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    p = subprocess.run(["git", "-C", str(repo), *args], env=env,
                       capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"git {args} failed: {p.stderr.strip()[:200]}")
    return p


# S29-110: yanked-requirement relaxation (the polars 0017-0026 dep
# patch). Flag-gated default OFF pending its pilot: the rewrite trades
# an era requirement for a wildcard (cargo picks the newest resolvable),
# which may jump APIs — the honest outcome is that the gate then fails
# with REAL compile errors instead of a registry artifact.
# S29-121: default ON after the targeted slice's behavioral
# verification (polars 0017/0019 resolve + PASS 1.000 only under the
# pass; tikv controls unaffected — a resolvable tree is untouched by
# construction: the relax fires only when cargo metadata FAILS).
# CAPYBASE_DEP_RELAX=0 disables.
_DEP_RELAX = os.environ.get("CAPYBASE_DEP_RELAX", "1") != "0"
# S29-149/T7: the gate-less marker-strip terminal fallback (default OFF;
# the pilot is prusaslicer-0089). When a resolution escalates with
# residual conflict regions in the final buffer and NO gate can run
# (the prusaslicer GUI-stack class), each region takes its smaller
# side — the minimal-change side — and the marker-free buffer is what
# gets scored, preserved, and pinned (marker_strip_regions records the
# substitution count). CAPYBASE_TERMINAL_MARKER_STRIP=1 enables.
_TERMINAL_MARKER_STRIP = os.environ.get(
    "CAPYBASE_TERMINAL_MARKER_STRIP", "") == "1"
_DEP_RELAX_DIAG: dict[str, dict] = {}
# the per-case submodule-population diag (None when nothing ran — the
# disarmed flag, a prepare that succeeded, or no demand in the output);
# lifted onto the row's `submodules` field by the case loop
_SUBMODULE_DIAG: dict[str, dict] = {}
# C-0A2 slice 2 (S30-79): SERIES-CONTEXT MATERIALIZATION — GRADUATED
# 2026-11-17 under the zero-flags law (self-gating: anchored cases
# only, every refusal carries its reason; CAPYBASE_SERIES_
# MATERIALIZATION=0 opts out). Anchored cases
# (merge_sha + a local clone) materialize from the REAL ancestry
# (capybase.materialization.materialize_series_context — the
# case-equivalence gates there guarantee the stopped rebase IS the
# case's own triple at the topic tip); every other shape and every
# refused anchor runs the legacy flattened builder with the REASON
# recorded (never silent — the row's `materialization` field
# carries the mode). Rust cases do not attempt series while
# dep-relax is armed (the relax rewrites the manifest across the
# synthetic history — impossible on the real one); the
# CAPYBASE_DEP_RELAX=0 posture adopts them.
_SERIES_MATERIALIZATION = os.environ.get(
    "CAPYBASE_SERIES_MATERIALIZATION", "1") != "0"
# The per-case materialization outcome (mode/reason/series_length),
# keyed by case.id — the case loop lifts it onto the row.
_MATERIALIZATION_DIAG: dict[str, dict] = {}
# TRIAL-R41-FORENSICS fix 14: SAFE SUBMODULE INIT. The archive/series
# trees carry no submodule content; a build that calls for it
# (clickhouse's "Submodules are not initialized", protobuf's era
# third_party/utf8_range) dies before any gate exists. When the prepare
# FAILS and its own output asks for submodules, the `git submodule
# update --init` equivalent runs — the content at each recorded commit
# lands from a per-URL cache of fetched objects — and the prepare
# retries, under the local-work law (submodule_content.py's module
# docstring): never the git porcelain, never an existing checkout
# touched, tracked status + existing checkouts' HEAD/status tripwired,
# empty-or-absent targets only, free-space floors, one budget. Default
# ON (CAPYBASE_SUBMODULE_INIT=0 disarms the whole mechanism).
_SUBMODULE_INIT = os.environ.get("CAPYBASE_SUBMODULE_INIT", "1") != "0"
# the per-URL object cache lives with the dataset clones (persistent,
# git-ignored there) — never inside a clone, never a working tree
_SUBMODULE_CACHE = Path(os.environ.get(
    "CAPYBASE_SUBMODULE_CACHE",
    str(Path(__file__).resolve().parent.parent
        / "external-datasets" / ".submodule-cache")))
_SUBMODULE_MIN_FREE_GB = finite_float(
    os.environ.get("CAPYBASE_SUBMODULE_MIN_FREE_GB"), None)
_SUBMODULE_BUDGET_S = finite_float(
    os.environ.get("CAPYBASE_SUBMODULE_BUDGET_S"), None)
# a per-case anchor for the ARCHIVED commit — the tree's submodule
# gitlinks are read from it (the archive carries .gitmodules but no
# gitlinks); series-context trees carry theirs in the index
_ARCHIVE_ANCHOR: dict[str, str] = {}
# FU-RR45R-a: per-case PIPELINE PHASE attribution. The CASE_TIMEOUT
# row used to say nothing about WHERE the wall died — php-0058 burned
# 2300s twice with zero orchestrator artifacts, and the honest reason
# string could only point at a session that never existed (the wall
# died inside the unbounded S30-240 prepare, pre-session). The worker
# thread stamps its current phase here at each pipeline boundary; the
# timeout branch reads the stamp (the worker is still inside whatever
# phase it was in when the wall hit) and names it in the reason. Dict
# writes are GIL-atomic and cases run one worker at a time.
_CASE_PHASE: dict[str, dict] = {}


def _phase_stamp(case_id: str, phase: str) -> None:
    import time as _t
    _CASE_PHASE[case_id] = {
        "phase": phase, "since": _t.monotonic(), "wall": _t.time()}


def _phase_read(case_id: str) -> str:
    """The stamped phase + elapsed-in-phase, for the timeout reason."""
    import time as _t
    entry = _CASE_PHASE.get(case_id)
    if not entry:
        return "phase=unknown"
    return (f"phase={entry['phase']} "
            f"({ _t.monotonic() - entry['since']:.0f}s in phase)")


def _relax_in_manifests(repo: Path, crate: str, ver: str) -> int:
    """Rewrite every exact ``crate = "ver"`` requirement line to ``*``."""
    # cargo reports the implied caret — a manifest's "0.5" prints as
    # "^0.5" in the selection error — so the manifest side matches the
    # caret optionally.
    ver_pat = (r"\^?" + re.escape(ver[1:]) if ver.startswith("^")
               else re.escape(ver))
    # the tail is [ \t] — \s would eat the newline ($-adjacent) and glue
    # the rewritten line to the next one
    pat = re.compile(rf'(?m)^(\s*{crate}\s*=\s*)"{ver_pat}"[ \t]*$')
    # S29-163c: the TABLE form — `crate = { version = "ver" }` (the
    # sea-orm-0007 shape) — relaxed by wildcarding the version inside
    # the braces.
    ver_pat_t = (r"\^?" + re.escape(ver[1:]) if ver.startswith("^")
                 else re.escape(ver))
    tpat = re.compile(
        rf'(?m)^(\s*{crate}\s*=\s*\{{[^}}]*?version\s*=\s*")'
        + ver_pat_t + '(")')
    hits = 0
    for mf in sorted(repo.rglob("Cargo.toml")):
        if "target" in mf.parts:
            continue
        try:
            text = mf.read_text(encoding="utf-8")
        except OSError:  # noqa: PERF203 — unreadable manifest is skippable
            continue
        new, n = pat.subn(r'\1"*"', text)
        if not n:
            new, n = tpat.subn(r'\1*\2', text)
        if n:
            mf.write_text(new, encoding="utf-8")
            hits += n
    return hits


def _index_versions_with_feature(crate: str, feature) -> list[str]:
    """The sparse registry index: `crate`'s stable, non-yanked versions
    whose feature set carries ALL of `feature` (a str or an iterable —
    the multi-feature accumulation prevents churn: a second missing
    feature must not pick a version that drops the first), newest first.
    Best-effort by contract — the caller falls back to the wildcard on
    any failure."""
    import json as _json
    import urllib.request
    low = crate.lower()
    n = len(low)
    if n == 1:
        prefix = "1"
    elif n == 2:
        prefix = "2"
    elif n == 3:
        prefix = f"3/{low[0]}"
    else:
        prefix = f"{low[:2]}/{low[2:4]}"
    url = f"https://index.crates.io/{prefix}/{low}"
    req = urllib.request.Request(url, headers={"User-Agent": "capybase-eval"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        lines = resp.read().decode("utf-8", errors="replace").splitlines()

    def _key(v: str) -> tuple:
        return tuple(int("".join(c for c in part if c.isdigit()) or 0)
                     for part in v.split("."))

    want = {feature} if isinstance(feature, str) else set(feature)
    found = []
    for line in lines:
        try:
            e = _json.loads(line)
        except _json.JSONDecodeError:
            continue
        v = e.get("vers", "")
        if e.get("yanked") or not v or "-" in v:
            continue
        if want <= set(e.get("features") or {}):
            found.append(v)
    return sorted(found, key=_key, reverse=True)


def _pin_in_manifests(repo: Path, crate: str, ver: str) -> int:
    """Pin EVERY requirement line for `crate` (line and table forms, any
    current value — typically the "*" a previous round wrote) to the
    exact version."""
    pat = re.compile(rf'(?m)^(\s*{crate}\s*=\s*)"[^"]*"[ \t]*$')
    tpat = re.compile(
        rf'(?m)^(\s*{crate}\s*=\s*\{{[^}}]*?version\s*=\s*")[^"]*(")')
    hits = 0
    for mf in sorted(repo.rglob("Cargo.toml")):
        if "target" in mf.parts:
            continue
        try:
            text = mf.read_text(encoding="utf-8")
        except OSError:
            continue
        # \g<1>, not \1: a version starting with a digit ("0.26.4")
        # would make \1<digit> parse as a group reference
        new, n = pat.subn(rf'\g<1>"{ver}"', text)
        if not n:
            new, n = tpat.subn(rf'\g<1>{ver}\g<2>', text)
        if n:
            mf.write_text(new, encoding="utf-8")
            hits += n
    return hits


def _relax_yanked_requirements(repo: Path, case_id: str) -> None:
    """Resolve a yanked/unsatisfiable requirement by relaxing it to ``*``.

    ``cargo metadata --no-deps`` is the cheap resolver probe (seconds, no
    compilation): rc 0 means the tree resolves — zero work. On a
    dep-selection failure it names exactly one ``crate = "req"``, whose
    manifest line is rewritten to the wildcard so cargo selects the
    newest non-yanked. At most three rounds (each round surfaces the next
    unresolvable requirement). Everything is best-effort and diagnosed:
    a tree this pass cannot fix materializes exactly as it did before.
    """
    rounds: list[str] = []
    # crates deliberately pinned by the feature-aware branch — the generic
    # select-error branch must never relax them back to the wildcard
    # (that would undo the fix and re-select the feature-less newest)
    _pinned: set[str] = set()
    _pinned_feats: dict[str, set[str]] = {}
    _prev_net = os.environ.get("CARGO_NET_OFFLINE")
    _prev_rustflags = os.environ.get("RUSTFLAGS")
    try:
        # the resolution path's env contract (S28-27), scoped to the probe
        if (repo / "vendor").is_dir():
            os.environ["CARGO_NET_OFFLINE"] = "true"
            os.environ["RUSTFLAGS"] = "--cap-lints warn"
        for _ in range(3):
            # plain `cargo metadata` (deps INCLUDED): resolves the whole
            # graph, compiles nothing. (--no-deps skips resolution and
            # passes yanked trees — live-verified on polars d2504d1d.)
            proc = _run_shell_tree("cargo metadata --format-version 1",
                                   cwd=str(repo), timeout=180)
            if proc.returncode == 0:
                break
            out = (proc.stderr or "") + (proc.stdout or "")
            m = re.search(
                r"failed to select a version for the requirement `([^`]+)`",
                out)
            # S29-166's overshoot: AFTER a wildcard round cargo selects
            # the newest and may fail with the FEATURE shape ("depends on
            # `X` with feature `f` but `X` does not have that feature") —
            # the wildcard cast the net too wide. Query the sparse index
            # and pin the newest stable version that carries the feature.
            m_feat = re.search(
                r"package `[^`]+` depends on `([^`]+)` with feature "
                r"`([^`]+)` but `[^`]+` does not have that feature", out)
            if m_feat:
                tgt, feat = m_feat.group(1), m_feat.group(2)
                feats = _pinned_feats.setdefault(tgt, set())
                feats.add(feat)
                try:
                    vers = _index_versions_with_feature(tgt, feats)
                except Exception as exc:  # noqa: BLE001 — index is best-effort
                    rounds.append(f"{tgt}: feature `{feat}` — index lookup "
                                  f"failed ({type(exc).__name__})")
                    break
                if not vers:
                    rounds.append(f"{tgt}: feature `{feat}` — no stable "
                                  "non-yanked version carries it")
                    break
                pick = vers[0]
                if not _pin_in_manifests(repo, tgt, pick):
                    rounds.append(f'{tgt} -> "{pick}": no manifest line '
                                  "found — not retried")
                    break
                rounds.append(f'{tgt} -> "{pick}" (feature-aware: {feat})')
                _pinned.add(tgt)
                continue
            if not m:
                break
            req = m.group(1).strip()
            m2 = re.match(r'^([A-Za-z0-9_.-]+)\s*=\s*"([^"]*)"$', req)
            if not m2:
                break
            crate, ver = m2.groups()
            if crate in _pinned:
                rounds.append(f'{crate}="{ver}": pinned feature-aware — '
                              "not relaxed back")
                break
            # S29-110 review: a 0-hit rewrite (the requirement lives in a
            # table-form line the line-regex cannot match, e.g.
            # `ahash = { version = "0.5" }`) would otherwise log a
            # phantom "-> *" and retry the identical metadata — record
            # the miss and stop; this pass is line-form only.
            if not _relax_in_manifests(repo, crate, ver):
                rounds.append(f'{crate}="{ver}": no line-form requirement '
                              "found — not retried")
                break
            rounds.append(f'{crate}="{ver}" -> "*"')
    except Exception as exc:  # noqa: BLE001 — repair is best-effort
        rounds.append(f"error: {type(exc).__name__}: {str(exc)[:80]}")
    finally:
        if _prev_net is None:
            os.environ.pop("CARGO_NET_OFFLINE", None)
        else:
            os.environ["CARGO_NET_OFFLINE"] = _prev_net
        if _prev_rustflags is None:
            os.environ.pop("RUSTFLAGS", None)
        else:
            os.environ["RUSTFLAGS"] = _prev_rustflags
    if rounds:
        _DEP_RELAX_DIAG[case_id] = {"rounds": rounds}
        print(f"  [dep-relax] {case_id}: {'; '.join(rounds)}", flush=True)


def _materialize_case(case: Case, repo: Path, *, crate_source: Path | None = None) -> None:
    """C-0A2 slice 2: the ADOPTION SEAM over both materialization
    modes. Armed (CAPYBASE_SERIES_MATERIALIZATION=1) and anchored
    (a merge_sha + a local clone, and not a rust case under
    dep-relax), the case first materializes from the REAL ancestry;
    SERIES_CONTEXT runs the same post-conflict tail the flattened
    path runs (vendor/prepare/patches — one shared setup) and
    returns. Every refusal — unusable anchor, an ancestry that
    cannot reproduce the case's triple — falls through to the
    legacy flattened builder with the reason recorded in
    _MATERIALIZATION_DIAG (the row's `materialization` field); an
    anchored case never silently switches representations. Unarmed:
    exactly the legacy behavior (the diag untouched, the row's
    field None). Raises _NoConflictError only the way the flattened
    builder always did (the series attempt falls back instead — the
    vanishing-conflict class stays the flattened path's call)."""
    # a fresh tree: no earlier repeat's archive anchor or submodule
    # record may describe it
    _ARCHIVE_ANCHOR.pop(case.id, None)
    _SUBMODULE_DIAG.pop(case.id, None)
    if (_SERIES_MATERIALIZATION and crate_source is not None
            and getattr(case, "merge_sha", "")
            and not (_DEP_RELAX and case.language == "rust")):
        from capybase.materialization import materialize_series_context
        result = materialize_series_context(
            crate_source, case.merge_sha, repo,
            conflict_path=(getattr(case, "conflict_path", "")
                           or case.path),
            current_text=case.current,
            replayed_text=case.replayed)
        _MATERIALIZATION_DIAG[case.id] = {
            "mode": result.mode,
            "reason": result.reason,
            "series_length": result.series_length,
            # TRIAL-R58 IC-SIBLING-CONFLICTS: the non-case conflicted
            # paths resolved from the merge's blobs (protobuf-0046's
            # Piper-sync class — sibling markers used to stand into
            # the toolchain probe and read tree_unbuildable)
            "siblings": getattr(result, "siblings", None) or [],
        }
        if result.mode == "series_context":
            _post_conflict_tail(case, repo, crate_source)
            return
        # the reasoned fallback — the flattened build runs below, but
        # under the armed mode's LEAK-FREE baseline (S30-233: the merge
        # tree carries the human's fixups; the pre-merge target + the
        # topic's own other-file changes is what a real replay sees)
        _materialize_conflict(case, repo, crate_source=crate_source,
                              pre_merge_baseline=True)
        # TRIAL-R61 IC-SIBLING-FALLBACK: the fallback's rebase is a
        # REAL-ANCESTRY rebase too — it can conflict on siblings just
        # like the series path (R61's two UNVERIFIED rows: the case
        # file resolved and staged, the siblings left UU, rebase
        # --continue refusing "mark them as resolved" until the
        # s27-51 watchdog bounded it; near-oracle content at
        # 0.97-0.99 lost to bookkeeping). The same shared pass runs.
        from capybase.materialization import _resolve_sibling_conflicts
        _sib = _resolve_sibling_conflicts(
            repo, case.merge_sha,
            (getattr(case, "conflict_path", "") or case.path))
        if _sib:
            _MATERIALIZATION_DIAG[case.id]["siblings"] = _sib
            _MATERIALIZATION_DIAG[case.id]["reason"] += (
                f" (+{len(_sib)} sibling conflict(s) resolved from "
                f"the merge)")
        return
    _materialize_conflict(case, repo, crate_source=crate_source)


def _populate_referenced_submodules(case: "Case", repo: Path,
                                    crate_source: Path | None,
                                    prepare: str) -> None:
    """TRIAL-R43 IC4: the proactive leg. The failed-prepare hook (fix 14)
    never fires when the prepare SUCCEEDS — protobuf-0020's cmake
    configure builds fine with third_party/abseil-cpp EMPTY, and every
    compile then dies on absl includes no resolution could pass (the
    oracle included). After a SUCCESSFUL C/C++ prepare, the pinned
    gitlinks the build's own include flags reference (compile_commands'
    -I/-isystem prefixes) are populated when empty — the same
    submodule_content law (cache, budget, tripwire), one prepare re-run
    to regenerate the build files that now see real content. Best
    effort: a fault records itself and the session proceeds as before.
    """
    from capybase import submodule_content as _sc
    try:
        if not _SUBMODULE_INIT or case.language not in ("c", "cpp", "c++"):
            return
        links = _sc.read_gitlinks(
            repo, source=crate_source,
            treeish=_ARCHIVE_ANCHOR.get(case.id, ""))
        if not links:
            return
        import json as _json_pr
        _flags: list[str] = []
        for cc_path in (repo / "compile_commands.json",
                        repo / "build" / "compile_commands.json"):
            if not cc_path.is_file():
                continue
            try:
                for _e in _json_pr.loads(cc_path.read_text(
                        encoding="utf-8", errors="replace")):
                    _c = _e.get("command") or _e.get("arguments") or ""
                    _flags.extend(_c if isinstance(_c, list)
                                  else str(_c).split())
            except Exception:  # noqa: BLE001 — the probe is best-effort
                pass
        referenced = [
            lk for lk in links
            if _sc._unpopulated(repo, lk.path)
            and any(f.lstrip("-I").lstrip("-isystem").startswith(lk.path)
                    or lk.path in f for f in _flags)]
        if not referenced:
            return
        min_free = (int(max(0.0, _SUBMODULE_MIN_FREE_GB) * 1024 ** 3)
                    if _SUBMODULE_MIN_FREE_GB is not None
                    else _sc.DEFAULT_MIN_FREE_BYTES)
        budget = (_SUBMODULE_BUDGET_S
                  if _SUBMODULE_BUDGET_S is not None
                  and _SUBMODULE_BUDGET_S > 0 else _sc.DEFAULT_BUDGET_S)
        _phase_stamp(case.id, "submodules")
        res = _sc.populate(
            repo, referenced, cache_dir=_SUBMODULE_CACHE,
            min_free_bytes=min_free, budget_s=budget)
        diag = {"trigger": "include_flags", "populated": len(res.populated),
                "paths": list(res.populated)[:8],
                "declines": [d for _, d in res.declined][:4],
                "left": [p for p, _ in res.left_alone][:4]}
        _SUBMODULE_DIAG[case.id] = diag
        print(f"\n      [submodules: {diag['populated']} populated"
              f" via include flags]", end="")
        if res.populated:
            _phase_stamp(case.id, "prepare")
            _run_shell_tree(prepare, cwd=str(repo),
                            timeout=_PREPARE_SOFT_WALL)
    except Exception as exc:  # noqa: BLE001 — best-effort, recorded
        _SUBMODULE_DIAG[case.id] = {
            "error": f"{type(exc).__name__}: {str(exc)[:200]}"}


def _prepare_with_submodules(case: Case, repo: Path,
                             crate_source: Path | None, prepare: str,
                             proc) -> "subprocess.CompletedProcess":
    """TRIAL-R41-FORENSICS fix 14: the FAILED prepare ``proc`` called
    for submodules → their content at the recorded commits (the
    `git submodule update --init` equivalent, under
    submodule_content's local-work law) and the SAME prepare re-runs;
    its own output names the next round's demand (the recursive shape),
    one budget across every round. Returns the last prepare's result —
    the original ``proc`` when nothing was called for or nothing landed.
    Best-effort: a population fault records itself and never breaks the
    prepare's own degradation path."""
    from capybase import submodule_content as _sc

    timed_out: list = []
    try:
        base_url = ""
        if crate_source is not None:
            r = subprocess.run(
                ["git", "-C", str(crate_source), "config", "--get",
                 "remote.origin.url"],
                capture_output=True, text=True, stdin=subprocess.DEVNULL)
            if r.returncode == 0:
                base_url = r.stdout.strip()
        links = _sc.read_gitlinks(
            repo, source=crate_source,
            treeish=_ARCHIVE_ANCHOR.get(case.id, ""), base_url=base_url)
        if not links:
            return proc

        def _rebuild():
            # a retry that reaches the soft wall is the loop-killed
            # class: the rounds end (an empty output demands nothing)
            # and the wall re-raises below for the caller's diag
            _phase_stamp(case.id, "prepare")
            try:
                again = _run_shell_tree(prepare, cwd=str(repo),
                                        timeout=_PREPARE_SOFT_WALL)
            except subprocess.TimeoutExpired as exc:
                timed_out.append(exc)
                return False, "", None
            return (again.returncode == 0,
                    (again.stderr or "") + "\n" + (again.stdout or ""),
                    again)

        min_free = (int(max(0.0, _SUBMODULE_MIN_FREE_GB) * 1024 ** 3)
                    if _SUBMODULE_MIN_FREE_GB is not None
                    else _sc.DEFAULT_MIN_FREE_BYTES)
        budget = (_SUBMODULE_BUDGET_S
                  if _SUBMODULE_BUDGET_S is not None
                  and _SUBMODULE_BUDGET_S > 0 else _sc.DEFAULT_BUDGET_S)
        _phase_stamp(case.id, "submodules")
        outcome = _sc.populate_rounds(
            repo, (proc.stderr or "") + "\n" + (proc.stdout or ""),
            links, _rebuild, cache_dir=_SUBMODULE_CACHE,
            min_free_bytes=min_free, budget_s=budget)
    except Exception as exc:  # noqa: BLE001 — best-effort, recorded
        _SUBMODULE_DIAG[case.id] = {
            "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        return proc
    if outcome.diag is not None:
        if timed_out:
            outcome.diag["prepare_timed_out"] = True
        _SUBMODULE_DIAG[case.id] = outcome.diag
        print(f"\n      [submodules: {outcome.diag['populated']} populated"
              f" in {outcome.diag['rounds']} round(s), prepare "
              f"{'OK' if outcome.ok else 'still failing'}"
              + (f", TRIPWIRE: {outcome.diag['tripwire']}"
                 if outcome.diag.get("tripwire") else "") + "]", end="")
    if timed_out:
        raise timed_out[0]
    return outcome.rebuilt if outcome.rebuilt is not None else proc


def _level_tree_mtimes(repo: Path) -> int:
    """Give every file of a materialized tree one instant; returns how many.

    A checkout writes a tree's files one after another, and a filesystem
    stamps them in coarse steps, so a committed generated file can carry an
    instant before the file it was generated from. git writes php's
    zend_vm_execute.h before the generator inputs it was produced from, and
    where a step boundary falls between them the build regenerates the
    headers with the host's tools: on the tree of php-history-0217, 36 of
    60 checkouts of those six files did, and the generator of that branch,
    run by the host's PHP, stops the build. The tree's content is final when the
    shared tail starts; its timestamps say only which file was written
    first. Nothing has been built on it yet, so no artifact can be kept
    wrongly by one instant for all of it. git's own directory is left
    alone: its index records the stamps it saw.
    """
    now = time.time()
    leveled = 0
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in files:
            if name == ".git":
                continue
            try:
                os.utime(os.path.join(root, name), (now, now),
                         follow_symlinks=False)
            except OSError:
                continue  # a file that left, or one this user may not stamp
            leveled += 1
    return leveled


def _post_conflict_tail(case: Case, repo: Path,
                        crate_source: Path | None) -> None:
    """The post-conflict setup BOTH materialization modes share:
    the rust vendor pass, the adaptive C build-prepare (with
    the era-recovery patches and the sqlite derived headers),
    and the tracked-restore that keeps `git rebase --continue`
    usable on autotools trees. Runs on the STOPPED-rebase
    worktree — the synthetic flattened one or the real-ancestry
    series-context one (C-0A2 slice 2) alike."""
    # The tree's content is final here and nothing has been built on it:
    # one instant for all of it, before any prepare or build reads a stamp.
    _level_tree_mtimes(repo)
    # Sprint-26 A5: rust era recovery — patch the yanked/broken deps and
    # vendor them so the cargo gate runs offline (the tokio registry class).
    if case.language == "rust" and crate_source is not None:
        _vendor_rust_deps(repo, case.dataset)

    # For C cases: run the build-prepare step AFTER the rebase, so the build
    # dir is fresh on the final conflicted state. The rebase's git checkouts
    # don't destroy untracked files (build/), but cmake's cached paths may be
    # stale after the checkout operations. Running prepare here ensures the
    # orchestrator's verify_file build gate finds a valid build dir.
    #
    # The prepare command is ADAPTIVE: C repos change build systems across
    # their history (json-c moved from autotools to cmake). The per-dataset
    # default is preferred, but we probe the extracted tree and fall back when
    # the default's prerequisite is absent (e.g. no CMakeLists.txt → autotools).
    # The detected build command is stashed in _DETECTED_BUILD_CMD so _config_for
    # can set the matching in-loop gate.
    if case.language in ("c", "cpp", "c++"):
        default_prepare = C_PREPARE_COMMANDS.get(case.dataset, "")
        if "{jobs}" in default_prepare:
            # Resolve here (not $(nproc)): some runners invoke commands
            # without a shell, where a literal -j$(nproc) is an invalid
            # make option (usage text, rc=2, no attributable errors).
            # R51-IC4: the harness's OWN jobs (default 1, launch-time
            # CAPYBASE_BUILD_JOBS) — never the host's cpu_count (the
            # TRIAL-R51 -j12 class: OOM pressure + swallowed per-file
            # gcc diagnostics).
            default_prepare = default_prepare.format(
                jobs=harness_jobs())
        prepare, build_cmd = resolve_c_build(repo, case.dataset, default_prepare)
        prepare_ok = True

        # Fix sqlite's tool/lemon.c: the parser generator has K&R-style
        # forward declarations (void FuncName();) that conflict with the
        # definitions (void FuncName(struct lemon *)) under C11+. This
        # prevents lemon from compiling on modern GCC, which blocks the
        # entire sqlite build (lemon generates parse.h, opcodes.h, etc.).
        # Patch the 6 conflicting declarations with proper prototypes.
        _lemon_path = repo / "tool" / "lemon.c"
        if _lemon_path.exists():
            _lemon_src = _lemon_path.read_text()
            if re.search(r'^void\s+\w+\s*\(\s*\)\s*;', _lemon_src, re.MULTILINE):
                _func_defs = {}
                for m in re.finditer(r'^(void\s+(\w+)\s*\(([^)]{0,200})\))', _lemon_src, re.MULTILINE):
                    _func_defs[m.group(2)] = m.group(3)
                _fixed = _lemon_src
                for m in re.finditer(r'^(void\s+(\w+)\s*\(\s*\)\s*;)', _lemon_src, re.MULTILINE):
                    _fn = m.group(2)
                    if _fn in _func_defs:
                        _fixed = _fixed.replace(m.group(1), f'void {_fn}({_func_defs[_fn]});')
                if _fixed != _lemon_src:
                    _lemon_path.write_text(_fixed)

        # Sprint-26 A5-fmt (era recovery): old fmt's core.h lacks
        # <cstdint> (uint64_t does not name a type under libstdc++ 15 —
        # the 'types_' errors were downstream). One include addition;
        # VERIFIED: fmt-0004's full cmake build (incl. tests) rc=0.
        _fmt_core = repo / "include" / "fmt" / "core.h"
        if _fmt_core.exists():
            _fc = _fmt_core.read_text()
            if "#include <cstdint>" not in _fc and "uint64_t" in _fc:
                _fc = _fc.replace("#include <cstdio>", "#include <cstdio>\n#include <cstdint>", 1)
                if "#include <cstdint>" in _fc:
                    _fmt_core.write_text(_fc)
        # Sprint-26 A1-redis (era recovery): bundled hiredis carries
        # va_arg(ap, void) — invalid C, gcc 15 hard-errors it. Replace with
        # the (void)ap discard. VERIFIED: with the full redis stack the
        # tree builds redis-server/cli/benchmark.
        _hiredis = repo / "deps" / "hiredis" / "hiredis.c"
        if _hiredis.exists():
            _hc = _hiredis.read_text()
            if "va_arg(ap,void)" in _hc or "va_arg(ap, void)" in _hc:
                _hiredis.write_text(
                    _hc.replace("va_arg(ap,void);", "(void)ap;")
                       .replace("va_arg(ap, void);", "(void)ap;"))
        if prepare:
            # Run the prepare step (configure/cmake). The prepare is
            # deterministic per source tree but takes ~30s (cmake) to ~3-5
            # minutes (autoreconf+configure on old autotools trees —
            # protobuf's 2015-era commits intermittently exceeded the old
            # 180s budget under load, leaving no Makefile and a bare `make`
            # gate that poisoned verification). We accept this overhead per
            # case rather than caching, because cached Makefiles contain
            # absolute paths (TOP=/var/tmp/capy-rw-OLD/r) that break when
            # restored into a different temp dir.
            # S28-363: the budget is prepare-type aware and the attempt is
            # DIAGNOSED — previously one flat 180/300s covered the whole
            # chained command, TimeoutExpired and rc!=0 collapsed into the
            # same boolean, and the output was dropped: the classifier's
            # 31 prepare_failed rows were indistinguishable. The raise is
            # measured on the sweep's failures (clickhouse's cmake
            # cold-configure exceeds 180s; php's autoreconf+configure
            # chain on php-src exceeds 300s). Cost only on prepares that
            # currently die and poison the case's gate to "true".
            try:
                # FU-RR45R-a: the prepare stamp — the unbounded S30-240
                # chain (php's buildconf+configure) is exactly where a
                # case wall can die PRE-SESSION (php-0058, twice); the
                # stamp names the phase on the timeout row.
                _phase_stamp(case.id, "prepare")
                # S30-140: buildconf prepares join the autotools
                # budget (php's bootstrap+configure chain).
                # S30-240: a configure chain takes what it takes
                # (clickhouse's cold cmake configure exceeded 180s,
                # php's autoreconf+configure chain exceeded 300s; a
                # hard cap poisoned the case's gate) — UNBOUNDED up to
                # the R-e SOFT WALL: the era's configure RE-EXEC loop
                # (php-0014/0045/0094, 2298s+ to the case wall, the
                # model never consulted) is killed at the ceiling; no
                # build command then stands for the case and it is
                # era-dead at setup, its session never run. The row
                # carries loop_killed for the census.
                proc = _run_shell_tree(prepare, cwd=str(repo),
                                       timeout=_PREPARE_SOFT_WALL)
                prepare_ok = proc.returncode == 0
                if not prepare_ok and _SUBMODULE_INIT:
                    proc = _prepare_with_submodules(
                        case, repo, crate_source, prepare, proc)
                    prepare_ok = proc.returncode == 0
                elif prepare_ok:
                    # TRIAL-R43 IC4: a SUCCEEDING prepare can still ship
                    # an unusable tree — protobuf-0020's cmake configure
                    # builds with the pinned abseil-cpp gitlink empty
                    _populate_referenced_submodules(
                        case, repo, crate_source, prepare)
                _phase_stamp(case.id, "prepared")
                # S30-4b: the tail rides ALWAYS, not only on failure —
                # the autotools prepare string now emits its per-part rcs
                # (autoreconf_rc=/configure_rc=) on stderr precisely so
                # this field can see them; recording success-side tails
                # emptily would re-silence exactly the rc the fix
                # surfaces. Bounded at 300 chars either way.
                _PREPARE_DIAG[case.id] = {
                    "cmd": prepare[:200], "timed_out": False,
                    "rc": proc.returncode,
                    "stderr_tail": (
                        (proc.stderr or proc.stdout or "")[-300:]),
                }
            except Exception as _prep_exc:  # noqa: BLE001 — best-effort
                prepare_ok = False
                _loop_killed = isinstance(
                    _prep_exc, subprocess.TimeoutExpired)
                _PREPARE_DIAG[case.id] = {
                    "cmd": prepare[:200],
                    "timed_out": _loop_killed,
                    "loop_killed": _loop_killed,
                    "soft_wall_s": _PREPARE_SOFT_WALL if _loop_killed
                    else None,
                    "rc": None,
                    "stderr_tail": str(_prep_exc)[:300],
                }
                if _loop_killed:
                    print(
                        f"\n      [prepare SOFT WALL { _PREPARE_SOFT_WALL}s"
                        f" — the configure re-exec loop class; the case"
                        f" is era-dead at setup]",
                        end="")
        # If prepare failed (missing autotools macros, no compiler, etc.),
        # record ``true``: no build command stands for the case, and it is
        # era-dead at setup — its session never runs (the guard in
        # _execute_case). A prepare that succeeded leaves the build command
        # as it stands, whatever files the tree holds: the harness does not
        # look for a Makefile or a build directory. Whether the command can
        # build the tree is what its exit code says; a tree it cannot build
        # resolves nothing and ends era-dead like any other.
        _DETECTED_BUILD_CMD[case.id] = build_cmd if prepare_ok else "true"
        # Generate sqlite's derived headers (parse.h, opcodes.h, sqlite3.h,
        # keywordhash.h) after configure. These are needed by gcc -fsyntax-only
        # for per-file verification. They require the lemon parser generator
        # (tool/lemon.c, already patched) + mkkeywordhash + mkopcodeh. Building
        # just these targets (not the full project) is ~15-20s vs 75s for make.
        # Skip if the build cache was a hit (headers already present).
        if (
            prepare_ok
            and (repo / "tool" / "lemon.c").exists()
            and (repo / "Makefile").exists()
        ):
            try:
                # Build lemon, then the derived headers. These are the
                # prerequisite targets for compiling any sqlite source file.
                _run_shell_tree(
                    "make lemon sqlite3.h >/dev/null 2>&1 && "
                    "make parse.h >/dev/null 2>&1 && "
                    "make keywordhash.h >/dev/null 2>&1 && "
                    "make opcodes.h >/dev/null 2>&1",
                    cwd=str(repo), timeout=None,
                    env=_ccache_env() if _ccache_enabled() else None,
                )
            except Exception:  # noqa: BLE001 — header generation is advisory
                pass
        # Autotools prepares regenerate TRACKED files (config.h.in etc.)
        # after the rebase has stopped — leaving them unstaged makes the
        # worktree dirty, and `git rebase --continue` then refuses with
        # "You must edit all merge conflicts and then mark them as
        # resolved" on EVERY continue (jsonc 0013/0014/0016 spun to their
        # case timeouts on exactly this). The regeneration's useful
        # products are untracked (build/, generated headers); restore the
        # tracked side effects so the continue can proceed.
        try:
            import subprocess as _sp_restore
            _diff = _sp_restore.run(
                ["git", "diff", "--name-only"],
                cwd=str(repo), capture_output=True, text=True,
            )
            _dirty = [
                ln for ln in (_diff.stdout or "").splitlines()
                if ln.strip() and ln.strip() != case.path
                # Sprint-26 A1: keep the era patches applied — reverting
                # tool/lemon.c resurrects the K&R declarations the patcher
                # fixed (the harvest's 90 sqlite failures: the probe's make
                # rebuilt lemon from the REVERTED source).
                and ln.strip() != "tool/lemon.c"
                and ln.strip() != "deps/hiredis/hiredis.c"
                and ln.strip() != "include/fmt/core.h"
            ]
            if _dirty:
                _sp_restore.run(
                    ["git", "checkout", "--", *_dirty],
                    cwd=str(repo), capture_output=True, text=True,
                )
        except Exception:  # noqa: BLE001 — restoration is advisory
            pass


def _merge_both_changed(clone: Path, base_rev: str, up_rev: str,
                        top_rev: str, merge_sha: str, rel: str,
                        ) -> tuple[bytes | None, str]:
    """A non-conflict path BOTH sides changed: the human merge's own blob
    — the version of that file the human actually built against. Kind
    "merged" when git's clean 3-way merge of the sides equals it (no
    human content beyond the merge); "merge_blob" when the human changed
    it beyond what git could merge — a textual conflict (a real rebase
    would stop there too; the case models only its own conflict) or a
    SEMANTIC one a clean merge keeps (duckdb-0048: both sides added
    GetIndexName() to one class; the clean merge kept both, the header
    stopped compiling, and every case of the selection's duckdb sessions
    escalated on it). That second kind is the human's fix to a file
    outside the conflict — a narrow leak, the price of a tree that
    builds. ``(None, "")`` when a side deleted the path (the caller's
    legacy overlay rule decides); the clean merge stands in when the
    merge commit has no such path."""
    def _oid(rev: str) -> str | None:
        r = subprocess.run(
            ["git", "-C", str(clone), "rev-parse", "-q", "--verify",
             f"{rev}:{rel}"], capture_output=True, text=True,
            stdin=subprocess.DEVNULL)
        return r.stdout.strip() if r.returncode == 0 else None

    up, top = _oid(up_rev), _oid(top_rev)
    if up is None or top is None:
        return None, ""
    clean = None
    base = _oid(base_rev)
    if base is not None:
        r = subprocess.run(
            ["git", "-C", str(clone), "merge-file", "--object-id", "-p",
             up, base, top], capture_output=True, stdin=subprocess.DEVNULL)
        if r.returncode == 0:
            clean = r.stdout
    r = subprocess.run(
        ["git", "-C", str(clone), "show", f"{merge_sha}:{rel}"],
        capture_output=True, stdin=subprocess.DEVNULL)
    if r.returncode == 0:
        return r.stdout, ("merged" if clean == r.stdout else "merge_blob")
    if clean is not None:
        return clean, "merged"
    return None, ""


def _diff_overlay_paths(crate_source: Path, base_ref: str, tip_ref: str,
                        exclude: str) -> "list[str] | None":
    """TRIAL-R55 IC-GITLINK: the overlay paths a topic changed, with
    mode-160000 gitlink entries DROPPED. `git diff --name-only` (the
    former listing) names submodule bumps like any file, and every
    consumer downstream is wrong for a gitlink: the overlay walk's
    `git show sha:contrib/X` pays a ~75s promisor miss per submodule
    on the blob:none partial clones (clickhouse-0011 burned ~35-50m
    of its screen walking 68 of them), and on a clone where the
    commit object IS present git prints the COMMIT TEXT — rc 0 —
    which the walk writes as file content (a corrupt contrib/X; the
    partial clone's fetch failure was the only thing preventing it);
    `_merge_both_changed` would 3-way merge commit shas the same way.
    Parses `git diff --raw -z --no-renames` (modes visible; a rename
    reads as delete+add and the topic-tip path — the one the overlay
    reads — is kept). Returns None on any git failure so the caller
    keeps its legacy fallback; an empty list is a valid answer (the
    topic touched nothing outside the conflict path)."""
    import subprocess as _sp
    raw = _sp.run(
        ["git", "-C", str(crate_source), "diff", "--raw", "-z",
         "--no-renames", base_ref, tip_ref,
         "--", ".", f":(exclude){exclude}"],
        capture_output=True, text=True, stdin=_sp.DEVNULL)
    if raw.returncode != 0:
        return None
    parts = raw.stdout.split("\0")
    paths: list[str] = []
    i = 0
    while i < len(parts):
        rec = parts[i]
        if not rec.startswith(":"):
            i += 1
            continue
        fields = rec[1:].split(" ")
        # :<omode> <nmode> <osha> <nsha> <status> NUL <path> NUL
        if len(fields) >= 5 and "160000" not in fields[:2]:
            path = parts[i + 1] if i + 1 < len(parts) else ""
            if path:
                paths.append(path)
        i += 2
    return paths


def _materialize_conflict(case: Case, repo: Path, *, crate_source: Path | None = None,
                          pre_merge_baseline: bool = False) -> None:
    """Build a git history that produces the case's conflict markers on disk.

    Three commits: base, current (HEAD), replayed (the branch being rebased).
    A `git rebase` produces the UU conflict with case.marker_original on disk.

    When ``crate_source`` is provided (pointing to a local clone of the case's
    repo), the full crate tree at ``merge_sha`` is extracted first via
    ``git archive``, then the conflict file versions are overlaid on top.
    This gives the orchestrator's ``_run_cargo_syntax_check`` a real
    ``Cargo.toml`` and the full ``src/`` tree to compile against — turning

    S30-233 ``pre_merge_baseline=True`` (the series-armed fallback's
    mode): the baseline is the PRE-MERGE target — the tree at
    ``merge_sha^1`` plus the topic commit's (``merge_sha^2``) changes
    to every file EXCEPT the conflict path, overlaid as the topic
    tip's blob for each changed path. The merge-tree baseline leaks
    the human's post-merge content (the fixup surface the provenance
    audit measured: files the merge changed relative to BOTH
    parents) into every worktree scan — the investigator's candidate
    surfacing included. Approximation, documented: where upstream
    and topic BOTH changed a non-conflict path, a real rebase would
    stop on that path too, but the case models only its own
    conflict path — the topic tip's version is written (the pick's
    change is what is being replayed). On any failure the merge-tree
    baseline is used and the diag records it — never a silent mix.
    the brace-balance gate into a real ``cargo check`` gate.
    """
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q", "-b", "main")

    # Optionally extract the full crate tree at merge_sha from the clone.
    # This provides Cargo.toml, Cargo.lock, and the full src/ tree so cargo
    # check can actually run. Falls back to single-file mode when no clone.
    if crate_source is not None:
        merge_sha = getattr(case, "merge_sha", "") or ""
        if merge_sha:
            baseline_used = "merge"
            try:
                import subprocess as _sp
                archive_ref = merge_sha
                topic_overlays: list[str] = []
                both_changed: set[str] = set()
                both_counts = {"merged": 0, "merge_blob": 0}
                if pre_merge_baseline:
                    # S30-233: the pre-merge target baseline — see the
                    # docstring. Parents unresolvable in the clone -> the
                    # recorded merge-tree fallback.
                    parents = _sp.run(
                        ["git", "-C", str(crate_source), "rev-parse",
                         f"{merge_sha}^1", f"{merge_sha}^2"],
                        capture_output=True, text=True)
                    if parents.returncode == 0:
                        upstream, topic = parents.stdout.split()
                        archive_ref = upstream
                        _cp = getattr(case, "conflict_path", "") or case.path
                        # FU-RR45a(b): the overlay is the topic's
                        # CUMULATIVE changes since the MERGE BASE — the
                        # tree a real replay stops in at the tip pick
                        # (every earlier pick already applied). The tip
                        # commit's diff alone (topic^..topic) dropped
                        # files ADDED by intermediate topic commits:
                        # duckdb-0114's parsed_grammar.hpp — the include
                        # the conflict file itself needs — was in
                        # neither the upstream baseline nor the tip
                        # diff, an armed-fallback tree that could never
                        # compile. Merge-base unresolvable -> the
                        # legacy tip diff.
                        _mb = _sp.run(
                            ["git", "-C", str(crate_source),
                             "merge-base", upstream, topic],
                            capture_output=True, text=True)
                        _diff_base = (
                            _mb.stdout.strip()
                            if _mb.returncode == 0 and _mb.stdout.strip()
                            else f"{topic}^")
                        # TRIAL-R55 IC-GITLINK: the gitlink-free listing
                        # (a submodule bump in the topic diff is not an
                        # overlay path — see _diff_overlay_paths)
                        listing = _diff_overlay_paths(
                            crate_source, _diff_base, topic, _cp)
                        if listing is not None:
                            topic_overlays = listing
                            baseline_used = "pre_merge"
                            # TRIAL-R41 fix 3: a path BOTH sides changed
                            # takes their 3-way merge, never the topic's
                            # copy alone — sqlite-0080's sqlite.h.in
                            # lost upstream's sqlite3_ckpt declarations
                            # while upstream's pager.h/wal.h used them:
                            # no candidate, the oracle included, could
                            # build
                            _up = _diff_overlay_paths(
                                crate_source, _diff_base, upstream, _cp)
                            if _up is not None:
                                both_changed = set(topic_overlays) & set(_up)
                archive = _sp.run(
                    ["git", "-C", str(crate_source), "archive", archive_ref],
                    capture_output=True, check=True,
                )
                # Extract the tar into the repo directory.
                _sp.run(["tar", "-xf", "-", "-C", str(repo)],
                        input=archive.stdout, check=True)
                # the archived commit names the tree's submodules (the
                # archive carries .gitmodules but no gitlinks)
                _ARCHIVE_ANCHOR[case.id] = archive_ref
                # the topic commit's own other-file changes: the pick's
                # non-conflict content a real replay would carry
                for rel in topic_overlays:
                    if rel in both_changed:
                        merged, how = _merge_both_changed(
                            crate_source, _diff_base, upstream, topic,
                            merge_sha, rel)
                        if merged is not None:
                            target = repo / rel
                            target.parent.mkdir(parents=True, exist_ok=True)
                            target.write_bytes(merged)
                            both_counts[how] += 1
                            continue
                    blob = _sp.run(
                        ["git", "-C", str(crate_source), "show",
                         f"{merge_sha}^2:{rel}"],
                        capture_output=True)
                    if blob.returncode != 0:
                        continue  # deleted or renamed away in the topic tip
                    target = repo / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(blob.stdout)
                if pre_merge_baseline:
                    # the armed mode's diag only — the default mode is
                    # byte-identical to the recorded baselines and its
                    # diag stays untouched
                    _MATERIALIZATION_DIAG.setdefault(
                        case.id, {})["baseline"] = baseline_used
                    if both_changed:
                        _MATERIALIZATION_DIAG[case.id]["both_changed"] = {
                            "paths": len(both_changed), **both_counts}
            except Exception:  # noqa: BLE001 — best-effort; fall back to single-file
                if pre_merge_baseline:
                    _MATERIALIZATION_DIAG.setdefault(
                        case.id, {})["baseline"] = "merge(pre_merge_failed)"
        # S29-110: the yanked-requirement relaxation pass, BEFORE the
        # conflict history is committed (all three commits carry the
        # repaired manifest — identical across them, so the rebase never
        # conflicts on it). Runs only under CAPYBASE_DEP_RELAX=1, only on
        # rust trees whose resolution is actually broken.
        if _dep_relax_gate(repo, case.language):
            _relax_yanked_requirements(repo, case.id)

        # For C cases: run the build-prepare step (e.g. ./configure) AFTER the
        # rebase, not before. The rebase creates commits that don't touch the
        # untracked build dir, but git checkout during rebase CAN leave the
        # tree in a state where cmake's cached paths are stale. Running prepare
        # after the rebase ensures the build dir is fresh on the final
        # conflicted state that the orchestrator will resolve.
        # NOTE: the prepare runs inside _materialize_conflict which is called
        # BEFORE the orchestrator. The orchestrator's rebase is done here;
        # the prepare is deferred to after it via a flag the caller checks.
        # Actually, _materialize_conflict IS the function that sets up the
        # rebase, so the prepare needs to run at the END of this function
        # (after the rebase at line 295). Moved below.

    # Write the conflict file at its real path in all three versions.
    # (Overlays on top of the extracted tree.)
    # TRIAL-R80 (guzzle-0420): the adds are FORCE adds. The synthetic
    # worktree holds exactly what the REAL repo tracked — the
    # `git archive` output (tracked files by construction), the topic
    # overlays (tracked upstream), and the anchored conflict file
    # (tracked upstream) — but an ERA .gitignore can exclude paths
    # the real repo tracked BEFORE the rule landed (0420's era:
    # `.gitignore:12 src/Guzzle/` "ignore services being tested",
    # its `!`-negations unrescuable under git's parent-exclusion
    # law). A fresh synthetic repo has no tracked-first immunity:
    # `add -A` silently staged NOTHING for the anchored write, the
    # 'current' commit went empty, and git failed rc 1 SILENTLY
    # under -q — a 1-second SETUP_FAILED that read like a verdict.
    # -f stages the tracked set the archive already proves; the
    # ignore's other lines (cruft: phar, coverage) exist for the
    # DEVELOPER tree, not the archive.
    (repo / case.path).parent.mkdir(parents=True, exist_ok=True)
    (repo / case.path).write_text(case.base)
    _git(repo, "add", "-Af")
    _git(repo, "commit", "-q", "-m", "base")
    # current (upstream) commit — the branch HEAD advances to
    _git(repo, "checkout", "-q", "-b", "current")
    (repo / case.path).write_text(case.current)
    _git(repo, "add", "-Af")
    _git(repo, "commit", "-q", "-m", "current")
    # replayed commit — off base, will be rebased onto current
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "replayed")
    (repo / case.path).write_text(case.replayed)
    _git(repo, "add", "-Af")
    # S31-DESIGN-R3: stamp the synthetic commit with the MINED original
    # subject (merge_sha^2 in the crate source) instead of the constant
    # "replayed" — a human rebasing sees the applied commit's subject
    # (git's "applying:" line, .git/rebase-merge/message), and the
    # fork's decision state reads the same; the constant carried zero
    # signal. Best-effort: unmineable -> the legacy constant.
    _subj = "replayed"
    try:
        _ms = getattr(case, "merge_sha", "") or ""
        if _ms and crate_source is not None:
            _q = _sp.run(["git", "-C", str(crate_source), "log",
                          "--format=%s", "-1", f"{_ms}^2"],
                         capture_output=True, text=True)
            if _q.returncode == 0:
                _first = (_q.stdout or "").strip().splitlines()
                if _first and _first[0].strip():
                    _subj = _first[0].strip()[:200]
    except Exception:  # noqa: BLE001 — subject is best-effort
        pass
    _git(repo, "commit", "-q", "-m", _subj)
    # Drive the rebase onto current; expect a conflict.
    _git(repo, "checkout", "-q", "replayed")
    r = _git(repo, "rebase", "current", check=False)
    # S29-129: the rebase's CONFLICT(...) line names the conflict type
    # (content vs rename/rename vs modify/delete) — previously discarded,
    # which kept the tikv-0038 class undiagnosable for three sessions.
    _out = ((r.stderr or "") + (r.stdout or ""))
    _REBASE_DIAG[case.id] = {
        "rc": r.returncode,
        "head": _out[:600],
        "tail": _out[-600:],
    }
    if r.returncode != 0:
        _conflict = re.search(r"CONFLICT\([^)]*\)[^\n]*", _out)
        print(f"  [rebase] {case.id}: rc={r.returncode} "
              f"{_conflict.group(0) if _conflict else _out.strip()[:160]}",
              flush=True)
        # S29-130: the could-not-apply shape (tikv-0038: the overlay
        # lands on the dataset's conflict_path and git's replay fails
        # WITHOUT writing markers — the worktree keeps the current
        # side's text, the index stays UU). The dataset's synthetic
        # conflict is not realizable by rebase; the honest class is the
        # same as the vanishing-conflict class: SAFE_SKIP via
        # _NoConflictError, not an unsupported-paths escalate.
        _overlay = repo / case.path
        if (_conflict is None and "could not apply" in _out
                and _overlay.exists()
                and "<<<<<<<" not in _overlay.read_text(errors="replace")):
            raise _NoConflictError(
                f"rebase could not apply the replayed patch; the overlay "
                f"carries the current side's content with no conflict "
                f"markers ({case.id})")
    if r.returncode == 0:
        # No conflict from git's view — the three versions don't actually
        # conflict at git's merge level (they touch different regions or the
        # replayed change is a subset of current). Skip this case (it's not a
        # real conflict for capybase to resolve). The harness records it as an
        # escalate so it's not counted as a WRONG merge.
        raise _NoConflictError(
            f"git rebase resolved cleanly (no conflict) for {case.id}"
        )

    # Reconstruct the conflict file using git merge-file on the three
    # authoritative case versions — but ONLY for massively asymmetric
    # cases. The rebase's merge engine (merge-ort/merge-recursive) can
    # produce wider conflict regions than git merge-file when one side
    # massively rewrote the file (e.g., 8000-line rewrite vs 1-line
    # change), incorrectly including non-conflicting deletions in the
    # conflict region. For symmetric conflicts, the rebase's markers are
    # equivalent or tighter — reconstructing would only risk regression.
    # Asymmetry heuristic: one side's line count differs from base by >30%.
    _base_n = len(case.base.splitlines())
    _cur_n = len(case.current.splitlines())
    _rep_n = len(case.replayed.splitlines())
    _asymmetric = _base_n > 0 and (
        abs(_cur_n - _base_n) / _base_n > 0.30
        or abs(_rep_n - _base_n) / _base_n > 0.30
    )
    if _asymmetric:
        import tempfile as _tf_merge
        with _tf_merge.NamedTemporaryFile(mode="w", suffix=".cur", delete=False) as _cf:
            _cf.write(case.current); _cur_p = _cf.name
        with _tf_merge.NamedTemporaryFile(mode="w", suffix=".base", delete=False) as _bf:
            _bf.write(case.base); _base_p = _bf.name
        with _tf_merge.NamedTemporaryFile(mode="w", suffix=".rep", delete=False) as _rf:
            _rf.write(case.replayed); _rep_p = _rf.name
        try:
            _merge_proc = subprocess.run(
                ["git", "merge-file", "-p", "--diff3", _cur_p, _base_p, _rep_p],
                capture_output=True, text=True, timeout=30,
            )
            if _merge_proc.returncode > 0 and _merge_proc.stdout:
                # Overwrite the worktree file with the corrected conflict.
                (repo / case.path).write_text(_merge_proc.stdout)
        except Exception:
            pass  # fall back to the rebase's conflict file
        finally:
            from pathlib import Path as _Pf_merge
            for _p in (_cur_p, _base_p, _rep_p):
                _Pf_merge(_p).unlink(missing_ok=True)

    _post_conflict_tail(case, repo, crate_source)




# The resolved provider (endpoint host+model + required calibration profile),
# set once in main() from CLI flags > env > provider file. No endpoint default
# lives in this file; a run without a resolution refuses to start.
_PROVIDER: ResolvedProvider | None = None


def _require_provider() -> ResolvedProvider:
    if _PROVIDER is None:
        raise SystemExit(
            "no provider resolved: pass --provider NAME (see `capybase provider "
            "list`), set CAPYBASE_PROVIDER, or give explicit --base-url/--model "
            "/--profile flags"
        )
    return _PROVIDER


#: Build-target narrowing: for sqlite and redis, compile only the conflict
#: file's translation unit instead of the full project. sqlite's Makefile
#: has per-object rules (delete.lo:, update.lo:, etc.) and redis has a %.o
#: pattern rule. This cuts in-session build verification from ~54s (full
#: make) to ~2-5s (single object). Falls back to the full build when no
#: target rule exists. json-c uses cmake (awkward per-object targets).
#: The commands are the corpus's own (C_BUILD_TARGET_COMMANDS): each is the
#: family's registered build narrowed to the object, and carries every
#: variable that build sets — a bare `make aof.o` built the allocator of a
#: 2011 tree the registered command opts out of, and read a tree whose
#: registered build passes as one that does not build (redis-0033).
#: Hoisted to module scope for _oracle_builds (D10): the GATE_UNAVAILABLE
#: doctrine compares the oracle against the gate the resolver FACED —
#: the targeted build, not the full tree build.
_C_BUILD_TARGETS = C_BUILD_TARGET_COMMANDS

#: The session's build-gate budget, in seconds (2026-11-25). For the C and
#: C++ families the session's gate is a build, and it ran under the
#: product's default test budget: 300s, sized for a test command that
#: answers in seconds. A whole-tree build was killed mid-build at that cap.
#: php-src's cold build takes 455s at one build job; scoring builds of the
#: same commands have passed after 993s; and ten recorded sessions, of
#: php-src and duckdb cases, show the gate killed at exactly 300s. The
#: scoring build has no cap of its own (it draws from the case wall), so
#: the same build finished there and the session's resolution was judged
#: on a gate that had merely run out of time. 1800s is near twice the
#: longest build that has passed on record. CAPYBASE_BUILD_GATE_TIMEOUT
#: overrides it; a heavier tree needs a --case-timeout that holds two.
_BUILD_GATE_TIMEOUT_DEFAULT_S = 1800


def _parse_build_gate_timeout(raw: str) -> int:
    """The build-gate budget from ``CAPYBASE_BUILD_GATE_TIMEOUT``.

    A missing, unparseable, or non-positive value reads as the default: a
    non-positive budget would time out every valid build at once, and a
    typo must not brick the launch. The fallback is said, never silent.
    """
    try:
        value = int(str(raw).strip())
    except ValueError:
        value = 0
    if value > 0:
        return value
    if str(raw).strip():
        print(f"[CAPYBASE_BUILD_GATE_TIMEOUT={raw!r} is not a positive "
              f"number of seconds — using {_BUILD_GATE_TIMEOUT_DEFAULT_S}] ",
              end=" ")
    return _BUILD_GATE_TIMEOUT_DEFAULT_S


BUILD_GATE_TIMEOUT_S = _parse_build_gate_timeout(
    os.environ.get("CAPYBASE_BUILD_GATE_TIMEOUT", ""))


def _config_for(case: Case, *, has_crate: bool = False) -> Config:
    cfg = Config()
    # M11-7's A/B: the OFF leg — the model-seam interceptor disabled
    if globals().get("_NO_SOURCE_PORTFOLIO"):
        cfg.future.enable_source_portfolio = False
    # Endpoint + calibration profile, resolved once in main() from
    # CLI flags > env > provider file (see provider_config.resolve_provider).
    # Layering: the profile's capability/quality knobs apply FIRST (explicitly
    # selected, so name-mismatch reuse is allowed); the harness's corpus-tuned
    # values below (max_tokens sizing, context window, timeouts) then override
    # the knobs the harness knows better empirically; CAPYBASE_CONTEXT_WINDOW
    # and friends remain the final per-run env overrides.
    resolved = _require_provider()
    cfg, _profile_knobs, _cal_report = apply_to_config(cfg, resolved)
    # TRIAL-R39's catch (RR35-24's fourth door): stashed for the
    # per-case Orchestrator's journal — the harness is a LIVE entry
    # point the threading form missed (the R35 grep covered src/
    # only); its session journals, the flights a harvest reads,
    # carried zero facts about which calibration produced the LLM
    # draws. Same builder, same fact.
    globals()["_CAL_REPORT"] = _cal_report
    cfg.model.temperature = 0.2
    # A/B attribution switch for the wholesale-winner floor (regression
    # attribution): setting CAPYBASE_DISABLE_TAKEOVER=1 turns that floor
    # off, so a failing case can be rerun to decide whether the floor or
    # the underlying cascade is at fault. The switch once also turned off
    # the asymmetry takeover and the mid-band subsumption; both graduated
    # and lost their flags, and the assignments to the gone fields raised
    # on every case: the switch failed every case it was set for.
    if os.environ.get("CAPYBASE_DISABLE_TAKEOVER", "") == "1":
        cfg.future.enable_wholesale_winner_floor = False
    # S28-180 pilot gate: the side-consistent repair feedback is default
    # OFF; the screening rerun opts in via env (feedback-only — the
    # request-count pin must hold with it on).
    # S28-189/S28-204 pilot gate: the seam-aware repair feedback is
    # default OFF; the screening rerun opts in via env.
    # S28-247.2 pilot gate: the anti-reroll line is default OFF; the
    # next armed rerun opts in via env.
    # S28-239.1 pilot gate: build-what-you-ship (the pre-escalation
    # final gate probe) is default OFF; the next armed rerun opts in.
    # S28-233/243 pilot gate (queue item 4): the terminal-path arms are
    # default OFF; the next armed rerun opts in via env.
    # S28-268 pilot gate: the tree-absent-member deletion rung is
    # default OFF; the next armed rerun opts in via env.
    # S28-311: the syntax-class draw throttle (pilot-gated).
    # S28-309/310: the self-refuting-gate fallback (rust, pilot-gated).
    # S28-280: the judge-unavailable stamp (pilot-gated).
    # B10 (sprint-26): the self-consistency A/B arm —
    # CAPYBASE_SELF_CONSISTENCY=N (N>1) enables consensus sampling with N
    # samples (samples_complex follows). The per-candidate consensus fields
    # (agreement/clusters/n_samples) are journaled on candidate_generated
    # when active, so the A/B's cost model reads straight from the flights.
    # Default off = the harvest baseline arm; no CLI surface change.
    _sc_n = os.environ.get("CAPYBASE_SELF_CONSISTENCY", "").strip()
    if _sc_n.isdigit() and int(_sc_n) > 1:
        cfg.model.enable_self_consistency = True
        cfg.model.samples = int(_sc_n)
        cfg.model.samples_complex = int(_sc_n)
    # Common-span factoring A/B arm (S28-136): the treatment run flips the
    # default-off mechanism on without code edits; llm_skipped_oversized
    # events disappearing (conversions) is the headline metric.
    if os.environ.get("CAPYBASE_COMMON_SPAN_FACTORING", "").strip().lower() in (
            "1", "true", "yes"):
        cfg.future.enable_common_span_factoring = True
    # S30-72: the M13-9 choice-point retention armed for the live
    # harness (the first orchestrator adoption seat of the series
    # machinery).
    cfg.future.enable_series_choice_points = True
    # S30-74: the routing-features telemetry armed (the M13-8 seat).
    cfg.future.enable_routing_features = True
    # S30-76: the escalation freeze armed (the recovery loop's
    # entry move).
    cfg.future.enable_escalation_snapshot = True
    # S30-81: the read-only recovery stages armed (the discovery,
    # the eligibility gate + attribution, the origin selection).
    cfg.future.enable_series_recovery = True
    # S30-86: the counterfactual probe's seat armed (a within-
    # horizon origin's stored alternative realized in the fork).
    cfg.future.enable_speculative_probe = True
    # S30-99: the M13-15 on-demand generation armed (the M14-5
    # slice-2 composition's live surface — the sibling evidence
    # block rides the ask; the engine's cost rides the existing
    # EF+ budget seam)
    cfg.future.enable_on_demand_generation = True
    # Output token cap proportional to conflict size: a 3-line conflict doesn't
    # need 8K tokens of generation headroom (the model would hallucinate
    # boilerplate, wasting time on the slow endpoint). Cap at 16× the conflict's
    # non-blank line count, ceiling at 8192. Floor at 2048 (was 512): the gemma
    # server bills a large hidden prefill against the completion budget
    # (~800 tokens on a 5K-char prompt, per the adjudication pre-fill
    # measurements) — a 512-1120 token cap leaves ~0-300 effective output
    # tokens, so the model's merge gets cut mid-JSON with finish_reason=length
    # (tokio-0108's attempt2 produced a CORRECT merge cut at 696 chars;
    # flask-0006's bigger prompt starved the output to empty). The four
    # "truncation-looping" specimen cases are this starvation, not looping.
    #
    # The profile's calibrated max_tokens is a FLOOR of the sizing. The
    # sizing runs after the profile applied, and it sat UNDER the profile's
    # own cap — 2,240 for a 140-line conflict where the profile says 4,096 —
    # and the answer was cut at the cap on five draws in a row: the model's
    # hidden reasoning is billed against the completion, and the visible
    # answer began past it. A conflict large enough to need more than the
    # profile's cap is sized by its lines as before.
    _conflict_lines = sum(1 for ln in (case.marker_original or "").splitlines() if ln.strip())
    _profile_cap = (
        int(cfg.model.max_tokens or 0)
        if "max_tokens" in (_profile_knobs or ()) else 0)
    cfg.model.max_tokens = min(
        8192, max(2048, _profile_cap, _conflict_lines * 16))
    cfg.model.json_mode = True
    cfg.model.request_timeout_seconds = 600
    cfg.model.generation_timeout_seconds = 240
    # Context window: gemma-4-e4b has ~8K tokens (~32K chars). Setting this
    # enables the prompt builder's token-budget trimming (drops augmentation
    # sections like few-shot/history when the prompt is too large). The conflict
    # sides are NEVER trimmed (the model must see the actual conflict), but
    # knowing the limit lets the harness escalate early on oversized conflicts
    # instead of wasting 3 retries on empty responses.
    # Override via CAPYBASE_CONTEXT_WINDOW for models with different limits.
    cfg.model.context_window = int(os.environ.get("CAPYBASE_CONTEXT_WINDOW", "8192"))
    # Reserve more tokens for completion + prompt boilerplate. The default
    # completion_reserve=1024 only accounts for the model's output. But the
    # prompt's fixed boilerplate (intro/contract/rules + existing-imports
    # context + JSON formatting) adds ~800-1000 tokens that aren't trimmable.
    # Without this reserve, files that fit the marker threshold but push the
    # total prompt past the model's effective limit return empty responses.
    cfg.model.completion_reserve = int(os.environ.get("CAPYBASE_COMPLETION_RESERVE", "2048"))
    # TRIAL-R41 fix 12: the window holds the prompt AND the completion the
    # request asks for. max_tokens is sized from the conflict above (2,880
    # for tikv-0015) while the reserve stayed 2,048 — the input budget
    # admitted ~830 tokens the answer needed, and three of four draws hit
    # the length limit. Reserve the requested completion, never more than
    # half the window (a conflict whose answer needs more cannot fit its
    # own sides anyway).
    if "CAPYBASE_COMPLETION_RESERVE" not in os.environ:
        cfg.model.completion_reserve = max(
            cfg.model.completion_reserve,
            min(cfg.model.max_tokens, cfg.model.context_window // 2))
    # Self-consistency is DISABLED (samples=1). With n=2, Shannon entropy is
    # binary {0,1}, so the consensus entropy gate escalates on ANY disagreement
    # — even when both candidates are valid. The intent coverage ranker still
    # runs (it's a no-op with 1 candidate). Enable with samples>=3 (odd) for a
    # stronger model.
    # Test gate:
    # - Python: py_compile (always available)
    # - Rust with full crate: the orchestrator's _run_cargo_syntax_check runs
    #   `cargo check` naturally (it finds the real Cargo.toml). We don't need
    #   a separate test command — the syntax validator IS the cargo check.
    # - Rust without crate: 'true' (brace-balance is the only gate).
    if case.language == "python":
        # TRIAL-R43 IC2: py_compile judges PYTHON only — a Cython .pyx/.pxd
        # (cimport, cdef) fails it whatever the merge (cython-0008's human
        # file does), so those cases run no in-loop Python compile
        cfg.tests.pre_continue = (
            f"python3 -m py_compile {case.path}"
            if str(case.path).endswith(".py") else "true")
    elif case.language in ("c", "cpp", "c++"):
        # The in-loop whole-tree gate. The build command is matched to whatever
        # prepare actually ran in _materialize_conflict (stored in
        # _DETECTED_BUILD_CMD). This handles C repos that changed build systems
        # across their history (cmake → autotools fallback). Falls back to the
        # per-dataset default from C_BUILD_COMMANDS, then "true" — which names
        # no compile command: such a case is era-dead at setup and never
        # reaches a session.
        cfg.tests.pre_continue = clamp_build_jobs(
            _DETECTED_BUILD_CMD.get(case.id)
            or C_BUILD_COMMANDS.get(case.dataset, "")
            or "true")
        # The gate is a build: it gets the build budget, not the test
        # command's (see BUILD_GATE_TIMEOUT_S).
        cfg.tests.timeout_seconds = BUILD_GATE_TIMEOUT_S
    else:
        cfg.tests.pre_continue = "true"
    cfg.tests.final = cfg.tests.pre_continue
    cfg.tests.required = False  # harness judges; don't double-gate
    # The registered suite is the gate's second stage: the same command,
    # success line and budget the scoring stage judges by. The session's
    # verdict on the tree it leaves stands at scoring (see
    # _session_suite_reuse_row); the suite is not run twice on one content.
    cfg.tests.suite = (clamp_build_jobs(case.test_command)
                       if case.test_command else None)
    cfg.tests.suite_ok = case.test_ok or C_TEST_OK.get(case.dataset, "")
    cfg.tests.suite_timeout_seconds = case.test_timeout or 1800
    # S29-380 (the pre-harvest trials): the FULL intended posture's
    # pass-throughs — the v1 witness snapshot (config-only knob, no
    # env path; the harness's own env-knob pattern) and the
    # counterfactual switch flows via its own env (the orchestrator
    # reads CAPYBASE_COUNTERFACTUAL_SHADOW directly)
    _v1_snap = os.environ.get("CAPYBASE_POLICY_V1_SNAPSHOT", "")
    if _v1_snap:
        cfg.policy_v1_snapshot = _v1_snap
    # S29-386 (the witness leg): the CONFIG-OFF cf posture —
    # disable the union proposers so the MODEL resolves
    # proposer-shaped conflicts and the counterfactual shadow
    # can observe would_have_solved live (the M10-13 enable-it
    # evidence doctrine; the disabled mechanism stays in the
    # shadow's pure whitelist by design)
    if os.environ.get("CAPYBASE_DISABLE_UNIONS", "") == "1":
        cfg.future.enable_docs_union = False
        cfg.future.enable_list_union = False
    # Build-target narrowing: for sqlite and redis, compile only the conflict
    # file's translation unit instead of the full project. sqlite's Makefile
    # has per-object rules (delete.o:, update.o:, etc.) and redis has a %.o
    # pattern rule. This cuts build verification from ~54s (full make) to
    # ~2-5s (single object). Falls back to full build if no target rule.
    # json-c uses cmake (awkward per-object targets); leave empty.
    if case.language in ("c", "cpp", "c++"):
        _target = _C_BUILD_TARGETS.get(case.dataset, "")
        if _target:
            cfg.validation.cc_build_target_template = _target
    # THE ZERO-FLAGS PURGE: structural_resolution, combination_search
    # and rag are graduated UNGUARDED (no fields to set). The eval
    # isolation the old rag=False provided is structural: eval
    # worktrees are fresh per-case repos, so ExperienceStore.for_repo
    # anchors to an empty store and retrieval stays inert below
    # min_examples_for_retrieval — the 2026-08-28 stale-replay class
    # required a SEEDED store. A future shared store_path config must
    # re-derive its own isolation (registered in RESUME).
    # ── GRADUATED MECHANISMS (the zero-flags law, 2026-11-17: flags
    # live only during initial test and trial runs — a mechanism's
    # own triggers and gates are the when; env =0 stays as the
    # demonstrated-pressing-need kill switch, the S28-253 house
    # pattern). Twelve features graduated on the arc's live evidence
    # (fires noted per mechanism): semantic_investigation (632
    # events/364 journals), empty_side_decision (182/104), the
    # intent-contradiction consult (1/1, precise shape), add_add
    # (21/21), conflict_shape_gate (49/38), cap_boundary_select
    # (14/11), stall_frame (55/55), side_collapse_merge (32 declines
    # + 1 taken — both paths live), artifact_regeneration (41+48),
    # context_fault_round (127/106), hatch_side_share_bar (0 fires in
    # 11 armed trials — shape-starved, trigger precise), the union
    # bar (5/5, flag-don't-revert proven at two landings). The
    # run scripts carry NO flag lines for these anymore.
    # THE ZERO-FLAGS PURGE (2026-11-22, the user's stricter law):
    # fb081396's graduation stopped at default-ON; the deletion half
    # never happened. The thirteen graduated features are now UNGUARDED
    # ALWAYS-ON code — no config fields, no env kill switches, no toml
    # keys. The mechanisms' own triggers and gates are the when.
    print("!! the M15 resolve-seat investigation is ON for this run "
          "(advisory briefs; landing gates unchanged; graduated "
          "unguarded by the zero-flags purge).")
    if os.environ.get("CAPYBASE_GOLDEN_PATH", "") == "1":
        cfg.memory.store_path = os.environ.get(
            "CAPYBASE_MEMORY_DIR",
            "/var/tmp/capybase-live/s21/memory/experiences.jsonl")
        print("!! CAPYBASE_GOLDEN_PATH=1: memory ON in an EVAL run — "
              "policy violation unless this is the deliberate, "
              "freshness-validated A/B. Baseline rows must be memory-off.")
    cfg.policy.max_retries_per_unit = 2  # cap CEGIS retries for throughput
    # Disable the verifier model jury for high-region-count conflicts.
    # The jury makes 4 separate LLM calls (model + assertion + reflection +
    # guardrail) per non-fast_verify unit, at ~12s each = 48s per unit.
    # For 89-region files, even 7 non-deterministic units × 48s = 336s →
    # timeout. The Phase 2 whole-file build gate is the real verifier.
    # Threshold: >40 non-blank conflict lines ≈ >10 regions (each region
    # has ~3-4 non-blank lines: base/current/replayed).
    if _conflict_lines > 120:
        cfg.features.llm_critic = False
        cfg.validation.enable_verifier_reflection = False
        cfg.validation.enable_verifier_guardrail = False
    # Recovery retry budget: when the model self-reports needs_human, give it
    # one more attempt with a reframed prompt. Raised from 1 to 2 — the 12
    # MODEL_NEEDS_HUMAN cases in V6 had sim >= 0.85 (most >= 0.97), suggesting
    # the model CAN process these conflicts but gives up prematurely. A second
    # recovery attempt with different framing may produce output.
    cfg.policy.max_recovery_retries_per_unit = 2
    # Per-unit wall-time budget: escalate cleanly at the orchestrator level
    # (D2) rather than burning to the case cap and leaking the temp dir via an
    # abandoned daemon thread. 360s accommodates an on-premise weak LLM where a
    # single generation can take 80-120s, plus CEGIS retries. The wall-time
    # budget now EXCLUDES verification time (cargo check, rustc) — the budget
    # caps model/CEGIS loop iterations, not compilation time. This prevents a
    # slow first cargo check (dependency fetch) from eating the model's retry
    # budget. The v3 run lost 5 cases to the old 240s budget (all sim >= 0.92).
    cfg.policy.max_wall_time_per_unit_seconds = 360
    # File-level wall deadline: an outer cap on total resolution + repair time
    # per file. The whole-file repair loop creates nested _resolve_unit calls,
    # each with a fresh 360s per-unit budget — without this cap, 2 repair
    # iterations × ~5 model calls × ~100s = ~1000s, blowing the 900s case
    # timeout. 600s gives each file a generous shot while leaving 300s headroom
    # for materialization + build preparation under the case cap.
    cfg.policy.max_wall_time_per_file_seconds = 600
    # Whole-file repair retries: 1 (down from 2). For a ~100s/generation model,
    # 2 repair iterations × nested _resolve_unit is too generous — the first
    # repair attempt is the most likely to converge; subsequent retries on the
    # same conflict rarely produce a better result (the convergence detector
    # already catches identical failures). Combined with the file-level
    # deadline, this ensures cases complete within the timeout.
    cfg.policy.max_whole_file_repair_retries = 1
    # Tiered Phase 2 verification: bound the whole-file repair loop to 200s
    # wall time with at most 1 model re-resolve. This replaces the
    # multi-iteration CEGIS loop that could run 3-6 × (100s model + 75s
    # build) = 525-1050s, blowing the 900s case timeout for sqlite.
    cfg.policy.max_whole_file_repair_seconds = 200
    # Suppress Rust crate-path errors (E0432/E0433) in the diagnostic delta —
    # these are undecidable standalone (need the full crate's dependency tree)
    # and cause false-positive rejections of near-correct Rust merges (5 cases
    # in the live eval with sim >= 0.95).
    if case.language == "rust":
        cfg.validation.rust_suppress_codes = ["E0432", "E0433"]
    # Phase 4 comment jury. Three operating modes via CAPYBASE_JURY_MODE:
    #   off     — never runs (default).
    #   shadow  — records hypothetical routing decisions, NO merge effect. The
    #             data is stored as jury_verdict artifacts under
    #             --preserve-flights for offline analysis + replay.
    #   enforce — acts on the four typed routes (accept / comment_counterexample
    #             / human_review / code_reopen). The Python canary scope.
    # The legacy CAPYBASE_SHADOW_JURY=1 maps to shadow (back-compat).
    jury_mode = os.environ.get("CAPYBASE_JURY_MODE", "").strip().lower()
    if jury_mode in ("off", "shadow", "enforce"):
        cfg.future.jury_mode = jury_mode
    elif os.environ.get("CAPYBASE_SHADOW_JURY", "").lower() in ("1", "true", "yes"):
        cfg.future.jury_mode = "shadow"
    # Autonomous code_reopen is separately gated (default off). Enable only when
    # positive-path evidence exists outside the shadow corpus.
    reopen = os.environ.get("CAPYBASE_JURY_CODE_REOPEN", "").strip().lower()
    if reopen in ("1", "true", "yes"):
        cfg.future.enable_jury_code_reopen = True
    return cfg


def _contains_markers(text: str) -> bool:
    """True if the text contains git conflict markers.

    Checks for ``<<<<<<<``, ``=======``, ``>>>>>>>`` at the START of a line
    (after whitespace stripping). This avoids false positives from comment
    decorators like ``// ===================================================================``
    (common in protobuf/Google C++ style) which contain ``=======`` as a
    substring but are not conflict markers.
    """
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("<<<<<<<") or stripped.startswith(">>>>>>>"):
            return True
        # Git's conflict separator is exactly 7 '=' at line start (after
        # stripping). Comment decorators have a non-'=' prefix (// or #) or
        # more than 7 '=' and must NOT match.
        if stripped == "=======":
            return True
    return False


def _brace_balanced(text: str, lang: str) -> bool:
    try:
        from capybase.adapters.string_lexer import blank_strings_and_comments
        cleaned = blank_strings_and_comments(text, lang)
        return cleaned.count("{") == cleaned.count("}")
    except Exception:
        return True


def _py_compiles(text: str) -> bool:
    import py_compile, tempfile
    try:
        with tempfile.NamedTemporaryFile(dir=scratch_dir(), suffix=".py", delete=False, mode="w") as tf:
            tf.write(text); tmpf = tf.name
        py_compile.compile(tmpf, doraise=True)
        return True
    except Exception:
        return False
    finally:
        try: os.unlink(tmpf)
        except Exception: pass


def _note_build_diag(record: dict, case_id: str) -> None:
    """The last failing build's output head rides this gate's record
    (S28-225) — an EXCUSED build's too: the sibling-only excuse names no
    file, and without the lines two different causes read as one
    (redis-history-0033: a compile failing in a sibling file;
    sqlite-history-0005..0007: a target with no rule)."""
    if case_id in _LAST_C_BUILD_DIAG:
        record["diag"] = _LAST_C_BUILD_DIAG[case_id]


def _c_builds(repo: Path, case: Case,
              timeout_s: float | None = None) -> bool | None:
    """Run the C build command against the materialized temp repo tree.

    The orchestrator already wrote the resolved file into ``repo`` (which holds
    the full extracted tree + the prepare step from _materialize_conflict), so a
    real ``make`` compiles against the model's actual output and sibling files.
    Returns None when no build command is registered (caller falls back to
    brace-balance). Uses ``shell=True`` — the build command may chain, and this
    is a post-hoc harness check, not the production no-shell TestRunner.

    LINKER-ERROR TOLERANCE: a build that fails only at the link step
    (collect2/ld, multiple-definition, undefined-reference) is treated as a
    COMPILE PASS. This mirrors the orchestrator's own verification logic:
    linker errors are infrastructure (vendored deps compiled with
    conflicting flags, modern GCC's -fno-common default breaking older
    headers, missing sibling objects) — NOT model defects. Without this,
    12 redis cases at sim=1.00 (perfect oracle merge) were classified as
    'divergent' solely because redis's vendored hiredis/junkalloc header
    defines globals that multiply-define under -fno-common.
    """
    # Prefer the adaptively-detected build command (set by _materialize_conflict
    # via resolve_c_build), which matches whatever prepare actually ran. Falls
    # back to the static per-dataset default.
    cmd = clamp_build_jobs(
        _DETECTED_BUILD_CMD.get(case.id)
        or C_BUILD_COMMANDS.get(case.dataset, ""))
    # S30-163b: THE GATE-THE-RESOLVER-FACED DOCTRINE, implemented. The
    # session's in-loop gate is the TARGETED per-file build
    # (_C_BUILD_TARGETS -> cc_build_target_template -> the orchestrator's
    # _resolve_per_file_build); every harness-side build must measure the
    # same thing. The old full-tree-first shape let sandbox-era noise
    # (jemalloc on redis) decide oracle probes and compiles for content
    # that compiled clean on the gate the resolver actually faced
    # (redis-0032: the oracle's TU passes the targeted gate, rc=0, while
    # the full build failed — the GU rescue misfed). Datasets without a
    # target template keep the full command; so does a target the tree
    # has no rule for (below).
    _target_template = _C_BUILD_TARGETS.get(case.dataset, "")
    if _target_template:
        from pathlib import PurePosixPath as _PP_t
        cmd = _target_template.format(stem=_PP_t(case.path).stem)
    if not cmd or cmd == "true":
        return None
    # S28-191(3): this case's tree build already burned the 300s cap
    # once (a cold environment — content-independent). Repeats (and the
    # oracle probe's second cold build) buy nothing from another burn.
    if case.id in _C_BUILD_TIMED_OUT:
        return None
    try:
        _C_BUILD_EXCUSE.pop(case.id, None)
        _C_BUILD_FALLBACK.pop(case.id, None)
        proc = _run_shell_tree(cmd, cwd=str(repo), timeout=timeout_s)
        if proc.returncode == 0:
            return True
        stderr = (proc.stderr or "") + (proc.stdout or "")
        if _target_template and "No rule to make target" in stderr:
            # The per-file target has no rule in this tree: sqlite names
            # its objects explicitly, so a file compiled through a
            # generated unit, or a header, has none. The targeted gate
            # did not run. The session's own per-file seats take the
            # full build's verdict on that reply too (_run_raw_test), so
            # the gate the resolver faced is the build the prepare step
            # detected — the gate here too, then, as for a dataset
            # without a template. Read as a build failed in sibling
            # files only, it
            # excused the shipped tree and the pristine baseline alike,
            # and cases whose suite had passed were ERA_DEAD,
            # "pristine_tree_does_not_build" (sqlite-history-0005..0007,
            # four redis-history cases).
            _C_BUILD_FALLBACK[case.id] = cmd
            _full = clamp_build_jobs(
                _DETECTED_BUILD_CMD.get(case.id)
                or C_BUILD_COMMANDS.get(case.dataset, ""))
            if not _full or _full == cmd:
                return None
            proc = _run_shell_tree(_full, cwd=str(repo), timeout=timeout_s)
            if proc.returncode == 0:
                return True
            stderr = (proc.stderr or "") + (proc.stdout or "")
        # S28-250.3 (queue item 9, S28-242.1's harvest note): noisy
        # builds bury the diagnostic — redis's `#warning` storm from the
        # system include chain filled the 400-char head before the
        # error appeared. Store the gcc `error:` lines FIRST (bounded),
        # falling back to the head for failures no compiler diagnostic
        # describes (non-compile tool failures).
        _error_lines = [
            ln for ln in stderr.splitlines()
            if " error:" in ln or ln.startswith("error:")]
        _diag = "\n".join(_error_lines[:6]) if _error_lines else stderr
        _LAST_C_BUILD_DIAG[case.id] = _diag[:400]
        err_lines = stderr.splitlines()
        # Linker error → compile passed; link is infrastructure.
        is_linker_error = any(
            sig in stderr for sig in
            ("collect2:", "ld returned", "undefined reference",
             "multiple definition")
        )
        if is_linker_error:
            _C_BUILD_EXCUSE[case.id] = "link_only"
            return True
        # Sibling-file error → the error is in a file the merge didn't touch.
        # Delegate to verification's _cc_attribution so the harness shares
        # one rule with the in-session gate, including C/C++ header-includer
        # attribution (php-history-0055: session.c including php_session.h).
        from capybase.verification import _cc_attribution
        has_conflict_file_error = False
        for ln in err_lines:
            if "error" not in ln.lower():
                continue
            # Skip make/cmake driver lines.
            if (ln.startswith("make[") or ln.startswith("make:")
                    or "CMake Error" in ln or ln.startswith("ninja:")
                    or "Error 1" in ln or "Error 2" in ln):
                continue
            # Sprint-27: promotion excuse aligned with the in-session gate
            # (D13's doctrine, the curated categories) — without this, a
            # promoted warning in the conflict file failed the EVAL's
            # build while the orchestrator's gate correctly accepted the
            # merge: eval-stricter-than-session would misgrade a passing
            # resolution as not-compiling.
            if _is_promotion_tag(ln, stderr):
                continue
            if _cc_attribution(
                ln, case.path, repo_root=repo, build_output=stderr
            ) == "conflict":
                has_conflict_file_error = True
                break
        if not has_conflict_file_error:
            # All errors are in sibling files, -Werror, or build-driver lines →
            # the merge compiled fine; build failure is pre-existing infrastructure.
            _C_BUILD_EXCUSE[case.id] = "sibling_only"
            return True
        return False
    except subprocess.TimeoutExpired:
        # S28-192(c): a TIMEOUT is not "no gate". The None contract here
        # means "no build command registered" (the degraded route), and
        # conflating the two sent the oracle probe down the standalone
        # fallback on a gate that merely could not FINISH. Memoize the
        # case and re-raise so callers discriminate.
        _C_BUILD_TIMED_OUT.add(case.id)
        raise
    except Exception:  # noqa: BLE001 — best-effort; treat as "couldn't check"
        return None


_CC_ERROR_LINE_RE = re.compile(r"^\S+?:\d+:\d+:\s*(error:.*)$")

#: Era-probe honesty (redis-0038/0048): the tag gcc appends to promoted
#: warnings. Two renderings exist: `[-Werror=cat]` (explicit -Werror= flag)
#: and `[-Wcat]`. A plain `[-Wcat]` tag is NOT a promotion on its own:
#: gcc 14+ tags its hard errors by default in that shape, with or without
#: any -Werror on the compile line (php-history-0037 — a wrong pointer type
#: in the merged file was excused here AND in the session, and a tree that
#: could not build was committed). The rule is verification's, read from
#: the build's own compile line; the verdict build excuses promotions and
#: sibling-file errors as infrastructure, and the era probe must excuse
#: the SAME classes before comparing signatures — otherwise a case whose
#: only failures are infra-class can PASS the eval's localized build check
#: yet never stop being era-dead (0038: the va_arg sed homogenized the last
#: heterogeneous signature member). This delegates: one rule, no drift.
_CC_WERROR_TAG_RE = re.compile(r"\[-W(error[=+])?([^\]]+)\]\s*$")


def _is_promotion_tag(ln: str, build_output: str | None = None) -> bool:
    """Is this ``error:`` line a -Werror warning promotion? Verification's
    rule, with the build's own output as the evidence: an explicit
    ``[-Werror=…]`` tag is a promotion by construction; a plain ``[-W…]``
    tag is one only when the compile line turns that category into an
    error; structural tags (-Wtemplate-body — real syntax errors) are
    never promotions and stay IN the era signature (excluding them here
    weakened era detection: a false era-negative lets an un-passable case
    burn its full budget)."""
    from capybase.verification import _is_cc_werror_warning
    return _is_cc_werror_warning(ln, build_output)

# Environmental failure signatures (sprint-20 E2, post-reboot find): a
# dependency-fetch/network failure is identical across all three probe
# texts BY CONSTRUCTION (it never depends on content), so the strict
# "identical signatures" condition is trivially satisfied — sea-orm
# 0002/0009/0010/0011/0012/0028 were misclassified era-dead on exactly
# this ("failed to get `sea-query` as a dependency"). The probe only
# classifies TOOLCHAIN-era compile errors, never environment failures.
_PROBE_ENVIRONMENTAL_PATTERNS = (
    "failed to get ", "failed to fetch", "no matching package named",
    "network", "registry error", "does not have a lock file",
    "failed to download",
    # S29-110: the dependency-SELECTION and cache-integrity classes (the
    # polars 0017-0026 finding — all ten probes died on "failed to select
    # a version for the requirement `ahash = \"^0.5\"`", a yanked
    # requirement that stops fresh resolution before the gate compiles a
    # single line). Version selection, manifest parse, cache-source and
    # checksum failures are registry/cache state, never content signal:
    # identical across the three probe texts by construction, so without
    # this block they satisfy the strict era-dead condition on an
    # environment fact.
    "failed to select a version", "failed to parse manifest",
    "failed to load source for dependency", "failed to verify the checksum",
    "unable to get packages", "needs to be updated but --offline",
)


# S29-110: the cargo_infra classifier's marker set — the environmental
# tuple MINUS "network", whose substring is broad enough to appear in
# genuine compile errors (any symbol named network*: "cannot find value
# `network` in this scope"). The probe's _environmental guard keeps
# "network" (battle-tested since E2; safe there because EVERY signature
# line must match), but the classifier's any-substring test must not.
_CARGO_INFRA_MARKERS = tuple(
    p for p in _PROBE_ENVIRONMENTAL_PATTERNS if p != "network")


def _compile_error_signature(
    output: str, language: str, conflict_path: str | None = None,
) -> list[str]:
    """Normalized compile-error messages from a gate/cargo output.

    rustc/cargo top-level error lines carry no location prefix
    (``error[E0308]: msg``) and are kept whole; gcc/clang lines carry
    ``file:line:col:`` prefixes that are stripped (the same conflict
    file is compiled in every probe — locations carry no signal).
    Sorted+deduped so outputs compare by content, not position. An
    EMPTY signature means "no real compile errors" (usage text, make
    driver noise, environment output) and can never classify a case —
    the cf50f4b broken-gate class produces no signature.
    """
    sig: set[str] = set()
    for ln in (output or "").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        if language == "rust":
            if ln.startswith("error[") or ln.startswith("error:"):
                # Cargo/rustc driver summaries carry counts that vary with
                # warning totals ("...due to 6 previous errors; 71 warnings
                # emitted") — not error content, and they break signature
                # equality between sides that differ by a single warning
                # (tokio-0109: 71 vs 70). Exclude them.
                if (ln.startswith("error: could not compile")
                        or ln.startswith("error: aborting due to")):
                    continue
                sig.add(ln)
        else:
            m = _CC_ERROR_LINE_RE.match(ln)
            if m:
                # Era-probe honesty (redis-0038): excuse exactly what the
                # verdict build excuses — -Werror promotions and (when the
                # conflict path is known) sibling-file errors — before
                # signature comparison. Infra-class errors are identical
                # across sides BY CONSTRUCTION; letting them into the
                # signature makes era-dead the default for any era tree
                # built with strict flags, regardless of content.
                if _is_promotion_tag(ln, output):
                    continue
                if conflict_path:
                    _loc = re.match(r"^(\S+?):\d+:\d+:", ln)
                    if _loc and (Path(_loc.group(1)).stem
                                 != Path(conflict_path).stem):
                        continue
                sig.add(m.group(1).strip())
    return sorted(sig)


def _crate_source_for(case: "Case") -> Path | None:
    """The dataset's clone dir for full-tree materialization at merge_sha.

    S28-297's single-sourcing (the loader's authoritative registry, the
    legacy overrides kept for divergent local layouts) — shared by the
    resolution path and the S28-360 classifier."""
    _crate = None
    if case.merge_sha:
        _CLONE_OVERRIDES = {
            "jsonc-history": "json-c",
            "fmt-history": "fmtlib-fmt",
        }
        from corpus.rebase_scenario_loader import (
            _GIT_HISTORY_CLONE_SUBDIR as _CLONE_REGISTRY,
        )
        _clone_name = _CLONE_REGISTRY.get(case.dataset)
        if _clone_name is None:
            # Not a git-history dataset (zenodo-hdiff, protobuf,
            # nlohmann-json, fmt): keep the legacy overrides/convention.
            _clone_name = _CLONE_OVERRIDES.get(
                case.dataset,
                case.dataset.replace("-history", "") if case.dataset else "",
            )
        else:
            # The registry is authoritative but the legacy overrides
            # stay available for local dir layouts that diverge.
            _override = _CLONE_OVERRIDES.get(case.dataset)
            if _override:
                _clone_name = _override
        _clone_path = Path(__file__).resolve().parent.parent / "external-datasets" / _clone_name
        if _clone_path.is_dir():
            _crate = _clone_path
    return _crate


def _classify_case(case: "Case") -> dict:
    """S28-360: the era-classifier's per-case record.

    Materialize the tree, run the toolchain-era probe triple and the
    era-header screen, classify, clean up. NO resolution, NO model
    calls. Classes:
      era_dead        — the probe's strict toolchain classification
                        (both sides + the oracle fail identically; the
                        tikv-0012/tokio-0114 class)
      era_header_dead — the era-header screen fired (the oracle
                        references tree-absent APIs)
      builds          — all three probe texts compile (measurable)
      mixed_failures  — the probe ran, the strict class didn't fire
                        (content-dependent failures; the case still runs)
      no_gate         — python / no crate / no usable build command
      setup_failed    — materialization failed (harness defect)
    """
    import shutil as _shutil
    t0 = time.time()
    rec = {
        "case_id": case.id, "dataset": case.dataset,
        "language": case.language, "merge_sha": case.merge_sha,
    }
    _memo = _era_memo_load().get(case.id) or {}
    if _memo.get("spec_sha") == _era_spec_sha(case) \
            and _memo.get("flags_fp") == _ERA_FLAGS_FINGERPRINT:
        rec["class"] = "era_header_dead"
        rec["memo_hit"] = True
        rec["probe_s"] = 0.0
        return rec
    # RR36-13: the classifier's tree honors the one root (big-tree corpora
    # must not land on the tmpfs) and its sweep-known prefix
    td = tempfile.mkdtemp(prefix=CLASSIFIER_PREFIX, dir=_worktree_dir())
    _CLASSIFY_LIVE.add(td)
    _prev_net = os.environ.get("CARGO_NET_OFFLINE")
    _prev_rustflags = os.environ.get("RUSTFLAGS")
    try:
        repo = Path(td) / "r"
        try:
            _materialize_case(case, repo, crate_source=_crate_source_for(case))
            # C-0A2 slice 2: the mode rides the classifier's record
            # too (never silent — the same never-silent law as the
            # resolution rows' `materialization` field)
            if _MATERIALIZATION_DIAG.get(case.id):
                rec["materialization"] = _MATERIALIZATION_DIAG[case.id]
            if _SUBMODULE_DIAG.get(case.id):
                rec["submodules"] = _SUBMODULE_DIAG[case.id]
            # the resolution path's env contract (S28-27): a vendored crate
            # probes OFFLINE with capped lints — without this the rust
            # probe dies on network resolution in seconds and the row
            # misclassifies (the smoke's tokio catch).
            if (repo / "vendor").is_dir():
                os.environ["CARGO_NET_OFFLINE"] = "true"
                os.environ["RUSTFLAGS"] = "--cap-lints warn"
        except Exception as exc:
            rec["class"] = "setup_failed"
            rec["error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
            return rec
        if _DEP_RELAX_DIAG.get(case.id):
            rec["dep_relax"] = _DEP_RELAX_DIAG[case.id]
        # R-e: the prepare-loop class marker rides EVERY row (the php
        # shapes are non-C — the prepare diag's C-only consumption at
        # the prepare_failed class would leave them invisible)
        _prep_loop = _PREPARE_DIAG.get(case.id, {}).get("loop_killed")
        if _prep_loop:
            rec["prepare_loop"] = True
        if not (repo / case.path).exists():
            # the no-registry datasets (protobuf/nlohmann/zenodo/fmt
            # without a local clone) materialize without the full tree —
            # unclassifiable HERE, not "no gate" (the resolution path
            # still runs them; protobuf-0032 PASSED in t44)
            rec["class"] = "no_tree"
            return rec
        # the DETECTED gate (materialize's adaptive resolve_c_build),
        # not the static table: a prepare that failed this pass ("true"
        # fallback) means the build system didn't configure — the
        # honest class is prepare_failed, not a probe on a gate that
        # cannot work (protobuf's 2015-era prepare intermittently
        # exceeds its budget under load; the resolution path retries
        # per run)
        _detected = _DETECTED_BUILD_CMD.get(case.id)
        if (case.language in ("c", "cpp", "c++")
                and (not _detected or _detected == "true")):
            rec["class"] = "prepare_failed"
            # S28-363: the prepare attempt's diagnostics (cmd, timed_out,
            # rc, stderr tail) ride the row — timeout vs configure-error
            # vs env-absent stays distinguishable downstream.
            _diag = _PREPARE_DIAG.get(case.id)
            rec["prepare"] = dict(_diag) if _diag else {}
            rec["prepare"]["reason"] = (
                "prepare_ran_and_failed" if _diag
                else "build_system_undetectable")
            return rec
        _probe = _toolchain_era_probe(repo, case, has_crate=True)
        if _probe is None:
            rec["class"] = "no_gate"
            return rec
        rec["probe_s"] = round(time.time() - t0, 1)
        _p = _probe.get("probes", {})
        _probe_rcs = [_p.get(k, {}).get("rc")
                      for k in ("current", "replayed", "oracle")]
        if _probe.get("toolchain_dead"):
            rec["class"] = "era_dead"
            rec["sig_count"] = len(_p.get("current", {}).get("sig") or [])
            return rec
        if _probe.get("tree_unbuildable"):
            # R50-EXPERIMENT IC-A: the oracle-dead class rides the
            # classifier's record beside era_dead (the tree, not the
            # toolchain, died — the model is never consulted).
            rec["class"] = "tree_unbuildable"
            rec["keys"] = _probe.get("unbuildable_keys") or []
            return rec
        if _probe_rcs and all(rc == 0 for rc in _probe_rcs):
            rec["class"] = "builds"
        elif (case.language == "rust"
                and _probe_rcs
                and all(rc not in (0, None) for rc in _probe_rcs)):
            # S29-110: one marker source — the cargo_infra class reads the
            # environmental tuple the probe's decline guard does (minus
            # "network", see _CARGO_INFRA_MARKERS), replacing the old
            # private list that missed the dep-selection class.
            _sigs = " ".join(
                " ".join(_p.get(k, {}).get("sig") or [])
                for k in ("current", "replayed", "oracle"))
            if any(m in _sigs for m in _CARGO_INFRA_MARKERS):
                # cargo download/manifest/cache infrastructure (the
                # smoke's tokio catch: a corrupted registry entry) —
                # never an era signal; era_dead's strict class cannot
                # fire on it either
                rec["class"] = "cargo_infra"
            else:
                rec["class"] = "mixed_failures"
        else:
            rec["class"] = "mixed_failures"
        if _ERA_PRESCREEN:
            _screen = _era_header_screen(repo, case, _probe)
            if _screen and _screen.get("era_header_dead"):
                rec["class"] = "era_header_dead"
                rec["screen"] = {
                    k: v for k, v in _screen.items()
                    if isinstance(v, (str, int, float, bool))}
                try:
                    _era_memo_store(case.id, {
                        "spec_sha": _era_spec_sha(case),
                        "flags_fp": _ERA_FLAGS_FINGERPRINT,
                        "screen": _screen,
                    })
                except Exception:  # noqa: BLE001 — cache is best-effort
                    pass
        return rec
    finally:
        if _prev_net is None:
            os.environ.pop("CARGO_NET_OFFLINE", None)
        else:
            os.environ["CARGO_NET_OFFLINE"] = _prev_net
        if _prev_rustflags is None:
            os.environ.pop("RUSTFLAGS", None)
        else:
            os.environ["RUSTFLAGS"] = _prev_rustflags
        _shutil.rmtree(td, ignore_errors=True)
        _CLASSIFY_LIVE.discard(td)


#: R50-EXPERIMENT IC-C: the gcc error-location grammar — a location line
#: is `path:line:col: error:` with the path RELATIVE for in-tree sources
#: (gcc runs from the build dir) and ABSOLUTE for system/toolchain
#: headers. Vendored in-tree roots are tree code but never first-party
#: API surface; the first-party class excludes them (conservative).
_CC_LOCATION_ERROR_RE = re.compile(
    r"^\s*(\S+?):\d+:\d+:\s*(?:fatal\s+)?error:")
_CC_VENDORED_ROOTS = ("third_party/", "vendor/", "deps/", "ext/")


def _cc_first_party_errors(output: str) -> bool:
    """R50-EXPERIMENT IC-A: True when at least one gcc error location
    names an IN-TREE, non-vendored path — the tree's own first-party
    code failed to compile. gcc prints tree sources relative to the
    invocation cwd (``../../../src/parser/parser.cpp``) and out-of-tree
    headers absolute (``/usr/include/...``); the leading ``../`` walk is
    stripped before the root check. 0122's oracle leg carries exactly
    this shape (a relative ``src/parser/parser.cpp:283:40`` error) —
    first-party by construction, the tree's own defect."""
    for ln in (output or "").splitlines():
        m = _CC_LOCATION_ERROR_RE.match(ln)
        if not m:
            continue
        path = re.sub(r"^(?:\.\./|\./)+", "", m.group(1))
        if (path and not path.startswith("/")
                and not path.startswith(_CC_VENDORED_ROOTS)):
            return True
    return False


def _cc_first_party_audit(output: str, limit: int = 6) -> dict:
    """TRIAL-R101-b: WHY ``_cc_first_party_errors`` decided what it did.

    The boolean is the oracle-dead arm's one declining input, and on
    php-0224 (and php-0236: the same zend_vm_opcodes.h key) it read
    False on a tree whose oracle, current, AND replayed legs fail
    identically — yet only the basename error KEYS were recorded, so
    the raw gcc lines the guard actually judged were unrecoverable.
    Three candidate fixes for that arm were each falsified by the
    absence of this evidence (one would have reclassified a PASS row
    as infrastructure and skipped its session).

    This records the DECISION'S INPUTS, never changes it: the location
    lines the guard matched, each with the normalized path and the
    guard's verdict, plus the lines that carry an ``error:`` yet match
    no location grammar (a key without a location is exactly the
    key-matched / guard-declined split 0224 shows). Bounded; advisory."""
    rows: list[dict] = []
    unlocated: list[str] = []
    for ln in (output or "").splitlines():
        if "error" not in ln:
            continue
        m = _CC_LOCATION_ERROR_RE.match(ln)
        if not m:
            if len(unlocated) < limit:
                unlocated.append(ln.strip()[:160])
            continue
        if len(rows) >= limit:
            continue
        path = re.sub(r"^(?:\.\./|\./)+", "", m.group(1))
        if not path:
            verdict = "declined:empty_path"
        elif path.startswith("/"):
            verdict = "declined:absolute_path"
        elif path.startswith(_CC_VENDORED_ROOTS):
            verdict = "declined:vendored_root"
        else:
            verdict = "first_party"
        rows.append({"raw": ln.strip()[:160], "path": path[:120],
                     "verdict": verdict})
    return {"locations": rows, "error_lines_without_location": unlocated}


def _cargo_dep_source_errors(output: str, language: str = "rust") -> bool:
    """S29-118: True when EVERY error location in the gate output is
    OUT-OF-TREE — cargo prints workspace members relative to the
    invocation root (the materialized repo) and everything else
    absolute, so an all-absolute location set means the tree's own code
    was never compiled. Covers the registry/git-checkout class
    (rustc-serialize 0.3.18, nix 0.4.2 — tikv-0013's era lock pins
    2015-2016 crates modern rustc rejects) AND the std-source notes the
    dependency macros cite (tikv-0022's rustup toolchain locations):
    content-independent BY CONSTRUCTION, and the two-judge machinery
    (rust_gate_suspect -> rust-analyzer) is the designed handler —
    delta-2 proved such rows PASS. No `-->` locations at all reads
    False (conservative: era-dead stays possible).

    R50-EXPERIMENT IC-C: the ``-->`` grammar is RUST'S — gcc never
    emits it, so the unconditional read made EVERY failing C-family
    probe triple dep_errors=True (the no-locations flip), permanently
    vetoing the strict class for c/cpp/c++ gates (it could only ever
    fire for rust; 0122's row carries the mislabel). The C-family leg
    uses gcc's own grammar: ``path:line:col: error:`` — relative paths
    are in-tree (the tree's own code compiled and failed → False),
    all-absolute means only system/vendored headers were reached
    (True), and no locations at all keeps the S29-132 doctrine (a
    non-compilation failure never compiled tree code → True)."""
    if language in ("c", "cpp", "c++"):
        locs = [m.group(1)
                for ln in (output or "").splitlines()
                if (m := _CC_LOCATION_ERROR_RE.match(ln))]
        if not locs:
            return True
        return all(p.startswith("/") for p in locs)
    locs = [ln.split("-->", 1)[1].strip()
            for ln in (output or "").splitlines() if "-->" in ln]
    if not locs:
        # S29-132: a rust output with error lines but NO locations is a
        # non-compilation failure (manifest/lock parse, git, driver) —
        # rustc always locates tree-side errors, so no locations means
        # the tree's own code was never compiled either. The empty-sig
        # probes cannot reach the strict class (it requires non-empty
        # sigs), so this default flip is safe.
        return True
    return all(ln.startswith("/") for ln in locs)


def _rust_gate_command(case: "Case") -> str:
    """The command the harness's own Rust gates run in a case's tree.

    The family's registered gate (``cargo_check_command``): its suite under
    ``cargo check``, the same environment and the same targets, at the
    harness's build parallelism. A bare ``cargo check`` only where the family
    registers none. The toolchain-era probe, the oracle probe, the pristine
    baseline and the shipped text's build state all run this one command, so
    each says of a tree what the registered suite would say of it.
    """
    return clamp_build_jobs(cargo_check_command(case.dataset)) or "cargo check"


def _toolchain_era_probe(repo: Path, case: "Case", *, has_crate: bool) -> dict | None:
    """Sprint-20 S20.2: compile both pristine sides + the oracle in the
    materialized worktree BEFORE the resolution pipeline runs.

    tokio-0109 lesson: when historical code (both sides AND the oracle)
    doesn't compile under the eval's newer toolchain, the case is
    un-passable — the full majority-of-3 pipeline can only ever produce
    an honest escalate, at full budget cost. Classification is strict:
    all three texts fail the REAL gate command, the failures carry real
    compile errors, and the two sides' normalized error signatures are
    IDENTICAL (era-intrinsic, not content-dependent). Anything less
    returns toolchain_dead=False and the case runs normally.

    Returns a probe dict (cached per case id across majority repeats —
    the pristine sides and the oracle don't change between runs) or
    None when no usable in-crate gate exists: python (no era class),
    rust without a crate (standalone rustc on one file fails on
    ``use crate::`` paths for era-independent reasons — not evidence),
    or a degraded/absent C gate command.
    """
    if case.language == "python":
        return None
    if case.language == "rust" and not has_crate:
        return None
    if case.language == "rust":
        gate = _rust_gate_command(case)
    else:
        gate = clamp_build_jobs(
            _DETECTED_BUILD_CMD.get(case.id)
            or C_BUILD_COMMANDS.get(case.dataset, ""))
    if not gate or gate == "true":
        return None
    # R34-F2: a prepare phase that loop-killed (the S30-240 configure
    # re-exec class) left the tree's gate unprobeable BY CONSTRUCTION —
    # re-running it can only re-enter the same loop. Skip to the
    # degraded session (which owns the case from there); the skip is
    # recorded for the census.
    _prep_diag = _PREPARE_DIAG.get(case.id) or {}
    if _prep_diag.get("timed_out") or _prep_diag.get("loop_killed"):
        return {"skipped": "prepare_loop_killed",
                "prepare_rc": _prep_diag.get("rc")}
    target = repo / case.path
    if not target.exists():
        return None
    saved = target.read_bytes()
    probes: dict[str, dict] = {}
    _probe_t0 = time.time()
    try:
        for name, text in (("current", case.current),
                           ("replayed", case.replayed),
                           ("oracle", case.expected_resolved)):
            target.write_text(text, encoding="utf-8")
            if time.time() - _probe_t0 > _TOOLCHAIN_PROBE_PHASE_WALL:
                probes[name] = {
                    "rc": None, "sig": [], "dep_errors": False,
                    "error": "probe phase wall exceeded",
                }
                continue
            try:
                proc = _run_shell_tree(gate, cwd=str(repo),
                                       timeout=_TOOLCHAIN_PROBE_RUN_WALL)
                out = (proc.stderr or "") + (proc.stdout or "")
                probes[name] = {
                    "rc": proc.returncode,
                    "sig": _compile_error_signature(out, case.language, conflict_path=case.path),
                    "dep_errors": _cargo_dep_source_errors(
                        out, case.language),
                }
                if case.language in ("c", "cpp", "c++"):
                    # R50-EXPERIMENT IC-A: the all-file error keys (the
                    # sig keeps only the conflict file's — a sibling
                    # failure reads sig=[]) and, for the oracle leg, the
                    # first-party location class. The oracle-dead arm's
                    # inputs, captured at the leg's own output.
                    # RR45-11/15 (RF-920, the cut-consumer sweep): the
                    # FULL key set is computed ONCE — the [:60] cut was
                    # display in its old life but now feeds TWO PROOFS
                    # (the oracle-dead containment and, via the errors
                    # alias, _oracle_exempt_pairs' calibration
                    # exemption list): >60 distinct keys with divergence
                    # past the sorted boundary misrouted rows to
                    # INFRA_LOST (probed with real gcc keys — 70 keys,
                    # the 10 oracle-only past the cut: containment True
                    # under the cut, False on the full set) and dropped
                    # oracle-only tail keys from the exemption list (a
                    # lost repair, one consumer further). Display-only
                    # consumers apply their own bound.
                    probes[name]["cc_keys"] = _cc_error_keys(out)
                    if name == "oracle" and proc.returncode != 0:
                        probes[name]["errors"] = probes[name]["cc_keys"]
                        probes[name]["first_party"] = (
                            _cc_first_party_errors(out))
                        # TRIAL-R101-b: the decision's inputs ride the
                        # row (advisory — the boolean above is unchanged).
                        probes[name]["first_party_audit"] = (
                            _cc_first_party_audit(out))
            except Exception as exc:  # noqa: BLE001 — probe is best-effort
                probes[name] = {
                    "rc": None, "sig": [], "dep_errors": False,
                    "error": f"{type(exc).__name__}: {str(exc)[:120]}",
                }
    finally:
        target.write_bytes(saved)  # restore the conflicted content exactly
    # Sprint-24 cycle-G: the conditional-omission case. A full-tree gate
    # can pass rc=0 for all three texts while the CONFLICT FILE's target is
    # conditionally omitted from the build — sqlite's configure drops the
    # tcl extension when tcl.h is absent, so `make -j12` "builds the oracle"
    # without ever compiling tclsqlite.c (sqlite-0040: oracle probe rc 0
    # while every resolution-time `make tclsqlite.lo` died on tcl.h). Probe
    # the conflict file's own object target with the oracle text in place:
    # when it fails (and the rule exists), the file-level gate can never
    # validate ANY resolution — toolchain-dead for the conflict file.
    target_probe = None
    _target_sigs: dict[str, list[str]] = {}
    if (case.language in ("c", "cpp", "c++")
            and probes and all(p["rc"] == 0 for p in probes.values())):
        stem = Path(case.path).stem
        # The object's gate is the one the resolver's file gate runs: the
        # registered per-file build where the family has one, every variable
        # of its registered build included (_c_builds' own narrowing). A
        # bare `make x.o` is tried, both suffixes, only where none is
        # registered: on its own it built the allocator of a 2011 tree that
        # the registered command opts out of (redis-0033).
        from capybase.verification import _template_build_command
        _object_gate = _template_build_command(
            _C_BUILD_TARGETS.get(case.dataset, ""), case.path) or ""
        try:
            for cmd in ((_object_gate,) if _object_gate
                        else (f"make {stem}.lo", f"make {stem}.o")):
                # RR28-19: the target-probe loop rides the SAME phase
                # clock the main loop enforces — it runs only after all
                # three main probes passed, but unbounded in aggregate
                # (~3 sides x the run wall, up to two suffixes) it could
                # burn ~3600s past the budget the census assumes.
                if time.time() - _probe_t0 > _TOOLCHAIN_PROBE_PHASE_WALL:
                    target_probe = {
                        "rc": None, "error": "probe phase wall exceeded",
                    }
                    break
                _suffix_ok = True
                for name, text in (
                        ("oracle", case.expected_resolved),
                        ("current", case.current),
                        ("replayed", case.replayed)):
                    target.write_text(text, encoding="utf-8")
                    tp = _run_shell_tree(cmd, cwd=str(repo),
                                         timeout=_TOOLCHAIN_PROBE_RUN_WALL)
                    out = (tp.stderr or "") + (tp.stdout or "")
                    if "No rule to make target" in out:
                        _suffix_ok = False
                        break  # wrong suffix — try the other
                    _target_sigs[name] = _compile_error_signature(
                        out, case.language,
                        conflict_path=case.path)[:5]
                if _suffix_ok:
                    target_probe = {
                        "cmd": cmd,
                        "rc": 0 if not _target_sigs.get("oracle") else 2,
                        "sig": _target_sigs.get("oracle", [])[:3],
                        "sides_sig": _target_sigs.get("current", [])[:3],
                    }
                    break
        except Exception:  # noqa: BLE001 — probe is best-effort
            target_probe = None
        finally:
            target.write_bytes(saved)
    # Mixed-signature semantics (sprint-21 S21.1): the 8 "environmentally
    # purged" cases re-ran and re-classified era-dead legitimately — their
    # probes carried environmental lines AND genuine era compile errors.
    # Declining on ANY environmental line over-triggers (false-negative
    # corrections); decline only when EVERY signature line is
    # environmental (a pure environment failure has no content signal).
    _env_lines = sum(
        1 for p in probes.values() for s in (p.get("sig") or [])
        if any(pat in s for pat in _PROBE_ENVIRONMENTAL_PATTERNS))
    _total_lines = sum(
        len(p.get("sig") or []) for p in probes.values())
    _environmental = _total_lines > 0 and _env_lines == _total_lines
    dead = (
        probes["current"]["rc"] not in (0, None)
        and probes["replayed"]["rc"] not in (0, None)
        and probes["oracle"]["rc"] not in (0, None)
        and bool(probes["current"]["sig"])
        and probes["current"]["sig"] == probes["replayed"]["sig"]
        and not _environmental
        # S29-118: the dependency-era guard — when every error location
        # in every probe is a cargo dependency source, the gate never
        # compiled the tree's own code, so "identical errors" carries no
        # content signal and the strict class would steal rows the
        # two-judge machinery resolves (tikv-0013: delta-2 PASS, while
        # its era lock's rustc-serialize/nix/getopts die under modern
        # rustc before the conflict file is reached).
        and not all(p.get("dep_errors") for p in probes.values())
    )
    # Conditional-omission dead: full gate green everywhere, but the
    # oracle's own conflict-file target fails — the pass-criterion file is
    # not in the build the gate measures.
    if (not dead and target_probe is not None
            and target_probe["rc"] not in (0, None)):
        # Template-file guard (sqlite-0039 lesson): a conflict file that
        # fails its target with "expected expression before '%'" is a
        # GENERATOR TEMPLATE (lemon's lempar.c) — never compiled directly
        # by the real build (the full gate proved rc 0). The target rule
        # exists but is not on the default build path; classifying it
        # toolchain-dead steals a passable case. Computed over ALL three
        # target signatures — the equivalence block below needs the same
        # guard: 0039's template errors are identical across sides, which
        # re-flagged it dead through THAT path in the s26 pool.
        _template_sig = any(
            "before '%' token" in s or 'before ‘%’' in s
            for _sigs in _target_sigs.values()
            for s in (_sigs or [])
        ) or any(
            "before '%' token" in s or 'before ‘%’' in s
            for s in (target_probe.get("sig") or [])
        )
        if not _template_sig:
            dead = True
    # Signature equivalence (sprint-25 item 2): when ALL THREE texts fail
    # the conflict-target build with IDENTICAL signatures, the errors are
    # era/content-intrinsic (redis-0049: the era code lives in the sides
    # and the oracle alike) — the resolver cannot distinguish its output
    # from the human resolution. Semantically honest: identical signatures
    # across all three is content evidence, not denominator trimming.
    # Template guard applies here too: a generator template's identical
    # '%'-token errors are not content evidence.
    _all3 = (_target_sigs.get("oracle") and _target_sigs.get("current")
             and _target_sigs.get("replayed"))
    if (not dead and _all3
            and not _template_sig
            and _target_sigs["oracle"] == _target_sigs["current"]
            and _target_sigs["current"] == _target_sigs["replayed"]):
        dead = True
    # R50-EXPERIMENT IC-A — THE ORACLE-DEAD ARM: all three texts fail
    # the gate AND the oracle's own all-file error keys are a SUBSET of
    # both sides' keys AND at least one oracle error location is
    # FIRST-PARTY (in-tree, non-vendored). The failure then exists
    # INDEPENDENT of the conflict file's content — no resolution can
    # pass the gate, the oracle included — and the row is
    # infrastructure, never a resolver ESCALATE (0122: the armed
    # pre-merge baseline faithfully carried a transiently-broken
    # upstream parent — parser.cpp on the new API, the header member
    # was the human MERGE's fixup, stripped by design — so all three
    # probe legs died at src/parser/parser.cpp:283 identically while
    # the sig (conflict-file-scoped) read empty and the strict class
    # declined). The subset form (not set equality) also catches the
    # composite shape — sibling failure shared by all three PLUS
    # per-leg conflict-file errors — while DECLINING when the oracle's
    # text changes the failure set (the content matters: a resolution
    # could still fix it — 0110's header-caller class keeps its
    # resolver row). An rc=None leg (probe wall) disarms the arm —
    # undecidable is not dead (0110's own probe shape).
    _o_keys = set(probes["oracle"].get("cc_keys") or [])
    tree_unbuildable = bool(
        case.language in ("c", "cpp", "c++")
        and _o_keys
        and all(probes[k]["rc"] not in (0, None)
                for k in ("current", "replayed", "oracle"))
        and _o_keys <= (set(probes["current"].get("cc_keys") or [])
                        & set(probes["replayed"].get("cc_keys") or []))
        and probes["oracle"].get("first_party"))
    return {"toolchain_dead": dead, "gate": gate, "probes": probes,
            # whether the gate is the family's registered one (a Rust case);
            # False is the bare check, which nothing verified for the family
            "gate_registered": (bool(cargo_check_command(case.dataset))
                                if case.language == "rust" else None),
            "environmental": _environmental,
            "conflict_target_probe": target_probe,
            "tree_unbuildable": tree_unbuildable,
            "unbuildable_keys": sorted(_o_keys)[:3]}


def _mark_toolchain_dead(res: "CaseResult", probe: dict, t0: float) -> "CaseResult":
    res.elapsed = time.time() - t0
    res.escalated = True
    res.toolchain_dead = True
    res.toolchain_probe = probe
    # the cargo command itself; what the tree's environment set before it
    # rides the probe's record
    _gate = str(probe.get('gate', '')).rsplit("; ", 1)[-1]
    res.reason = (
        "toolchain-era: both pristine sides and the oracle fail the gate "
        f"with identical compile errors ({_gate})"
    )
    return res


def _mark_tree_unbuildable(res: "CaseResult", probe: dict,
                           t0: float) -> "CaseResult":
    """R50-EXPERIMENT IC-A: the oracle-dead row — verdict ESCALATE +
    terminal_reason INFRA_LOST (the RR43-22 shape every infra-aware
    consumer keys on; never a verdict-as-terminal). The tree's own
    first-party code fails the gate under ALL THREE probe texts (the
    oracle included) with the same errors — the failure is independent
    of the conflict file, no resolution can pass, and the model was
    never consulted. The toolchain itself is FINE (toolchain_dead stays
    False — the ESCALATE_TOOLCHAIN verdict is a different class): what
    died is the tree, most typically the armed pre-merge baseline
    faithfully carrying a transiently-broken upstream parent whose
    human-merge fixup the S30-233 baseline strips by design."""
    res.elapsed = time.time() - t0
    res.escalated = True
    res.terminal_reason = "INFRA_LOST"
    res.toolchain_probe = probe
    keys = "; ".join(probe.get("unbuildable_keys") or []) or "n/a"
    res.reason = (
        "tree unbuildable by construction: all three probe texts (both "
        "sides and the oracle) fail the gate with the same first-party "
        f"compile errors ({keys} at {probe.get('gate', '')}) — the "
        "tree's own code fails independent of the conflict file; the "
        "resolver was never consulted (R50-EXPERIMENT IC-A)")
    return res


#: S28-254.3/S28-243.2 (queue item 6): the gcc error shapes that name a
#: symbol the conflict file's TU needs. Mirrors the S28-245 side-note set.
_ERA_SYMBOL_PATTERNS = (
    re.compile(r"no member named\s+'?([A-Za-z_]\w*)"),
    re.compile(r"no matching function for call to\s+'([\w:]+)"),
    re.compile(r"no declaration matches\s+'?([\w:]+)"),
    re.compile(r"'([A-Za-z_]\w*)' does not name a type"),
    re.compile(r"unknown type name\s+'([A-Za-z_]\w*)"),
    re.compile(r"use of undeclared identifier\s+'([A-Za-z_]\w*)"),
)


def _tree_defines_symbol(repo: Path, symbol: str) -> bool:
    """True when ``symbol`` appears anywhere in the materialized tree
    (fixed-string git grep — presence anywhere counts, so a miss is a
    real miss; conservative against the S28-243.2 macro/default
    false-positive risk)."""
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), "grep", "-I", "-l", "-F", symbol,
             "--", ".",],
            capture_output=True, text=True, timeout=60)
        return bool((out.stdout or "").strip())
    except Exception:  # noqa: BLE001 — the grep is best-effort
        return True  # inconclusive counts as present (never a false GU)


#: S28-268: the era memo — persisted per-case era classifications so a
#: relaunched trial classifies at setup without re-running the probe builds.
#: Keyed (case_id) with a spec content hash + the armed-flag fingerprint for
#: validity. Since 2026-11-25 the memo is the TRIAL's own: main points it
#: beside the trial's results file. It used to be one file in the home
#: directory shared by every run, so a later trial classified a case from an
#: earlier trial's record and never ran its probe or its session. A new trial
#: starts with no memo and probes every case itself. None outside main: no
#: memo is read or written.
_ERA_MEMO_PATH: "Path | None" = None
_ERA_NO_MEMBER_RE = re.compile(r"no member named\s+[‘']?([A-Za-z_]\w*)")
_ERA_NO_DECL_RE = re.compile(
    r"no declaration matches\s+[‘']?[\w:<> ]*?([A-Za-z_]\w*)\s*\(")
_ERA_FLAGS_FINGERPRINT = "|".join(sorted(
    # S30-186: the constant semantics component — the screen now
    # requires the ORACLE-COMPILE leg (the probe's oracle rc must
    # genuinely fail). Every memo entry stored under the older
    # spelling-only semantics (the 14 false kills, S30-185) stops
    # matching and re-judges on next contact.
    ["s30-186-oracle-leg"] +
    [name for name, env in (("ERA_PRESCREEN", "CAPYBASE_ERA_PRESCREEN"),
                            ("SHIP_GATE_PROBE", "CAPYBASE_SHIP_GATE_PROBE"),
                            ("TERMINAL_ARMS", "CAPYBASE_TERMINAL_ARMS"),
                            ("TREE_ABSENT_DELETION",
                             "CAPYBASE_TREE_ABSENT_DELETION"),
                            ("ANTI_REROLL", "CAPYBASE_ANTI_REROLL"))
     if os.environ.get(env, "") == "1"]))


def _era_spec_sha(case: "Case") -> str:
    import hashlib as _hl
    return _hl.sha1(
        ((case.current or "") + "\x00" + (case.replayed or "") + "\x00"
         + (case.expected_resolved or "")).encode("utf-8", "replace")
    ).hexdigest()[:16]


def _era_memo_load() -> dict:
    if _ERA_MEMO_PATH is None:
        return {}
    try:
        return json.loads(_ERA_MEMO_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — a missing/corrupt memo is a miss
        return {}


def _era_memo_store(case_id: str, entry: dict) -> None:
    if _ERA_MEMO_PATH is None:
        return
    memo = _era_memo_load()
    memo[case_id] = entry
    try:
        _ERA_MEMO_PATH.parent.mkdir(parents=True, exist_ok=True)
        _ERA_MEMO_PATH.write_text(json.dumps(memo, indent=1),
                                  encoding="utf-8")
    except Exception:  # noqa: BLE001 — the memo is best-effort
        pass


def _era_side_symbols(probe: dict) -> list[str]:
    """The member symbols the probe's SIDE builds named (the era
    screen's extraction, hoisted for the memo's subset check)."""
    probes = probe.get("probes") or {}
    syms: list[str] = []
    for side in ("current", "replayed"):
        for ln in (probes.get(side) or {}).get("sig") or []:
            m = _ERA_NO_MEMBER_RE.search(ln or "") or _ERA_NO_DECL_RE.search(ln or "")
            if m:
                sym = m.group(1).split("::")[-1]
                if len(sym) >= 4 and sym not in syms:
                    syms.append(sym)
    return syms


def _era_header_screen(repo: Path, case: "Case",
                       probe: dict) -> dict | None:
    """S28-243.2 (queue item 6): the era-header pre-screen.

    The toolchain probe already built BOTH pristine sides AND the
    oracle, and holds their failures. Extract the symbols the side
    errors name; the API-drift evidence (a symbol the oracle's text
    uses or calls) is a DIAGNOSTIC — the DECISION (S30-186) requires
    the oracle leg to have GENUINELY failed to compile the oracle text
    in this tree (rc not 0/None, not an exception leg, not dep errors,
    not environmental). The spelling-only rule (S28-261 v2) was a
    false-kill machine: it inferred oracle death from a side-probe
    error naming X plus the oracle calling X( — but the side's error
    proves invalidity in the SIDE'S broken context, never the oracle's
    (S30-185: all three "era-death" GU rows across rounds 18-20 had
    oracles that compile rc=0 in their own trees; 14 memo kills, some
    on symbols as common as `insert`/`resize`). Returns the screen
    dict or None when nothing is decidable."""
    if not probe or probe.get("toolchain_dead"):
        return None
    probes = probe.get("probes") or {}
    # S30-186: THE ORACLE-COMPILE LEG (the user's conjunction — the
    # drift evidence alone never kills; the oracle compile must fail).
    _o = probes.get("oracle") or {}
    oracle_failed = (
        _o.get("rc") not in (0, None)
        and not _o.get("dep_errors")
        and "error" not in _o
        and not probe.get("environmental"))
    symbols: list[str] = []
    oracle_repeats: list[str] = []
    _no_member = re.compile(r"no member named\s+[‘']?([A-Za-z_]\w*)")
    _no_decl = re.compile(
        r"no declaration matches\s+[‘']?[\w:<> ]*?([A-Za-z_]\w*)\s*\(")
    oracle_text = case.expected_resolved or ""
    for side in ("current", "replayed"):
        for ln in (probes.get(side) or {}).get("sig") or []:
            ln = ln or ""
            m = _no_member.search(ln) or _no_decl.search(ln)
            if not m:
                continue
            sym = m.group(1).split("::")[-1]
            if len(sym) < 4:
                continue
            if sym not in symbols:
                symbols.append(sym)
            # S28-261: the v2 discriminator's DRIFT EVIDENCE — a
            # side-probe error names the symbol and the oracle's text
            # calls it. S30-186 demoted this to a diagnostic: the
            # 0113/0137/0039 oracles all COMPILED (the census
            # validated selectivity, never soundness).
            if (sym not in oracle_repeats
                    and re.search(rf"[.>\-]{{1,2}}{sym}\s*\(", oracle_text)):
                oracle_repeats.append(sym)
    missing = [s for s in symbols[:8]
               if not _tree_defines_symbol(repo, s)]
    oracle_uses = [s for s in missing
                   if s in oracle_text]
    return {"era_header_dead": bool((oracle_uses or oracle_repeats)
                                    and oracle_failed),
            "missing_symbols": missing,
            "oracle_uses_missing": oracle_uses,
            "oracle_repeats_invalid": oracle_repeats,
            "oracle_probe_rc": _o.get("rc")}


def _mark_era_header_dead(res: "CaseResult", screen: dict,
                          t0: float) -> "CaseResult":
    """S28-243.2's GU door: the case is era-mismatched at the conflict
    file BEFORE any model budget — an unpassable case is not a resolver
    outcome (the toolchain-probe doctrine). S30-186: the door now
    requires the ORACLE-COMPILE leg — the reason states the oracle's
    actual probe rc so the evidence chain (compile, not spelling) is
    what a future reader sees."""
    res.elapsed = time.time() - t0
    res.escalated = True
    res.era_header_dead = True
    _uses = screen.get("oracle_uses_missing") or []
    _repeats = screen.get("oracle_repeats_invalid") or []
    _orc = screen.get("oracle_probe_rc")
    _leg = ("the oracle text FAILS the same compile "
            f"(probe rc={_orc})" if _orc is not None
            else "the oracle leg did not compile cleanly")
    res.reason = (
        "era-header pre-screen: conflict-file APIs absent from the tree "
        f"({', '.join(_uses)}) — the oracle itself references them; "
        f"invalid uses the oracle repeats ({', '.join(_repeats)}); "
        f"{_leg}; no in-file resolution can pass this gate (S28-243.2, "
        "S30-186)"
    ) if _uses else (
        "era-header pre-screen: the oracle repeats API uses the compiler "
        f"proved invalid on the sides ({', '.join(_repeats)}); {_leg}; "
        "no in-file resolution can pass this gate (S28-243.2, S30-186)"
    )
    return res


def _api_drift_probe(
    clone: Path, merge_sha: str, path: str,
    expected_current: str, expected_replayed: str,
    escalated_reason: str,
) -> str | None:
    """S28-110: is the escalation cross-revision API drift?

    S28-95's validated 2-grep probe: for member references in the
    escalation reason (the build errors name the undeclared identifiers /
    missing members), count tree-wide occurrences in each merge parent.
    A member present in the REPLAYED tree and absent from the CURRENT
    tree is drift — the fragment called the API as the replayed side's
    headers define it, and the gate compiles against current's. Returns
    the evidence string ("member X: current 0 / replayed N hits") or
    None (no drift shape, or the greps are inconclusive).
    """
    try:
        parents = subprocess.run(
            ["git", "-C", str(clone), "rev-parse",
             f"{merge_sha}^1", f"{merge_sha}^2"],
            capture_output=True, text=True, check=True,
        ).stdout.split()
    except Exception:
        return None
    if len(parents) != 2:
        return None
    # identify which parent carries the current side's version of the file
    try:
        cur_blob = subprocess.run(
            ["git", "-C", str(clone), "show", f"{parents[0]}:{path}"],
            capture_output=True, text=True, check=True).stdout
        cur_parent, rep_parent = parents[0], parents[1]
        if cur_blob != expected_current:
            cur_parent, rep_parent = parents[1], parents[0]
    except Exception:
        return None

    members: list[str] = []
    for m in re.finditer(
            r"[‘\']([A-Za-z_]\w*)[’\'] was not declared", escalated_reason):
        if m.group(1) not in members:
            members.append(m.group(1))
    if not members:
        return None
    for member in members[:2]:
        counts = []
        for parent in (cur_parent, rep_parent):
            r = subprocess.run(
                ["git", "-C", str(clone), "grep", member, parent],
                capture_output=True, text=True)
            counts.append(len(r.stdout.splitlines()))
        if counts[0] == 0 and counts[1] > 0:
            return (f"member {member!r}: 0 occurrences in the current tree, "
                    f"{counts[1]} in the replayed tree — cross-revision API "
                    f"drift; the correct merge must carry the API-defining "
                    f"changes")
        if counts[1] == 0 and counts[0] > 0:
            return (f"member {member!r}: present only in the current tree "
                    f"({counts[0]} hits) — reverse drift")
    return None


def _oracle_include_roots(repo: Path, case: "Case") -> list[str]:
    """S28-192(b): the standalone probe's include paths — repo + the
    file's dir (the S28-105 baseline) plus the tree's REAL roots: the
    conventional include dirs that exist on disk, and any -I flags in
    the adaptively-detected build command."""
    roots = [str(repo), str((repo / case.path).parent)]
    for sub in ("src/include", "include", "src"):
        cand = repo / sub
        if cand.is_dir():
            roots.append(str(cand))
    for m in re.finditer(r"-I\s*(\S+)",
                         _DETECTED_BUILD_CMD.get(case.id, "")):
        roots.append(m.group(1))
    return roots


#: FU-PH15-2: per-case cause stamp for the oracle probe's False —
#: "side_shared" when a pristine side reproduces the oracle's errors
#: (the probe measured the tree; oracle_builds reads None) vs "" (a
#: genuine content rejection — the honest GU discriminator). The row
#: carries it for the census.
_ORACLE_PROBE_CAUSE: dict = {}


def _normalize_gate_error_lines(diag: str) -> set:
    """FU-PH15-2: a gate diag's error lines with locations stripped.

    The same semantic error lands on different line numbers for
    different texts of the same file, so cause comparison keys on
    ``file: error: message``.
    """
    return {
        re.sub(r":\d+:\d+: ", ": ", ln).strip()
        for ln in (diag or "").splitlines()
        if " error:" in ln or ln.startswith("error:")
    }


def _oracle_probe_cause(repo: Path, case: Case, target: Path,
                        oracle_diag: str,
                        saved: "bytes | None") -> "bool | None":
    """FU-PH15-2: is the oracle probe's targeted-build failure
    CONTENT-caused?

    sqlite-0117: our runner build failed on real merge-defect errors
    (the dropped both-sides lines: 'iMeta' undeclared...) while the
    oracle's targeted failure was the tree's own era class — the
    pristine REPLAYED side fails the same targeted build the same way
    (the preupdate-hook members the era's headers never grew). The
    outcome-level False equated the two and the 0.95 GU door
    reclassified a genuine content rejection as a sandbox artifact.
    Rebuild both pristine sides through the same targeted command: when
    every error line the oracle probe produced also appears for a side,
    the probe measured the environment, not the resolution — None
    (undecidable) and the GU doors close. Any oracle-specific error —
    or an undecidable side leg — keeps False (today's verdict). The
    comparison is bounded to each leg's first six recorded error lines
    (_LAST_C_BUILD_DIAG's cap); the stash is popped before each side
    leg so a PASSING side contributes nothing stale.
    """
    oracle_errs = _normalize_gate_error_lines(oracle_diag)
    if not oracle_errs:
        return False  # nothing recorded — conservative: today's verdict
    side_errs: set = set()
    try:
        for text in (case.current, case.replayed):
            target.write_text(text, encoding="utf-8")
            _LAST_C_BUILD_DIAG.pop(case.id, None)
            try:
                _c_builds(repo, case, timeout_s=None)
            except Exception:  # noqa: BLE001 — a side leg that could not
                # run (a fresh timeout included — the S28-192(c) memo
                # now owns the case) proves nothing; keep False.
                return False
            side_errs |= _normalize_gate_error_lines(
                _LAST_C_BUILD_DIAG.get(case.id) or "")
    finally:
        if saved is not None:
            target.write_bytes(saved)
        # the stash ends holding the ORACLE leg's lines again (the side
        # loop overwrote it) — the census diag must be the probe's own.
        if oracle_diag:
            _LAST_C_BUILD_DIAG[case.id] = oracle_diag
    if oracle_errs <= side_errs:
        _ORACLE_PROBE_CAUSE[case.id] = "side_shared"
        return None
    return False


def _oracle_builds(repo: Path, case: Case, crate_source: Path | None,
                   runner_build_passed: bool | None = None) -> bool | None:
    """S28-191(1): per-case memo around the probe — repeats read the
    cache (the oracle text is iteration-invariant; the toolchain-probe
    precedent). ``runner_build_passed`` feeds S28-241.2's cap choice."""
    if case.id in _ORACLE_PROBE_CACHE:
        return _ORACLE_PROBE_CACHE[case.id]
    result = _oracle_builds_uncached(repo, case, crate_source,
                                     runner_build_passed=runner_build_passed)
    _ORACLE_PROBE_CACHE[case.id] = result
    return result


def _oracle_builds_uncached(repo: Path, case: Case, crate_source: Path | None,
                            runner_build_passed: bool | None = None) -> bool | None:
    """Does the ORACLE (expected_resolved) pass the same gate the merge faced?

    Writes expected_resolved into the materialized tree and runs the gate the
    resolver itself faced: the C/C++ tree build for c/cpp cases, the cargo
    new-error delta (vs the one-side-blanked baseline — the orchestrator's own
    baseline construction) for rust-with-crate cases. Returns None when no
    gate applies or the probe is undecidable. Used by the GATE_UNAVAILABLE
    classification: a sim >= 0.95 merge the gate rejected is a sandbox
    artifact, not a resolver failure, when the human resolution fails the
    same gate.

    S28-241.2 (queue item 8): the probe's build cap is 300s only when the
    RUNNER build passed (the tree demonstrably builds; the oracle probe
    gets the full envelope); otherwise 120s — an na outcome is
    undecidable at any cap, and the trial's 7 x 300s na-burns all sat on
    content-failed trees (1.5-5s runner failures), so 120s carries the
    same information at 40% of the wall.
    """
    target = repo / case.path
    saved = target.read_bytes() if target.exists() else None
    try:
        target.write_text(case.expected_resolved)
        if case.language in ("c", "cpp", "c++"):
            # S28-191(2)/S28-192(c): a runner build that TIMED OUT marks
            # this cold tree's gate undecidable — the same command on the
            # oracle text cannot finish either (pilot4: 300.0s ×3), and
            # a build that never completes cannot discriminate content.
            # Skip the second cold burn AND refuse the standalone route
            # (designed for ABSENT gates, not unfinished ones).
            if case.id in _C_BUILD_TIMED_OUT:
                return None
            _full = _c_builds(
                repo, case,
                timeout_s=None)
            if _full is False:
                # FU-PH15-2: an oracle-False probe is GU evidence only
                # when the failure is CONTENT-caused. The decisive
                # build's own error lines ride _LAST_C_BUILD_DIAG
                # (populated by this very call).
                return _oracle_probe_cause(
                    repo, case, target,
                    _LAST_C_BUILD_DIAG.get(case.id) or "",
                    saved)
            if _full is None:
                # S28-105 (the D10 extension): the tree gate is DEGRADED
                # ("true" — no prepare/build entry, S28-78's honest
                # degrade), so the resolver's whole-file verdicts came from
                # the STANDALONE SYNTAX FALLBACK. Probe the oracle through
                # the SAME check, mirroring the verifier's own invocation.
                # S28-192(b): the probe runs with the tree's REAL include
                # roots — with them, a failure is the environment's true
                # state (the php arginfo band's generated headers are
                # ABSENT, not misplaced), and False is the sound
                # discriminator S28-199 dispositioned. S28-192(a)'s
                # missing-include→None rule is deliberately NOT applied
                # here: the unsound population (timeout-routed probes) is
                # handled above by the S28-192(c) split, and applying (a)
                # to the degraded route would strip the sound php band of
                # its honest GU (the D10 pin caught exactly that).
                from capybase.verification import _compile_ccs
                _cpp = case.language in ("cpp", "c++")
                _ok, _ = _compile_ccs(
                    case.expected_resolved,
                    cc_path="g++" if _cpp else "gcc",
                    std="c++17" if _cpp else "c11",
                    suffix=".cpp" if _cpp else ".c",
                    include_paths=_oracle_include_roots(repo, case),
                )
                return bool(_ok)
            # S30-163b: the D10 doctrine now holds by construction — the
            # decisive gate above IS the gate the resolver faced (the
            # targeted per-file build for _C_BUILD_TARGETS datasets via
            # _c_builds' narrowing; the full build only for template-less
            # datasets, matching their sessions). The old second targeted
            # step here ran only AFTER a full-build pass and could never
            # rescue a full-tree False (redis-0032: the oracle's TU
            # compiles clean while jemalloc-era noise failed the full
            # build — the GU rescue misfed on a content defect).
            #
            # R50-EXPERIMENT IC-B: an EXCUSED pass is not evidence the
            # tree builds. _c_builds's sibling_only excuse (all error
            # lines name files other than the conflict file → "the merge
            # compiled fine; the failure is pre-existing infrastructure")
            # is right for SCORING a candidate, but read as oracle_builds
            # it HIDES tree-level unbuildability: 0122's oracle probe
            # "passed" in 2.2s through the excuse (the build died at
            # src/parser/parser.cpp on every text) while the toolchain
            # probe's raw rc=2 triple said the opposite — the row read
            # oracle_builds=True and every GATE_UNAVAILABLE door closed.
            # The honest value is None (undecidable — this probe's gate
            # never compiled the tree clean) with the cause stamped; a
            # GENUINE rc-0 pass clears the excuse marker (the "absent
            # after an rc-0 build" law) and still reads True (0110's
            # 805s real pass keeps its oracle_builds=True and its
            # resolver ESCALATE).
            if _C_BUILD_EXCUSE.get(case.id) == "sibling_only":
                _ORACLE_PROBE_CAUSE[case.id] = "excused_sibling_only"
                return None
            return True
        if case.language == "rust" and crate_source is not None:
            from capybase.adapters import lsp as lsp_mod
            from capybase.verification import (
                _blank_markers_one_side,
                compute_diagnostic_delta,
            )
            runner = lsp_mod.RustAnalyzerRunner(timeout=None)
            baseline = runner.check(
                _blank_markers_one_side(case.marker_original, "rust"),
                path=case.path, repo_root=str(repo))
            oracle = runner.check(
                case.expected_resolved, path=case.path, repo_root=str(repo))
            if not baseline.checked or not oracle.checked:
                return None
            new = compute_diagnostic_delta(
                list(baseline.errors), list(oracle.errors))
            if new:
                return False
            # D10-rust (s27): the diagnostic-delta probe says "no new
            # errors", but the resolver's ACTUAL gate is cargo check's
            # new-error delta. axum-0019: the tree's file at merge_sha
            # is byte-identical to the oracle; cargo check fails it
            # identically on all three texts — a sim-1.0 merge rejected
            # by a gate the oracle shares. Run the real gate on the
            # oracle text; errors in the conflict file mean False.
            from pathlib import Path as _P
            _tcl = repo / case.path
            _saved_tcl = _tcl.read_bytes() if _tcl.exists() else None
            try:
                _tcl.write_text(case.expected_resolved)
                _oc = _run_shell_tree(_rust_gate_command(case),
                                      cwd=str(repo), timeout=None)
                if _oc.returncode != 0:
                    _out = (_oc.stderr or "") + (_oc.stdout or "")
                    _stem = _P(case.path).stem
                    _hit = any(
                        re.search(
                            rf"\b{re.escape(_stem)}\.rs\b", ln)
                        and "error" in ln.lower()
                        for ln in _out.splitlines())
                    if _hit:
                        return False
                return True
            except Exception:  # noqa: BLE001 — probe is best-effort
                return None
            finally:
                if _saved_tcl is not None:
                    _tcl.write_bytes(_saved_tcl)
        if case.language == "python":
            # S28-288 (trial36 case study, scikit-learn-0052): the python
            # oracle probe was UNIMPLEMENTED, so oracle_builds read None
            # and the UNVERIFIED/identity doors read not-implemented as
            # undecidable — a mislabel class (0052's honest verdict is
            # ESCALATE: the human merge py_compiles, the candidate does
            # not). py_compile is the millisecond judge; a syntax error
            # in the oracle text is the only False (a probe this cheap
            # cannot time out into None except under true pathology).
            import py_compile as _pyc
            import tempfile as _tfd
            try:
                with _tfd.NamedTemporaryFile(
                        mode="w", suffix=".py", delete=False,
                        encoding="utf-8") as _tf:
                    _tf.write(case.expected_resolved)
                    _tmp_py = _tf.name
                try:
                    _pyc.compile(_tmp_py, doraise=True)
                    return True
                except _pyc.PyCompileError:
                    return False
                finally:
                    from pathlib import Path as _P2
                    _P2(_tmp_py).unlink(missing_ok=True)
            except Exception:  # noqa: BLE001 — probe is best-effort
                return None
        return None
    except Exception:  # noqa: BLE001 — best-effort probe
        return None
    finally:
        if saved is not None:
            target.write_bytes(saved)


#: TRIAL-R41 fix 13: "the content matches the human resolution" holds when
#: the content differs from the oracle on at most this share of the
#: conflict region's lines
_IDENTITY_REGION_DIVERGENCE_MAX = 0.05


def _region_divergence(content: str, oracle: str,
                       marker_original: str) -> float | None:
    """Non-blank lines the content and the oracle differ on (whitespace-
    normalized) ANYWHERE in the file, over the number of non-blank lines
    inside the case's complete conflict blocks (all sections, the marker
    lines excluded) — REGION-NORMALIZED, not region-bounded. None without
    a complete block.

    RR42-39 (calibrated): the numerator is whole-file BY DESIGN — the
    identity doors claim "the content matches the human resolution",
    a whole-file claim, and a divergence outside the region (a
    whole-file takeover mangling a neighbor) must refuse identity too;
    normalizing by the region's size is what keeps a region-size
    divergence visible in a big file (sqlite-0080). The old field
    comment ("the share of the conflict REGION's lines ...") was the
    lie, and the ratio was unbounded (30 outside lines on a 6-line
    region read 7.5); it caps at 1.0 so the recorded field is a share
    — the 0.05 identity bar decides identically."""
    import difflib as _dl
    from capybase.search_expansion import _conflict_interior
    mlines = (marker_original or "").split("\n")
    inside = _conflict_interior(mlines)
    region = sum(1 for i, ln in enumerate(mlines) if inside[i] and ln.strip()
                 and not ln.startswith(("<<<<<<<", "|||||||", "=======",
                                        ">>>>>>>")))
    if region == 0:
        return None

    def _content_lines(text):
        # formatting never decides identity: whitespace runs collapse,
        # blank lines drop
        return [" ".join(ln.split()) for ln in (text or "").splitlines()
                if ln.strip()]

    sm = _dl.SequenceMatcher(None, _content_lines(content),
                             _content_lines(oracle), autojunk=False)
    differing = sum(max(i2 - i1, j2 - j1)
                    for tag, i1, i2, j1, j2 in sm.get_opcodes()
                    if tag != "equal")
    return round(min(1.0, differing / region), 4)


def _identity_region_ok(r) -> bool:
    """TRIAL-R41 fix 13: the identity doors' guards — the content's
    divergence from the oracle over the conflict region is small (unknown
    on legacy rows keeps the old door), and the shipped content raised no
    compile error in the conflict file the oracle does not have."""
    d = getattr(r, "region_divergence", None)
    if d is not None and d > _IDENTITY_REGION_DIVERGENCE_MAX:
        return False
    return not getattr(r, "merge_introduced_errors", None)


def _merge_introduced_errors(diag: str, conflict_path: str,
                             probe: dict | None) -> list | None:
    """The runner build's errors located in the conflict file that the
    oracle probe's own error list lacks. None when the oracle's errors
    are unknown (an oracle that BUILT has none: every conflict-file error
    is then the merge's)."""
    o = ((probe or {}).get("probes") or {}).get("oracle") or {}
    if o.get("rc") is None:
        return None
    oracle_keys = set(o.get("errors") or []) if o.get("rc") != 0 else set()
    if o.get("rc") != 0 and "errors" not in o:
        return None
    name = Path(conflict_path).name
    lines = (diag or "").split("\n")
    if len(diag or "") >= 400 and len(lines) > 1:
        lines = lines[:-1]          # the stored diag is cut at 400 chars
    out = [k for k in _cc_error_keys("\n".join(lines))
           if k.split("|", 1)[0] == name and k not in oracle_keys]
    return out


def _token_jaccard(a: str, b: str) -> float:
    ta, tb = set(a.split()), set(b.split())
    if not ta and not tb: return 1.0
    u = ta | tb
    return len(ta & tb) / len(u) if u else 0.0


# Sprint-20 S20.11 — control-flow skeleton intent metric (EVAL ONLY;
# never a production gate — the compiler is the authority). Flags
# "idiomatic rewrites": outputs whose token similarity to the oracle is
# low but whose structural intent (the ordered control-flow/definition
# keyword stream) is preserved. Informs future metric design; the
# verdict chain is untouched.
_SKELETON_KEYWORDS = frozenset(
    "if else elif for while do switch case default match guard try catch "
    "finally return break continue throw raise yield def fn func impl "
    "trait class struct enum interface namespace union typedef".split())


def _skeleton_signature(text: str) -> list[str]:
    """Ordered control-flow/definition keyword stream — the code's
    structural intent, ignoring naming, formatting, and idiom swaps."""
    return [t for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text or "")
            if t in _SKELETON_KEYWORDS]


def _skeleton_similarity(a: str, b: str) -> float:
    """Sequence similarity of two skeletons (difflib ratio on the keyword
    streams). High similarity with LOW token jaccard flags an idiomatic
    rewrite rather than a wrong merge."""
    import difflib as _dl
    sa, sb = _skeleton_signature(a), _skeleton_signature(b)
    if not sa or not sb:
        return 0.0
    return _dl.SequenceMatcher(None, sa, sb, autojunk=False).ratio()


#: Minimum per-side preservation for the WORKING verdict: the output must
#: carry at least this share of EACH side's changed-line content, so the
#: label means "both sides' work survived", not "half a merge".
WORKING_PRESERVATION_MIN = 0.50


def _norm_lines(text: str) -> set[str]:
    return {ln.strip() for ln in text.splitlines() if ln.strip()}


def _side_preservation(base_text: str, side_text: str, output_text: str) -> float | None:
    """Delegate to the canonical capybase.merge_intent.side_preservation.

    The WORKING classification's numbers MUST match the orchestrator's
    wholesale-winner floor — one implementation (consistency contract
    documented there).
    """
    from capybase.merge_intent import side_preservation
    return side_preservation(base_text, side_text, output_text)


def _preservation_fields(case, content: str) -> tuple[float | None, float | None]:
    """(loser, winner) side-preservation fractions for a resolved output.

    Loser/winner by full-file churn (the merge_intent seam) — the loser is
    the lower-churn side whose small changes the oracle may have dropped.
    """
    if not content:
        return None, None
    try:
        from capybase.merge_intent import side_churn
        c = side_churn(case.base, case.current)
        r = side_churn(case.base, case.replayed)
        loser_side, winner_side = (
            (case.replayed, case.current) if c >= r else (case.current, case.replayed))
        return (
            _side_preservation(case.base, loser_side, content),
            _side_preservation(case.base, winner_side, content),
        )
    except Exception:
        return None, None


def _oracle_line_presence(content: str, oracle: str) -> float | None:
    """Multiset line presence: the share of the oracle's nonblank lines
    (counted with multiplicity) the output contains — the S28-167
    census's exact computation. Multiset counting so a line repeated in
    the output can never cover more oracle occurrences than the oracle
    itself has. Whitespace-normalized like every other line judge."""
    from collections import Counter as _Counter
    o = [ln.strip() for ln in oracle.splitlines() if ln.strip()]
    if not o:
        return None
    out = _Counter(ln.strip() for ln in content.splitlines() if ln.strip())
    want = _Counter(o)
    return sum(min(n, out[ln]) for ln, n in want.items()) / len(o)


def _oracle_order_score(content: str, oracle: str) -> float | None:
    """Normalized order score: the share of the LONGER line sequence the
    matching-block decomposition covers. Order-sensitive where the token
    sim is not — the oracle's lines returned in scrambled order score
    presence 1.0 but well below 1.0 here. difflib's block decomposition
    under-approximates the true LCS; that bias is conservative for the
    audit (it can only deepen a reorder signal, never mask one)."""
    a = [ln.strip() for ln in content.splitlines() if ln.strip()]
    b = [ln.strip() for ln in oracle.splitlines() if ln.strip()]
    if not a or not b:
        return None
    from capybase.merge_intent import _SIDE_CHURN_MULTISETH_LINES as _guard
    if max(len(a), len(b)) > _guard:
        return None  # S28-164: the quadratic matcher is monster-file-only
    import difflib as _dl
    m = sum(
        blk.size
        for blk in _dl.SequenceMatcher(
            None, a, b, autojunk=False).get_matching_blocks())
    return m / max(len(a), len(b))


def _oracle_order_fields(content: str, oracle: str) -> tuple[float | None, float | None]:
    """(oracle_line_presence, oracle_order_score) for a resolved output —
    the S28-167 pair, recorded beside matches_oracle on every row."""
    if not content:
        return None, None
    try:
        return (
            _oracle_line_presence(content, oracle),
            _oracle_order_score(content, oracle),
        )
    except Exception:
        return None, None


def _structure_match(content: str, oracle: str,
                     language: str) -> float | None:
    """TRIAL-R39 (E): the multiset Jaccard of the output's and the oracle's
    definition identities — (container path, kind, name) — from the
    abstract parser. EVAL ONLY, never a gate (S28-167's discipline). The
    token-SET sim is blind to the C/C++ false-PASS class when the build
    cannot run: clickhouse-0013's PASS-0.991 output closed a function one
    `}` early (every later definition nested inside it) and dropped the
    ErrorCodes declarations — structure 0.20 against the oracle's 1.0;
    prusaslicer-0042's sim-1.000 PASS declares its class TWICE (a
    duplicated line the set-based sim cannot count). Calibration (1,537
    C/C++ sessions): PASS median 1.0, but parser misnesting on
    preprocessor-heavy files scores real-build passes as low as 0.15 —
    hence recorded, with the gating bar a user decision. None = not
    measurable (no parse, or an empty side)."""
    if not content or not oracle:
        return None
    try:
        from collections import Counter
        from capybase.adapters import abstract_parser as _ap

        def _keys(text: str) -> "Counter | None":
            ir = _ap.parse_file(text, language=language)
            if ir is None or ir.parse_confidence == 0.0:
                return None
            out: Counter = Counter()
            stack = [((), u) for u in ir.units]
            while stack:
                path, u = stack.pop()
                out[(path, u.kind, u.name)] += 1
                stack.extend((path + (u.name or "?",), ch)
                             for ch in (getattr(u, "children", None) or []))
            return out

        a, b = _keys(content), _keys(oracle)
        if a is None or b is None:
            return None
        union = sum((a | b).values())
        return round(sum((a & b).values()) / union, 4) if union else None
    except Exception:  # noqa: BLE001 — advisory, never breaks scoring
        return None


_STRUCTURE_SUSPECT_BAR = 0.5


def _structure_suspects(results: list) -> list[str]:
    """PASS rows whose PASS rests on no real build (brace balance or a
    degraded build) and whose definition structure disagrees grossly
    with the oracle — the false-PASS audit list. Never a verdict."""
    return [r.id for r in results
            if r.verdict == "PASS"
            and getattr(r, "compiles_scope", "") != "c_build"
            and (getattr(r, "structure_match", None) is not None)
            and r.structure_match < _STRUCTURE_SUSPECT_BAR]


def _oracle_check_inapplicable(
        *, expected: str, language: str,
        marker_free: bool | None, compiles: bool | None,
        gate_applies: bool = True,
        compiles_from_build: bool = False) -> bool:
    """S28-146: did the ORACLE fail the same TEXTUAL check the candidate
    failed? When yes, the check is inapplicable for the file — the oracle
    defines correctness, so a verdict computed from that check would
    label oracle-class content a resolver failure (the 17-row class:
    sim >= 0.95, 8 at 1.000, all compiles=False).

    Only the checks the runner applies to the TEXT calibrate for free:
    markers, brace balance, python compile. A build-derived compiles
    verdict (``compiles_from_build``) is S28-144's oracle_builds
    business — the harness cannot re-run the tree build on the oracle
    text alone, so this guard declines there.
    """
    if not expected:
        return False
    if marker_free is False and _contains_markers(expected):
        return True
    if compiles is not False or not gate_applies or compiles_from_build:
        return False
    if language == "python":
        return _py_compiles(expected) is False
    return _brace_balanced(expected, language) is False


#: S28-170(2): outcome quality order for the repeat-flip census. A PASS
#: repeat beats an ESCALATE kept verdict; equal ranks compare sim.
_VERDICT_RANK = {"PASS": 6, "WORKING": 5, "NEAR_MATCH": 4,
                 "GATE_UNAVAILABLE": 3, "UNVERIFIED": 2, "ESCALATE": 2,
                 "ORACLE_DIVERGENT": 1, "ERA_DEAD": 3,
                 "BUILD_FAILURE": 1, "TEST_FAILURE": 1}


def _verdict_rank(v: str) -> int:
    return _VERDICT_RANK.get(v or "", 0)


def _is_repeat_flip(r: "CaseResult") -> bool:
    """S28-170(2): True when the row's best repeat beats the kept
    verdict — by outcome rank, or by sim within the same rank. Such rows
    are the repeat-flip queue: the cheapest re-score targets in the
    corpus (a repeat already proved the better outcome)."""
    if not r.best_repeat_verdict:
        return False
    kept, best = _verdict_rank(r.verdict), _verdict_rank(r.best_repeat_verdict)
    if best != kept:
        return best > kept
    return (r.best_repeat_sim or 0.0) > (r.matches_oracle or 0.0) + 0.005


def _promote_best_repeat(r: "CaseResult", kept_verdict: str,
                         records: list, best_i: int) -> str:
    """S28-239.2/240.1 (queue item 2): copy the best repeat's outcome
    fields (verdict, sim, reason, session_id) over the kept row's,
    recording the demoted record on ``r.repeat_flips``. Zero new model
    requests — the repeats are already paid; the harvest's per-case rows
    stop understating the system (trial15: 4/15 rows kept a worse
    verdict than an existing repeat). Returns the promoted verdict."""
    best = records[best_i]
    prev = list(r.repeat_flips or [])
    prev.append({
        "verdict": kept_verdict,
        "matches_oracle": r.matches_oracle,
        "reason": r.reason,
        "session_id": r.session_id,
    })
    r.repeat_flips = prev
    r.matches_oracle = best.matches_oracle
    r.reason = best.reason
    r.session_id = best.session_id
    # S28-284 (trial36 case study, nlohmann-0038): the DESCRIPTIVE fields
    # ride too — a promoted row carrying the demoted escalation's
    # `escalated=True` (and its 1200s clock) beside a clean repeat's PASS
    # reads as an unstamped door (3 of 30 trial36 rows at the time of the
    # finding). terminal_reason classifies from r.reason after promotion,
    # so fixing the flag fixes that classification too.
    r.escalated = best.escalated
    r.elapsed = best.elapsed
    # S28-265 (0126/0130's case studies): the VERDICT-EVIDENCE fields
    # ride too — a promoted row carrying the demoted row's
    # harness_builds (0126: runner_c_build FAIL under a PASS verdict)
    # or missing them entirely (0130: the cold/warm divergence
    # invisible) is an auditor trap. The row must be self-consistent.
    for _f in ("compiles", "marker_free", "oracle_builds",
               "harness_builds", "ship_gate_unproven",
               "oracle_equivalent"):
        setattr(r, _f, getattr(best, _f, None))
    r.verdict = r.best_repeat_verdict
    return r.best_repeat_verdict


def _compile_evidence_missing(events) -> bool:
    """S28-170(1): the escalation is a compile-evidence artifact.

    True when the session's own acceptance_trust proposed FOR REVIEW
    because compile evidence was missing AND a gate build timed out (the
    SYNTAX_ONLY degrade, a timed-out pre-continue gate, or a timeout
    probe). The cold-tree duckdb-0053 shape: identical candidates PASS
    on a warm tree — the escalation measured the environment, not the
    resolver. Requires BOTH signals: the engine's own confession and the
    missed deadline that explains it."""
    trust = timed_out = False
    for e in events or []:
        t = getattr(e, "event_type", None)
        p = getattr(e, "payload", None) or {}
        if t == "acceptance_trust" and p.get("decision") == "PROPOSE_FOR_REVIEW":
            reasons = p.get("reasons") or []
            if any("compile evidence missing" in str(x) for x in reasons):
                trust = True
        if (t == "build_state"
                or (t == "tests_finished" and p.get("timed_out"))
                or (t == "build_probe" and p.get("outcome") == "timeout")):
            timed_out = True
    return trust and timed_out


#: S28-176(a): the head-region bounds — a terminal gcc diagnostic at or
#: above the include/type-visibility territory (first ~50 lines) of a
#: file whose conflict units start at the head is the class that killed
#: the near-oracle REPAIR_FAILUREs (libuv-0089's uv_loop_t at line 3,
#: duckdb-0099's optional_ptr at 1:1).
_HEAD_REGION_LINE_LIMIT = 50
_HEAD_REGION_UNIT_START = 10


def _terminal_error_attribution(events) -> tuple[int | None, bool]:
    """S28-176(a): the LAST gcc diagnostic in the captured session events,
    attributed. Returns (error_line, head_region). Head region = the
    error sits at or above the include/type-visibility territory AND the
    conflict units start at the head (or no unit info survived — the
    error line alone still reads head-ish at <=50)."""
    pat = re.compile(r"[\w./\\+-]+:(\d+):\d+: error: ")
    unit_starts: list[int] = []
    last_line: int | None = None
    for e in events or []:
        t = getattr(e, "event_type", None)
        p = getattr(e, "payload", None) or {}
        if t == "conflict_unit_extracted":
            uid = str(p.get("unit_id") or "")
            parts = uid.split(":")
            if len(parts) >= 2:
                try:
                    unit_starts.append(int(parts[-2]))
                except ValueError:
                    pass
        blob = None
        for k in ("errors", "stderr_tail", "stdout_tail", "message",
                  "diagnostics"):
            v = p.get(k)
            if isinstance(v, str) and " error: " in v:
                blob = v
                break
        if blob:
            for m in pat.finditer(blob):
                try:
                    last_line = int(m.group(1))
                except ValueError:
                    pass
    if last_line is None:
        return None, False
    head = last_line <= _HEAD_REGION_LINE_LIMIT and (
        not unit_starts or min(unit_starts) <= _HEAD_REGION_UNIT_START)
    return last_line, head


# S29-161d: default ON after the acceptance (3/3 PASS — jsonc-0004
# 0.858, sea-orm-0014 0.735, sea-orm-0027 0.793; the tests passed
# in-run on every row). CAPYBASE_OUTPUT_TEST_PASS=0 disables.
_OUTPUT_TEST_PASS = os.environ.get("CAPYBASE_OUTPUT_TEST_PASS", "1") != "0"


def _is_working(r: "CaseResult") -> bool:
    """WORKING: compiling, marker-free, below the PASS bar, and preserving
    both sides' changes — a functioning both-features merge the oracle
    diverged from for out-of-band (human/planning) reasons."""
    if (
        not r.escalated
        and r.marker_free
        and r.compiles
        and r.matches_oracle < PASS_THRESHOLD
        and getattr(r, "output_tests", None) is True
    ):
        return True  # the project's own tests accept the merge
    return (
        not r.escalated
        and r.marker_free
        and r.compiles
        and r.matches_oracle < PASS_THRESHOLD
        and r.loser_preservation is not None
        and (r.winner_preservation or 0.0) >= WORKING_PRESERVATION_MIN
        and r.loser_preservation >= WORKING_PRESERVATION_MIN
        # M12-5b: the scaffold floor — the preservation judges are
        # changed-line-SET membership and count a deleted line
        # preserved when ABSENT, so an EMPTY buffer scores
        # deletion-heavy churn at 1.0 (emptiness reads as
        # deletion-respect — php-0148's s29 WORKING row). The
        # undisputed scaffold is the structural counter-evidence; a
        # whole-file conflict has none to judge (None passes).
        # S30-243's windowed judge; the bar 0.80 -> 0.70 (S30-244b,
        # the user's recalibration after the shakedown witness
        # duckdb-0011 cleared 0.80 by 0.009).
        # Distant content touches nothing (bulk-invariance —
        # redis-0003's distant-drop class reads 1.0),
        # conflict-adjacent gutting trips at any file size (the
        # whole-file metric read 1.00 with a 329-line neighborhood
        # deleted on clickhouse-0003's shape). 0.80 clears the
        # legitimate witnesses with margin (sqlite-0103's lowest
        # side-take: 0.888 windowed — a restored 0.90 would reject
        # it). Bars history: 0.90 (side-take calibration), 0.70 (the
        # whole-file compromise), both superseded.
        and (getattr(r, "scaffold_share", None) is None
             or r.scaffold_share >= FRAGMENT_GUARD_FLOOR)
    )


def _lift_stall_frame_outcome(events) -> str:
    """R51-IC2: the LAST stall_coherence_decision outcome, or "".

    The stall-frame fork journals its coherence verdict (phase=probe,
    outcome=neither_feasible when BOTH pristine frames fail the gate);
    the row carries it so the verdict chain can consume the evidence
    (the fork's probes are the only in-session build of the PRISTINE
    frames — the oracle probe cannot substitute, R50-IC-B reads its
    excused passes as None).
    """
    outcome = ""
    for e in events or []:
        if getattr(e, "event_type", None) == "stall_coherence_decision":
            p = getattr(e, "payload", None) or {}
            if p.get("outcome"):
                outcome = str(p["outcome"])
    return outcome


def _lift_session_build_records(events) -> "tuple[list, list]":
    """S30-4a/4b: census rows + infra signatures from session events.

    The pre-continue build runs INSIDE the orchestrator — the harness
    cannot wrap it with _timed_harness_build, so the orchestrator
    journals ``pre_continue_build`` (outcome/duration/attributed files)
    and this lift carries it into the row's harness_builds census (site
    ``pre_continue_gate``; multiple steps -> multiple rows, journal
    order). ``gate_infra_abstain`` events (a gate — whole-file build or
    causal — hitting an infrastructure signature, never a merge
    verdict) lift into the row's signature list, deduped in journal
    order (one machinery-dead gate can emit candidate + baseline +
    confirmation abstentions), so the environmental class splits from
    the results file alone.
    """
    rows: list = []
    sigs: list = []
    for e in events or []:
        et = getattr(e, "event_type", None)
        p = getattr(e, "payload", None) or {}
        if et == "pre_continue_build":
            _row = {
                "site": "pre_continue_gate",
                "duration_s": p.get("duration_s"),
                "outcome": p.get("outcome"),
                "label": p.get("label"),
                "attributed": p.get("attributed_files") or [],
            }
            # FU-RR45R-d: the content fingerprint rides the census row
            if p.get("worktree_diff_sha"):
                _row["worktree_diff_sha"] = p["worktree_diff_sha"]
            rows.append(_row)
        elif et == "suite_gate":
            # the gate's second stage: the session's own run of the
            # registered suite, on the content it judged (content_sha)
            _row = {
                "site": "session_suite_gate",
                "duration_s": p.get("duration_s"),
                "outcome": p.get("outcome"),
                "content_sha": p.get("content_sha"),
            }
            if p.get("failing"):
                _row["failing"] = list(p["failing"])[:12]
            if p.get("reused"):
                _row["reused"] = p["reused"]
            rows.append(_row)
        elif et == "gate_infra_abstain" and p.get("signature"):
            if p["signature"] not in sigs:
                sigs.append(p["signature"])
    return rows, sigs


def _divergence_fields(harness_builds, c_builds_result):
    """FU-SEATS-TRIAL-1/2: the gate/probe divergence detector v2 + the
    vacuous-pass census, as a pure function over the row's census
    entries.

    Divergence (the protobuf-0059/duckdb-0111 class): a pre_continue
    gate FAILED at a worktree fingerprint the runner build PASSED —
    equal content, divergent outcomes (a lying incremental build on
    one side). The old last-build_probe heuristic missed BOTH live
    cases (the tail's warm stall-frame probes pass after the mid-loop
    gate failures); the fingerprint pair is decisive, with the legacy
    last-gate-fail + runner-pass shape as the no-fingerprint fallback.

    Vacuous passes: a sub-150ms PASS on a case with at least one
    failing gate rebuilt nothing (make's nothing-to-retry shape) —
    such a pass is not build evidence (duckdb-0111's runner 'pass'
    at 2.6s warm and 0059's 0.1s oracle 'pass' both sit in the
    suspect band; the duration arm catches the instant class).
    """
    gates = [b for b in (harness_builds or [])
             if b.get("site") == "pre_continue_gate"]
    any_gate_fail = any(b.get("outcome") == "fail" for b in gates)
    runner = next((b for b in reversed(harness_builds or [])
                   if b.get("site") == "runner_c_build"), None)
    oracle = next((b for b in reversed(harness_builds or [])
                   if b.get("site") == "oracle_probe"), None)
    divergence = False
    if (runner or {}).get("outcome") == "pass":
        runner_sha = runner.get("worktree_diff_sha")
        if runner_sha and any(
                b.get("outcome") == "fail"
                and b.get("worktree_diff_sha") == runner_sha
                for b in gates):
            divergence = True                  # the equal-fingerprint pair
        elif not runner_sha and gates and gates[-1].get("outcome") == "fail" \
                and c_builds_result is True:
            divergence = True                  # the legacy no-fingerprint arm
    def _vacuous(entry):
        try:
            d = float((entry or {}).get("duration_s") or -1)
        except (TypeError, ValueError):
            return False
        return ((entry or {}).get("outcome") == "pass"
                and any_gate_fail and 0 <= d < 0.15)
    return divergence, _vacuous(runner), _vacuous(oracle)


def _preserve_timeout_flight(flights_dir, case_id, live_journals):
    """FU-RR45b(a): snapshot the LIVE session on the CASE_TIMEOUT exit.

    The flight copy lives in the worker's post-run() path — which the
    abandoned daemon thread never reaches — and deferred_cleanup
    eventually rmtree's the temp tree. Without this snapshot the
    timeout class is POST-HOC UNDIAGNOSABLE (php-0058's "endless
    CEGIS retries" verdict had no journal to census). Best-effort:
    the daemon may still be writing (copytree of a live tree; the
    copy is advisory exactly like the worker's own).
    """
    if flights_dir is None or not live_journals:
        return None
    import shutil
    try:
        live_root = live_journals[-1].parent   # newest by mtime
        dest = flights_dir / "flights" / case_id / (
            "TIMEOUT-" + live_root.name)
        shutil.copytree(live_root, dest, dirs_exist_ok=True)
        return dest
    except Exception:  # noqa: BLE001 — flight recorder is advisory
        return None


def _dep_relax_gate(repo: Path, language: str) -> bool:
    """RR46-30: the yanked-requirement relaxation gate, extracted —
    only under CAPYBASE_DEP_RELAX, only on rust trees whose
    materialized repo carries a ROOT manifest (the resolution actually
    lives there). One law, one seat, one witness."""
    return bool(_DEP_RELAX and language == "rust"
                and (repo / "Cargo.toml").is_file())


def _content_blame_arbitration(res: "CaseResult") -> bool:
    """RR46-29: the scoring-tail content-blame arbitration, extracted —
    a compiler-authority escalation on content whose same fingerprint
    passed the scoring build (gate_divergence_suspect) carries the
    UNPROVEN note. One law, one seat, one witness."""
    return bool(
        res.escalated and res.gate_divergence_suspect
        and "compiler authority" in (res.reason or ""))


def _content_blame_note(res, runner_vacuous: bool,
                        oracle_vacuous: bool) -> str:
    """R49-IC1 (the triaged disposition): the UNPROVEN annotation's
    text. The verdict softening (GU/WORKING when the scoring build
    passed the same fingerprint) was DECLINED at triage — the divergent
    scoring pass is typically an EXCUSED build (sibling_only: the
    conflict file is a header, the targeted build never compiles its
    blast radius — duckdb-history-0110: one deleted header line broke
    catalog.cpp, an unowned caller, under the full build the oracle
    passes; the R43-IC1 door already encodes this exact lesson). The
    honest improvement is the NOTE'S SCOPE: an auditor reading "passed
    the scoring build" concluded two equal-strength builds disagreed;
    the excused scope names the asymmetry (the full gate sees strictly
    more)."""
    _vac = []
    if runner_vacuous:
        _vac.append("the runner pass is vacuous (<150ms)")
    if oracle_vacuous:
        _vac.append("the oracle probe pass is vacuous (<150ms)")
    _scope = (
        f"scoring-pass scope: {res.compiles_scope}"
        + (f" (excused: {res.compiles_excused})"
           if getattr(res, "compiles_excused", None) else ""))
    return (" — CONTENT BLAME UNPROVEN: the same content fingerprint "
            "passed the scoring build (gate/probe divergence"
            + ("; " + "; ".join(_vac) if _vac else "")
            + "; " + _scope + "; see gate_divergence_suspect)")


def _verdict_chain(r: "CaseResult") -> str:
    """The pure per-run verdict chain (module-level so tests can pin it).

    ESCALATE / PASS / WORKING / NEAR_MATCH / ORACLE_DIVERGENT per the fields,
    then the GATE_UNAVAILABLE override: a gate rejection where
    the ORACLE fails the same gate (oracle_builds probed on the live tree) is
    a sandbox artifact, not a resolver failure — sim >= 0.95 for any
    verdict, >= 0.80 for escalations (S28-144: the escalation cannot
    implicate a merge when the oracle fails the gate too). Above that,
    S28-146: a failed TEXTUAL check the oracle fails too (verified by
    running the check on the oracle text) makes the check inapplicable —
    the verdict follows sim. ESCALATE_TOOLCHAIN comes
    first: the preflight proved all three texts (both sides + oracle) fail
    the gate identically — the case is un-passable by construction."""
    if getattr(r, "toolchain_dead", False):
        return "ESCALATE_TOOLCHAIN"
    # S30-241: the case-level budget expiring is its own EVENT — the
    # user set ONE timeout and the case consumed it (builds included);
    # never folded into ESCALATE's engine-gave-up story, and never
    # confused with GATE_UNAVAILABLE's sandbox-could-not-decide story
    if r.escalated and "case timeout" in (getattr(r, "reason", "")
                                           or ""):
        return "CASE_TIMEOUT"
    if getattr(r, "era_header_dead", False):
        # S28-243.2 (queue item 6): the pre-screen's GU door — the
        # conflict file needs tree-absent APIs and the ORACLE uses them
        # too, so the gate cannot judge any resolution here (the
        # environment's era gap, not a resolver failure).
        return "GATE_UNAVAILABLE"
    if r.escalated:
        # S28-253 (build-what-you-ship's fresh-gate read, same flag): an
        # escalation whose SHIPPED buffer the HARNESS's own build passes,
        # marker-free at sim >= PASS, reads PASS — the escalation reason
        # cited the session's stale/poisoned gate (fmt-0003: the session
        # probe failed in 0.6s on cmake state while the harness build of
        # the same content passed in 6.7s with oracle PASS). The
        # acceptance rerun named this: the session gate cannot be the
        # authority for its own poisoned environment; the harness build
        # can. Order: ahead of the UNVERIFIED doors — a passing harness
        # build is stronger evidence than either undecidable signal.
        # The premise is a build that PASSED the shipped buffer: the
        # row's own record of the gate its text faced (build_state),
        # never the scoring mark. For a Rust row, a C build that could
        # not run and a conflict with no compile step, ``compiles`` is a
        # brace balance or a formality — and a Rust row whose text failed
        # the registered gate read PASS here, under this door's reason.
        if (_SHIP_GATE_READ
                and getattr(r, "build_state", "") == "pass"
                and r.marker_free
                and (r.matches_oracle or 0.0) >= PASS_THRESHOLD
                # S28-368 review: the fresh-gate read must not preempt the
                # GU evidence — when the ORACLE fails the same gate
                # (oracle_builds False), the sandbox-artifact label is the
                # honest verdict (the read's premise is that the SESSION
                # gate was poisoned; a failing oracle says the case, not
                # the gate, is unjudgeable). The GU doors at the chain's
                # tail outrank it.
                and getattr(r, "oracle_builds", None) is not False
                # TRIAL-R43 IC1: the read overrides the PIPELINE's
                # escalation, so it needs a build that PASSED — an excused
                # failure (link-only / sibling-only) is no such evidence:
                # duckdb-0052/0127/0130 were three correct escalations of
                # wrong merges relabelled PASS on exactly that.
                and not getattr(r, "compiles_excused", None)):
            # S28-272: the door STAMPS its reason — an escalated row
            # reading PASS with an empty reason was an auditor trap
            # (cython-0054's trial16 row: escalated=True, verdict PASS,
            # reason empty).
            r.reason = ("fresh-gate read: the harness build passed the "
                        "shipped buffer (S28-253)")
            return "PASS"
        # S28-265 (case study: scikit-0005's sim-0.998 row): the
        # oracle-IDENTITY door, the relabel's top rung (same flag) —
        # the content IS the human resolution (sim >= 0.99,
        # marker-free) and the oracle probe is UNDECIDABLE (None): the
        # tree cannot compile the oracle itself, so the class is the
        # environment's (S28-144's identity doctrine extended to the
        # undecidable half). GU, not UNVERIFIED — "we couldn't judge"
        # is dishonest when the answer is the oracle's own content.
        # Ordered after the fresh-gate read (a passing harness build is
        # the stronger claim); the 0.80-0.99 band stays UNVERIFIED.
        if (_UNVERIFIED_RELABEL
                and r.marker_free and (r.matches_oracle or 0.0) >= 0.99
                and _identity_region_ok(r)
                and getattr(r, "oracle_builds", None) is None):
            r.reason = ("oracle-identity: the content matches the human "
                        "resolution; the oracle probe is undecidable "
                        "(S28-265)")
            return "GATE_UNAVAILABLE"
        # TRIAL-R82 (duckdb-0452): THE SIBLING-ERA ORACLE-GRADE DOOR.
        # The union bar flagged a takeover whose union share was low —
        # but the f1 ladder MEASURED the opposite side unbuildable
        # (the orchestrator's era-context marker rides the reason) AND
        # the content is oracle-grade (>= 0.95, marker-free — at 0452
        # the ORACLE ITSELF is 98.7% the replayed side: the human made
        # the same 'content-light' choice). A capability-flagging
        # escalation is dishonest when the union question was
        # unjudgeable by construction and the answer matches the
        # human's: GU (the environment's era constraint), not
        # ESCALATE. Stronger evidence than S28-265's undecidable
        # probe — the unbuildability was MEASURED — so the band is
        # 0.95 (not 0.99); still above S28-144's escalation bar.
        if ((_ERA_CONTEXT_ORACLE_GRADE)
                and r.marker_free
                and (r.matches_oracle or 0.0) >= 0.95
                and "the cause is the tree" in (
                    getattr(r, "reason", "") or "")):
            r.reason = (
                (getattr(r, "reason", "") or "")
                + " [sibling-era oracle-grade: the union question was "
                "unjudgeable (the opposite side measured unbuildable) "
                "and the content matches the human resolution at "
                f"{(r.matches_oracle or 0.0):.2f} — TRIAL-R82]")
            return "GATE_UNAVAILABLE"
        if (getattr(r, "terminal_reason", "") == "TIMEOUT_AFTER_ACCEPT"
                and (r.marker_free is None or r.compiles is None)):
            # S30-153 (trial round seven, duckdb-0063): the ENGINE
            # ACCEPTED; the post-resolution scoring builds blew the
            # wall, so the checks never ran — "unverified must never
            # read as the worst verdict" (S28-161). Not a resolver
            # outcome: the resolver finished its job and the row
            # records the environment's scoring budget, not a
            # failure to merge.
            return "UNVERIFIED"
        if getattr(r, "compile_evidence_missing", False):
            # S28-170(1): the environment could not judge the merge (the
            # gate build timed out and the engine proposed FOR REVIEW on
            # missing compile evidence) — the S28-161 UNVERIFIED class at
            # the runner level. RR46-06: the old "excluded from
            # capability denominators" claim was the false twin of the
            # S28-161 comment R51-IC3 corrected — the results tooling
            # has NO UNVERIFIED exclusion (terminal_reason-keyed
            # everywhere); such rows ride the real-conflict denominator
            # as unjudged and the summary prints their count on its
            # own line.
            return "UNVERIFIED"
        # R51-IC2 (the stall-frame evidence door, TRIAL-R51's
        # sqlite-0126): the session PROVED the gate uninformative — the
        # stall-frame fork's feasibility probes failed on BOTH pristine
        # frames (neither_feasible: the current side's frame and the
        # replayed side's frame fail the same gate identically, so no
        # merge of them can be blamed for it), and the runner's own
        # targeted build PASSED the conflict file (compiles_excused
        # "sibling_only" — the surviving errors live in pre-broken
        # sibling files). That is S28-144's evidence doctrine without
        # the oracle leg (the oracle probe read None through R50-IC-B's
        # belt — an excused pass is not oracle evidence): the gate
        # cannot judge ANY resolution in this tree state. Ordered ahead
        # of S28-244: GU ("the environment's class") is the more honest
        # label than UNVERIFIED ("could not judge") when the session
        # already proved WHICH class it is. Tight by construction: the
        # stall outcome is merge-independent evidence, so the content
        # guard stays the S28-144 escalation floor (sim >= 0.80, the
        # near-match band — NOT an identity claim, RR42-37's parity)
        # plus marker-free; rows without the excuse (no targeted pass
        # of the conflict file) keep UNVERIFIED below.
        if (_UNVERIFIED_RELABEL
                and r.marker_free
                and getattr(r, "stall_frame_outcome", "") == "neither_feasible"
                and getattr(r, "compiles_excused", None) == "sibling_only"
                and (r.matches_oracle or 0.0) >= 0.80):
            r.reason = ("stall-frame both-infeasible: BOTH pristine frames "
                        "fail the gate identically and the runner's targeted "
                        "build passes the conflict file (sibling-only "
                        "excuse) — the gate is uninformative in this tree "
                        "state (R51-IC2, S28-144's evidence doctrine)")
            return "GATE_UNAVAILABLE"
        # S28-244 (queue item 10, pilot-gated via CAPYBASE_UNVERIFIED_RELABEL):
        # escalated + the oracle probe UNDECIDABLE (None — post-S28-192(c)
        # a timeout reads None, not False) + sim >= the S28-144 floor
        # (0.80): the environment could not judge the merge, so the row
        # reads UNVERIFIED rather than ESCALATE — completing S28-192's
        # original intent; the harvest's failure counts stop absorbing
        # the environment's blind spot. The label history (GU -> ESCALATE
        # at constant sim across the hygiene fix) is the argument.
        if (_UNVERIFIED_RELABEL
                and getattr(r, "oracle_builds", None) is None
                and (r.matches_oracle or 0.0) >= 0.80
                # RR42-37 (RF-886's door-parity law): fix 13's refusal
                # fell through to THIS door — a MEASURED merge-introduced
                # compile error means the environment DID judge the
                # merge (the harness build ran and found an error the
                # oracle lacks), so "could not judge" is false and the
                # row must not exit the failure census as UNVERIFIED.
                # The identity bar (region_divergence <= 0.05) is
                # deliberately NOT carried: this is the 0.80 near-match
                # band, not an identity claim.
                and not getattr(r, "merge_introduced_errors", None)):
            return "UNVERIFIED"
        verdict = "ESCALATE"
    elif r.marker_free and r.compiles:
        if r.matches_oracle >= PASS_THRESHOLD:
            verdict = "PASS"
        elif _is_working(r):
            verdict = "WORKING"
            # S29-161c/T14: the project's own tests ACCEPTED the merge —
            # the suite ran the real build against the real merge, which
            # outranks the 0.90 jaccard proxy. A test-passing WORKING row
            # at sim >= 0.70 reads PASS under the relabel (the 3-row
            # population: jsonc-0004 0.858, sea-orm-0014 0.735, 0027
            # 0.793). Default OFF pending the acceptance.
            if (_OUTPUT_TEST_PASS
                    and getattr(r, "output_tests", None) is True
                    and (r.matches_oracle or 0.0) >= 0.70):
                verdict = "PASS"
        elif r.matches_oracle >= 0.80:
            verdict = "NEAR_MATCH"
        else:
            verdict = "ORACLE_DIVERGENT"
    elif getattr(r, "oracle_check_inapplicable", False):
        # S28-146: the ORACLE fails the same textual check on the same
        # file — the check cannot implicate the candidate, so the verdict
        # follows sim (the anomaly rides oracle_check_inapplicable).
        if r.matches_oracle >= PASS_THRESHOLD:
            verdict = "PASS"
        elif r.matches_oracle >= 0.80:
            verdict = "NEAR_MATCH"
        else:
            verdict = "ORACLE_DIVERGENT"
    elif r.marker_free is None or r.compiles is None:
        # S28-161: the checks never ran (exception path / harness crash) —
        # "unverified" must never read as the worst verdict (17 s28 rows at
        # sim >= 0.95, 8 at 1.000, were mislabeled ORACLE_DIVERGENT this
        # way). R51-IC3 corrected the old claim here: the results tooling
        # has NO UNVERIFIED exclusion (checked — merge_harvest_tables is
        # terminal_reason-keyed) — such rows ride the real-conflict
        # denominator as unjudged, and the summary prints their count on
        # its own line; the sim stays on the row for post-hoc analysis.
        verdict = "UNVERIFIED"
    else:
        verdict = "ORACLE_DIVERGENT"
    if (verdict in ("ESCALATE", "ORACLE_DIVERGENT")
            and getattr(r, "oracle_builds", None) is False
            and r.matches_oracle >= 0.95):
        if _UNVERIFIED_RELABEL and r.marker_free:
            return "UNVERIFIED"
        return "GATE_UNAVAILABLE"
    # R32-F1: THE NON-ESCALATED ORACLE-IDENTITY DOOR — S28-265's sibling
    # for the rows that never escalated. The S265/S244 identity doors
    # live inside `if r.escalated:`; this door serves the only other
    # row shape that can carry their facts (sqlite-0058: the shipped
    # buffer byte-identical to the oracle, the harness build failing —
    # the oracle cannot compile in this sandbox either — yet the tail
    # read ORACLE_DIVERGENT, a divergence that factually does not exist
    # at a zero unified diff). marker-free + sim >= 0.99 + the oracle
    # probe UNDECIDABLE (None) on a non-escalated ORACLE_DIVERGENT is
    # the environment's class, not the resolver's. Same flag, same
    # identity bar, same stamped-reason rule as S28-265.
    if (verdict == "ORACLE_DIVERGENT"
            and _UNVERIFIED_RELABEL
            and r.marker_free
            and getattr(r, "oracle_builds", None) is None
            and r.matches_oracle >= 0.99
            and _identity_region_ok(r)
            and not r.escalated):
        r.reason = ("oracle-identity (non-escalated): the content "
                    "matches the human resolution; the harness build "
                    "failed and the oracle probe is undecidable — the "
                    "environment's class (R32-F1, S28-265's sibling)")
        return "GATE_UNAVAILABLE"
    # S28-144(1): an ESCALATED session whose oracle ALSO fails the build
    # is un-passable in this environment — the escalation cannot implicate
    # the merge. The NEAR_MATCH bar (0.80) widens the old 0.95 door: the
    # census population (duckdb-0126/0127 at 0.899/0.916, php-0116 at
    # 0.894) sat just under it.
    if (verdict == "ESCALATE"
            and getattr(r, "oracle_builds", None) is False
            and r.matches_oracle >= 0.80):
        # S29-150: the UNVERIFIED band extends to the GU door — a
        # marker-free, scoreable near-resolution (sim >= 0.80) refused
        # by an oracle-failing gate reads UNVERIFIED (the content may be
        # right; this environment cannot judge) instead of GU. The 7-row
        # redis/prusaslicer/sea-orm/libuv GU class (sims 0.85-0.99) is
        # the population (the S29-142 re-census). GU stays for
        # sub-threshold rows and when the relabel is off.
        if _UNVERIFIED_RELABEL and r.marker_free:
            return "UNVERIFIED"
        return "GATE_UNAVAILABLE"
    return verdict


def _recover_infra_lost(r: "CaseResult") -> bool:
    """S28-159: verdict-loss recovery for SETUP_FAILED rows with content.

    A setup failure that strikes AFTER the run already produced scoreable
    content (matches_oracle >= 0.80, the NEAR_MATCH bar) is INFRA_LOST —
    the resolution existed (php-0089's first run sat at sim 0.9998) and
    only the verdict was lost to infrastructure (the 0106 re-score
    incident class). Such rows are excluded from every capability
    denominator (the SETUP_FAILED doctrine) and queued for re-score
    instead of silently reading as failures. Returns True when
    reclassified. Pure on ``r`` apart from the two field writes.
    """
    if r.terminal_reason != "SETUP_FAILED":
        return False
    if r.matches_oracle < 0.80:
        return False
    r.terminal_reason = "INFRA_LOST"
    r.verdict = "INFRA_LOST"
    return True


class _OracleCalibratedVerification:
    """S28-140 part 1: the oracle-calibration gate (eval-harness side).

    The toolchain-era preflight already compiled the ORACLE in the
    materialized tree; when it fails with real compile errors, those
    error texts are the oracle's OWN defects — a candidate hard failure
    carrying the same text is the validator rejecting against an
    impossible bar (nlohmann-json-0038: three candidates rejected on
    "stray '@' in program" while the case scored sim 1.00). This wrapper
    downgrades matching hard failures to warnings and recomputes the
    verdict. Contamination guard: only the oracle's normalized error
    TEXTS cross into the gate — never the oracle source; the engine and
    its verification pipeline are unmodified.
    """

    def __init__(self, inner, exempt_errors, case_id: str = "",
                 exempt_pairs=None):
        self._inner = inner
        self._exempt = [e for e in (exempt_errors or []) if e]
        self._pairs = {p for p in (exempt_pairs or []) if p}
        self._case_id = case_id
        self.exemptions_applied: list[dict] = []

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def _match(self, msg: str):
        hit = next((e for e in self._exempt if e and e in msg), None)
        if hit is not None or not self._pairs:
            return hit
        lines = [ln for ln in msg.splitlines() if ln.strip()]
        keys = _cc_error_keys(msg)
        if lines and len(keys) == len(lines) and all(
                k in self._pairs for k in keys):
            return keys[0]
        return None

    def _calibrate(self, r):
        if r.passed or not (self._exempt or self._pairs):
            return r
        from capybase.verification import VerificationWarning
        kept, moved = [], []
        for f in (r.hard_failures or []):
            msg = getattr(f, "message", "") or ""
            matched = self._match(msg)
            if matched is not None:
                moved.append((f, matched))
            else:
                kept.append(f)
        if not moved:
            return r
        r.hard_failures = kept
        r.passed = not kept
        for f, matched in moved:
            r.warnings = list(getattr(r, "warnings", []) or []) + [
                VerificationWarning(
                    validator=getattr(f, "validator", "") or "oracle_calibrated",
                    message=("[oracle-calibrated] "
                             + (getattr(f, "message", "") or "")))]
        self.exemptions_applied.append({
            "matched": moved[0][1],
            "downgraded": len(moved),
            "remaining_hard": len(kept),
        })
        return r

    def verify(self, *a, **kw):
        return self._calibrate(self._inner.verify(*a, **kw))

    def verify_file(self, *a, **kw):
        return self._calibrate(self._inner.verify_file(*a, **kw))


def _oracle_exempt_errors(probe: dict | None) -> list[str]:
    """The oracle's own compile-error texts from the preflight probe.

    Non-empty only when the oracle probe RAN and failed with a real
    error signature (rc != 0, non-empty sig) while the case was NOT
    toolchain-dead (the sides did not fail identically — the era class
    already owns that shape)."""
    if not probe or probe.get("toolchain_dead"):
        return []
    o = (probe.get("probes") or {}).get("oracle") or {}
    if o.get("rc") in (0, None):
        return []
    return [s for s in (o.get("sig") or []) if s]


_CC_ERROR_KEY_RE = re.compile(r"^\s*(\S+?):\d+:\d+:\s*(error:.*?)\s*$")


def _cc_error_keys(output: str) -> list[str]:
    """Every C/C++ compile error as ``basename|message`` (line and column
    dropped — an unmodified sibling's errors sit at the same lines, but
    the key must not depend on it). -Werror promotions excluded (the
    signature's own law), read from the compile line in ``output``."""
    keys = set()
    for ln in (output or "").splitlines():
        m = _CC_ERROR_KEY_RE.match(ln)
        if m and not _is_promotion_tag(ln, output):
            keys.add(f"{Path(m.group(1)).name}|{m.group(2)}")
    return sorted(keys)


def _oracle_exempt_pairs(probe: dict | None) -> list[str]:
    """TRIAL-R41 fix 3: the oracle's errors in EVERY file (its signature
    keeps only the conflict file's). sqlite-0080's oracle failed only in
    pager.h/wal.h — an empty signature, so the gate went on failing
    every candidate on the tree's own defect. Same preconditions as
    ``_oracle_exempt_errors``."""
    if not probe or probe.get("toolchain_dead"):
        return []
    o = (probe.get("probes") or {}).get("oracle") or {}
    if o.get("rc") in (0, None):
        return []
    return [k for k in (o.get("errors") or []) if k]


def _strip_conflict_regions(content: str) -> tuple[str, int] | None:
    """S29-149/T7: resolve every residual conflict region by taking its
    SMALLER side (the minimal-change side; ties -> ours). The gate-less
    terminal fallback for shapes where no gate can run (the
    prusaslicer GUI-stack class): a marker-free buffer scores honestly
    by sim instead of the row reading GATE_UNAVAILABLE on markers.
    Returns (marker-free content, region count), or None when no
    complete region exists (malformed markers -> don't touch)."""
    lines = content.split("\n")
    out: list[str] = []
    regions = 0
    i, n = 0, len(lines)
    while i < n:
        ln = lines[i]
        if ln.startswith("<<<<<<<"):
            j = i + 1
            while j < n and not lines[j].startswith("======="):
                j += 1
            if j >= n:
                return None
            k = j + 1
            while k < n and not lines[k].startswith(">>>>>>>"):
                k += 1
            if k >= n:
                return None
            ours, theirs = lines[i + 1:j], lines[j + 1:k]
            out.extend(ours if len(ours) <= len(theirs) else theirs)
            regions += 1
            i = k + 1
        else:
            out.append(ln)
            i += 1
    if regions == 0:
        return None
    return "\n".join(out), regions


def _preserve_final_buffer(orch, case, repo: Path, res) -> str:
    """S29-109: persist the case's final buffer and pin it on the row.

    Reads the conflict file from the materialized repo (the exact text
    matches_oracle scores), writes it to the session's
    ``final/resolved-<path>`` (``/`` flattened to ``__``, the flight
    naming convention), and stamps sha256 + byte length on the row. The
    accept-report carries per-unit notes and the validations store
    resolved_text on repair-rung fires only — without this write an
    accepted row's content was unrecoverable post-hoc (the divergence
    study reconstructed 13 of 50 rows). Advisory: a write failure notes
    the reason and never blocks the case. Returns the buffer text (or
    "" when the file is absent).
    """
    import hashlib as _hl
    final = repo / case.path
    content = final.read_text() if final.exists() else ""
    if not content:
        return ""
    raw = content.encode("utf-8")
    res.resolved_sha256 = _hl.sha256(raw).hexdigest()
    res.resolved_bytes = len(raw)
    try:
        final_dir = getattr(orch.paths, "final", None)
        if final_dir is not None:
            final_dir.mkdir(parents=True, exist_ok=True)
            (final_dir / ("resolved-" + case.path.replace("/", "__"))
             ).write_bytes(raw)
    except Exception as exc:  # noqa: BLE001 — preservation is advisory
        res.reason = (res.reason + f" | final-buffer write failed: {exc}"
                      ).strip(" |")
    return content


def _scoring_worktree_sha(repo: Path) -> "str | None":
    """TRIAL-R97-c: the scoring-time worktree fingerprint — the SAME
    recipe the census rows carry (HEAD oid + the full diff), so a
    session gate's fingerprint and the scoring fingerprint compare
    bytes, never mtimes (the mtime touches below never move it)."""
    import hashlib as _hl
    import subprocess as _sp
    try:
        _hd = _sp.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                      capture_output=True, text=True, timeout=15)
        _ws = _sp.run(["git", "-C", str(repo), "diff", "--no-color"],
                      capture_output=True, text=True, timeout=15)
        if _ws.returncode != 0:
            return None
        _matter = ((_hd.stdout.strip() if _hd.returncode == 0 else "")
                   + "\0" + _ws.stdout)
        return _hl.sha1(
            _matter.encode("utf-8", "replace")).hexdigest()[:16]
    except Exception:  # noqa: BLE001 — fingerprint is advisory
        return None


def _session_verified_reuse_row(harness_builds, sha: "str | None"):
    """TRIAL-R97-c (duckdb-0370's law): the SHA-EXACT scoring-reuse
    door — when the session's own pre-continue gate PASSED at the
    very worktree fingerprint the scoring tree now carries, the
    scoring rebuild re-judges byte-identical content and can only
    disagree through nondeterminism; duckdb paid ~444s for that
    tautology and died mid-scoring at sim=0.00. STRICT by design
    (the S30-156b/FU-SEATS-TRIAL anti-lying law stands): reuse fires
    only on an UNEXCUSED, NON-VACUOUS (>=0.15s — the vacuous-pass
    census's own threshold) pass at this sha with NO failing gate at
    the same fingerprint (an equal-sha fail is the lying-build
    divergence class — the redo must run and arbitrate honestly).
    Returns the census row to append, else None."""
    if not sha:
        return None
    gates = [b for b in (harness_builds or [])
             if b.get("site") == "pre_continue_gate"]
    same = [b for b in gates if b.get("worktree_diff_sha") == sha]
    if not same or any(b.get("outcome") == "fail" for b in same):
        return None
    last = same[-1]
    if last.get("outcome") != "pass" or last.get("excused"):
        return None
    dur = last.get("duration_s")
    if dur is not None and dur < 0.15:
        return None  # the nothing-to-retry shape is not build evidence
    return {"site": "runner_c_build", "duration_s": 0.0,
            "outcome": "pass", "label": "scoring",
            "reused": f"session_verified_sha:{sha}",
            "worktree_diff_sha": sha}


def _session_suite_reuse_row(
        events, sha: "str | None") -> "tuple[bool | None, str] | None":
    """The session's suite verdict on exactly this content.

    The session's gate runs the registered suite on the tree it judges
    (the gate's second stage; ``suite_gate`` in the journal). When the
    tree the session left is that content — the same tree id, which
    survives the continue that commits it — the verdict is already in:
    a pass or a fail, it stands, and the suite is not run again on it. A
    re-run here could only disagree through the suite's own
    nondeterminism, and a failure flipped to a pass would read as a PASS
    row for a commit the gate had refused (the verdict law passes any row
    whose suite passed). Content the session never gated returns None:
    the scoring stage runs the suite itself, as before.

    Returns (verdict, the tail of the gate's output), else None.
    """
    if not sha:
        return None
    last = None
    for e in events or []:
        if getattr(e, "event_type", None) != "suite_gate":
            continue
        payload = getattr(e, "payload", None) or {}
        if payload.get("content_sha") == sha:
            last = payload
    if last is None:
        return None
    outcome = last.get("outcome")
    verdict = (True if outcome == "pass"
               else False if outcome == "fail" else None)
    return verdict, str(last.get("tail") or "")[-600:]


def _last_suite_gate_outcome(events) -> str:
    """The session's last suite gate: pass, fail, timeout or undecided;
    empty when the session gated no content."""
    last = ""
    for e in events or []:
        if getattr(e, "event_type", None) == "suite_gate":
            last = str((getattr(e, "payload", None) or {}).get("outcome")
                       or "")
    return last


def _touch_session_written(repo: Path, case: Case,
                           session_events) -> None:
    """S30-156b: freshen the scoring build against stale object files.

    The session's failed pre-continue build compiles the tree WITHOUT
    writing source files, leaving ``.o`` artifacts NEWER than the
    resolved buffer; the runner's C build then short-circuits ("nothing
    to do") and records compiles=True for a buffer the compiler
    rejects — and the S28-253 fresh-gate flip trusts that flag. Touch
    every source file the session actually wrote (the case's own paths
    plus the file_written / file_removed / micro_cegis_patch journal
    paths, existence-filtered) so the build recompiles them: compiles
    reflects the shipped buffer again. The _invalidate_pycache
    doctrine (orchestrator.py): mtime is cache state, not evidence.
    """
    paths = {case.path}
    if getattr(case, "conflict_path", None):
        paths.add(case.conflict_path)
    for ev in session_events:
        if getattr(ev, "event_type", None) not in (
                "file_written", "file_removed", "micro_cegis_patch"):
            continue
        p = (getattr(ev, "payload", None) or {}).get("path")
        if p:
            paths.add(p)
    for rel in paths:
        f = repo / rel
        try:
            if f.is_file():
                os.utime(f, None)
        except OSError:
            pass  # racing cleanup — the build's own stat is authoritative


def _touch_gate_failed_sources(repo: Path, session_events) -> int:
    """FU-SEATS-TRIAL build-reconcile: force the scoring build to
    RE-JUDGE exactly the translation units the in-session gate failed
    on.

    The divergence census (9 equal-fingerprint gate-fail/runner-pass
    rows across 5 cases): the gate's make fails on a TU, the runner's
    later make passes the same content because incremental state says
    nothing-to-retry (or recompiles a different slice) — one build is
    lying and the row could not tell which. Touching the ERROR-NAMED
    source files (the gcc ``path:line:col: error`` shapes in the
    failing build gates' diagnostics, normalized against the repo
    root) forces the runner's make to recompile those TUs: a real
    error fails the runner too (a consistent row); a stale-state
    error passes legitimately (a divergence the census can trust as
    genuine). Returns how many sources were freshened.
    """
    rel: list[str] = []
    _err_re = re.compile(
        r"([^\s:]+?\.[ch]\+\*)(?::\d+:\d+:\s*(?:fatal\s+)?error)"
        r"|([^\s:]+?\.[chp])(?::\d+:\d+:\s*(?:fatal\s+)?error)",
        re.IGNORECASE)
    for ev in session_events or []:
        if getattr(ev, "event_type", None) != "tests_finished":
            continue
        p = getattr(ev, "payload", None) or {}
        if not p.get("build_gate") or p.get("passed"):
            continue
        blob = "\n".join(
            str(p.get(k) or "") for k in
            ("diagnostics", "stderr_tail", "stdout_tail", "verdict_summary"))
        for m in _err_re.finditer(blob):
            path = (m.group(1) or m.group(2) or "").strip()
            if path:
                rel.append(path)
    n = 0
    prefix = str(repo) + "/"
    for raw in rel:
        # absolute log paths normalize to repo-relative; the ./ form too
        cand = raw[2:] if raw.startswith("./") else raw
        if cand.startswith(prefix):
            cand = cand[len(prefix):]
        f = repo / cand
        try:
            if f.is_file():
                os.utime(f, None)
                n += 1
        except OSError:
            pass
    return n


# S28-140 part 1: the oracle-calibrated gate. Opt-in until TRIAL-R41
# fix 3 ("check that the human's resolution builds before trusting any
# build gate"): the S28-164 targeted rerun measured it (four PASS
# conversions, zero failures introduced) and sqlite-0080 showed the
# cost of the default — a gate that failed the ORACLE drove the
# session's repairs and takeover declines. Default ON;
# CAPYBASE_ORACLE_CALIBRATE=0 restores the uncalibrated gate.
_ORACLE_CALIBRATE = os.environ.get("CAPYBASE_ORACLE_CALIBRATE", "1") != "0"
# S28-162: the relaxed floor band A/B (default off; --relaxed-floor).
_RELAXED_FLOOR = False
# RR36-13: the classifier's live tree(s) — the classify-only branch exits
# before the resolution loop's SIGTERM/SIGINT handlers exist, so a
# `timeout`-killed classify sweep skipped _classify_case's finally and
# leaked the tree; its own handler drains this set.
_CLASSIFY_LIVE: set = set()


def _setup_failure_reason(exc: Exception) -> str:
    """S30-143: the setup-failure row reason, with ENOSPC self-diagnosis.

    "No space left on device" on tmpfs is usually INODES not bytes
    (the clickhouse class: an 89k-file tree + its git objects
    transiently exceed a heavily-used tmpfs), and a truncated
    git-add error names neither resource. The doctrine (the
    clickhouse-0003 SETUP_FAILED precedent): infrastructure failures
    are diagnosable from the row alone — so the reason carries the
    scratch filesystem's free bytes AND free inodes plus the
    relocation lever (CAPYBASE_WORKTREE_DIR).
    """
    reason = f"setup failed: {type(exc).__name__}: {str(exc)[:100]}"
    if "No space left on device" in str(exc):
        fs = os.statvfs(worktree_root())
        reason += (
            f" [ENOSPC: scratch "
            f"{fs.f_bavail * fs.f_frsize // (1 << 30)}G bytes free, "
            f"{fs.f_ffree} inodes free — big-tree corpora: relocate "
            "with CAPYBASE_WORKTREE_DIR]")
    return reason


# ---------------------------------------------------------------------------
# The verdict law's evidence (2026-11-25)
#
# PASS means one thing in a trial: the case's conflict was resolved, the
# tree built, and the test suite registered for the case's family passed.
# The functions below gather that evidence on the row; _verdict_law reads
# it. Similarity to the human's resolution is recorded and decides nothing.
# ---------------------------------------------------------------------------

def _scoring_gate_command(case: Case) -> str:
    """The build command the scoring build runs for a C/C++ case — the same
    resolution ``_c_builds`` makes: the adaptively detected command, narrowed
    to the targeted per-file template where the family has one."""
    cmd = clamp_build_jobs(
        _DETECTED_BUILD_CMD.get(case.id)
        or C_BUILD_COMMANDS.get(case.dataset, ""))
    template = _C_BUILD_TARGETS.get(case.dataset, "")
    if template:
        from pathlib import PurePosixPath as _PP
        cmd = template.format(stem=_PP(case.path).stem)
    return cmd


def _decode(b) -> str:
    return b.decode("utf-8", "replace") if isinstance(b, bytes) else (b or "")


def _text_gate(repo: Path, case: Case, text: str, crate_source) -> "tuple[bool | None, str]":
    """Run the case's compile gate with ``text`` in the conflict's place.

    Returns True (it built), False (it did not), None (no gate, or the gate
    could not finish), and what happened. A build that passes only because
    its errors are excused did not pass.
    """
    if case.language in ("c", "cpp", "c++"):
        cmd = _scoring_gate_command(case)
        if not cmd or cmd == "true":
            return None, "no_build_command"
        _C_BUILD_EXCUSE.pop(case.id, None)
        try:
            built = _c_builds(repo, case)
        except Exception as exc:  # noqa: BLE001 — a gate that raised did not finish
            return None, f"build_error: {type(exc).__name__}"
        if built is None:
            return None, ("build_timeout"
                          if case.id in _C_BUILD_TIMED_OUT
                          else "build_did_not_run")
        excuse = _C_BUILD_EXCUSE.get(case.id)
        if excuse:
            return False, f"build_failed: excused {excuse}"
        return (True, "") if built else (False, "build_failed")
    if case.language == "python":
        if not str(case.path).endswith(".py"):
            return None, "no_compile_step"
        return ((True, "") if _py_compiles(text)
                else (False, "python_compile_failed"))
    if case.language == "rust":
        if crate_source is None:
            return None, "no_crate"
        try:
            proc = _run_shell_tree(_rust_gate_command(case),
                                   cwd=str(repo), timeout=1800)
        except subprocess.TimeoutExpired:
            return None, "build_timeout"
        except Exception as exc:  # noqa: BLE001 — the gate could not run
            return None, f"build_error: {type(exc).__name__}"
        if proc.returncode == 0:
            return True, ""
        if proc.returncode in (126, 127):
            return None, "cargo_unavailable"
        # where the family registers no gate the bare check spoke: its
        # refusal is named, never passed off as the registered build's
        return False, ("cargo_check_failed" if cargo_check_command(case.dataset)
                       else "bare_cargo_check_failed")
    return None, "no_compile_step"


def _shipped_build_state(repo: Path, case: Case, content,
                         c_builds_result, excused, crate_source) -> "tuple[str, str]":
    """(state, cause) of the gate the SHIPPED content faced.

    ``c_builds_result`` is the scoring build already run for a C/C++ case;
    every other language's gate is run here on the shipped text.
    """
    if not content:
        return "none", "nothing_shipped"
    if case.language in ("c", "cpp", "c++"):
        cmd = _scoring_gate_command(case)
        if not cmd or cmd == "true":
            return "unavailable", "no_build_command"
        if c_builds_result is True:
            if excused:
                return "fail", f"build_failed: excused {excused}"
            return "pass", ""
        if c_builds_result is False:
            return "fail", "build_failed"
        return "unavailable", ("build_timeout"
                               if case.id in _C_BUILD_TIMED_OUT
                               else "build_did_not_run")
    built, why = _text_gate(repo, case, content, crate_source)
    if built is True:
        return "pass", ""
    if built is False:
        return "fail", why
    return ("none" if why == "no_compile_step" else "unavailable"), why


def _run_registered_tests(repo: Path, case: Case) -> "tuple[bool | None, str]":
    """Run the case's registered test suite in the tree at ``repo``.

    The verdict is ``suite_verdict``'s: True only on a zero exit whose output
    carries the family's success line. The second element is the tail of the
    output, for the row.
    """
    if not case.test_command:
        return None, ""
    try:
        # lift_as_limit: the suite runs up to the hard limit the case child
        # was given for it (its own ceiling, _SUITE_AS_LIMIT), not under the
        # session's
        proc = _run_shell_tree(
            clamp_build_jobs(case.test_command), cwd=str(repo),
            timeout=case.test_timeout or 1800, lift_as_limit=True)
    except subprocess.TimeoutExpired as exc:
        return None, (_decode(exc.stdout) + _decode(exc.stderr))[-600:]
    except Exception as exc:  # noqa: BLE001 — a suite that could not run
        return None, f"{type(exc).__name__}: {str(exc)[:160]}"
    out = _decode(proc.stdout) + _decode(proc.stderr)
    return suite_verdict(case.dataset, proc.returncode, out), out[-600:]


#: Why the pristine baseline's gate failed, per case: the era cause names the
#: bare check where that, and no registered gate, refused the human's
#: resolution.
_BASELINE_GATE_CAUSE: dict[str, str] = {}


def _pristine_baseline(repo: Path, case: Case,
                       crate_source) -> "tuple[bool | None, bool | None] | None":
    """The PRISTINE tree under the case's own build gate and registered suite.

    Puts the human's resolution in the conflict's place, runs the same gate
    and (when it passed) the same suite, and restores whatever stood there.
    Returns (build, tests), each True, False or None; None altogether when
    the probe itself could not run. A tree that is not green here was broken
    before the merge touched it: its failures are the environment's.
    """
    target = repo / case.path
    saved = target.read_bytes() if target.exists() else None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(case.expected_resolved, encoding="utf-8")
        built, _why = _text_gate(repo, case, case.expected_resolved, crate_source)
        _BASELINE_GATE_CAUSE[case.id] = _why
        tests = (_run_registered_tests(repo, case)[0]
                 if built is True and case.test_command else None)
        return built, tests
    except Exception:  # noqa: BLE001 — no verdict
        return None
    finally:
        if saved is not None:
            target.write_bytes(saved)


def _baseline_contradicted(reading, output_tests_result: bool | None) -> bool:
    """True when the pristine tree's ``reading`` failed and the registered
    suite passed on the tree the resolution shipped in.

    Two readings of one tree that disagree are not settled by the first.
    A pristine suite that fails in a second while the same suite passed a
    moment earlier on the same tree failed for the environment's reason —
    a lock, a cold cache, the network — and a terminal ERA_DEAD written on
    that one reading hid a scored row (three rows of the s30 record). So
    the baseline is read once more before the verdict is written; the
    second reading is the row's, whichever way it goes. No contradiction —
    the suite did not pass on the resolution's tree, or the pristine tree
    was green, or nothing was read — and the first reading stands alone.
    """
    if reading is None or output_tests_result is not True:
        return False
    built, tests = reading
    return built is False or tests is False


def _era_cause_detail(r: "CaseResult") -> str:
    """Why a verified-nowhere row is ERA_DEAD, from the baseline's facts."""
    if r.baseline_build is False:
        if _BASELINE_GATE_CAUSE.get(r.id) == "bare_cargo_check_failed":
            return "pristine_tree_does_not_build_under_bare_check"
        return "pristine_tree_does_not_build"
    if r.baseline_build is None:
        return "pristine_tree_build_undecided"
    if r.baseline_tests is False:
        return "pristine_tree_suite_fails"
    if r.baseline_tests is None:
        return "pristine_tree_suite_undecided"
    return "unverified"


def _verdict_law(r: "CaseResult", chain: str) -> str:
    """The campaign's verdict law, applied after the diagnostic chain.

    PASS means one thing: the conflict was resolved, the tree built, and the
    test suite registered for the case's family passed.

      ERA_DEAD        the gate could not run here, or the PRISTINE tree is
                      not green under the same build and suite (era_cause
                      says which). A case failure: never a PASS.
      BUILD_FAILURE   the pristine tree is green and the resolution broke
                      the build.
      TEST_FAILURE    the pristine tree is green and the resolution broke
                      the suite.
      PASS            built, and the registered suite passed.
      UNVERIFIED      the pristine tree is green and this resolution's suite
                      could not decide.
      anything else   the resolver's own non-success, as the chain labelled
                      it: no marker-free resolution to verify.
    """
    if r.terminal_reason in ("SAFE_SKIP", "SETUP_FAILED", "INFRA_LOST"):
        return chain
    if chain == "CASE_TIMEOUT":
        return chain
    cause = ""
    if getattr(r, "toolchain_dead", False):
        cause = "toolchain_dead"
    elif getattr(r, "era_header_dead", False):
        cause = "era_header_dead"
    elif chain in ("ESCALATE_TOOLCHAIN", "GATE_UNAVAILABLE"):
        cause = chain.lower()
    elif r.build_state == "unavailable":
        # a cause already named at setup is more specific than the class
        cause = r.era_cause or r.build_cause or "build_unavailable"
    if cause:
        r.era_cause = cause
        return "ERA_DEAD"
    if r.marker_free is not True:
        return chain
    if not r.test_registered:
        # No suite is registered for this case's family, so nothing vouches
        # for the resolution.
        return "UNVERIFIED"
    if r.build_state in ("pass", "none") and r.output_tests is True:
        return "PASS"
    green = (r.baseline_build is True and r.baseline_tests is True)
    if green:
        if r.build_state == "fail":
            return "BUILD_FAILURE"
        if r.output_tests is False:
            return "TEST_FAILURE"
        if r.output_tests is None:
            return "UNVERIFIED"
    r.era_cause = _era_cause_detail(r)
    return "ERA_DEAD"


def _split_unregistered(cases: "list[Case]") -> "tuple[list[Case], list[Case]]":
    """(admitted, not admitted) by the entry law: a case is admitted to a
    trial only when its family has a registered test suite."""
    return ([c for c in cases if c.test_command],
            [c for c in cases if not c.test_command])


def _unregistered_families(unregistered: "list[Case]") -> str:
    """The not-admitted cases by family, as ``family count, ...``, for the
    entry law's refusal and its draw warning."""
    from collections import Counter
    by_family = Counter(c.dataset for c in unregistered)
    return ", ".join(f"{k} {v}" for k, v in sorted(by_family.items()))


def _verdict_facts(r: "CaseResult") -> str:
    """The evidence behind a row's verdict, for the per-case line: the gate
    the shipped content faced, the registered suite's result, the pristine
    tree's, and the cause when the row is ERA_DEAD."""
    parts = [f"build={r.build_state or '-'}"]
    if r.test_registered:
        parts.append(f"tests={r.output_tests}")
    if r.baseline_build is not None or r.baseline_tests is not None:
        parts.append(f"pristine=({r.baseline_build},{r.baseline_tests})")
    cause = r.era_cause or (r.build_cause if r.build_state == "unavailable" else "")
    if cause:
        parts.append(f"cause={cause}")
    return "  ".join(parts)


def run_case(case: Case, client: OpenAICompatibleClient, *,
             flights_dir: Path | None = None,
             td: str | None = None,
             crate_source: Path | None = None) -> CaseResult:
    """Run one case. ``td`` is a pre-created temp dir (D3: the main thread owns
    cleanup so a timeout-abandoned daemon thread doesn't leak the temp tree).
    When ``td`` is None, a temp dir is created AND cleaned up within this call
    (the pre-D3 behavior, for non-timeout callers).
    ``crate_source``: when provided, the full crate tree at merge_sha is
    extracted into the temp repo so cargo check can run."""
    res = _stamp_row(CaseResult(
        id=case.id, language=case.language, dataset=case.dataset))
    res.conflict_region_count = case.marker_original.count("<<<<<<<")
    t0 = time.time()
    # Sprint-20 S20.2: a case already classified toolchain-era by an
    # earlier repeat skips even materialization — the pristine sides and
    # the oracle are identical across repeats by construction.
    _cached_probe = _TOOLCHAIN_PROBE_CACHE.get(case.id)
    if _cached_probe is not None and _cached_probe.get("toolchain_dead"):
        return _mark_toolchain_dead(res, _cached_probe, t0)
    # R50-EXPERIMENT IC-A: the oracle-dead skip rides the same
    # cross-repeat cache branch as toolchain-dead (the probe triple and
    # its verdict are content-invariant across repeats by construction).
    if _cached_probe is not None and _cached_probe.get("tree_unbuildable"):
        return _mark_tree_unbuildable(res, _cached_probe, t0)
    owns_td = td is None
    if owns_td:
        # Worktrees live on the DISK-BACKED /var/tmp/capy-rw
        # (RR51-10: /tmp is tmpfs=RAM — the AGENTS.md law after the
        # OOM; the old "fast builds, wiped on reboot" rationale is
        # the retired design story). Env-overridable.
        td = tempfile.mkdtemp(
            prefix="capy-rw-",
            dir=_worktree_dir())
    # Sprint-27: offline + lint-capped env scoped to THIS case when its
    # deps vendored (the 2019 rustdoc drift needs --cap-lints; the vendor
    # needs offline). Previously set process-wide on the first vendored
    # case — LEAKING into every later rust case: a cold-cache non-vendored
    # case would fail cargo resolution OFFLINE and era-exit falsely (the
    # 0008 chain's sibling hazard). Restored in the finally below.
    _prev_net = os.environ.get("CARGO_NET_OFFLINE")
    _prev_rustflags = os.environ.get("RUSTFLAGS")
    try:
        repo = Path(td) / "r"
        try:
            _phase_stamp(case.id, "materialize")
            _materialize_case(case, repo, crate_source=crate_source)
            res.materialization = _MATERIALIZATION_DIAG.get(case.id)
            res.submodules = _SUBMODULE_DIAG.get(case.id)
            if _DEP_RELAX_DIAG.get(case.id):
                res.dep_relax_rounds = (
                    _DEP_RELAX_DIAG[case.id].get("rounds") or [])
            if (repo / "vendor").is_dir():
                os.environ["CARGO_NET_OFFLINE"] = "true"
                os.environ["RUSTFLAGS"] = "--cap-lints warn"
        except _NoConflictError as exc:
            res.elapsed = time.time() - t0
            res.materialization = _MATERIALIZATION_DIAG.get(case.id)
            # Sprint-22 P1: git resolved cleanly — nothing to resolve.
            # Mark as SAFE_SKIP (excluded from the real-conflict
            # denominator) instead of counting it as a failure.
            res.escalated = True
            res.terminal_reason = "SAFE_SKIP"
            res.reason = f"skipped (no conflict): {exc}"
            return res
        except Exception as exc:
            res.elapsed = time.time() - t0
            res.materialization = _MATERIALIZATION_DIAG.get(case.id)
            res.reason = _setup_failure_reason(exc)
            res.escalated = True
            return res
        # 2026-11-25: a compiled case whose tree has no working build
        # command has no gate here. Nothing in it can be built or tested,
        # so no resolution could be verified: the row is ERA_DEAD at setup
        # and the session is not run (the posture of a toolchain-dead
        # case). The prepare's own diagnosis rides the row.
        if case.language in ("c", "cpp", "c++"):
            _gate = _scoring_gate_command(case)
            if not _gate or _gate == "true":
                res.elapsed = time.time() - t0
                res.build_state = "unavailable"
                res.build_cause = "no_build_command"
                res.test_registered = bool(case.test_command)
                _prep = _PREPARE_DIAG.get(case.id) or {}
                res.prepare_diag = dict(_prep) or None
                res.era_cause = ("prepare_failed" if _prep
                                 else "build_system_undetectable")
                _tail = " ".join(str(_prep.get("stderr_tail") or "").split())
                res.reason = (
                    "era-dead at setup: the tree has no working build "
                    "command ({}), so nothing in it can be built or "
                    "tested here{}". res.era_cause,
                    f"; prepare rc={_prep.get('rc')}: {_tail[-240:]}"
                    if _tail else "")
                return res
        # Sprint-20 S20.2: toolchain-era preflight — one probe triple per
        # case (cached across repeats), strictly before the pipeline
        # spends any budget. Declines to classify on anything short of
        # identical real compile errors on both sides AND an oracle
        # failure; passable cases are behavior-identical (the probes
        # restore the conflicted file byte-exact and warm the build).
        # S28-171(1): the harness's own builds are instrumented (site-
        # tagged, durations) — the session journal cannot see them, so
        # the wall-time census reads them from the row.
        _harness_builds: list = []

        def _timed_harness_build(site: str, fn, *args, **kwargs):
            # S28-191(3): a build that RAISES (the timeout path —
            # _run_shell_tree re-raises TimeoutExpired) must still land
            # in the census: previously the entry vanished and the
            # caller's `_harness_builds[-1]` mislabelled the PREVIOUS
            # site's entry.
            _t0 = time.time()
            try:
                out = fn(*args, **kwargs)
            except Exception:
                _harness_builds.append({
                    "site": site, "duration_s": round(time.time() - _t0, 1),
                    "outcome": "timeout"})
                raise
            _harness_builds.append(
                {"site": site, "duration_s": round(time.time() - _t0, 1)})
            return out

        # TRIAL-R89 (tree_unbuildable) / TRIAL-R92 (era-header): the
        # per-era retry as ONE closure — rebuild the case's tree on the
        # MERGE-TREE baseline (the human merge's own tree, buildable by
        # construction, its fixups in it) and re-probe fresh. Returns
        # the FRESH probe dict when the rebuild ran, else None (a
        # failed retry latches per_era_retry_failed on the input —
        # repeat runs never re-grind). Gated on the pre_merge baseline
        # (retrying an unarmed case's merge baseline with itself is a
        # no-op) and a crate source. The provenance leak is stamped by
        # the CALLER on success — never silent.
        def _per_era_retry(cached_probe):
            if (cached_probe.get("per_era_retry_failed")
                    or crate_source is None
                    or (_MATERIALIZATION_DIAG.get(case.id) or {}).get(
                        "baseline") != "pre_merge"):
                return None
            import shutil as _sh_retry
            _t0_retry = time.time()
            _rebuilt = False
            try:
                _sh_retry.rmtree(repo, ignore_errors=True)
                _materialize_conflict(
                    case, repo, crate_source=crate_source,
                    pre_merge_baseline=False)
                _rebuilt = True
            except Exception:
                _rebuilt = False
            _harness_builds.append({
                "site": "per_era_rematerialize",
                "duration_s": round(time.time() - _t0_retry, 1),
                "outcome": "rebuilt" if _rebuilt else "failed"})
            if not _rebuilt:
                cached_probe["per_era_retry_failed"] = True
                return None
            _phase_stamp(case.id, "toolchain_probe")
            _rp = _timed_harness_build(
                "toolchain_probe", _toolchain_era_probe,
                repo, case, has_crate=crate_source is not None)
            _harness_builds[-1]["outcome"] = (
                "dead" if (_rp or {}).get("toolchain_dead")
                else ("unbuildable" if (_rp or {}).get(
                    "tree_unbuildable") else "pass"))
            return _rp

        # S28-268: the era signature memo — when run N recorded that this
        # case's terminal gate failures were a symbol-subset of the
        # probe's side failures (the era errors known before the first
        # draw), run N+1 classifies at setup WITHOUT re-running the probe
        # builds. Validity: the spec content hash + the armed-flag
        # fingerprint (arms changes re-probe).
        if _ERA_PRESCREEN and _cached_probe is None:
            _memo_entry = _era_memo_load().get(case.id) or {}
            if (_memo_entry.get("spec_sha") == _era_spec_sha(case)
                    and _memo_entry.get(
                        "flags_fp") == _ERA_FLAGS_FINGERPRINT):
                res.harness_builds = _harness_builds or None
                return _mark_era_header_dead(
                    res, _memo_entry.get("screen") or {}, t0)

        if _cached_probe is None:
            _phase_stamp(case.id, "toolchain_probe")
            _cached_probe = _timed_harness_build(
                "toolchain_probe", _toolchain_era_probe,
                repo, case, has_crate=crate_source is not None)
            _harness_builds[-1]["outcome"] = (
                "dead" if (_cached_probe or {}).get("toolchain_dead")
                else ("unbuildable" if (_cached_probe or {}).get(
                    "tree_unbuildable")
                else ("declined" if _cached_probe is not None
                      else "skipped")))
            _TOOLCHAIN_PROBE_CACHE[case.id] = _cached_probe
        if _cached_probe is not None and _cached_probe.get("toolchain_dead"):
            # S28-171(1) review: carry the probe's own instrumentation —
            # the early return precedes the scoring block's assignment.
            res.harness_builds = _harness_builds or None
            return _mark_toolchain_dead(res, _cached_probe, t0)
        if _cached_probe is not None and _cached_probe.get(
                "tree_unbuildable"):
            # TRIAL-R89 (duckdb-0194's commission; R79's registered
            # toolchain-probe-failure -> merge-baseline retry): the
            # leak-free pre-merge baseline's era-mix killed the tree
            # (the V1_4_5 pocket: 413 both-changed overlays). The
            # retry closure rebuilds on the MERGE-TREE baseline; the
            # leak is stamped in the diag — never silent, strictly
            # better than an INFRA row that consults no one.
            _rp = _per_era_retry(_cached_probe)
            if _rp is not None and not (
                    _rp.get("toolchain_dead")
                    or _rp.get("tree_unbuildable")):
                _MATERIALIZATION_DIAG.setdefault(
                    case.id, {}).update({
                        "per_era_retry": "merge_baseline",
                        "baseline": "merge(per_era_retry)"})
                _cached_probe = _rp
                _TOOLCHAIN_PROBE_CACHE[case.id] = _rp
                print(f"  [per-era retry] {case.id}: merge-baseline"
                      f" tree builds — case proceeds (leak stamped"
                      f" in materialization)", flush=True)
            elif _rp is not None:
                _cached_probe["per_era_retry_failed"] = True
                _TOOLCHAIN_PROBE_CACHE[case.id] = _cached_probe
        if _cached_probe is not None and _cached_probe.get(
                "tree_unbuildable"):
            # R50-EXPERIMENT IC-A: the oracle-dead row — infra-class,
            # the resolver never consulted (0122: the pre-merge baseline
            # carried a transiently-broken upstream parent; six causal
            # rounds and a wrong ESCALATE were the old outcome).
            res.harness_builds = _harness_builds or None
            return _mark_tree_unbuildable(res, _cached_probe, t0)
        if _cached_probe is not None:
            # Declined classification — still recorded for the audit trail
            # (the harvest census reads per-case probe outcomes).
            res.toolchain_probe = _cached_probe
            # S28-243.2 (queue item 6, CAPYBASE_ERA_PRESCREEN=1): the
            # era-header pre-screen — compose with the probe's held
            # side-build failures; a case whose ORACLE references
            # tree-absent APIs is unpassable in-place, classified BEFORE
            # any model budget.
            if _ERA_PRESCREEN:
                _screen = _era_header_screen(repo, case, _cached_probe)
                if _screen and _screen.get("era_header_dead"):
                    # TRIAL-R92 (duckdb-0207): the SAME root cause as the
                    # V1_4_5 pocket caught by a different classifier —
                    # the oracle repeats an API the tree's compiler
                    # rejects. The per-era retry gets this branch too:
                    # rebuild on the merge baseline (the human merge
                    # compiled against these APIs by construction) and
                    # RE-SCREEN. Cleared → the case proceeds (leak
                    # stamped); still dead → the honest mark stands.
                    _still_dead = True
                    _rp = _per_era_retry(_cached_probe)
                    if _rp is not None:
                        _rescreen = _era_header_screen(repo, case, _rp)
                        if not (_rescreen or {}).get("era_header_dead"):
                            _still_dead = False
                            _MATERIALIZATION_DIAG.setdefault(
                                case.id, {}).update({
                                    "per_era_retry": "merge_baseline",
                                    "baseline": "merge(per_era_retry)"})
                            _cached_probe = _rp
                            _TOOLCHAIN_PROBE_CACHE[case.id] = _rp
                            print(f"  [per-era retry] {case.id}: merge-"
                                  f"baseline tree clears the era-header "
                                  f"screen — case proceeds (leak stamped)",
                                  flush=True)
                    if _still_dead:
                        if _rp is not None:
                            _cached_probe["per_era_retry_failed"] = True
                            _TOOLCHAIN_PROBE_CACHE[case.id] = _cached_probe
                        res.harness_builds = _harness_builds or None
                        res.toolchain_probe = {
                            **(_cached_probe or {}),
                            "era_header_screen": _screen}
                        # S28-312/316: store HERE — the scoring-tail writer's
                        # toolchain_probe precondition excludes the duckdb GU
                        # family (no toolchain_probe), so the memo never cached
                        # the rows it was built for. The read path at the top of
                        # the pre-screen expects exactly this entry shape.
                        try:
                            _era_memo_store(case.id, {
                                "spec_sha": _era_spec_sha(case),
                                "flags_fp": _ERA_FLAGS_FINGERPRINT,
                                "screen": _screen,
                            })
                        except Exception:  # noqa: BLE001 — cache is best-effort
                            pass
                        return _mark_era_header_dead(res, _screen, t0)
        cfg = _config_for(case, has_crate=crate_source is not None)
        if _RELAXED_FLOOR:
            cfg.future.enable_floor_relaxed_band = True
        engine = ResolutionEngine(cfg.model, client=client)
        orch = Orchestrator(cfg, repo=str(repo), resolution_engine=engine,
                            out=lambda *_a, **_k: None)
        # RR35-24 at the fourth door (see _config_for's stash): the
        # audit fact rides every session journal, never blocking.
        _cal = globals().get("_CAL_REPORT")
        if _cal:
            try:
                from capybase.provider_config import (
                    calibration_applied_payload)
                orch.journal.emit(
                    "calibration_applied",
                    calibration_applied_payload(_cal))
            except Exception:  # noqa: BLE001
                pass

        # S28-170(1): capture the session's events in memory — the
        # compile-evidence-missing guard reads them after the run.
        _session_events: list = []
        try:
            orch.journal.subscribe(_session_events.append)
        except Exception:  # noqa: BLE001 — capture is best-effort
            pass
        # S28-140 part 1: oracle-calibrated validation (opt-in). The
        # preflight's oracle probe ran above; its error texts become the
        # exemption set the gate downgrades to warnings.
        if _ORACLE_CALIBRATE:
            _ex = _oracle_exempt_errors(_cached_probe)
            _pairs = _oracle_exempt_pairs(_cached_probe)
            if _ex or _pairs:
                orch.verification = _OracleCalibratedVerification(
                    orch.verification, _ex, case_id=case.id,
                    exempt_pairs=_pairs)
        try:
            _phase_stamp(case.id, "session")
            # R35 (the R34-F3 hunt): the harness python's RSS at each
            # case start — the accumulation curve across cases names
            # whether the 16-24GB growth is gradual (a cross-case leak)
            # or a single-case spike (the php firehose class).
            try:
                with open("/proc/self/status") as _st:
                    for _ln in _st:
                        if _ln.startswith("VmRSS"):
                            print(f"[mem] {case.id} session-start "
                                  f"{_ln.split()[1]} kB", flush=True)
                            break
            except Exception:  # noqa: BLE001 — diagnostic only
                pass
            step = orch.run()
            res.escalated = bool(step.escalated)
            res.reason = step.reason or ""
            # Mechanism reporting: who produced the accepted candidates
            # (the results histogram). Single-step scenarios: the last
            # step's outcomes are the case's units.
            try:
                (res.resolution_bucket,
                 res.provenance_mix) = classify_resolution_bucket(
                    getattr(step, "outcomes", None))
            except Exception:  # noqa: BLE001 — reporting is advisory
                res.resolution_bucket, res.provenance_mix = "", {}
        except Exception as exc:
            # A swallowed orchestrator exception is undiagnosable from the
            # truncated reason alone (jsonc-0001's TypeError hid for a whole
            # soak). Print the full traceback to stderr — it lands in the
            # per-case log next to the summary.
            import traceback as _tb
            _tb.print_exc()
            res.escalated = True
            res.reason = f"orch raised: {type(exc).__name__}: {str(exc)[:100]}"
        # The tree the session left, as the content identity its suite gate
        # keys on — read here, before anything below is done to the tree.
        _session_content_sha = worktree_content_sha(repo)
        # FR2a flight recorder: copy the per-case session artifacts out of the
        # temp repo. The session root contains the full §1 artifact list.
        res.session_id = getattr(orch, "session_id", "")
        # S28-140 part 1: journal the calibration outcomes for the census.
        _cal = getattr(orch.verification, "exemptions_applied", None)
        if _cal:
            try:
                orch.journal.emit(
                    "oracle_calibrated_exemption",
                    {"applied": len(_cal), "detail": _cal[:5]},
                    step_index=getattr(orch, "step", 0))
            except Exception:  # noqa: BLE001 — journaling is advisory
                pass
        # S29-109: the final-buffer preservation. The scored text IS this
        # buffer (matches_oracle reads it below), but the accept-report
        # carries per-unit notes and the validations store resolved_text
        # on repair-rung fires only — an accepted row's final content was
        # unrecoverable post-hoc (37 of the 50 divergence-study rows).
        # Write it into the session's final/ BEFORE the flight copy so
        # both the session root and the flight carry it, and pin its sha
        # on the row.
        content = _preserve_final_buffer(orch, case, repo, res)
        if (_TERMINAL_MARKER_STRIP and res.escalated and content
                and "<<<<<<<" in content):
            _stripped = _strip_conflict_regions(content)
            if _stripped is not None:
                content, _regions = _stripped
                res.marker_strip_regions = _regions
                try:
                    (repo / case.path).write_text(content, encoding="utf-8")
                except Exception:  # noqa: BLE001 — best-effort
                    pass
        if flights_dir is not None and res.session_id:
            try:
                import shutil
                dest = flights_dir / "flights" / case.id / res.session_id
                src = getattr(orch.paths, "root", None)
                if src is not None and src.exists():
                    shutil.copytree(src, dest, dirs_exist_ok=True)
                # D5 (M15-8's registered follow-up): the FABRIC STORE —
                # the session journal replayed into the evidence fabric
                # and saved beside the flight (fabric.json). The journal
                # stays the audit surface; the store makes the fabric
                # directly loadable without replay (from_journal
                # equivalence pinned in test_evidence_fabric).
                try:
                    from capybase.evidence_fabric import Fabric
                    jpath = dest / "journal.jsonl"
                    if jpath.exists():
                        Fabric.from_journal(str(jpath)).save(
                            str(dest / "fabric.json"))
                except Exception:  # noqa: BLE001 — the store is advisory
                    pass
            except Exception as exc:  # noqa: BLE001 — flight recorder is advisory
                res.reason = (res.reason + f" | flight copy failed: {exc}").strip(" |")
        # S28-170(1): the compile-evidence-missing guard — an escalated
        # session whose acceptance_trust proposed FOR REVIEW on missing
        # compile evidence AND whose gate build timed out measured the
        # environment, not the resolver.
        if res.escalated:
            res.compile_evidence_missing = _compile_evidence_missing(
                _session_events)
        # S28-173(3): the splice's preservation-net flag (eval-only).
        res.splice_loser_dropped = any(
            getattr(e, "event_type", None) == "splice_loser_dropped"
            for e in _session_events)
        # S28-194: carry the engine's acceptance trust onto the row
        # (last acceptance_trust event wins — the splice_loser_dropped
        # capture pattern).
        # S28-232: the ship-gate census — escalated compile-gated rows
        # with no passing probe after the last acceptance shipped
        # unproven content (the fmt-0003 pattern: acceptance at seq 29
        # on a red last probe, then strangers' probes dominated the
        # escalation reason).
        if (case.language in ("c", "cpp", "c++") and res.escalated):
            res.ship_gate_unproven = _ship_gate_unproven_census(
                _session_events)
        for _e in _session_events:
            if getattr(_e, "event_type", None) == "acceptance_trust":
                _p = getattr(_e, "payload", None) or {}
                if _p.get("tier"):
                    res.acceptance_tier = str(_p["tier"])
                if _p.get("decision"):
                    res.acceptance_decision = str(_p["decision"])
        # S30-4a/4b: the session-journal lifts — the pre-continue build
        # census rows and the gate-infra abstention signatures (the
        # harness cannot time or classify gates it doesn't run; the
        # orchestrator journals them, the row carries them).
        _pc_rows, _infra_sigs = _lift_session_build_records(_session_events)
        _harness_builds.extend(_pc_rows)
        res.session_suite = _last_suite_gate_outcome(_session_events)
        if _infra_sigs:
            res.gate_infra_abstain = True
            res.gate_infra_signatures = _infra_sigs
        # R51-IC2: the stall-frame coherence verdict rides the row
        res.stall_frame_outcome = _lift_stall_frame_outcome(_session_events)
        # S28-176(a): the terminal gcc diagnostic, attributed (eval-only).
        res.terminal_error_line, res.failure_head_region = (
            _terminal_error_attribution(_session_events))
        # S29-153/T11: the model_involved split — the comment pass's
        # SUCCESS emit (comment_model_call) joined its failure twin, so
        # the journal distinguishes the call sites: comment-involved iff
        # either comment event exists, resolution-involved iff any model
        # call happened outside them. RR49-15: the computation is
        # extracted (the pin drove a local copy — a drift in the None
        # arm or the comparison direction shipped green).
        res.model_comment_involved, res.model_resolution_involved = \
            _model_involvement_split(
                getattr(client, "calls", None), _session_events)
        # C post-hoc compile check must run WHILE the repo tree is on disk (the
        # finally below removes it). python/rust checks operate on the content
        # string alone, so they run after cleanup; the C build needs the tree.
        # S30-156b: touch the session-written sources FIRST — the failed
        # pre-continue build left stale-newer objects that would turn the
        # scoring build into a 0.6s "nothing to do" false pass.
        try:
            _touch_session_written(repo, case, _session_events)
            # FU-SEATS-TRIAL build-reconcile: freshen the gate-FAILED
            # sources too, so the scoring build re-judges the exact TUs
            # the in-session gate rejected (the equal-fingerprint
            # divergence class — one build was lying; now it must redo
            # the work and agree or disagree HONESTLY).
            _touch_gate_failed_sources(repo, _session_events)
        except Exception:  # noqa: BLE001 — freshness is best-effort
            pass
        c_builds_result: bool | None = None
        if case.language in ("c", "cpp", "c++") and content:
            # TRIAL-R97-c: the sha-exact reuse door FIRST — when the
            # session's own pre-continue gate passed at the very
            # worktree fingerprint this tree now carries, the rebuild
            # is a tautology duckdb paid ~444s for (0370 died
            # mid-scoring at sim=0.00 on exactly that). The door is
            # strict (see _session_verified_reuse_row): equal-sha
            # failures, excused or vacuous passes, and sha drift all
            # keep today's honest-redo behavior.
            _reuse_row = _session_verified_reuse_row(
                _harness_builds, _scoring_worktree_sha(repo))
            if _reuse_row is not None:
                _harness_builds.append(_reuse_row)
                c_builds_result = True
            else:
                # S28-192(c): a timed-out runner build RAISES (the memo is
                # set inside _c_builds first) — catch so the case still
                # scores; the census entry already reads outcome=timeout.
                try:
                    c_builds_result = _timed_harness_build(
                        "runner_c_build", _c_builds, repo, case)
                except Exception:  # noqa: BLE001 — scoring is best-effort
                    c_builds_result = None
            # TRIAL-R43 IC1: an excused pass is named on the row and the
            # census entry (the S28-253 door refuses it)
            res.compiles_excused = (_C_BUILD_EXCUSE.get(case.id)
                                    if c_builds_result is True else None)
            if res.compiles_excused:
                _harness_builds[-1]["excused"] = res.compiles_excused
            _harness_builds[-1]["outcome"] = (
                "pass" if c_builds_result is True
                else "fail" if c_builds_result is False
                else _harness_builds[-1].get("outcome", "na"))
            # S30-163b: record WHICH gate ran — the harvest compares the
            # targeted per-file gate (the resolver's) against the old
            # full-tree measure. A target the tree has no rule for did
            # not run: the build judged, and the record names the target.
            _no_rule_target = _C_BUILD_FALLBACK.get(case.id)
            _harness_builds[-1]["gate"] = (
                "full" if _no_rule_target
                else "targeted" if _C_BUILD_TARGETS.get(case.dataset)
                else "full")
            if _no_rule_target:
                _harness_builds[-1]["target_without_rule"] = _no_rule_target
            # FU-RR45R-d: the same worktree fingerprint the pre-continue
            # gates carry — a fail-then-pass divergence then arbitrates
            # ITSELF from the row (content-changed vs a stale .o).
            try:
                import hashlib as _hl_ws
                import subprocess as _sp_ws
                _hd = _sp_ws.run(
                    ["git", "-C", str(repo), "rev-parse", "HEAD"],
                    capture_output=True, text=True, timeout=15)
                _ws = _sp_ws.run(
                    ["git", "-C", str(repo), "diff", "--no-color"],
                    capture_output=True, text=True, timeout=15)
                if _ws.returncode == 0:
                    _matter = (_hd.stdout.strip() if _hd.returncode == 0
                               else "") + "\0" + _ws.stdout
                    _harness_builds[-1]["worktree_diff_sha"] = (
                        _hl_ws.sha1(_matter.encode(
                            "utf-8", "replace")).hexdigest()[:16])
            except Exception:  # noqa: BLE001 — fingerprint is advisory
                pass
            if c_builds_result is False or res.compiles_excused:
                _note_build_diag(_harness_builds[-1], case.id)
            if c_builds_result is False and case.id in _LAST_C_BUILD_DIAG:
                # TRIAL-R41 fix 13: the conflict file's errors the ORACLE
                # does not have (its full error list rides the toolchain
                # probe since fix 3) — sqlite-0080's 'sC' undeclared
                res.merge_introduced_errors = _merge_introduced_errors(
                    _LAST_C_BUILD_DIAG[case.id], case.path, _cached_probe)
        # WS1c oracle-build-check — only for cases heading to a non-clean
        # verdict (cost: one tree build / two cargo runs per failing case;
        # clean passes never need reclassification). The predicate mirrors
        # the verdict chain: escalated, markers left, empty output, or a
        # structural-gate failure on a code file.
        # E1 (sprint-22): ALSO fire when the c/cpp tree build FAILED on a
        # marker-free, non-escalated buffer — the four cpp DIV regressions
        # (clickhouse-0049 et al.) left oracle_builds=None, so the
        # GATE_UNAVAILABLE sandbox-artifact rescue could not even be
        # evaluated. Probing classifies them honestly instead.
        oracle_builds_result: bool | None = None
        from capybase.verification import structural_gate_applies as _sga_probe
        _gate_failed_clean_buffer = (
            c_builds_result is False and not res.escalated and bool(content)
            and not _contains_markers(content))
        if content and (
                res.escalated
                or _contains_markers(content)
                or (_sga_probe(case.path)
                    and not _brace_balanced(content, case.language))
                or _gate_failed_clean_buffer):
            # FU-PH15-2 observability: the census diag must be the
            # PROBE's own failure lines — pop the runner build's stash
            # first, and attach whatever the probe leaves behind (the
            # PH15R rerun's 0.1s oracle fail was undiagnosable without
            # it: the row carried outcome only).
            _LAST_C_BUILD_DIAG.pop(case.id, None)
            try:
                oracle_builds_result = _timed_harness_build(
                    "oracle_probe", _oracle_builds, repo, case, crate_source,
                    runner_build_passed=(c_builds_result is True))
                _harness_builds[-1]["outcome"] = (
                    "pass" if oracle_builds_result is True
                    else "fail" if oracle_builds_result is False else "na")
                if (_harness_builds[-1].get("outcome") == "fail"
                        and case.id in _LAST_C_BUILD_DIAG):
                    _harness_builds[-1]["diag"] = (
                        _LAST_C_BUILD_DIAG[case.id])
            except Exception:  # noqa: BLE001 — classification is best-effort
                oracle_builds_result = None
        # S28-110: the API-drift probe (attribution-only, zero model cost).
        # When the merge escalated with undeclared-member failures, check
        # whether the named members exist in the REPLAYED tree but not the
        # CURRENT tree — cross-revision API drift (S28-95's validated
        # 2-grep probe): the conflict is under-scoped, the correct merge
        # must carry the API-defining files, and no in-case mechanism can
        # fix it. Stamps api_drift + evidence onto the row so the next
        # failure analysis reads the class directly.
        api_drift_result: bool | None = None
        api_drift_evidence: str | None = None
        if (case.language in ("c", "cpp", "c++")
                and res.escalated and case.merge_sha and content
                and crate_source is not None):
            try:
                drift = _api_drift_probe(
                    clone=crate_source, merge_sha=case.merge_sha,
                    path=case.path, expected_current=case.current,
                    expected_replayed=case.replayed,
                    escalated_reason=res.reason or "",
                )
                if drift is not None:
                    api_drift_result = True
                    api_drift_evidence = drift
            except Exception:  # noqa: BLE001 — attribution is best-effort
                pass
        # The verdict law's evidence (2026-11-25; _verdict_law). A PASS is
        # "built, and the project's own tests pass", so the registered
        # suite runs on EVERY marker-free resolution that passed its build
        # gate. (It used to run only below the similarity bar.) When the
        # build failed or the suite did not pass, the PRISTINE tree goes
        # through the same build and the same suite: a tree that is not
        # green before the merge touched it cannot blame the merge.
        output_tests_result: bool | None = None
        _output_tests_detail = ""
        res.test_registered = bool(case.test_command)
        _shipped = _shipped_build_state(
            repo, case, content, c_builds_result, res.compiles_excused,
            crate_source)
        res.build_state, res.build_cause = _shipped
        if (case.test_command and content
                and res.build_state in ("pass", "none")
                and not _contains_markers(content)):
            # The session gated this exact content with the same suite: its
            # verdict stands (_session_suite_reuse_row). The suite runs here
            # only on content the session never gated.
            _suite_reuse = _session_suite_reuse_row(
                _session_events, _session_content_sha)
            if _suite_reuse is not None:
                output_tests_result, _output_tests_detail = _suite_reuse
                _harness_builds.append({
                    "site": "output_tests", "duration_s": 0.0,
                    "outcome": ("pass" if output_tests_result is True
                                else "fail" if output_tests_result is False
                                else "na"),
                    "reused": f"session_suite_sha:{_session_content_sha}"})
            else:
                try:
                    output_tests_result, _output_tests_detail = (
                        _timed_harness_build(
                            "output_tests", _run_registered_tests, repo, case))
                except Exception:  # noqa: BLE001 — the row reads "no verdict"
                    output_tests_result = None
                _harness_builds[-1]["outcome"] = (
                    "pass" if output_tests_result is True
                    else "fail" if output_tests_result is False else "na")
        if (case.test_command and content
                and not _contains_markers(content)
                and (res.build_state == "fail"
                     or (res.build_state in ("pass", "none")
                         and output_tests_result is not True))):
            # S28-225: the baseline's record carries its own gate's lines.
            # The stash is cleared first: an earlier build's would read as
            # the baseline's.
            _LAST_C_BUILD_DIAG.pop(case.id, None)
            try:
                _baseline = _timed_harness_build(
                    "pristine_baseline", _pristine_baseline,
                    repo, case, crate_source)
            except Exception:  # noqa: BLE001 — the row reads "not green"
                _baseline = None
            if _baseline is not None:
                res.baseline_build, res.baseline_tests = _baseline
            _harness_builds[-1]["outcome"] = (
                "green" if (res.baseline_build is True
                            and res.baseline_tests is True) else "not_green")
            _harness_builds[-1]["build"] = res.baseline_build
            _harness_builds[-1]["tests"] = res.baseline_tests
            if res.baseline_build is False:
                _note_build_diag(_harness_builds[-1], case.id)
            if _baseline_contradicted(_baseline, output_tests_result):
                # the second reading (_baseline_contradicted): the record
                # carries it under its own site, with its own gate's lines
                _LAST_C_BUILD_DIAG.pop(case.id, None)
                _again = None
                try:
                    _again = _timed_harness_build(
                        "pristine_baseline_reread", _pristine_baseline,
                        repo, case, crate_source)
                except Exception:  # noqa: BLE001 — the first reading stands
                    pass
                _rec = _harness_builds[-1]
                if _rec.get("site") == "pristine_baseline_reread":
                    _b, _t = _again if _again is not None else (None, None)
                    _rec["outcome"] = (
                        "green" if (_b is True and _t is True) else "not_green")
                    _rec["build"], _rec["tests"] = _b, _t
                    if _b is False:
                        _note_build_diag(_rec, case.id)
                if _again is not None:
                    res.baseline_build, res.baseline_tests = _again
    finally:
        # Sprint-27: restore the pre-case env (offline/lints were scoped).
        for _k, _v in (("CARGO_NET_OFFLINE", _prev_net),
                       ("RUSTFLAGS", _prev_rustflags)):
            if _v is None:
                os.environ.pop(_k, None)
            else:
                os.environ[_k] = _v
        # FU-RR45R-a: the phase stamp is per-running-case; the timeout
        # path pops it itself (the worker never reaches this finally —
        # a timed-out case's stamp must SURVIVE until the row is built).
        if not _CASE_PHASE.get(case.id, {}).get("timed_out"):
            _CASE_PHASE.pop(case.id, None)
        # D3: when the main thread owns the temp dir, it cleans up after the
        # worker returns or times out. When we own it, clean up here.
        if owns_td:
            import shutil
            shutil.rmtree(td, ignore_errors=True)
    res.elapsed = time.time() - t0
    res.oracle_builds = oracle_builds_result
    res.oracle_probe_cause = _ORACLE_PROBE_CAUSE.get(case.id, "")
    res.api_drift = api_drift_result
    res.api_drift_evidence = api_drift_evidence
    res.output_tests = output_tests_result
    # S29-163: the ran-None diagnosis rides the row (the harvest's None
    # rows were undiagnosable — the output was pattern-checked and
    # dropped).
    res.output_tests_detail = _output_tests_detail
    res.marker_free = not _contains_markers(content) if content else False
    # Non-code files (markdown, lockfiles, prose): marker-free is the only
    # structural gate. Brace-balance on prose rejects perfect merges — a
    # CHANGELOG code fence or template placeholder with an unbalanced brace
    # classified four sim-1.000 axum CHANGELOG.md merges as ORACLE_DIVERGENT
    # (sprint-16 census). The C build gate is skipped too: a docs-only
    # conflict can't affect compilation, so the tree build's outcome would
    # be orthogonal to the merge.
    from capybase.verification import structural_gate_applies as _sga
    if not content:
        res.compiles = False
        res.compiles_scope = "empty"
    elif not _sga(case.path):
        res.compiles = True
        res.compiles_scope = "not_applicable"
    elif case.language == "python":
        res.compiles = _py_compiles(content)
        res.compiles_scope = "py_compile"
    elif case.language in ("c", "cpp", "c++"):
        # Use the build verdict captured before cleanup; fall back to brace-
        # balance if the build couldn't run (no command registered or no tree).
        res.compiles = c_builds_result if c_builds_result is not None else (
            _brace_balanced(content, case.language)
        )
        # S28-329: a None build is a DEGRADED gate (timeout/error) — the
        # php-0005 PASS<->GU flips were this, undiagnosable at scope=brace.
        res.compiles_scope = (
            "c_build" if c_builds_result is not None
            else "c_build_degraded")
    else:
        res.compiles = _brace_balanced(content, case.language)
        res.compiles_scope = "brace"
    # S28-267 + FU-SEATS-TRIAL-1/2: the gate-divergence suspect, v2.
    # The old LAST-build_probe heuristic missed both live divergences
    # (the tail's warm stall-frame probes pass after the mid-loop gate
    # failures); the v2 detector keys on the equal-fingerprint pair
    # (pre_continue fail == runner pass sha) with the old shape as a
    # fallback arm, and the vacuous-pass census fields ride the row.
    _gd, _rv, _ov = _divergence_fields(_harness_builds, c_builds_result)
    res.runner_vacuous_pass = _rv
    res.oracle_probe_vacuous = _ov
    if (c_builds_result is True and _session_events):
        _sess_bp = [e for e in _session_events
                    if getattr(e, "event_type", None) == "build_probe"]
        _legacy = bool(
            _sess_bp
            and (getattr(_sess_bp[-1], "payload", None) or {}).get("outcome")
            == "fail")
        res.gate_divergence_suspect = _gd or _legacy
    else:
        res.gate_divergence_suspect = _gd
    # FU-SEATS-TRIAL-1: the content-blame arbitration — a compiler-
    # authority escalation on content whose SAME fingerprint passed
    # the scoring build carries the UNPROVEN note (the verdict class
    # is unchanged; GATE_UNAVAILABLE still requires a real oracle
    # failure, never a vacuous pass). RR46-29: the condition lives in
    # the ONE helper (the seat and the pin call the same law — the
    # inline replication certified nothing but a test-local if).
    if _content_blame_arbitration(res):
        res.content_blame_unproven = True
        res.reason += _content_blame_note(res, _rv, _ov)
    res.matches_oracle = _token_jaccard(content, case.expected_resolved) if content else 0.0
    res.region_divergence = (
        _region_divergence(content, case.expected_resolved,
                           case.marker_original)
        if content else None)
    # Sprint-20 S20.11: skeleton intent similarity (EVAL ONLY — never a
    # gate). Recorded on every result; the harvest cross-tabs it against
    # matches_oracle to surface idiomatic-rewrite candidates (low jaccard,
    # high skeleton).
    res.skeleton_similarity = (
        _skeleton_similarity(content, case.expected_resolved)
        if content else 0.0)
    res.loser_preservation, res.winner_preservation = _preservation_fields(case, content)
    # M12-5b: the scaffold stamp (resolved rows only — the judge needs
    # the final content; the one implementation in merge_intent).
    if content:
        try:
            from capybase.merge_intent import (
                scaffold_presence, _scaffold_presence_fullfile)
            res.scaffold_share = scaffold_presence(
                case.marker_original, content)
            res.scaffold_share_full = _scaffold_presence_fullfile(
                case.marker_original, content)
        except Exception:  # noqa: BLE001 — the stamp never breaks scoring
            res.scaffold_share = None
            res.scaffold_share_full = None
        # S31-D2 (review: its OWN guard — a conflict-metric failure must
        # never blank the scaffold stamps beside it)
        try:
            from capybase.merge_intent import (
                conflict_excess_share, conflict_union_presence)
            res.conflict_union_presence = conflict_union_presence(
                case.marker_original, content)
            res.conflict_excess_share = conflict_excess_share(
                case.marker_original, content)
        except Exception:  # noqa: BLE001 — advisory, never breaks scoring
            res.conflict_union_presence = None
            res.conflict_excess_share = None
    # S28-167: order-sensitive secondary metrics (EVAL ONLY — never a
    # gate). Recorded on every row; the harvest cross-tabs sim-high /
    # order-low PASS rows as the reorder-audit population and reads the
    # presence field as the oracle-equivalence doctrine's basis.
    res.oracle_line_presence, res.oracle_order_score = _oracle_order_fields(
        content, case.expected_resolved)
    if case.language in ("c", "cpp", "c++"):
        res.structure_match = _structure_match(
            content, case.expected_resolved, case.language)
    # S28-146: calibrate the runner's textual checks against the oracle.
    # REVIEW (2026-09-23): guarded on non-empty content — an EMPTY
    # resolution fails both checks vacuously, and marking the check
    # inapplicable would misdescribe a nothing-output as oracle-class.
    res.oracle_check_inapplicable = bool(content) and _oracle_check_inapplicable(
        expected=case.expected_resolved, language=case.language,
        marker_free=res.marker_free, compiles=res.compiles,
        gate_applies=bool(_sga(case.path)),
        compiles_from_build=(
            case.language in ("c", "cpp", "c++")
            and c_builds_result is not None))
    # S28-144(2): the oracle-equivalence flag (eval-only).
    res.oracle_equivalent = (
        res.oracle_builds is False
        and res.marker_free is True
        and res.matches_oracle >= 0.99)
    # S28-171(1): the harness's own builds ride the row.
    res.harness_builds = _harness_builds or None
    # S28-268: the era memo WRITE — when the terminal gate failure's
    # symbols are a subset of the probe's side symbols (the era errors
    # were known at setup), persist so run N+1 classifies without
    # re-running the probe builds. S30-186: the ORACLE-COMPILE LEG
    # gates this synthesis too — an escalated row whose oracle BUILDS
    # is an honest resolver failure and must never poison the memo
    # (the same spelling-only unsoundness as the pre-screen).
    if (_ERA_PRESCREEN and res.escalated
            and res.oracle_builds is False
            and isinstance(res.toolchain_probe, dict)
            and res.toolchain_probe.get("probes")):
        _probe_syms = _era_side_symbols(res.toolchain_probe)
        if _probe_syms:
            _final_syms = [s for s in _era_side_symbols(
                {"probes": {"current": {"sig": [res.reason or ""]}}})
                if s in _probe_syms]
            if _final_syms:
                _era_memo_store(case.id, {
                    "spec_sha": _era_spec_sha(case),
                    "flags_fp": _ERA_FLAGS_FINGERPRINT,
                    "screen": {
                        "era_header_dead": True,
                        "missing_symbols": _probe_syms[:8],
                        "oracle_uses_missing": _final_syms[:8],
                        "oracle_repeats_invalid": [],
                    },
                })
    return res

def _print_census(results_path: str) -> None:
    """Print a failure census report from an existing results JSON.

    Classifies each escalated case by root diagnostic category using
    ``_classify_ccs_parse_error`` and pattern matching on the reason string.
    The reviewer feedback's Stage A recommendation: don't build more rules
    blindly — classify the actual failures first. Makes every future run
    self-documenting.
    """
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
    from capybase.verification import _classify_ccs_parse_error
    from collections import Counter

    results = json.loads(Path(results_path).read_text())
    cases = results if isinstance(results, list) else results.get("cases", [])

    def classify(r: dict) -> str:
        reason = r.get("reason", "")
        terminal = r.get("terminal_reason", "")
        if not r.get("escalated"):
            return "RESOLVED"
        # Sprint-20 S20.2: un-passable under this toolchain — not a
        # resolver failure, budget was never spent.
        if r.get("toolchain_dead") or "toolchain-era" in reason:
            return "toolchain_era"
        # Try gcc parse-error classification first
        cat = _classify_ccs_parse_error(reason)
        if cat:
            return cat
        # Infrastructure / build-system categories
        if "build is not a directory" in reason or "cmake" in reason.lower():
            return "build_system_config"
        if "collect2" in reason or "ld returned" in reason:
            return "linker_error"
        if "lemon.c" in reason or "tool/" in reason:
            return "pre_existing_tool_error"
        if "could not re-resolve" in reason:
            return "repair_loop_exhausted"
        if "splice coherence" in reason or "brace" in reason.lower():
            return "brace_imbalance"
        if "oversized prompt" in reason or terminal == "OVERSIZED":
            return "oversized_prompt"
        if "no hard-failure progress" in reason or terminal == "CARGO_NO_PROGRESS":
            return "no_progress_loop"
        if "GitError" in reason or terminal == "OTHER":
            return "git_state_error"
        if "needs_human" in reason.lower() or terminal == "MODEL_NEEDS_HUMAN":
            return "model_needs_human"
        if "undeclared" in reason or "unknown type" in reason:
            return "semantic_resolution"
        if "incomplete type" in reason:
            return "semantic_incomplete_type"
        return "unclassified"

    cats = Counter()
    details: dict[str, list[tuple[str, str]]] = {}
    for c in cases:
        cat = classify(c)
        cats[cat] += 1
        details.setdefault(cat, []).append((c.get("id", "?"), c.get("reason", "")[:120]))

    total = len(cases)
    escalated = sum(1 for c in cases if c.get("escalated"))
    resolved = total - escalated

    print("=" * 64)
    print("FAILURE CENSUS REPORT")
    print("=" * 64)
    print(f"Total cases:      {total}")
    print(f"Resolved:         {resolved}")
    print(f"Escalated:        {escalated}")
    print()
    print("Escalation root-diagnostic distribution:")
    for cat, count in cats.most_common():
        if cat == "RESOLVED":
            continue
        pct = 100 * count / max(escalated, 1)
        print(f"  {cat:35} {count:3d} ({pct:.0f}%)")
        for id, reason in details[cat][:2]:
            print(f"    {id:30} {reason[:90]}")
        if len(details[cat]) > 2:
            print(f"    ... ({len(details[cat]) - 2} more)")
    print()
    # Near-miss analysis
    near = [c for c in cases if c.get("escalated") and c.get("matches_oracle", 0) >= 0.95]
    print(f"Near-misses (sim >= 0.95): {len(near)} of {escalated} escalations")
    print(f"  (these are the highest-ROI repair targets)")


def _kill_stale_build_processes():
    """Sweep stale build processes via the shared capybase hygiene module.

    Kept as a thin wrapper so the atexit registration and the module's
    historical call sites stay stable; the implementation (cmdline + cwd
    matching, /proc scan, 5s budget) lives in capybase.process_hygiene so
    every entry point shares one net (sprint-20 S20.5b).

    FU-RR45d: atexit callbacks must NEVER raise — a SIGTERM arriving
    during interpreter shutdown injects SystemExit into whatever
    frame is executing (RR45 part A: the handler's raise landed inside
    this sweep and surfaced as 'Exception ignored in atexit callback',
    ABORTING the sweep mid-scan). The belt swallows everything; the
    process is exiting regardless and the sweep's own per-pid
    resilience (process_hygiene) carries the load.
    """
    try:
        from capybase.process_hygiene import kill_stale_build_processes
        kill_stale_build_processes()
    except BaseException:  # noqa: BLE001 — atexit must never raise
        pass


def _worktree_dir() -> str:
    """The worktree root, created on demand: mkdtemp does not create its
    parent, so a FRESH relocation dir (the documented CAPYBASE_WORKTREE_DIR
    lever) crashed the first case with a FileNotFoundError traceback —
    found by the TRIAL-R39 forensic-fix verification run."""
    root = worktree_root()
    os.makedirs(root, exist_ok=True)
    return root


def _stale_worktree_dirs() -> list[str]:
    """Every scratch-prefixed dir (process_hygiene.SCRATCH_PREFIXES:
    the per-case worktrees AND the classifier's trees) under every
    worktree root — the startup sweep's target list (the configured
    root included, so a killed RELOCATED run's trees are found)."""
    import glob
    return [d for root in worktree_roots() for p in SCRATCH_PREFIXES
            for d in glob.glob(os.path.join(root, p + "*"))]


#: TRIAL-R46 IC19: per-case process isolation for multi-case runs (see
#: the loop seat's law text). On by default; env-off restores the
#: in-process posture. The AS ceiling is virtual-memory — python arenas
#: over-reserve, so 16G sits far above every recorded legit session
#: (peaks < 2G vm) and far below the firehose class (12-22G REAL).
_PER_CASE_ISOLATION = os.environ.get("CAPYBASE_CASE_ISOLATION", "1") != "0"


def _parse_as_limit(raw, default: int,
                    knob: str = "CAPYBASE_CASE_AS_LIMIT") -> int:
    """RR43-26 (RF-896): the tolerant size parser for the address-space
    ceilings (CAPYBASE_CASE_AS_LIMIT, CAPYBASE_SUITE_AS_LIMIT) — plain
    bytes or a K/M/G/T suffix (case-insensitive, optional B). The old bare
    ``int()`` CRASHED THE IMPORT on ``16G``; garbage now reads the default
    with a printed warning, never bricking the launch."""
    s = str(raw).strip().upper()
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([KMGT]?)B?", s)
    if not m:
        if str(raw).strip():
            print(f"[{knob}={raw!r} unparseable — "
                  f"using the default ceiling] ", end=" ")
        return default
    mult = {"": 1, "K": 1024, "M": 1024 ** 2,
            "G": 1024 ** 3, "T": 1024 ** 4}[m.group(2)]
    return int(float(m.group(1)) * mult)


_CASE_AS_LIMIT = _parse_as_limit(
    os.environ.get("CAPYBASE_CASE_AS_LIMIT", ""),
    16 * 1024 ** 3)

#: The registered suite's address-space ceiling in a multi-case run. The case
#: child runs the session under the ceiling above as RLIMIT_AS's soft limit;
#: its hard limit is the suite's, and the suite's process raises its soft
#: limit to the hard one before it runs (_run_registered_tests). The session's
#: ceiling is sized for the session, and the suite inherited it for no reason
#: but the order of the spawns — and a suite can map far more address space
#: than it ever occupies. The duckdb unittest peaks at 280 GiB of address
#: space with 2.6 GiB resident; under the session's ceiling every mapping
#: past it failed ("failed to map segment from shared object"), so a suite
#: that passes on its own read ERA_DEAD in a trial, and 64 GiB was still too
#: little for it. The session and its builds keep the session's ceiling.
#: Default 0: the suite has no ceiling of its own and runs as it does in a
#: single-case run, where nothing isolates; what bounds a suite's memory is
#: the memory limit the run itself is given. A size (K/M/G/T) bounds the
#: suite at that; one under the session's ceiling is the session's ceiling.
_SUITE_AS_LIMIT = _parse_as_limit(
    os.environ.get("CAPYBASE_SUITE_AS_LIMIT", ""),
    0, "CAPYBASE_SUITE_AS_LIMIT")


def _case_ceiling_status() -> "tuple[bool, str]":
    """RR43-26 (RF-896): can this parent apply the isolation ceiling?

    A parent already running under a hard RLIMIT_AS below the ceiling
    (the post-OOM defensive ``ulimit -v`` / systemd ``LimitAS``
    posture) can never raise it — ``setrlimit`` in ``preexec_fn``
    raises, the spawn dies, and EVERY case reads SETUP_FAILED blaming
    the memory ceiling. The pre-check reads the parent's own limits:
    when they forbid the ceiling, isolation still runs (it contains
    crashes) but WITHOUT the ceiling, and the named marker rides the
    row (``isolation_ceiling``) so the census can see the degraded
    posture. Returns ``(applicable, marker)``; ``marker == ""`` when
    the ceiling applies (or is disabled by the operator, not degraded).
    """
    import resource as _res_ccs
    if _CASE_AS_LIMIT <= 0:
        return False, ""  # operator-disabled — not a degradation
    try:
        _soft, hard = _res_ccs.getrlimit(_res_ccs.RLIMIT_AS)
    except (OSError, ValueError):
        return False, "skipped:getrlimit unavailable"
    if hard != _res_ccs.RLIM_INFINITY and hard < _CASE_AS_LIMIT:
        return False, f"skipped:hard_as_limit={hard}"
    return True, ""


def _apply_case_ceiling() -> None:
    """In the case child, between fork and exec: RLIMIT_AS's soft limit
    becomes the session's ceiling, its hard limit the suite's (as far as
    the parent's own hard limit allows; none, by default). The suite
    raises the soft limit to the hard one when it runs; nothing else does.
    Only two syscalls through what is bound at import — nothing here
    imports or locks. A refusal leaves the child uncapped, which the
    parent's pre-check makes the rare unknown class (RR43-26's belt)."""
    if _CASE_AS_LIMIT <= 0:
        return
    try:
        parent_hard = _res_ceiling.getrlimit(_res_ceiling.RLIMIT_AS)[1]
        if _SUITE_AS_LIMIT <= 0:
            suite = _res_ceiling.RLIM_INFINITY       # the suite's own: none
        else:
            suite = max(_SUITE_AS_LIMIT, _CASE_AS_LIMIT)
        if parent_hard != _res_ceiling.RLIM_INFINITY and (
                suite == _res_ceiling.RLIM_INFINITY or suite > parent_hard):
            suite = parent_hard                       # a hard limit cannot be raised
        _res_ceiling.setrlimit(_res_ceiling.RLIMIT_AS, (_CASE_AS_LIMIT, suite))
    except (OSError, ValueError):
        pass


def _child_argv_posture(argv: "list[str] | None" = None) -> list[str]:
    """RR43-23 (RF-896): the child inherits the parent's FULL argv
    posture — every flag the operator actually passed rides verbatim
    (``--model/--base-url/--api-key/--profile``, the embeddings and
    systemone overrides, ``--relaxed-floor``, ``--no-source-portfolio``,
    and the REPEAT PROTOCOL: the child is this script with one case,
    so forwarded ``--repeat-nonpass/--repeat-all`` run the majority
    bookkeeping natively and the parent's row is the majority-kept
    row). Dropped, because the child must not inherit them:
    ``--out``/``--case`` (the child's own ride the cmd), ``--limit``/
    ``--skip-existing`` (parent-level selection/resume), and
    ``--census``/``--classify-only`` (parent-level modes — a forwarded
    ``--census`` would make the child print and exit without running
    the case), and ``--trial-id`` (the child's own rides the cmd: the
    parent's trial id as the parent holds it, which its argv may name
    differently or not at all)."""
    if argv is None:
        argv = sys.argv[1:]
    drop_with_value = {"--out", "--case", "--limit", "--census",
                       "--trial-id"}
    drop_flags = {"--skip-existing", "--classify-only"}
    out: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in drop_with_value:
            i += 2
            continue
        if a in drop_flags:
            i += 1
            continue
        if "=" in a and a.split("=", 1)[0] in drop_with_value:
            i += 1
            continue
        out.append(a)
        i += 1
    return out


def _child_wall_s(args) -> "int | None":
    """RR43-25 (RF-896): the parent's wait — the child's OWN legal wall
    plus spawn overhead, or None (uncapped) when ``--case-timeout 0``.

    The old ``case_timeout + 900`` sat INSIDE the child's own legal
    grace (the S28-137 scoring grace extends the in-process wall to
    ``case_timeout + max(300, case_timeout//2)`` — 3450s at the default
    2300), so the parent SIGKILLed exactly the slow-scoring class
    mid-grace and the synthetic rc=-9 read like a kernel OOM; and
    ``--case-timeout 0`` (documented "0 = no cap") became a 900s kill.
    Repeats multiply the child's wall (each attempt draws its own
    budget); 600s of spawn/telemetry overhead covers the fork itself.
    """
    raw = getattr(args, "case_timeout", 2300)
    case_to = 2300 if raw is None else int(raw)
    if case_to <= 0:
        return None  # the operator uncapped the case — the parent too
    repeat_n = max(int(getattr(args, "repeat_all", 1) or 1),
                   int(getattr(args, "repeat_nonpass", 1) or 1))
    grace = max(300, case_to // 2)
    return repeat_n * (case_to + grace) + 600


def _infra_lost_row(case: Case, wall_s: float, death: str) -> "CaseResult":
    """RR43-22 (RF-896): THE dead-child infra row — the shape every
    infra-aware consumer keys on. Verdict ESCALATE + terminal_reason
    INFRA_LOST (never a verdict-as-reason: the old verdict=SETUP_FAILED
    landed in the summary's ORACLE_DIVERGENT bucket and, with
    terminal_reason unset, INSIDE the real-conflict denominator and
    derive_priors — every infra-aware consumer missed it). Stamped
    (S30-127's construction-site law) and carrying the REAL wall clock
    (elapsed=0.0 was the S28-169 blindness the in-process seats fixed).
    The INFRA_LOST class also queues the case for re-score — php-0059
    itself proved the class winnable once the architecture stopped
    killing it."""
    if death.startswith("oom:"):
        # the child did write a result; a process of the case was taken
        _head = "memory ceiling killed a process of the case"
        _death_txt = (f"the kernel's OOM killer took {death[4:]} process(es) "
                      "of the trial's cgroup while the case ran")
    else:
        _head = "case child died before writing a result"
        _death_txt = (
            "the parent's own wall expired (RR43-25 — not a memory death)"
            if death == "timeout" else
            f"spawn failure ({death[6:]} — RR43-24)"
            if death.startswith("spawn:") else
            "memory ceiling or crash") + " — TRIAL-R46 IC19 per-case isolation"
    r = _stamp_row(CaseResult(
        id=case.id, language=case.language, dataset=case.dataset,
        verdict="ESCALATE", escalated=True,
        terminal_reason="INFRA_LOST",
        conflict_region_count=case.marker_original.count("<<<<<<<"),
        reason=f"{_head} ({_death_txt})"))
    r.matches_oracle = 0.0
    r.elapsed = wall_s
    return r


def _cgroup_oom_kills(who: Path = Path("/proc/self/cgroup"),
                      root: Path = Path("/sys/fs/cgroup")) -> "int | None":
    """How many processes the kernel's OOM killer has taken from the cgroup
    this process runs in — the ``oom_kill`` and ``oom_group_kill`` counts
    of its ``memory.events`` — or None where that is not readable: a v1
    hierarchy, no such file."""
    try:
        where = next((ln[3:].strip() for ln in who.read_text().splitlines()
                      if ln.startswith("0::")), "")
        if not where:
            return None
        kills = 0
        for ln in (root / where.lstrip("/") / "memory.events").read_text(
                ).splitlines():
            name, _sep, count = ln.partition(" ")
            if name in ("oom_kill", "oom_group_kill"):
                kills += int(count)
        return kills
    except (OSError, ValueError):
        return None


def _oom_lost_row(case: Case, row: "CaseResult", kills: int,
                  wall_s: float) -> "CaseResult":
    """The row of a case during which the kernel's OOM killer took
    ``kills`` processes from the trial's cgroup. What the session measured
    after a kill — a suite whose server died, a build whose compiler died
    — is the kill's doing, not the resolution's. So the row is the
    infra-lost shape every infra-aware consumer keys on (out of every
    denominator, into the re-score queue), with the kill count on it, and
    what the session did establish about the content rides along."""
    lost = _infra_lost_row(case, wall_s, f"oom:{kills}")
    lost.oom_kills = kills
    for name in ("matches_oracle", "marker_free", "session_id"):
        setattr(lost, name, getattr(row, name, None))
    return lost


def _with_oom_registration(run, case: Case, t0: float, stamp=None) -> "CaseResult":
    """``run`` one case; ``stamp`` its row. Where the kernel's OOM killer
    took a process from the trial's cgroup meanwhile, the case's row is
    the infra-lost one in the session's row's place. Nothing is claimed
    where the count could not be read on either side of the case.

    This stands only where the harness outlives the kill: the unit the
    trial runs in has to keep running after a kill of one of its
    processes (systemd's OOMPolicy=continue). Under the default policy
    the unit stops with the harness in it, and no row is written at all
    — the registration around the trial is then the only one."""
    before = _cgroup_oom_kills()
    row = run()
    if stamp is not None:
        stamp(row)
    after = _cgroup_oom_kills()
    if before is None or after is None or after <= before:
        return row
    return _oom_lost_row(case, row, after - before, time.time() - t0)


#: How often a step that waits for memory reads it again, and how long a
#: wait goes without a line in the log.
_MEMORY_WAIT_POLL_S = 15
_MEMORY_WAIT_NOTE_S = 300


def _wait_for_available_memory(step: str) -> float:
    """Wait until the machine has the floor's memory available; returns
    the seconds waited.

    A run shares the machine with work that comes and goes, and a case
    started under the floor is where the kernel's OOM killer took an
    unrelated application down with the run. The wait stands before a
    step and never inside one: a case's wall-clock cap must not count the
    machine's time. A reading that cannot be taken is named and not waited
    on — the preflight refuses a launch on it, and a run in flight goes on.
    """
    try:
        floor_gb = memory_floor_gb()
        available = available_memory_gb()
    except (OSError, StopIteration) as exc:
        _note_unreadable_memory(step, exc)
        return 0.0
    if available >= floor_gb:
        return 0.0
    began = time.monotonic()
    noted = began
    print(f"[memory] {step}: {available:.1f} GB available, under the "
          f"{floor_gb:.1f} GB floor — waiting", flush=True)
    while True:
        time.sleep(_MEMORY_WAIT_POLL_S)
        try:
            available = available_memory_gb()
        except (OSError, StopIteration) as exc:
            _note_unreadable_memory(step, exc)
            break
        now = time.monotonic()
        if available >= floor_gb:
            print(f"[memory] {step}: {available:.1f} GB available after "
                  f"{now - began:.0f}s", flush=True)
            break
        if now - noted >= _MEMORY_WAIT_NOTE_S:
            print(f"[memory] {step}: still waiting, {available:.1f} GB "
                  f"available after {(now - began) / 60:.0f} min", flush=True)
            noted = now
    return time.monotonic() - began


def _note_unreadable_memory(step: str, exc: BaseException) -> None:
    print(f"[memory] {step}: the available memory cannot be read "
          f"({type(exc).__name__}); the step is not waited on", flush=True)


def _run_case_isolated_child(
        case: Case, args) -> "tuple[CaseResult | None, str]":
    """IC19: run ONE case in a child process under an RLIMIT_AS ceiling.

    The child re-execs this script with the parent's FULL argv posture
    (RR43-23) minus the parent-level selectors, plus ``--case <id>``,
    a temp ``--out``, and ``CAPYBASE_CASE_CHILD=1``; its stdout streams
    to ours so the log's per-case verdict lines are unchanged. Returns
    ``(row, death_note)`` — the row is None when the child died before
    writing (the memory ceiling's MemoryError, a crash, the parent's
    own wall) and ``death_note`` names the death class ("" for a
    healthy child, "timeout" for the parent wall, "spawn:TypeName" for
    a spawn failure — RR43-25: the synthetic rc=-9 must never read
    like a kernel OOM).
    """
    import subprocess as _sp_ic
    import sys as _sys_ic
    import tempfile as _tf_ic

    child_out = Path(_tf_ic.mkdtemp(prefix="capy-case-out-")) / "row.json"
    # 2026-11-25: the child belongs to the parent's trial. It re-enters
    # main() with the parent's --preserve-flights, and a flights directory
    # is admitted only to the trial its stamp names — so the child carries
    # the parent's trial id explicitly (the argv posture holds none when
    # the parent minted its id itself), and the trial's probe memo in place
    # of a temporary one of its own.
    cmd = ([_sys_ic.executable, str(Path(__file__).resolve())]
           + _child_argv_posture()
           + ["--case", case.id, "--out", str(child_out),
              "--trial-id", _TRIAL_ID])
    env = {**os.environ, "CAPYBASE_CASE_CHILD": "1"}
    if _ERA_MEMO_PATH is not None:
        env["CAPYBASE_ERA_MEMO"] = str(_ERA_MEMO_PATH)
    ceiling_ok, _marker = _case_ceiling_status()

    def _ceiling():
        # RR43-26 belt: a preexec_fn exception kills the spawn with
        # SubprocessError — the ceiling function swallows its own
        # refusals (the child runs uncapped; the parent's pre-check
        # makes this the rare unknown class).
        _apply_case_ceiling()

    death = ""
    try:
        proc = _sp_ic.run(
            cmd, env=env,
            preexec_fn=(_ceiling if ceiling_ok else None),
            timeout=_child_wall_s(args))
        rc = proc.returncode
    except _sp_ic.TimeoutExpired:
        rc = -9
        death = "timeout"  # the PARENT's wall, not a kernel OOM
    except Exception as exc:  # noqa: BLE001 — spawn failure is the row's
        print(f"[isolation spawn failed: {type(exc).__name__}] ", end=" ")
        rc = -1
        death = f"spawn:{type(exc).__name__}"
    try:
        if child_out.exists():
            row = json.loads(child_out.read_text())
            rows = row if isinstance(row, list) else [row]
            if rows and isinstance(rows[0], dict):
                return CaseResult(**{
                    k: v for k, v in rows[-1].items()
                    if k in CaseResult.__dataclass_fields__}), death
    except Exception:  # noqa: BLE001 — a corrupt row reads as a lost child
        pass
    finally:
        shutil.rmtree(child_out.parent, ignore_errors=True)
    if rc != 0:
        print(f"[child rc={rc}] ", end=" ")
    return None, death


def _known_env_names() -> "set[str]":
    """RR43-07 (RF-890): the unknown-env gate's closed vocabulary.

    Three sources, unioned: (1) the SHARED shell-export constant (the
    same tuple cli.py's emitter validates against — the old
    quoted-literal-only scan REFUSED the interpolated export forms
    `f"export CAPYBASE_PROFILE_PATH=..."` and the DOCUMENTED
    shell-resolution flow bricked every live run at this gate for the
    repo's own exported names); (2) the quoted-literal scan over the
    harness, the package and the corpus build library the harness runs
    (the original IC5 form — env names ARE string literals at their
    read sites; the build commands read their job count and their era
    include prefix from the environment, and both were refused here);
    (3) the EXPORT-FORM scan (`export CAPYBASE_X=`) so future emitters'
    export lines are known even when the constant drifts."""
    from capybase.provider_config import SHELL_EXPORT_ENV_NAMES
    _root = Path(__file__).resolve().parent.parent
    _env_srcs = [Path(__file__).read_text(encoding="utf-8")] + [
        p.read_text(encoding="utf-8")
        for p in (list((_root / "src" / "capybase").rglob("*.py"))
                  + list((_root / "corpus").glob("*.py")))]
    return (
        {"CAPYBASE_WORKTREE_DIR"}
        | set(SHELL_EXPORT_ENV_NAMES)
        | {m.group(1)
           for src in _env_srcs
           for m in re.finditer(r'"(CAPYBASE_[A-Z0-9_]+)"', src)}
        | {m.group(1)
           for src in _env_srcs
           for m in re.finditer(
               r'export[ "]+(CAPYBASE_[A-Z0-9_]+)[="]', src)})


def _write_record(path: Path, payload, *, indent: int) -> None:
    """Write one of the trial's record files whole, and never torn.

    The JSON lands through atomic_io: a pid-tagged temporary in the same
    directory and one replace, so a kill mid-write leaves the previous
    file standing under its name. That file is also kept, as the one
    ``.bak`` beside it. A torn results file is what a relaunch refuses,
    and the refusal blocked ``--preserve-flights`` under a new ``--out``
    too: every completed row of a multi-hour trial behind a hand repair.

    The serialization stays Python's own ``json.dumps`` default, non-finite
    numbers included. The file has always been read back with
    ``json.loads``, and one such number in one row must not stop the
    trial at the write, after the case had run.
    """
    from capybase.atomic_io import atomic_write_json
    p = Path(path)
    if p.exists():
        try:
            shutil.copy2(p, p.with_name(p.name + ".bak"))
        except OSError:
            pass   # the backup is the second defence; the write still runs
    atomic_write_json(p, payload, indent=indent, allow_nan=True)


def _named_cases_missing(named: "list[str] | None", cases: list) -> list[str]:
    """The ``--case`` ids that are not among the loaded ``cases``, sorted.

    A named case that is not loaded never runs, and an exit 0 with
    nothing done reads as a complete run: the subset-run hazard the
    loader's own register refusal names. Nothing when no case was named
    or every named one loaded."""
    if not named:
        return []
    return sorted(set(named) - {c.id for c in cases})


def main():
    # Kill stale compiler/ccache processes from previous runs before starting.
    _kill_stale_build_processes()
    import atexit
    atexit.register(_kill_stale_build_processes)
    # D9 (s27): eagerly extract the tcl dev tree (headers + lib +
    # tclConfig.sh) and expose the config path for sqlite's output-test
    # command (CAPYBASE_TCL_CONFIG_SH; the command is assembled at import
    # from the env, so it must be set before cases run).
    _ensure_dataset_includes()
    _tcl_cfg = _tcl_config_sh()
    if _tcl_cfg:
        os.environ.setdefault("CAPYBASE_TCL_CONFIG_SH", _tcl_cfg)
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument(
        "--provider", default=None, metavar="NAME_OR_PATH",
        help="provider config: a name under ~/.config/capybase/providers/ or a "
             "JSON path (canonical endpoint mechanism; env: CAPYBASE_PROVIDER)",
    )
    ap.add_argument("--base-url", default=None,
                    help="explicit LLM endpoint override (env: CAPYBASE_BASE_URL)")
    ap.add_argument("--model", default=None,
                    help="explicit model id override (env: CAPYBASE_MODEL)")
    ap.add_argument("--api-key", default=None,
                    help="explicit API key override (env: CAPYBASE_API_KEY)")
    ap.add_argument("--profile", default=None,
                    help="calibration profile name/path override (a run without "
                         "a profile is an error; env: CAPYBASE_PROFILE)")
    ap.add_argument("--embeddings-base-url", default=None,
                    help="explicit embeddings endpoint override")
    ap.add_argument("--embeddings-model", default=None,
                    help="explicit embeddings model override")
    ap.add_argument("--systemone-base-url", default=None,
                    help="explicit Decisions endpoint override (env: "
                         "CAPYBASE_SYSTEMONE_BASE_URL)")
    ap.add_argument("--systemone-model", default=None,
                    help="explicit Decisions model override (env: "
                         "CAPYBASE_SYSTEMONE_MODEL)")
    ap.add_argument("--systemone-api-key", default=None,
                    help="explicit Decisions API key override (env: "
                         "CAPYBASE_SYSTEMONE_API_KEY)")
    ap.add_argument("--lang", choices=("rust", "python", "c", "cpp", "c++"), default=None)
    ap.add_argument("--case", action="append", default=None, metavar="CASE_ID",
                    help="Select a specific case id (repeatable). Enables targeted "
                         "single-case reruns in seconds instead of a full 5-hour run. "
                         "Example: --case sea-orm-history-0016 --case tokio-history-0019")
    ap.add_argument("--out", default="/var/tmp/capybase-live/realworld-results.json")
    ap.add_argument("--skip-existing", action="store_true",
                    help="Continue the trial that wrote --out (resume after a kill): "
                         "skip the cases whose id is already in it. The file's rows must "
                         "all belong to one trial graded under this program's verdict "
                         "rule, with the same --case selection as the trial's first "
                         "launch. Never combines two trials; "
                         "scripts/launch_trial.sh --resume <trial-dir> replays a trial's "
                         "own launch exactly.")
    ap.add_argument("--trial-id", default="", metavar="ID",
                    help="Name the trial this run belongs to. Every results row and the "
                         "flights directory's stamp carry it, and a run is refused when "
                         "--out or --preserve-flights hold another trial's. "
                         "scripts/launch_trial.sh names one per trial; unnamed, a run "
                         "gets a fresh id and so can only start a new trial.")
    ap.add_argument("--case-timeout", type=int, default=2300,
                    help="Per-case wall-clock cap (seconds); 0 = no cap. Prevents one "
                         "hard case (endless CEGIS retries) from stalling the run. "
                         "Raised 900 -> 1200 (V6, more repair iterations) -> 2300 "
                         "(S30-240: builds are UNBOUNDED now — a cold first build "
                         "draws from the case budget, and duckdb-class trees need "
                         "the room; still the ONE timeout level, user-set) "
                         "converge but each is more focused.")
    ap.add_argument("--repeat-nonpass", type=int, default=1,
                    help="Variance-aware evaluation: rerun a case whose first verdict "
                         "is not PASS until this many total runs exist (3 = first run "
                         "+ 2 retries) and keep the MAJORITY verdict. A single run at "
                         "temperature > 0 is not evidence — the sprint-16 tokio-0109/"
                         "0110 chase burned an hour on what repeat runs showed was "
                         "single-run variance. The kept record is the first run with "
                         "the majority verdict; all verdicts are stored in "
                         "repeat_verdicts. Cases that PASS first try are not rerun.")
    ap.add_argument("--repeat-all", type=int, default=1,
                    help="Like --repeat-nonpass but repeats EVERY case (a first-try "
                         "PASS can itself be variance). The majority-of-3 yardstick "
                         "for calibration A/Bs (B9/B10): the WITHOUT arm is the "
                         "harvest itself; the WITH arm needs honest repeats on "
                         "coin-flip cases that pass first try 50-70%% of the time. "
                         "When both flags are set, --repeat-all wins.")
    ap.add_argument("--preserve-flights", default=None,
                    help="Directory to copy per-case orchestrator session artifacts into "
                         "(FR2a flight recorder). Produces <dir>/flights/<case_id>/<session_id>/ "
                         "and <dir>/manifest.json. Required for shadow-jury replay.")
    ap.add_argument("--census", default=None,
                    help="Print a failure census report from an existing results JSON and exit. "
                         "Classifies each escalated case by root diagnostic category. Example: "
                         "--census /var/tmp/capybase-live/c-live-full-corpus.json")
    ap.add_argument("--no-source-portfolio", action="store_true",
                    help="M11-7's A/B apparatus: the OFF leg — the "
                         "model-seam interceptor disabled (model-"
                         "seam states go straight to the LLM)")
    ap.add_argument("--relaxed-floor", action="store_true",
                    help="S28-162 A/B: enable the wholesale-winner floor's "
                         "relaxed band (ratio 0.81, shrinkage dominance "
                         "0.35; every firing stays output-gated).")
    ap.add_argument("--classify-only", action="store_true",
                    help="S28-360: the era-classifier sweep — per case, "
                         "materialize + the toolchain-era probe + the "
                         "era-header screen ONLY (no resolution, no LLM). "
                         "Writes classifications JSON next to --out and "
                         "exits; prices the harvest's era-gated ceiling.")
    ap.add_argument("--oracle-calibrate", action="store_true",
                    help="S28-140 part 1: when the toolchain-era preflight's oracle probe "
                         "fails with real compile errors, downgrade candidate hard failures "
                         "carrying the same error text to warnings (the oracle's own defects "
                         "cannot implicate the resolution). Eval-only. DEFAULT ON since "
                         "TRIAL-R41 fix 3 (CAPYBASE_ORACLE_CALIBRATE=0 disables); the flag "
                         "is kept for old run scripts.")
    args = ap.parse_args()
    # TRIAL-R43 IC5: a misspelled CAPYBASE_* flag is silently ignored —
    # runR42/runR42F carried CAPYBASE_INTENT_CONTRADICTION_CONSUST and
    # the consult ran OFF through both trials (0 banners vs R41's 16).
    # Refuse before any work: every set CAPYBASE_* name must be one the
    # HARNESS, the capybase package or the corpus build library it runs
    # reads (the env names are string literals throughout;
    # CAPYBASE_WORKTREE_DIR is read by the runner library the harness
    # spawns).
    _unknown = sorted(
        n for n in os.environ
        if n.startswith("CAPYBASE_") and n not in _known_env_names())
    if _unknown:
        ap.error(
            f"unknown CAPYBASE_* environment variable(s): "
            f"{', '.join(_unknown)} — a misspelling silently disables "
            f"its flag (the R42 CONSUST typo)")
    if args.oracle_calibrate:
        globals()["_ORACLE_CALIBRATE"] = True
    globals()["_RELAXED_FLOOR"] = bool(args.relaxed_floor)
    # M11-7: the model-seam A/B's OFF leg (the portfolio interceptor)
    globals()["_NO_SOURCE_PORTFOLIO"] = bool(args.no_source_portfolio)

    flights_dir = Path(args.preserve_flights) if args.preserve_flights else None
    out = Path(args.out)
    global _TRIAL_ID, _ERA_MEMO_PATH
    # The era memo is this trial's own: a new trial probes every case itself.
    _ERA_MEMO_PATH = _era_memo_path_for(out)
    _rows: list[dict] = []
    # 2026-11-25: one results file holds one trial, graded under one verdict
    # rule. A run never overwrites a file that holds rows, never appends to
    # another trial's file, and never resumes rows graded under another
    # rule. Asked before the corpus is stamped and before stale trees are
    # swept, so a refused launch starts no work.
    if not args.census and not args.classify_only:
        _TRIAL_ID, _why, _rows = _admit_launch(
            out, flights_dir, resuming=bool(args.skip_existing),
            trial_id=args.trial_id)
        if _why:
            print(f"REFUSED: {_why}", file=sys.stderr)
            return 2

    # Startup sweep: remove stale capy-rw-* temp dirs from prior runs that
    # were killed (SIGTERM/SIGKILL) before their atexit handler could run.
    # These leak ~50-200MB each (full crate tree) and accumulate across
    # killed eval runs. Safe because no two eval runs should coexist.
    # TRIAL-R39's second catch: the sweep once globbed ONLY /tmp and
    # /var/tmp while this run's own worktrees honor CAPYBASE_WORKTREE_DIR —
    # the trial finished with eleven killed php-src trees (3.0G) still in
    # the relocated root. _stale_worktree_dirs covers every root; the reap
    # runs again AFTER the rmtree (an orphan's cwd arm needs the tree
    # DELETED — a reap before the sweep spares every orphan still
    # compiling inside its tree until the atexit leg, hours later).
    import shutil as _shutil_sweep
    for _stale in _stale_worktree_dirs():
        _shutil_sweep.rmtree(_stale, ignore_errors=True)
    _kill_stale_build_processes()

    # Export the ccache wiring into the eval process itself so EVERY child
    # build inherits it — not just the paths that pass _ccache_env()
    # explicitly. The orchestrator's Phase-2 build gate (_run_raw_test) and
    # the TestRunner's pre_continue run `make` with the inherited
    # environment; without this they compile cold (observed: cache counters
    # frozen during build-heavy runs). The PATH shim prefix is idempotent.
    if _ccache_enabled():
        os.environ.update(_ccache_env())

    if args.census:
        _print_census(args.census)
        return

    # Shared cargo registry cache so dependencies are fetched once and reused
    # across cases (the per-case temp repo is destroyed, but the cache persists).
    # This is essential for full-crate materialization to be practical.
    os.environ.setdefault("CARGO_HOME", str(cargo_cache_home()))
    # ccache is handled by capybase's verification module (_ccache_env /
    # _ccache_enabled in verification.py) — it detects ccache at runtime,
    # wires it into build commands transparently, and falls back to plain
    # gcc if ccache fails or is absent. No harness-level setup needed.

    # S30-127: FAIL-FAST the corpus — a corrupt case refuses at
    # startup (the named error), never discovered post-run
    try:
        _stamp = init_corpus_stamping()
        print(f"corpus manifest {_stamp} (verified at startup)")
    except ValueError as exc:
        print(f"!! CORPUS REFUSED: {exc}", file=sys.stderr)
        return 2
    dropped: list[str] = []
    cases = load_cases(limit=args.limit, lang=args.lang, case_ids=args.case,
                       dropped_ids=dropped)
    # E3 (sprint-23): an empty expected_resolved is a corpus extraction
    # defect (zenodo-0044) — the case is unpassable by construction and its
    # verdicts measure nothing. Exclude at load, loudly.
    _bad_oracle = [c.id for c in cases
                   if not (c.expected_resolved or "").strip()]
    if _bad_oracle:
        print("!" * 72)
        print(f"!! EXCLUDING {len(_bad_oracle)} CASE(S) WITH EMPTY ORACLE "
              f"(corpus defect — E3): {_bad_oracle}")
        print("!" * 72, flush=True)
        _bad = set(_bad_oracle)
        cases = [c for c in cases if c.id not in _bad]
    if dropped:
        print("!" * 72)
        # RR51-14: the 1M fact (the 48K era number was stale — the guard
        # was re-baselined to 1M chars by S28-99, see the size-guard seat)
        print(f"!! SUBSET RUN: the 1M size guard DROPPED {len(dropped)} cases"
              f" (lang={args.lang or 'all'}) — this run is INCOMPLETE for the corpus")
        print("!! Full-corpus runs must launch with: env CAPYBASE_SKIP_SIZE_GUARD=1 ...")
        print("!! (Incident 2026-08-23: shard-4 first launch ran 80/167 this way,"
              " exit=0, looked complete)")
        print("!" * 72, flush=True)
    # A named case that is not loaded never runs, and an exit 0 with
    # nothing done reads as a complete run (the subset-run hazard the
    # notices above name). The loader already refuses a named id on the
    # UNBUILDABLE register; every other way a named id drops out is
    # refused here.
    _missing_named = _named_cases_missing(args.case, cases)
    if _missing_named:
        print(
            f"REFUSED: {len(_missing_named)} named case(s) not loaded: "
            + ", ".join(_missing_named)
            + ". No such id, or --lang, the 1M size guard or an empty "
              "oracle excluded it (the notices above say which). "
              "Nothing was run.",
            file=sys.stderr)
        return 2
    print(f"loaded {len(cases)} cases (lang={args.lang or 'all'})")
    if not cases:
        print("no cases; exiting"); return

    out.parent.mkdir(parents=True, exist_ok=True)
    # Resume support: the rows of this trial the admission above loaded;
    # their case ids are skipped. (classify-only and census never get here.)
    results: list[CaseResult] = [
        CaseResult(**{k: v for k, v in r.items()
                      if k in CaseResult.__dataclass_fields__})
        for r in _rows]
    done_ids: set[str] = {r.get("id") for r in _rows}
    if done_ids:
        print(f"resume: loaded {len(done_ids)} prior results from trial "
              f"{_TRIAL_ID} in {out}; skipping those ids")

    if args.classify_only:
        # S28-360: the era-classifier sweep. Serial, incremental write
        # (crash-safe), cleanup per case; exits BEFORE any provider/LLM
        # setup — classification makes zero model calls.
        out_path = str(Path(args.out).with_suffix("")) + ".classifications.json"
        rows: list = []
        import signal as _sig_cl

        def _classify_signal_cleanup(signum, frame):
            for _d in list(_CLASSIFY_LIVE):
                shutil.rmtree(_d, ignore_errors=True)
            raise SystemExit(128 + signum)
        for _s in (_sig_cl.SIGTERM, _sig_cl.SIGINT):
            _sig_cl.signal(_s, _classify_signal_cleanup)
        print(f"classify-only: {len(cases)} cases -> {out_path}")
        for i, case in enumerate(cases, 1):
            print(f"[classify {i}/{len(cases)}] {case.id} "
                  f"({case.language}/{case.dataset}) ...", end=" ",
                  flush=True)
            try:
                rec = _classify_case(case)
            except Exception as exc:  # noqa: BLE001 — a classifier bug is
                # one row's error, not the sweep's
                rec = {"case_id": case.id, "dataset": case.dataset,
                       "language": case.language,
                       "class": "classifier_error",
                       "error": f"{type(exc).__name__}: {str(exc)[:120]}"}
            rows.append(rec)
            print(f" {rec['class']} ({rec.get('probe_s', 0)}s)")
            _write_record(Path(out_path), rows, indent=1)
        from collections import Counter as _C2
        print("\nCLASSIFICATION SUMMARY")
        for _k, _v in _C2(r["class"] for r in rows).most_common():
            print(f"  {_v:4d}  {_k}")
        _probe_wall = sum(r.get("probe_s") or 0 for r in rows)
        print(f"probe wall: {_probe_wall:.0f}s across {len(rows)} cases")
        return 0

    # 2026-11-25, the entry law. A case runs in a trial only when its
    # family has a registered test suite: PASS is "built, and the
    # registered suite passed", so a case without one could never be
    # graded. Naming such a case with --case is a loud refusal, never a
    # silent skip; a draw leaves the cases out and says how many.
    cases, _unregistered = _split_unregistered(cases)
    if _unregistered:
        _families = _unregistered_families(_unregistered)
        if args.case:
            print(
                f"REFUSED: no registered test suite for the family of "
                f"{len(_unregistered)} named case(s) ({_families}): "
                + ", ".join(c.id for c in _unregistered)
                + ". Register the family's test command "
                  "(corpus/_realworld_build.py, C_TEST_COMMANDS) or take "
                  "the cases out of the corpus.",
                file=sys.stderr)
            return 2
        print("!" * 72)
        print(f"!! NOT ADMITTED: {len(_unregistered)} case(s) have no "
              f"registered test suite and are left out of this run: "
              f"{_families}")
        print("!! Register the family's test command "
              "(corpus/_realworld_build.py, C_TEST_COMMANDS) or take the "
              "cases out of the corpus.")
        print("!" * 72, flush=True)
        if not cases:
            print("no admitted cases; exiting")
            return 0

    # The flights directory belongs to this trial alone.
    if flights_dir is not None:
        _why = _flights_dir_refusal(flights_dir, _TRIAL_ID)
        if _why:
            print(f"REFUSED: {_why}", file=sys.stderr)
            return 2
        flights_dir.mkdir(parents=True, exist_ok=True)
        _stamp_flights(flights_dir, _TRIAL_ID, out)
    print(f"trial {_TRIAL_ID}: verdict rule {VERDICT_LAW}; results -> {out}")

    global _PROVIDER
    try:
        _PROVIDER = resolve_provider(
            provider=args.provider,
            base_url=args.base_url,
            model=args.model,
            api_key=args.api_key,
            profile=args.profile,
            embeddings_base_url=args.embeddings_base_url,
            embeddings_model=args.embeddings_model,
            systemone_base_url=args.systemone_base_url,
            systemone_model=args.systemone_model,
            systemone_api_key=args.systemone_api_key,
        )
    except ProviderError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    # DEF-3: the calibration audit trail — which profile, which sections,
    # which prompt layout is in force for this run (harvest attribution).
    _, _, _cal_report = apply_to_config(Config(), _PROVIDER)
    print(
        f"calibration: {_cal_report['profile_model']} @ "
        f"{_cal_report['profile_path']} — sections "
        f"{','.join(_cal_report['sections'])}, prompt "
        f"{_cal_report['prompt_layout']}")
    print(_PROVIDER.provider.describe())

    cfg0 = _config_for(cases[0])
    client = OpenAICompatibleClient(cfg0.model)
    print(f"endpoint: {cfg0.model.base_url} model={cfg0.model.model}")

    # R51-IC3: the headline tallies live in ONE dict classified by
    # _tally_bucket (both loops count through it). The init sums stay
    # FIELD-AWARE for the resumed rows (legacy results carry no
    # preservation fields; a verdict-sum would misread them).
    tally = _init_tally(results)
    t_start = time.time()
    skipped = 0
    # Temp dirs for timed-out cases are deferred: the daemon worker thread may
    # still be accessing them when the main thread moves on. Destroying them
    # immediately causes GitError/FileNotFoundError crashes (the race that
    # produced the infra_crash bucket in v3). Cleaned up at the end of the run.
    deferred_cleanup: list[str] = []

    # Register an atexit handler so temp dirs are cleaned up even if the run is
    # killed (Ctrl-C, OOM, crash). Without this, killed runs leak their capy-rw-*
    # dirs in /var/tmp (observed: 90 leaked dirs = 6.7G after multiple runs).
    import atexit
    import signal as _signal
    def _cleanup_eval_temp_dirs():
        for td in deferred_cleanup:
            shutil.rmtree(td, ignore_errors=True)
    atexit.register(_cleanup_eval_temp_dirs)
    # Signal handlers: atexit doesn't fire on SIGTERM (what `timeout` sends).
    # Register explicit handlers so temp dirs are cleaned up on kill.
    def _signal_cleanup(signum, frame):
        _cleanup_eval_temp_dirs()
        # Re-raise to get the correct exit code
        raise SystemExit(128 + signum)
    for _sig in (_signal.SIGTERM, _signal.SIGINT):
        _signal.signal(_sig, _signal_cleanup)
    for i, case in enumerate(cases, 1):
        if case.id in done_ids:
            skipped += 1
            continue
        # the step waits for the machine's memory before it starts. A
        # child of the per-case isolation does not: its parent waited, and
        # the parent's wall on the child is already running.
        if os.environ.get("CAPYBASE_CASE_CHILD") != "1":
            _wait_for_available_memory(f"[{i}/{len(cases)}] {case.id}")
        print(f"[{i}/{len(cases)}] {case.id} ({case.language}/{case.dataset}) ...", end=" ", flush=True)
        # TRIAL-R46 IC19: PER-CASE PROCESS ISOLATION for multi-case runs.
        # php-0059's runner phase allocated 22.5GB anon in C calls that
        # HOLD THE GIL (no in-process tripwire can sample them — two
        # faulthandler watchers proved it), the kernel OOM-killer took
        # the whole run AND the desktop session with it, twice. The
        # child re-execs this script with --case <id> under an
        # RLIMIT_AS ceiling (default 16G, far above every legit session's
        # footprint and far below the firehose): a blowup dies INSIDE
        # the child as MemoryError — one infra row, the run continues,
        # the box is never at risk. Children mark themselves via
        # CAPYBASE_CASE_CHILD so the isolation never recurses;
        # CAPYBASE_CASE_ISOLATION=0 restores the in-process posture.
        # RR43-22..26 (RF-896), the review's parity batch: single-case
        # runs never isolate (len(cases) > 1 — the invocation IS the
        # case); the child inherits the FULL argv posture; and the
        # dead-child row is an honest infra row — verdict ESCALATE +
        # terminal_reason INFRA_LOST (the vocabulary member, never a
        # verdict-as-reason: SETUP_FAILED-as-verdict landed in the
        # summary's ORACLE_DIVERGENT bucket and, with terminal_reason
        # unset, INSIDE the real-conflict denominator — every infra-
        # aware consumer missed it), stamped and carrying the real wall
        # clock and the ceiling's degradation marker.
        if (_PER_CASE_ISOLATION and len(cases) > 1
                and os.environ.get("CAPYBASE_CASE_CHILD") != "1"):
            _ceiling_ok, _ceiling_marker = _case_ceiling_status()
            _iso_t0 = time.monotonic()
            r, _death = _run_case_isolated_child(case, args)
            _iso_wall = time.monotonic() - _iso_t0
            if r is None:
                # RR43-22: the honest infra row — verdict ESCALATE +
                # terminal_reason INFRA_LOST, stamped, real wall clock
                # (elapsed=0.0 was the S28-169 blindness the in-process
                # seats fixed).
                r = _infra_lost_row(case, _iso_wall, _death)
            verdict = r.verdict
            if not _ceiling_ok and _ceiling_marker:
                r.isolation_ceiling = _ceiling_marker
            print(f"{verdict}  {r.elapsed:.0f}s  sim={r.matches_oracle:.2f}"
                  f"  {r.reason[:60]}")
            tally[_tally_bucket(verdict)] += 1
            if not r.stability:
                r.stability = "single-run"
            results.append(r)
            _write_record(out, [r.__dict__ for r in results], indent=2)
            if flights_dir is not None:
                manifest_path = flights_dir / "manifest.json"
                manifest: list = []
                if manifest_path.exists():
                    try:
                        manifest = json.loads(manifest_path.read_text())
                    except Exception:
                        manifest = []
                manifest = [m for m in manifest
                            if m.get("case_id") != r.id]
                manifest.append({
                    "case_id": r.id, "session_id": r.session_id,
                    "language": r.language, "dataset": r.dataset,
                    "verdict": verdict, "elapsed": round(r.elapsed, 1),
                    "matches_oracle": round(r.matches_oracle or 0.0, 3),
                    "escalated": r.escalated,
                    "reason": r.reason[:200],
                })
                _write_record(manifest_path, manifest, indent=1)
            continue
        # Run with a per-case wall-clock cap so one hard case (endless CEGIS
        # retries) can't stall the whole run. Implemented via a watchdog thread
        # that interrupts the worker. If the cap fires, treat as an escalate.
        import threading
        import shutil

        def _execute_case_once() -> CaseResult:
            """One full attempt: fresh temp repo, worker thread, wall-clock cap."""
            _case_t0 = time.time()
            # D3: create the temp dir in the MAIN thread so we own cleanup. The
            # worker receives it via `td=`; if the worker times out and is
            # abandoned, the main thread cleans up here (no leaked temp trees).
            _td = tempfile.mkdtemp(
                prefix="capy-rw-",
                dir=_worktree_dir())
            # Resolve the crate source clone for full-tree materialization.
            # Maps dataset name → external-datasets clone dir. Enables cargo check.
            # S28-360: single-sourced into _crate_source_for (shared with the
            # classifier; the registry + overrides live in ONE place).
            _crate = _crate_source_for(case)
            _holder: list = []

            # The llm column's source of truth: count every model call
            # this CASE's whole resolution makes (candidates, repairs,
            # ballots, comment reconciliation all funnel through the
            # client's three call surfaces). Per-run counter — each
            # repeat gets a fresh wrapper, so the kept row's flag
            # reflects its own run.
            _counting = _CallCountingClient(client)

            def _worker():
                try:
                    _res = run_case(case, _counting, flights_dir=flights_dir,
                                    td=_td, crate_source=_crate)
                    _res.model_involved = _counting.calls > 0
                    _holder.append(_res)
                except Exception as exc:
                    _res = _stamp_row(CaseResult(
                        id=case.id, language=case.language, dataset=case.dataset,
                        escalated=True,
                        conflict_region_count=case.marker_original.count("<<<<<<<"),
                        reason=f"harness error: {type(exc).__name__}: {str(exc)[:250]}"))
                    _res.model_involved = _counting.calls > 0
                    _holder.append(_res)

            _th = threading.Thread(target=_worker, daemon=True)
            _th.start()
            _th.join(timeout=args.case_timeout or None)
            # D3: clean up the temp dir from the main thread. BUT only when the
            # worker has actually finished — if the thread is still alive
            # (timeout), destroying its temp dir causes a race: the daemon
            # thread tries to access .rebase-agent/sessions/ or run git, and
            # crashes with GitError/FileNotFoundError because the directory is
            # gone. Defer cleanup to the end of the run for timed-out cases.
            _live_journals = sorted(
                Path(_td).glob(
                    "*/.rebase-agent/sessions/*/journal.jsonl"),
                key=lambda pth: pth.stat().st_mtime)
            _post_accept = (
                _post_accept_activity(_live_journals)
                if (_th.is_alive()
                    and _engine_session_completed(
                        flights_dir, case.id, live_root=_td))
                else None)
            # S30-154a: the S28-137 grace buys DETERMINISTIC scoring
            # time only — post-accept MODEL activity (a repair spin:
            # duckdb-0063's 61 causal-repair calls) is unbounded by
            # the grace's premise and gets no extension; the reason
            # names it honestly instead.
            if _post_accept == "scoring":
                # S28-137: the engine has ACCEPTED a candidate — the thread is
                # in post-resolution work (its own build probes/tests, then the
                # scoring builds; cold cmake runs ~300s each), which is
                # deterministic, not an endless CEGIS loop. Extend the wall
                # once by a scoring grace (half the case budget) so a finished
                # resolution gets scored instead of being abandoned and
                # mislabeled. The LIVE journal under _td is the decisive
                # source here: the flight copy only lands after orch.run()
                # returns, which is exactly the phase the wall dies in.
                _th.join(timeout=max(300, (args.case_timeout or 0) // 2))
            if _th.is_alive():
                # The worker is still running — abandon it (daemon) and record
                # an escalate. The next case starts fresh. DON'T destroy the
                # temp dir yet — the daemon thread may still write.
                deferred_cleanup.append(_td)
                print(f"\n      [TIMEOUT after {args.case_timeout}s — moving on]", end="")
                # FU-RR45b(b): the old wording asserted a DIAGNOSIS the
                # harness never made ('endless CEGIS retries') — the audit
                # found every per-unit loop FINITELY bounded (_eff_budget
                # + the latched relaxation grants; rotation delays the
                # no-progress stop but cannot unbind the count); the wall
                # is the only CROSS-UNIT bound, so many units x budget x
                # latency legitimately consumes it. State what is KNOWN
                # and point at the preserved TIMEOUT- flight for the
                # census. FU-RR45R-a: NAME THE PHASE — php-0058's wall
                # died inside the unbounded prepare twice, pre-session,
                # and the reason had nothing true to point at.
                _phase_info = _phase_read(case.id)
                _timeout_reason = (
                    "case timeout after "
                    f"{args.case_timeout}s ({_phase_info} — no completion "
                    "signal before the wall; see the preserved TIMEOUT- "
                    "flight if a session exists)")
                if _engine_session_completed(flights_dir, case.id, live_root=_td):
                    if _post_accept == "repair":
                        _timeout_reason = (
                            f"case timeout after {args.case_timeout}s "
                            "(engine accepted; post-resolution REPAIR "
                            "exceeded the wall — model activity after "
                            "the last accept)")
                    else:
                        _timeout_reason = (
                            f"case timeout after {args.case_timeout}s "
                            "(engine accepted; post-resolution scoring exceeded "
                            "the wall)")
                _trow = _stamp_row(CaseResult(
                    id=case.id, language=case.language, dataset=case.dataset,
                    escalated=True,
                    conflict_region_count=case.marker_original.count("<<<<<<<"),
                    reason=_timeout_reason))
                # FU-RR45b(a): the live journal snapshot — see the helper.
                _preserve_timeout_flight(
                    flights_dir, case.id, _live_journals)
                # S28-169: the timeout path returned a fresh result with
                # elapsed=0.0 — 8 s28 TIMEOUT_CAPABILITY rows carry no wall
                # time, blinding the throughput analysis to exactly the
                # slowest cases. Record the real wall clock.
                _trow.elapsed = time.time() - _case_t0
                # FU-RR45R-a: the stamp did its job — release it (and
                # flag it so run_case's finally, if the daemon ever
                # unwinds later, doesn't double-pop what's gone).
                _entry = _CASE_PHASE.get(case.id)
                if _entry is not None:
                    _entry["timed_out"] = True
                    _CASE_PHASE.pop(case.id, None)
                return _trow
            # Worker finished — safe to clean up the temp dir now.
            shutil.rmtree(_td, ignore_errors=True)
            if _holder:
                return _holder[0]
            # S31-A1 (the runner-0.0s observation's unstamped tail): the
            # no-result fallback returned a fresh row with the default
            # elapsed=0.0 — the S28-169 timeout fix's sibling path, with
            # the same blindness. The real wall clock rides the row.
            # RR51-31's code half: the row rides the stamp like every
            # in-process construction — the empty corpus_manifest/
            # case_fingerprint rode the child->parent rehydrate and the
            # fingerprint-keyed harvest joins silently dropped these
            # cases.
            _frow = _stamp_row(CaseResult(
                id=case.id, language=case.language, dataset=case.dataset,
                escalated=True, conflict_region_count=case.marker_original.count("<<<<<<<"),
                reason="worker produced no result"))
            _frow.elapsed = time.time() - _case_t0
            return _frow

        def _execute_case() -> CaseResult:
            # VALIDATION-RUN REVIEW (php-0014, live): every row this
            # closure returns — the worker's row, the timeout row, the
            # no-result fallback, and every repeat — gets the
            # prepare-loop marker read POST-execution, the only time
            # _PREPARE_DIAG can carry it. run_case has exactly one
            # caller (the worker inside _execute_case_once), so this is
            # the complete choke point. A process the kernel's OOM killer
            # takes from the trial's cgroup meanwhile is registered here
            # too: the session's row is stamped, then replaced by the
            # infra-lost one. The clock starts here, outside the case:
            # the infra row's wall is this execution's, repeats included.
            return _with_oom_registration(
                _execute_case_once, case, time.time(),
                stamp=_stamp_prepare_loop)

        def _verdict_for(res: CaseResult) -> str:
            """The diagnostic chain first (its label rides the row as
            chain_verdict), then the verdict law over the row's evidence."""
            res.chain_verdict = _verdict_chain(res)
            return _verdict_law(res, res.chain_verdict)

        r = _execute_case()
        verdict = _verdict_for(r)
        r.repeat_verdicts = []
        # --repeat-all (B9/B10 majority yardstick) subsumes --repeat-nonpass:
        # repeat regardless of the first verdict.
        _repeat_n = max(args.repeat_all, args.repeat_nonpass)
        _repeat_only_nonpass = args.repeat_all <= 1
        if _repeat_n > 1 and (not _repeat_only_nonpass or verdict != "PASS"):
            # Variance-aware majority: rerun non-PASS cases, keep the modal
            # verdict (the first run exhibiting it) so a single lucky or
            # unlucky draw doesn't label the case.
            from collections import Counter as _VC
            _verdicts = [verdict]
            _records = [r]
            for _k in range(_repeat_n - 1):
                print(f"\n      [repeat {_k + 2}/{_repeat_n}] ...", end=" ")
                _rr = _execute_case()
                _vv = _verdict_for(_rr)
                _rr.verdict = _vv
                _verdicts.append(_vv)
                _records.append(_rr)
                print(f"{_vv}  {_rr.elapsed:.0f}s  sim={_rr.matches_oracle:.2f}", end="")
            print()
            _maj, _ = _VC(_verdicts).most_common(1)[0]
            # The first run exhibiting the majority verdict (records[0].verdict
            # isn't assigned yet — index the verdict list instead).
            _kept = _records[_verdicts.index(_maj)]
            _kept.repeat_verdicts = _verdicts
            # S28-170(2): stability + best-repeat evidence on the kept row.
            _best_i = max(range(len(_verdicts)),
                          key=lambda i: (_verdict_rank(_verdicts[i]),
                                         _records[i].matches_oracle or 0.0))
            _kept.stability = (
                "stable" if len(set(_verdicts)) == 1 else "unstable")
            _kept.best_repeat_verdict = _verdicts[_best_i]
            _kept.best_repeat_sim = _records[_best_i].matches_oracle
            if _kept is not r:
                print(f"      [majority: {_maj} (verdicts: {','.join(_verdicts)})]",
                      end=" ")
                r, verdict = _kept, _maj
            # The kept row exhibits the majority verdict — assigned BEFORE
            # any predicate reads it (the S28-264 trial catch: the
            # promotion's _is_repeat_flip read r.verdict while it was
            # still unassigned on the records[0] path, rank 0, and fired
            # a spurious promotion on every first-run-kept row).
            r.verdict = _maj
            # S28-239.2/240.1 (queue item 2, CAPYBASE_KEEP_BEST=1):
            # keep-the-best — the kept row flips to its best repeat's
            # outcome; the demoted record rides the row.
            if _KEEP_BEST_REPEATS and _is_repeat_flip(r):
                _kept_sim = r.matches_oracle
                _new_verdict = _promote_best_repeat(r, _maj, _records, _best_i)
                verdict = _new_verdict
                print(f"\n      [keep-the-best: promoted repeat {_new_verdict} "
                      f"sim={r.matches_oracle:.3f} over kept {_maj} "
                      f"sim={_kept_sim:.3f}]", end=" ")
        print(f"{verdict}  {r.elapsed:.0f}s  {_verdict_facts(r)}  "
              f"sim={r.matches_oracle:.2f}  {r.reason[:60]}")
        # R51-IC3: one classifier for every verdict (UNVERIFIED and
        # CASE_TIMEOUT are NOT divergence — s27-72's ESCALATE_TOOLCHAIN
        # arm folded into the same law).
        tally[_tally_bucket(verdict)] += 1
        r.verdict = verdict
        if not r.stability:
            r.stability = "single-run"
        r.terminal_reason = (
            _classify_terminal_reason(
                r.reason, elapsed_s=r.elapsed,
                budget_s=float(getattr(args, "case_timeout", 2300) or 2300))
            if r.escalated else "")
        # Subclassify timeouts: throughput (many regions overwhelm the budget)
        # vs capability (few regions but the model can't solve them).
        if r.terminal_reason == "TIMEOUT_CASE":
            if r.conflict_region_count > 20:
                r.terminal_reason = "TIMEOUT_THROUGHPUT"
            else:
                r.terminal_reason = "TIMEOUT_CAPABILITY"
        if _recover_infra_lost(r):
            verdict = r.verdict  # INFRA_LOST: excluded + queued, not ESCALATE
        results.append(r)
        # Incremental write: a kill won't lose progress.
        _write_record(out, [r.__dict__ for r in results], indent=2)
        # FR2a/FR2b: incremental flight manifest write. Maps case_id →
        # session_id → verdict → artifacts, so the shadow jury can replay
        # cases without rerunning code resolution. The manifest is the
        # resume source of truth for flights (alongside the results JSON).
        if flights_dir is not None:
            manifest_path = flights_dir / "manifest.json"
            manifest: list = []
            if manifest_path.exists():
                try:
                    manifest = json.loads(manifest_path.read_text())
                except Exception:
                    manifest = []
            manifest = [m for m in manifest if m.get("case_id") != r.id]
            manifest.append({
                "case_id": r.id, "session_id": r.session_id,
                "language": r.language, "dataset": r.dataset,
                "verdict": verdict, "elapsed": round(r.elapsed, 1),
                "matches_oracle": round(r.matches_oracle, 3),
                "escalated": r.escalated, "reason": r.reason[:200],
            })
            _write_record(manifest_path, manifest, indent=2)

    # Clean up deferred temp dirs from timed-out cases. By now all daemon
    # threads have either finished or been killed on process exit, so it's
    # safe to destroy their temp dirs.
    for td in deferred_cleanup:
        shutil.rmtree(td, ignore_errors=True)

    elapsed = time.time() - t_start
    print("\n" + "=" * 64)
    print("REALWORLD LIVE EVAL SUMMARY")
    print("=" * 64)
    print(f"cases:    {len(results)} ({skipped} resumed, {len(results)-skipped} fresh this run)")
    print("PASS means: the conflict was resolved, the tree built, and the "
          "test suite registered for the case's family passed.")
    print(f"PASS:       {tally['pass']}")
    print(f"TEST_FAILURE: {tally['test_fail']}  (the pristine tree is green "
          "and the resolution broke its test suite)")
    print(f"BUILD_FAILURE: {tally['build_fail']}  (the pristine tree is green "
          "and the resolution does not build)")
    print(f"ERA_DEAD:   {tally['era_dead']}  (case failure: the build or the "
          "test suite could not run here, or the pristine tree is not green "
          "here. Never a PASS.)")
    print(f"WORKING:    {tally['working']}  (compiles + preserves both sides; diverged from")
    print(f"              the human oracle for out-of-band reasons — near-success)")
    print(f"NEAR_MATCH: {tally['near']}  (sim 0.80–{PASS_THRESHOLD}: defensible but imperfect)")
    print(f"ESCALATE:   {tally['escalate']}")
    print(f"ORACLE_DIVERGENT: {tally['wrong']}  (sim < 0.80 or marker/brace failure)")
    print(f"GATE_UNAVAILABLE: {tally['gate']}  (gate rejection the oracle shares — "
          f"sim >= 0.95 any verdict, >= 0.80 for escalations (S28-144) — "
          f"sandbox artifact, not a resolver failure)")
    if tally["unverified"]:
        # R51-IC3: its own line, and the honest accounting — the row
        # RIDES the real-conflict denominator as unjudged (the harvest
        # tooling has no UNVERIFIED exclusion; both count it, checked
        # at R51). The line keeps the rate's conservatism legible.
        print(f"UNVERIFIED:    {tally['unverified']}  (the environment could "
              f"not judge (S28-161/S28-244) — rides the real-conflict "
              f"denominator as unjudged, not a divergence)")
    if tally["timeout"]:
        print(f"CASE_TIMEOUT:  {tally['timeout']}  (the case-level budget "
              f"expired (S30-241) — the user's one timeout, not an engine "
              f"give-up)")
    if tally["infra_lost"]:
        # RR46-01: the recovery mint's own line — the row is EXCLUDED
        # from both real-conflict denominators (terminal_reason-keyed)
        # and queued for re-score; its recovery gate guarantees
        # sim >= 0.80, so it can never print under the divergence label.
        print(f"INFRA_LOST:    {tally['infra_lost']}  (verdict-loss "
              f"recovered rows (S28-159) — excluded from the denominators, "
              f"queued for re-score; not a divergence)")
    oeq_ct = sum(1 for r in results if getattr(r, "oracle_equivalent", False))
    if oeq_ct:
        print(f"  oracle-equivalent: {oeq_ct} of the GATE_UNAVAILABLE rows are "
              f"marker-free at sim >= 0.99 — PASS-equivalent by identity with "
              f"an oracle that cannot build here (S28-144, eval-only flag)")
    ochk_ct = sum(1 for r in results
                  if getattr(r, "oracle_check_inapplicable", False))
    if ochk_ct:
        print(f"  check-inapplicable: {ochk_ct} rows failed a textual check the "
              f"ORACLE fails too — verdict follows sim (S28-146)")
    _unstable = sum(1 for r in results if r.stability == "unstable")
    if _unstable:
        print(f"  unstable verdicts: {_unstable} repeated rows disagreed across "
              f"runs (S28-170 — cold-start flips and model variance)")
    _struct_suspect = _structure_suspects(results)
    if _struct_suspect:
        print(f"  structure-suspect PASS: {len(_struct_suspect)} C/C++ PASS rows "
              f"with no real build and definition structure < "
              f"{_STRUCTURE_SUSPECT_BAR} vs the oracle (TRIAL-R39, eval-only): "
              + ", ".join(_struct_suspect))
    # Sprint-20 S20.11 (eval-only): idiomatic-rewrite candidates —
    # non-clean verdicts with content whose token jaccard to the oracle
    # is low but whose control-flow skeleton is largely preserved.
    # Diagnostic for future metric design; never affects verdicts.
    idiomatic_ct = sum(
        1 for r in results
        if r.verdict in ("ORACLE_DIVERGENT", "NEAR_MATCH", "WORKING")
        and r.matches_oracle < 0.80
        and getattr(r, "skeleton_similarity", 0.0) >= 0.85)
    print(f"SKELETON-INTENT CANDIDATES: {idiomatic_ct}  (sim < 0.80 but "
          f"skeleton >= 0.85 — idiomatic rewrites; eval-only diagnostic)")
    print(f"wall:       {elapsed:.0f}s ({elapsed/60:.1f}m) [this run only]")
    # Real-conflict pass rate: excludes SAFE_SKIP (no real conflict),
    # SETUP_FAILED (infrastructure failure — not a resolver outcome) and
    # INFRA_LOST (S28-159: setup failure AFTER scoreable content existed —
    # the verdict is lost, not the resolution) from the denominator.
    _excluded = ("SAFE_SKIP", "SETUP_FAILED", "INFRA_LOST")
    real_conflicts = [
        r for r in results if r.terminal_reason not in _excluded]
    # RR44-03 (RF-906): the measurement close-out is LIVE again — the
    # real-conflict rates, the terminal-reason census, the INFRA_LOST
    # re-score queue (RR43-22's fix depends on it), the final results
    # write, the repeat-flip queue, and the SUBSET RUN warning. The
    # dead-tail detector (statements after a top-level return) is
    # pinned module-wide in tests/test_rr44_phase1.py.
    _emit_run_summary(results, args, dropped)


def _init_tally(results) -> dict:
    """The headline tally of a run's rows: one row, one bucket.

    Every bucket reads the row's VERDICT through _tally_bucket, so a row the
    verdict law graded ERA_DEAD is never counted as a pass for resembling the
    human's resolution (the pass and near buckets used to be recomputed from
    the similarity fields). A recovered INFRA_LOST row still lands in exactly
    one bucket: _tally_bucket gives infra_lost precedence (RR47-21).
    """
    buckets: dict[str, int] = {}
    for r in results:
        _b = _tally_bucket(r.verdict)
        buckets[_b] = buckets.get(_b, 0) + 1
    return {
        "pass": buckets.get("pass", 0),
        "near": buckets.get("near", 0),
        "working": buckets.get("working", 0),
        "escalate": buckets.get("escalate", 0),
        "gate": buckets.get("gate", 0),
        "unverified": buckets.get("unverified", 0),
        "timeout": buckets.get("timeout", 0),
        "infra_lost": buckets.get("infra_lost", 0),
        "era_dead": buckets.get("era_dead", 0),
        "build_fail": buckets.get("build_fail", 0),
        "test_fail": buckets.get("test_fail", 0),
        "wrong": buckets.get("wrong", 0),
    }


def _tally_bucket(verdict: str) -> str:
    """R51-IC3: the ONE verdict -> headline-bucket classifier.

    The R51 driver: two per-loop elif chains and a field-sum init each
    carried their own else-branch, and every one of them absorbed
    UNVERIFIED (and CASE_TIMEOUT) into wrong_ct — which prints as
    ``ORACLE_DIVERGENT: N (sim < 0.80 or marker/brace failure)``. The
    R51 row that exposed it was UNVERIFIED at sim=1.00, marker-free
    (sqlite-0126: the environment could not judge). s27-72 fixed this
    disease for ESCALATE_TOOLCHAIN one sprint earlier; this classifier
    closes it for the remaining verdicts at every seat: both loops
    count through here, and no seat may grow its own chain back.
    """
    if verdict == "PASS":
        return "pass"
    if verdict == "ERA_DEAD":
        return "era_dead"
    if verdict == "BUILD_FAILURE":
        return "build_fail"
    if verdict == "TEST_FAILURE":
        return "test_fail"
    if verdict == "WORKING":
        return "working"
    if verdict == "NEAR_MATCH":
        return "near"
    if verdict in ("ESCALATE", "ESCALATE_TOOLCHAIN"):
        return "escalate"
    if verdict == "GATE_UNAVAILABLE":
        return "gate"
    if verdict == "UNVERIFIED":
        return "unverified"
    if verdict == "CASE_TIMEOUT":
        return "timeout"
    if verdict == "INFRA_LOST":
        # RR46-01: the recovery mint's shadow member — _recover_infra_lost
        # (S28-159) writes verdict="INFRA_LOST" (not the canonical
        # ESCALATE+terminal_reason shape), and its recovery gate
        # GUARANTEES sim >= 0.80 — the one value whose fall into "wrong"
        # reproduced R51-IC3's label lie one value wide: the headline
        # counted a guaranteed-high-sim row under "sim < 0.80 or
        # marker/brace failure" while the same summary's denominator
        # excluded it by terminal_reason.
        return "infra_lost"
    return "wrong"  # ORACLE_DIVERGENT — and the honest residual


def _verdict_fold(rows):
    """S30-142: the per-group verdict partition for the summary tables.

    Columns PARTITION by VERDICT — the escalated FLAG must not double-
    count a row that already landed in a verdict column (the 50-case
    trial's negative DIVERGE residuals: a PASS row carrying escalated=
    True from the S28-253 fresh-gate read, and UNVERIFIED /
    GATE_UNAVAILABLE environmental rows that keep the flag for the
    terminal-reason census). Returns per-key dicts of the five named
    counts plus the honest residual (ORACLE_DIVERGENT, UNVERIFIED, and
    anything unlisted) so the columns always sum to the group size.
    """
    def _one(sub):
        return {
            "pass": sum(1 for r in sub if r.verdict == "PASS"),
            "work": sum(1 for r in sub if r.verdict == "WORKING"),
            "near": sum(1 for r in sub if r.verdict == "NEAR_MATCH"),
            "esc": sum(1 for r in sub if r.verdict == "ESCALATE"),
            "gate": sum(1 for r in sub
                        if r.verdict == "GATE_UNAVAILABLE"),
            "era": sum(1 for r in sub if r.verdict == "ERA_DEAD"),
            "broken": sum(1 for r in sub
                          if r.verdict in ("BUILD_FAILURE", "TEST_FAILURE")),
            "other": sum(1 for r in sub if r.verdict not in (
                "PASS", "WORKING", "NEAR_MATCH", "ESCALATE",
                "GATE_UNAVAILABLE", "ERA_DEAD", "BUILD_FAILURE",
                "TEST_FAILURE")),
        }
    by_lang = {lang: _one([r for r in rows if r.language == lang])
               for lang in {r.language for r in rows}}
    datasets = sorted({r.dataset for r in rows})
    by_ds = {ds: _one([r for r in rows if r.dataset == ds])
             for ds in datasets}
    return by_lang, by_ds


def _emit_run_summary(results: list, args, dropped) -> None:
    """RR44-03 (RF-906): the measurement close-out — RESURRECTED from
    the dead tail. S30-142's ``def _verdict_fold`` insertion left the
    24 statements after its ``return`` unreachable inside the function
    body (main's last live statement was the unused ``real_conflicts``
    assignment): the real-conflict PASS rates, the terminal-reason
    census, the ``re-score-queue.json`` write (RR43-22's INFRA_LOST
    fix DEPENDS on it — "the INFRA_LOST class also queues the case for
    re-score" was untrue at HEAD, and ``--skip-existing`` then treated
    every dead-child row as done, the case leaving the measurement
    permanently), the final results write, ``repeat-flip-queue.json``,
    and the SUBSET RUN warning were all silently absent. This function
    is the verbatim tail, called from main once the run's rows exist.
    """
    _excluded = ("SAFE_SKIP", "SETUP_FAILED", "INFRA_LOST")
    real_conflicts = [
        r for r in results if r.terminal_reason not in _excluded]
    real_pass = sum(1 for r in real_conflicts if r.verdict == "PASS")
    real_work = sum(1 for r in real_conflicts if r.verdict == "WORKING")
    safe_skip_ct = sum(1 for r in results if r.terminal_reason == "SAFE_SKIP")
    setup_fail_ct = sum(
        1 for r in results if r.terminal_reason == "SETUP_FAILED")
    infra_lost = [r for r in results if r.terminal_reason == "INFRA_LOST"]
    # Explicit denominator breakdown so pass-rate comparisons are meaningful
    # across runs (Sprint 8: 64/76 vs Sprint 9: 52/75 — the denominator
    # changed by 1 with no explanation).
    print(f"total: {len(results)} | SAFE_SKIP: {safe_skip_ct} | "
          f"SETUP_FAILED: {setup_fail_ct} | INFRA_LOST: {len(infra_lost)} | "
          f"real conflicts: {len(real_conflicts)}")
    # 2026-11-25: the trial's outcome in the verdict law's own terms. PASS is
    # counted from the verdict alone, and every ERA_DEAD row is named.
    from collections import Counter as _VC_sum
    _counts = _VC_sum(r.verdict for r in results)
    print("verdicts: " + (", ".join(
        f"{k} {v}" for k, v in sorted(_counts.items(), key=lambda kv: (-kv[1], kv[0])))
        or "none"))
    print(f"PASS (resolved, built, and the registered test suite passed): "
          f"{real_pass} of {len(results)} case(s)")
    _era_rows = [r for r in results if r.verdict == "ERA_DEAD"]
    if _era_rows:
        print(f"ERA_DEAD (case failure: the gate or compile was unavailable "
              f"here, or the pristine tree is not green here; never a PASS): "
              f"{len(_era_rows)}")
        for r in _era_rows:
            print(f"    {r.id}: {r.era_cause or 'unspecified'}")
    if infra_lost:
        lost_ids = [r.id for r in infra_lost]
        print(f"INFRA_LOST re-score queue ({len(lost_ids)}): "
              f"{', '.join(lost_ids)}")
        try:
            (Path(args.out).parent / "re-score-queue.json").write_text(
                json.dumps({
                    "reason": "INFRA_LOST: first-run content (sim >= 0.80) "
                              "lost to a setup failure; re-score these "
                              "cases",
                    "cases": lost_ids,
                }, indent=2))
        except Exception:  # noqa: BLE001 — queue is best-effort
            pass
    if real_conflicts:
        print(f"real-conflict PASS rate: {real_pass}/{len(real_conflicts)} = "
              f"{real_pass/len(real_conflicts)*100:.0f}%")
    _folds = _verdict_fold(results)
    for lang in ("python", "rust", "c", "cpp"):
        sub = [r for r in results if r.language == lang]
        if not sub: continue
        f = _folds[0][lang]
        print(f"  {lang}: {len(sub)} → PASS {f['pass']} / WORK {f['work']} / "
              f"NEAR {f['near']} / ESC {f['esc']} / GATE_UNAVAIL {f['gate']} / "
              f"ERA_DEAD {f['era']} / BROKEN {f['broken']} / "
              f"OTHER {f['other']}")
    from collections import Counter
    dt = Counter(r.dataset for r in results)
    print("  by dataset:")
    for ds in sorted(dt):
        t = dt[ds]
        f = _folds[1][ds]
        print(f"    {ds:24s} {t:3d} → PASS {f['pass']:3d} / WORK {f['work']:3d} / "
              f"NEAR {f['near']:3d} / ESC {f['esc']:3d} / GATE_UNAVAIL {f['gate']:3d} / "
              f"ERA_DEAD {f['era']:3d} / BROKEN {f['broken']:3d} / "
              f"OTHER {f['other']:3d}")
    # Terminal reason distribution for escalations
    from collections import Counter as _C
    tr = _C(r.terminal_reason for r in results if r.escalated)
    if tr:
        print(f"\n  escalation terminal reasons:")
        for reason, count in tr.most_common():
            print(f"    {reason:25s} {count}")

    out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
    _write_record(out, [r.__dict__ for r in results], indent=2)
    # S28-170(2): the repeat-flip queue — rows whose best repeat beat the
    # kept verdict (by outcome rank, or sim within the rank). The corpus's
    # cheapest re-score population: a repeat already proved the better
    # outcome and its candidate sits in the preserved flights.
    _flips = [r for r in results if _is_repeat_flip(r)]
    if _flips:
        (out.parent / "repeat-flip-queue.json").write_text(json.dumps(
            [{"id": r.id, "kept_verdict": r.verdict,
              "kept_sim": r.matches_oracle,
              "best_repeat_verdict": r.best_repeat_verdict,
              "best_repeat_sim": r.best_repeat_sim,
              "repeat_verdicts": r.repeat_verdicts,
              "stability": r.stability} for r in _flips], indent=2))
        print(f"repeat-flip queue: {len(_flips)} rows whose best repeat beat "
              f"the kept verdict -> {out.parent / 'repeat-flip-queue.json'}")
    if dropped:
        print(f"\n!! SUBSET RUN — size guard dropped {len(dropped)} corpus cases;"
              " these results are NOT a full shard")
    print(f"\nfull results: {out}")


if __name__ == "__main__":
    # main() returns 2 for a refusal: a refused launch must not exit 0 and
    # read as a run that completed.
    raise SystemExit(main())
