"""Command-line interface for capybase.

Usage::

    # Safety-first workflow (recommended for a first real run):
    capybase check                    # git + LLM + tools ready? (no mutation)
    capybase rebase --dry-run <tgt>   # rehearse in a throwaway worktree
    capybase rebase <tgt>             # own the entire rebase, start → finish
                                     #   (on escalation with a terminal attached,
                                     #    drops into an interactive fallback:
                                     #    paste a resolution, edit the file, skip,
                                     #    or abort — then continues)
    capybase status                   # read-only: latest session + backups

    # Stepping through conflicts manually:
    capybase inspect                  # detect + journal + review bundle, no mutation
    capybase manual                   # interactive manual resolver, stage (no continue)
    capybase run [--resume ID]        # full auto loop with tests + continue
    capybase calibrate                # probe the model and store a tuned profile
    capybase --version

Global flags (before the subcommand): --config DIR, --repo, --profile PATH,
-v/--verbose, -q/--quiet.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Callable

from capybase import __version__
from capybase.config import (
    DEFAULT_EMBEDDING_MIN_SIMILARITY,
    Config,
    ModelConfig,
    embeddings_client_config,
)
from capybase.orchestrator import Orchestrator
import pydantic
from pydantic import ValidationError

# RR51-09: a retired repo-local write default, now help-text-only — the
# unset-path behavior writes the config-dir artifact (cli.py's "no
# repo-local ambient default"); provider configs are the canonical
# profile source. The constant documents the OLD spelling for
# --profile's help and has no production consumer.
DEFAULT_PROFILE_PATH = ".rebase-agent/memory/model_profile.json"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="capybase",
        description="A rebase-conflict resolution agent with research-grade seams.",
    )
    p.add_argument("--version", action="version", version=f"capybase {__version__}")
    # Verbose mirrors the capybase logger to stderr at DEBUG so a first-time
    # user can watch the pipeline; quiet suppresses the console handler (the
    # rotating file log at <data_dir>/logs/capybase.log always runs).
    p.add_argument(
        "-v", "--verbose", action="store_true",
        help="verbose: mirror debug logs to stderr while running",
    )
    p.add_argument(
        "-q", "--quiet", action="store_true",
        help="quiet: suppress console log output (the file log still runs)",
    )
    p.add_argument(
        "--config", "-c", default=None,
        help="path to the capybase config directory (reads capybase.toml, "
             "model_profile.json, calibration.json from it; default: "
             "~/.config/capybase). A repo-local ./capybase.toml still takes "
             "precedence over the dir's.",
    )
    p.add_argument("--repo", default=".", help="path to the git repository (default: .)")
    p.add_argument("--session", default=None, help="explicit session id (default: generated)")
    p.add_argument(
        "--profile",
        default=None,
        help=(
            "path to the model profile to read at runtime / write on calibrate "
            f"(default: {DEFAULT_PROFILE_PATH}). Shared by all commands."
        ),
    )
    p.add_argument(
        "--log-prompts",
        default=None,
        metavar="DIR",
        help=(
            "log every prompt sent to the LLM as a verbatim .md file under DIR. "
            "Used for external prompt review — the exact text the model saw, "
            "including all repair retries, in send order. Best-effort: a write "
            "failure never blocks a resolution."
        ),
    )
    # Comment jury (Phase 4). The post-comment-pass semantic sensor that
    # evaluates reconciled comment claims. off = never run; shadow = record
    # hypothetical routes with NO merge effect (the safe observe mode);
    # enforce = act on the four typed routes (accept / comment_counterexample
    # / human_review / code_reopen), restricted to jury_eligible_languages.
    # --no-jury is the one-action opt-out (sets mode off). These override the
    # [future] jury_mode from capybase.toml for this invocation.
    jury_group = p.add_mutually_exclusive_group()
    jury_group.add_argument(
        "--jury-mode",
        choices=["off", "shadow", "enforce"],
        default=None,
        help="comment jury operating mode for this run (overrides capybase.toml "
             "[future] jury_mode). shadow = observe + record, no merge effect; "
             "enforce = act on routes (Python-eligible only); off = skip",
    )
    jury_group.add_argument(
        "--no-jury",
        action="store_true",
        help="disable the comment jury entirely for this run (shorthand for "
             "--jury-mode off)",
    )
    p.add_argument(
        "--provider", metavar="NAME", default=None,
        help="provider config name under the providers dir (or an explicit "
             ".json path); carries the endpoint AND the required calibration "
             "profile (env: CAPYBASE_PROVIDER)",
    )
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("inspect", help="detect conflicts and write a review bundle; no mutation")
    sub.add_parser("manual", help="interactive manual resolver; stage files, do not continue")

    run_p = sub.add_parser("run", help="full auto loop: resolve, test, continue")
    run_p.add_argument("--resume", default=None, help="resume an existing session id")

    sub.add_parser(
        "check",
        help="sanity-check config, git, tools, and the LLM endpoint before a rebase",
    )

    status_p = sub.add_parser(
        "status",
        help="show the current/latest session state and any backup branches",
    )
    status_p.add_argument(
        "--session", default=None, help="show a specific session id (default: latest)",
    )

    promo_p = sub.add_parser(
        "promote",
        help="compare-and-swap a retained candidate branch onto its source "
             "ref: `git update-ref <source> <candidate> <expected-old>` — "
             "refuses on any drift, never forces",
    )
    promo_p.add_argument(
        "state", nargs="?", default=None,
        help="path to the candidate's session_state.json (default: the "
             "newest retained successful candidate)",
    )
    promo_p.add_argument(
        "--checkout", action="store_true",
        help="also refresh the checked-out worktree when the promoted "
             "branch is checked out and the tree is clean "
             "(git reset --hard <candidate>; refused on a dirty tree)",
    )
    promo_p.add_argument(
        "--keep-ref", action="store_true", dest="keep_ref",
        help="keep the candidate branch after promotion (default: delete "
             "it — its commit is reachable from the source ref)",
    )
    promo_p.add_argument(
        "--approve", action="store_true",
        help="approve a tier-B/C candidate for promotion (the review act: "
             "the acceptance policy proposed review — unknown oracles or "
             "model-assisted resolutions without full independent "
             "evidence — and promotion refuses without this)",
    )
    # A global flag: SUPPRESS keeps the subparser's default from overwriting
    # the value parsed before the subcommand (argparse copies the subparser's
    # namespace over the parent's, defaults included).
    promo_p.add_argument(
        "--repo", default=argparse.SUPPRESS,
        help="repository to promote in (default: current directory)",
    )
    pub_p = sub.add_parser(
        "publish",
        help="lease-protected remote publication (service mode): push the "
             "retained candidate with --force-with-lease=<ref>:<expected-"
             "oid> — the EXPLICIT expected-OID form; a remote that moved "
             "since the snapshot refuses, never forces",
    )
    pub_p.add_argument(
        "state", nargs="?", default=None,
        help="path to the candidate's session_state.json (default: newest "
             "retained successful candidate)",
    )
    pub_p.add_argument("--remote", default=None,
                       help="remote to publish to (default: the snapshot's)")
    pub_p.add_argument(
        "--approve", action="store_true",
        help="approve a tier-B/C candidate for publication (the review act)",
    )
    pub_p.add_argument("--dry-run", action="store_true", dest="dry_run",
                       help="rehearse the lease push without transferring")
    pub_p.add_argument("--repo", default=argparse.SUPPRESS,
                       help="repository (default: .)")
    cl_p = sub.add_parser(
        "clean",
        help="remove ALL unpromoted capybase state, leaving no trace: "
             "candidate/backup branches, recovery refs, linked worktrees, "
             ".rebase-agent/ — capybase's objects become unreachable and "
             "age out under git's own maintenance (clean never expires "
             "reflogs or runs gc, so your reflog-protected recovery data "
             "is never touched)",
    )
    cl_p.add_argument("--dry-run", action="store_true", dest="dry_run",
                      help="list what would be removed; mutate nothing")
    cl_p.add_argument(
        "--abort-in-progress", action="store_true",
        dest="abort_in_progress",
        help="assert an in-progress git operation is disposable residue "
             "(un-attributable crash state, or sentinels inherited by a "
             "copied directory) and abort it before cleaning")
    cl_p.add_argument("--repo", default=argparse.SUPPRESS,
                      help="repository (default: .)")
    rb_p = sub.add_parser(
        "rebase",
        help="own the entire rebase: start it, resolve conflicts, finish",
    )
    rb_p.add_argument(
        "target",
        help="the upstream/branch to rebase onto (passed to `git rebase <target>`)",
    )
    rb_p.add_argument(
        "--in-place",
        action="store_true",
        dest="in_place",
        help="run the rebase directly on the checked-out branch (the "
             "legacy mutate-and-abort mode with a backup ref). Default "
             "since P2: the candidate mode — the whole rebase runs on a "
             "retained candidate branch and the source is never touched; "
             "promote with `capybase promote`.",
    )
    rb_p.add_argument(
        "--fresh",
        action="store_true", dest="fresh",
        help="re-run even when a fingerprint-matching retained candidate "
             "exists (default: reuse the already-tested candidate — same "
             "source/target OIDs, config, profile, and toolchain)",
    )
    rb_p.add_argument(
        "--autostash",
        action="store_true",
        help="autostash dirty changes before rebasing (like git rebase --autostash)",
    )
    rb_p.add_argument(
        "--dry-run",
        action="store_true",
        dest="dry_run",
        help="rehearse the entire rebase in a throwaway worktree; report whether "
             "it would succeed WITHOUT moving the branch pointer. Real LLM calls "
             "are made — this proves the real pipeline, it doesn't simulate it.",
    )
    rb_p.add_argument(
        "--no-patch-map",
        action="store_true",
        dest="no_patch_map",
        help="disable the patch-map layer ENTIRELY (the shadow passes, "
             "the strict whole-commit transport rescue, partial "
             "transport, and the mapped-evidence bridge — all "
             "default-ON and fail-open); the coarse kill switch for "
             "baseline A/B and for answering 'is this regression the "
             "patch adaptation layer?'",
    )
    rb_p.add_argument(
        "--candidate",
        action="store_true",
        dest="candidate",
        help="run the entire rebase on a RETAINED candidate branch "
             "(capybase/candidate/<branch>@<ts>) inside an isolated "
             "per-session repo that borrows this repository's objects — "
             "the source branch and the object store are never touched; "
             "a discarded run leaves nothing behind. On success the "
             "scratch repo + audit bundle are kept for promotion "
             "(`capybase promote` imports the result; the expected-OID "
             "CAS guards the move).",
    )
    inter_group = rb_p.add_mutually_exclusive_group()
    inter_group.add_argument(
        "-i", "--interactive",
        dest="interactive", action="store_true", default=True,
        help="on escalation, drop into an interactive fallback to let you resolve "
             "the conflict capybase couldn't (paste a resolution or edit the file "
             "directly), then continue. The default when a terminal is attached.",
    )
    inter_group.add_argument(
        "--no-interactive",
        dest="interactive", action="store_false",
        help="never prompt; on escalation just leave the rebase stopped (or abort, "
             "per --abort-on-escalation). For CI / scripted runs.",
    )
    abort_group = rb_p.add_mutually_exclusive_group()
    abort_group.add_argument(
        "--abort-on-escalation",
        dest="abort_on_escalation",
        action="store_true",
        help="abort the rebase if a conflict can't be auto-resolved (the default, "
             "since rebase owns the process)",
    )
    abort_group.add_argument(
        "--no-abort-on-escalation",
        dest="abort_on_escalation",
        action="store_false",
        help="leave the rebase stopped at an unresolvable conflict (inspect the "
             "review bundle and finish manually)",
    )
    rb_p.set_defaults(abort_on_escalation=True)
    color_group = rb_p.add_mutually_exclusive_group()
    color_group.add_argument(
        "--no-color",
        dest="color", action="store_false", default=None,
        help="disable ANSI color in the terminal output (the conflict sides, "
             "side-analysis, and status markers). Default: auto-detect — color "
             "when stdout is a TTY and NO_COLOR is unset; see also FORCE_COLOR.",
    )
    color_group.add_argument(
        "--color",
        dest="color", action="store_true",
        help="force ANSI color even when stdout is not a TTY (e.g. piped to a "
             "pager that renders escapes).",
    )

    cal_p = sub.add_parser(
        "calibrate",
        help="probe the model endpoint and store a tuned runtime profile",
    )
    cal_p.add_argument(
        "--json",
        action="store_true",
        help="emit the profile as JSON instead of a human-readable report",
    )
    cal_p.add_argument(
        "--dry-run",
        action="store_true",
        help="run the probes and print results, but do not write the profile",
    )
    cal_p.add_argument(
        "--calibrate-reps",
        type=int,
        default=1,
        metavar="N",
        help="replication count for each two-phase design point (majority vote "
             "across N corpus passes); the noise-robustness fix for thinking "
             "models whose per-call success is a coin-flip. Default 1 (single-pass)",
    )
    cal_p.add_argument(
        "--calibrate-phase1-only",
        action="store_true",
        help="run only the Phase-1 screening and report the factor ranking, "
             "without committing to a Phase-2 selection (useful on slow models "
             "to read which dimensions matter before paying for refinement)",
    )
    cal_p.add_argument(
        "--enable-factor",
        action="append",
        default=[],
        metavar="NAME",
        help="force a factor into the two-phase screening (bypasses the "
             "capability-driven selection). Available: output_layout, "
             "instruction_position, history_framing, example_limit, samples, "
             "diverse_sampling, prompt_variants, rule_emphasis, "
             "conflict_summary_mode, side_ordering. Repeatable",
    )
    cal_p.add_argument(
        "--task",
        type=str,
        default=None,
        metavar="FAMILY",
        help="calibrate a specific task family (config_merge, test_port, "
             "merge_conflict_resolution). The stored profile is consulted "
             "(its embeddings calibration carries over when the model "
             "matches); the winning profile is written to a NEW, unique "
             "model_profile.<id>.json — nothing is replaced; activation is "
             "an explicit act (point the provider config's profile field "
             "at the written file)",
    )
    cal_p.add_argument(
        "--list-tasks",
        action="store_true",
        help="list available task families and their corpus sizes, then exit",
    )

    sub.add_parser(
        "metrics",
        help="show per-mechanism quality metrics from the experience store",
    )

    cen_p = sub.add_parser(
        "repair-census",
        help="count the causal-repair funnel + headline metrics from "
             "session journals (the Gate B/C analyses, durable)",
    )
    cen_p.add_argument(
        "paths",
        nargs="+",
        help="journal.jsonl files or directories to search recursively",
    )
    cen_p.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="emit the raw census report as JSON",
    )

    ta_p = sub.add_parser(
        "tier-a",
        help="the GATED Tier-A consideration (RP15): decide "
             "'planner bypasses Git entirely' ONLY at "
             "essentially-perfect plan correctness over the "
             "clean-Git oracle corpus — the decision is recorded, "
             "not presumed",
    )
    ta_p.add_argument(
        "paths",
        nargs="+",
        help="journal.jsonl files or directories to search "
             "recursively (the plan_correctness events; no session "
             "path emits them, so the judged count on a live journal "
             "is zero)",
    )
    ta_p.add_argument(
        "--record",
        help="write the decision record to this path (the "
             "explicit act — without it the decision is only "
             "printed)",
    )
    ta_p.add_argument(
        "--min-judged",
        type=int,
        default=None,
        help="the corpus bar (default 30; a real harvest raises "
             "it, a smoke corpus lowers it — the record carries "
             "the bar used)",
    )
    ta_p.add_argument(
        "--rate-bar",
        type=float,
        default=None,
        help="the essentially-perfect bar (default 1.0)",
    )

    se_p = sub.add_parser(
        "semantic-enforcement",
        help="the GATED enforcement-flip consideration "
             "(SA22/M9): decide whether the semantic gate "
             "enforces (reject on counterexample) ONLY at a "
             "measured silent-wrong-merge rate over a real "
             "shadow corpus — the decision is recorded, not "
             "presumed; it enables nothing by itself",
    )
    se_p.add_argument(
        "paths",
        nargs="+",
        help="journal.jsonl files or directories to search "
             "recursively (the semantic_assurance_shadow events)",
    )
    se_p.add_argument(
        "--record",
        help="write the decision record to this path (the "
             "explicit act — without it the decision is only "
             "printed)",
    )
    se_p.add_argument(
        "--min-shadowed",
        type=int,
        default=None,
        help="the corpus bar (default 30 shadowed flows; a real "
             "harvest raises it, a smoke corpus lowers it — the "
             "record carries the bar used)",
    )
    se_p.add_argument(
        "--rate-bar",
        type=float,
        default=None,
        help="the earned-its-blockage bar (default strictly "
             "above 0.0 — the gate must have caught silent "
             "wrong merges)",
    )

    co_p = sub.add_parser(
        "costs",
        help="the EF+ budget accounting's offline fold: total "
             "the cost_recorded events over session journals "
             "(wall / launches / model calls / tokens — the "
             "PASS-rate-vs-cost table's source)",
    )
    co_p.add_argument(
        "paths",
        nargs="+",
        help="journal.jsonl files or directories to search "
             "recursively (the cost_recorded events)",
    )
    co_p.add_argument(
        "--by-mechanism",
        action="store_true",
        help="also print the per-mechanism breakdown",
    )

    pr_p = sub.add_parser(
        "policy-replay",
        help="M10-17: replay the v0/v1 routing decisions from "
             "historical routing-state events with no git, no "
             "models, no compilers, no tests — a policy tweak "
             "compared across the whole history in seconds "
             "(agreement/disagreement, the alternative's known "
             "outcome, the estimated cost difference)",
    )
    pr_p.add_argument(
        "paths",
        nargs="+",
        help="journal.jsonl files or directories to search "
             "recursively (the routing_shadow / "
             "routing_v1_shadow events)",
    )
    pr_p.add_argument(
        "--snapshot",
        default=None,
        help="a v1 snapshot JSON to replay under (default: "
             "trained from the same roots — the current "
             "policy over history, named as evaluation data)",
    )
    hr_p = sub.add_parser(
        "harvest-report",
        help="S29-383: the resolution-universe partition + the "
             "harvest metrics over session journals — where "
             "cases resolve (pre-cascade / cascade / "
             "post-candidate, entry + participation), the "
             "waste ratio (same correctness with less useless "
             "work), and the shadow data-quality counters "
             "(the SA22 rate's interpretation stated where the "
             "reader needs it)",
    )
    hr_p.add_argument(
        "paths",
        nargs="+",
        help="journal.jsonl files or directories to search "
             "recursively",
    )
    pr_p.add_argument(
        "--cost-weight",
        type=float,
        default=0.0,
        help="rank's cost preference (default 0.0 — the "
             "runtime shadow's own posture; this replay is "
             "where a cost preference honestly enters)",
    )

    ev_p = sub.add_parser(
        "evidence",
        help="the evidence fabric's offline surfaces (journal replay)",
    )
    # RR30-22: required — bare `capybase evidence` used to fall past
    # every offline-mining branch into the provider gate and (with a
    # provider configured) constructed a full Orchestrator before a
    # generic "unknown command" error.
    ev_sub = ev_p.add_subparsers(dest="evidence_cmd", metavar="CMD",
                                 required=True)
    ev_replay = ev_sub.add_parser(
        "replay",
        help="recompute a session journal's decisions WITHOUT "
             "rerunning git/compilers/tests/models (the evidence "
             "was recorded)",
    )
    ev_replay.add_argument(
        "journal",
        help="a session journal.jsonl (or a directory holding one)",
    )
    ev_replay.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="emit the raw replay report as JSON",
    )

    ev_explain = ev_sub.add_parser(
        "explain",
        help="render the session's evidence explanation — every "
             "claim with its witnesses, contradictions, model "
             "involvement, and the decision traces",
    )
    ev_explain.add_argument(
        "journal",
        help="a session journal.jsonl",
    )

    ev_attr = ev_sub.add_parser(
        "attribute",
        help="the counterfactual attribution — remove one "
             "mechanism's evidence, replay the decisions, read the "
             "marginal/unique/redundant contributions (no reruns)",
    )
    ev_attr.add_argument(
        "journal",
        help="a session journal.jsonl",
    )
    ev_attr.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="emit the raw attribution report as JSON",
    )

    prov_p = sub.add_parser(
        "provider",
        help="inspect provider configs (endpoint host+model + required "
             "calibration profile); provider JSONs live in the shared config "
             "dir, never in the repo",
    )
    # RR30-22: required — bare `capybase provider` reached
    # `assert args.provider_cmd == "show"` (a raw AssertionError; an
    # AttributeError under -O) instead of the house convention: a
    # caller error is a clean usage error with rc 2.
    prov_sub = prov_p.add_subparsers(dest="provider_cmd", metavar="CMD",
                                     required=True)
    prov_show = prov_sub.add_parser(
        "show", help="resolve and print one provider config"
    )
    prov_show.add_argument(
        "name",
        help="provider name under <config-dir>/providers/ or an explicit JSON path",
    )
    prov_show.add_argument(
        "--shell",
        action="store_true",
        help="print CAPYBASE_* export lines (for `eval` in shell scripts)",
    )
    prov_sub.add_parser(
        "list", help="list provider configs found in the shared config dir"
    )

    cfg_p = sub.add_parser(
        "config",
        help="inspect the effective configuration",
    )
    cfg_sub = cfg_p.add_subparsers(dest="config_cmd", metavar="CMD")
    explain = cfg_sub.add_parser(
        "explain",
        help="show the effective value, source layer, and default for "
             "config keys — `config explain --all` or `config explain "
             "memory knobs` (graduated rag gone — the purge)",
    )
    explain.add_argument(
        "keys", nargs="*",
        help="dotted key paths (section.key); mechanisms/experimental "
             "aliases work for the [future]-model keys",
    )
    explain.add_argument(
        "--all", action="store_true",
        help="explain every key, grouped by section, plus loader diagnostics",
    )
    explain.add_argument(
        "--format", choices=("plain", "json"), default="plain",
        help="output format (default: plain)")

    emb_p = sub.add_parser(
        "calibrate-embeddings",
        help="calibrate the embedding-retrieval similarity floor for this model",
    )
    emb_p.add_argument(
        "--json",
        action="store_true",
        help="emit the calibration envelope as JSON instead of a human-readable report",
    )
    emb_p.add_argument(
        "--dry-run",
        action="store_true",
        help="run the calibration and print results, but do not write the profile",
    )

    return p


def _format_report(report, profile_path: Path, *, written: bool = False) -> str:
    """Human-readable summary of a calibration run + a diff vs current config."""
    from capybase.calibration_profile import PROFILE_KNOBS

    lines = [f"capybase calibrate — model: {report.profile.model}"]
    status = "ok" if report.ok else "INCOMPLETE (some knobs not tuned)"
    lines.append(f"status: {status}")
    lines.append("")
    lines.append("probes:")
    for r in report.results:
        mark = "✓" if r.ok else "✗"
        lines.append(f"  {mark} {r.name:<14} {r.detail}")
    lines.append("")
    lines.append("tuned profile:")
    lines.append(f"  max_tokens                = {report.profile.max_tokens}")
    lines.append(f"  json_mode                 = {report.profile.json_mode}")
    lines.append(f"  capture_token_entropy     = {report.profile.capture_token_entropy}")
    lines.append(f"  generation_timeout_seconds= {report.profile.generation_timeout_seconds}")
    lines.append(f"  avg_latency_ms            = {report.profile.avg_latency_ms}")
    # Mechanisms: empirically A/B-selected against the blessed corpus. Show the
    # chosen sample count and which mechanisms are ON, so the user sees what
    # calibration decided (and why their resolution path may change).
    lines.append("")
    lines.append("mechanisms (corpus A/B):")
    p = report.profile
    lines.append(f"  samples                   = {p.samples}")
    lines.append(f"  two_pass                  = {'on' if p.two_pass else 'off'}")
    lines.append(f"  plan_search               = {'on' if p.plan_search else 'off'}")
    lines.append(f"  prompt_variants           = {'on' if p.prompt_variants else 'off'}")
    lines.append(f"  diverse_sampling          = {'on' if p.diverse_sampling else 'off'}")
    lines.append(f"  enable_self_consistency   = {'on' if p.enable_self_consistency else 'off'}")
    if report.profile.notes:
        lines.append("")
        lines.append("notes:")
        for n in report.profile.notes:
            lines.append(f"  - {n}")
    lines.append("")
    lines.append(f"profile knobs: {', '.join(PROFILE_KNOBS)}")
    if report.ok:
        if written:
            lines.append(f"wrote profile to: {profile_path}")
        else:
            lines.append(f"profile path: {profile_path} (not written)")
    return "\n".join(lines)


def _unique_profile_path(resolved: str | Path) -> Path:
    """A NEW unique destination for a calibration result (s27-92).

    Nothing overwrites an existing profile: every calibrate writes its own
    file — ``<stem>.<YYYYmmdd-HHMMSS>-<id>.json`` beside the resolved path —
    probed for a free name. Activation is then an explicit act (point the
    provider config's ``profile`` field at the written file's name).
    """
    import time as _t
    from uuid import uuid4 as _u4

    p = Path(resolved)
    suffix = p.suffix or ".json"
    while True:
        cand = p.with_name(
            f"{p.stem}.{_t.strftime('%Y%m%d-%H%M%S')}-{_u4().hex[:6]}{suffix}")
        if not cand.exists():
            return cand


def _run_calibrate(
    config: Config,
    repo: str,
    profile_path: str,
    *,
    json_output: bool = False,
    dry_run: bool = False,
    calibrate_reps: int = 1,
    calibrate_phase1_only: bool = False,
    enable_factors: tuple[str, ...] = (),
    task: str | None = None,
    out=sys.stdout,
    err=sys.stderr,
    client_factory: Callable[[ModelConfig], object] | None = None,
) -> int:
    """Run calibration against the model named in ``config.model``.

    ``client_factory`` lets tests inject a fake client; when None the real
    :class:`OpenAICompatibleClient` is built from ``config.model``. Writes the
    profile unless ``dry_run``. Exits non-zero if the endpoint was unreachable
    (so a transient outage doesn't silently overwrite a good profile).
    """
    from capybase.calibration_profile import ModelProfile, resolve_profile_path
    from capybase.probes import run_calibration

    client = (
        client_factory(config.model)
        if client_factory is not None
        else _real_client(config.model)
    )
    # --dry-run skips the expensive two-phase sweep (resolves the corpus many
    # times); it's a quick capability check (max_tokens/json_mode/logprobs) only.
    # --calibrate-reps N makes each design point noise-robust (majority vote).
    # --calibrate-phase1-only runs the screening without Phase-2 refinement.
    _resolved_profile = resolve_profile_path(repo, profile_path)
    # RR35-02: the too-small-corpus guard's preserve contract needs a
    # LIVE producer — the sole caller never passed existing_profile,
    # so every --task config_merge calibrate (corpus 2 < 15) silently
    # returned DEFAULTS with the decision text claiming "keeping
    # existing config", wrote an all-off profile, and printed the
    # activation hint pointing at the downgrade. The s27-84 tolerant
    # load (below, for the embeddings carry-over) moves UP: one load
    # feeds the guard AND the carry-over.
    _prior = None
    try:
        _prior = ModelProfile.load(_resolved_profile)
    except Exception:  # noqa: BLE001 — a corrupt stored profile yields
        pass           # no carry-over; the fresh sweep data stands alone
    report = run_calibration(
        client,
        config.model,
        run_mechanisms=not dry_run,
        run_prompt_profile=not dry_run,
        n_reps=max(1, calibrate_reps),
        run_phase2=not calibrate_phase1_only,
        force_factors=tuple(enable_factors),
        task=task,
        embeddings_model=config.memory.embeddings_model,
        embeddings_base_url=config.memory.embeddings_base_url,
        existing_profile=_prior,
    )

    resolved = resolve_profile_path(repo, profile_path)
    written = False
    # Phase-1-only is a read-only diagnostic (it reports the factor ranking but
    # doesn't commit to a Phase-2 selection); never write the profile in that
    # mode, same as --dry-run. A full calibration (with Phase 2) writes.
    if report.ok and not dry_run and not calibrate_phase1_only:
        # Preserve the embeddings calibration across an LLM re-tune: the two
        # commands co-own this file, so a fresh ``calibrate`` must not silently
        # wipe the model-specific ``embedding_min_similarity`` + envelope that
        # ``calibrate-embeddings`` derived. Carry them over ONLY when the stored
        # profile is for the same model — a model swap correctly drops them (the
        # calibrated floor was fit for the old model and would be wrong now).
        # s27-84/90: tolerant load — a strict load here crashed AFTER the
        # multi-hour sweep on a corrupt/legacy profile, saving nothing.
        prior = _prior    # RR35-02: the one tolerant load, reused
        if prior is not None and prior.model == report.profile.model:
            report.profile.embedding_min_similarity = prior.embedding_min_similarity
            report.profile.embedding_calibration = prior.embedding_calibration
            report.profile.fusion_method = prior.fusion_method
        # s27-92: write a NEW, UNIQUE profile — nothing overwrites an
        # existing profile. The written path is the activation target.
        out_path = _unique_profile_path(resolved)
        report.profile.save(out_path)
        written = True
        written_path = out_path

    if json_output:
        import json

        payload = report.profile.to_dict()
        payload["_written"] = written
        payload["_ok"] = report.ok
        # s27-94: surface the ACTUAL written path + activation name — the
        # operator (or a wrapper) needs them to point the provider config
        # at the new profile.
        payload["_written_path"] = str(written_path) if written else None
        # RR39-48: a path-like --profile writes a NO-PREFIX file
        # (prof.<ts>-<id>.json) — a bare stem re-expands to
        # model_profile.prof.<ts>-<id>.json (profile_path_for's bare
        # mapping), a file that does not exist: the hint carries the
        # WRITTEN PATH, which resolves as-is.
        payload["_activation_name"] = (
            written_path.stem.removeprefix("model_profile.")
            if written and written_path.stem.startswith("model_profile.")
            else (str(written_path) if written else None))
        print(json.dumps(payload, indent=2), file=out)
    else:
        text = _format_report(report, written_path if written else resolved,
                              written=written)
        if written:
            text += f"\nwrote new profile: {written_path}"
            # s27-93: the activation NAME is the stem minus the
            # "model_profile." prefix — profile_path_for maps a bare name to
            # model_profile.<name>.json, and the raw stem (which still
            # carries the prefix) would expand to a double-prefixed path
            # that doesn't exist.
            _name = written_path.stem
            if _name.startswith("model_profile."):
                _name = _name[len("model_profile."):]
            else:
                # RR39-48 (the text twin): the no-prefix case carries
                # the WRITTEN PATH — the docstring's own "The written
                # path is the activation target".
                _name = str(written_path)
            text += ("\nactivate: set the provider config's \"profile\" "
                     f"field to \"{_name}\"")
        if dry_run:
            text += "\n(dry-run: profile not written)"
        elif not report.ok:
            # RR35-11: name the DECIDING signal — ok is the
            # max_tokens probe, not reachability; the old
            # text sent the operator to debug connectivity.
            text += ("\nmax_tokens probe failed — profile NOT "
                     "written (reachability may be fine; check "
                     "the model's answers/JSON contract)")
        print(text, file=out)
    return 0 if report.ok else 1


def _real_client(model_cfg: ModelConfig):
    """Build the live OpenAI-compatible client. Lazily imported to keep the
    CLI importable when the adapter has optional dependencies missing."""
    from capybase.adapters.llm_openai import OpenAICompatibleClient

    return OpenAICompatibleClient(model_cfg)


def _real_embeddings_client(emb_cfg: ModelConfig):
    """Build the live embeddings client from the embeddings client's config
    (``config.embeddings_client_config`` — the completion config with the two
    memory overrides applied).

    On a multi-model llama-server the embedding slot has a distinct id; on a
    single-model server the completion model name is reused. Mirrors the
    orchestrator's retriever construction.
    """
    from capybase.memory.embeddings import OpenAIEmbeddingsClient

    return OpenAIEmbeddingsClient(emb_cfg)


def _format_embeddings_report(
    cal, profile_path: Path, *, written: bool, prev_floor: float, drift=None
) -> str:
    """Human-readable summary of an embeddings-calibration run."""
    lines = [f"capybase calibrate-embeddings — model: {cal.model}"]
    lines.append(f"status: {'ok' if cal.ok else 'FAILED (endpoint unreachable)'}")
    lines.append("")
    lines.append("measured score distributions:")
    lines.append(
        f"  related   : n={cal.related.count}  "
        f"min={cal.related.minimum:.3f}  max={cal.related.maximum:.3f}  "
        f"mean={cal.related.mean:.3f}"
    )
    lines.append(
        f"  unrelated : n={cal.unrelated.count}  "
        f"min={cal.unrelated.minimum:.3f}  max={cal.unrelated.maximum:.3f}  "
        f"mean={cal.unrelated.mean:.3f}"
    )
    lines.append("")
    lines.append("threshold estimates:")
    lines.append(f"  quantile_gap (applied) = {cal.min_similarity:.3f}")
    lines.append(f"  related_p10            = {cal.related_p10:.3f}")
    lines.append(f"  unrelated_p90          = {cal.unrelated_p90:.3f}")
    if cal.has_isotonic_fit:
        # Score-calibration: the isotonic transform maps raw cosines
        # onto a model-agnostic scale; the three zones (§3.2) are derived on it.
        lines.append("")
        lines.append(
            f"score calibration: isotonic transform ({len(cal.isotonic_points)} pts), "
            f"KS separation = {cal.ks_separation:.3f} on calibrated scale"
        )
        lines.append("  three-zone thresholds (calibrated scale):")
        lines.append(f"    green (high-confidence) = {cal.green_threshold:.3f}")
        lines.append(f"    amber (borderline)      = {cal.amber_threshold:.3f}")
        lines.append(f"    red   (hard floor)      = {cal.red_threshold:.3f}")
    lines.append("")
    lines.append(f"chosen min_similarity   = {cal.min_similarity:.3f}  (was {prev_floor:.3f})")
    if cal.notes:
        lines.append("")
        lines.append("notes:")
        for n in cal.notes:
            lines.append(f"  - {n}")
    if drift is not None:
        lines.append("")
        flag = "DRIFT DETECTED" if drift.drifted else "no drift vs last calibration"
        lines.append(f"drift vs last calibration: {flag}")
        lines.append(
            f"  related median shift   = {drift.related_median_shift:+.3f}  "
            f"(MAD ratio {drift.related_mad_ratio:.2f})"
        )
        lines.append(
            f"  unrelated median shift = {drift.unrelated_median_shift:+.3f}  "
            f"(MAD ratio {drift.unrelated_mad_ratio:.2f})"
        )
        lines.append(f"  class separation Δ     = {drift.ks_separation_delta:+.3f}")
        for r in drift.reasons:
            lines.append(f"    - {r}")
    lines.append("")
    if written:
        lines.append(f"wrote embedding calibration to: {profile_path}")
    else:
        lines.append(f"profile path: {profile_path} (not written)")
    return "\n".join(lines)


def _run_calibrate_embeddings(
    config: Config,
    repo: str,
    profile_path: str,
    *,
    json_output: bool = False,
    dry_run: bool = False,
    out=sys.stdout,
    err=sys.stderr,
    client_factory: Callable[[ModelConfig, str], object] | None = None,
) -> int:
    """Calibrate the embedding-retrieval similarity floor for the active model.

    Derives a model-specific ``min_similarity`` from the corpus score distribution
    and writes it into the model profile (alongside the LLM-calibration knobs),
    preserving all other profile fields. ``client_factory`` lets tests inject a
    fake embeddings client; when None the real client is built. Exits non-zero if
    the embeddings endpoint was unreachable.
    """
    import json

    from capybase.calibration_profile import ModelProfile, resolve_profile_path
    from capybase.embeddings_calibration import (
        EmbeddingCalibration,
        calibrate_thresholds,
        compare_calibration,
    )

    embeddings_model = config.memory.embeddings_model
    # The embeddings client's config — model name AND host overrides: the
    # floor must be measured on the endpoint the run-time retriever embeds
    # against, or the gate is fitted on one host's score distribution and
    # applied to the other's.
    emb_cfg = embeddings_client_config(
        config.model,
        embeddings_model=embeddings_model,
        embeddings_base_url=config.memory.embeddings_base_url,
    )
    client = (
        client_factory(emb_cfg, embeddings_model)
        if client_factory is not None
        else _real_embeddings_client(emb_cfg)
    )
    cal = calibrate_thresholds(client, embeddings_model=embeddings_model)

    resolved = resolve_profile_path(repo, profile_path)
    written = False
    prev_floor = DEFAULT_EMBEDDING_MIN_SIMILARITY
    drift = None  # advisory drift-vs-baseline report
    drift_skip = ""   # RR38-41: why the drift comparison was skipped
    # s27-82: the placeholder profile (used when no VALID profile exists —
    # missing, corrupt, or invalid) carries the ACTIVE config's resolution
    # knobs. The old placeholder hardcoded max_tokens=1, which passed
    # validation (only <= 0 is rejected) and bricked every later
    # generation once apply_profile overlaid it.
    try:
        _existing = ModelProfile.load(resolved)
    except Exception:  # noqa: BLE001 — corrupt profile: the fresh save repairs it
        _existing = None
    placeholder = _existing is None
    if cal.ok:
        # Load the existing profile (preserving LLM-calibration knobs); a missing
        # profile is created fresh via from_dict (safe defaults for required
        # fields). Read the prior floor whenever the endpoint worked so the
        # "was X.XXX" delta in the report reflects the stored value — including
        # under --dry-run (the user runs it precisely to see what would change).
        profile = _existing
        if profile is None:
            # Construct a placeholder directly (not via from_dict, which now
            # validates load-bearing knobs and would reject a max_tokens of 0).
            # This placeholder only carries the model name + the embedding-floor
            # defaults the code below reads; the resolution knobs are inert here.
            profile = ModelProfile(
                model=config.model.model,
                max_tokens=config.model.max_tokens,
                json_mode=True,
                capture_token_entropy=False,
                generation_timeout_seconds=max(
                    180, config.model.generation_timeout_seconds),
            )
        if profile.model == config.model.model:
            # a profile that states no floor leaves the line's start
            # (the config's default) as it stands
            if profile.embedding_min_similarity is not None:
                prev_floor = profile.embedding_min_similarity
            # Offline drift detection: compare against the prior run's envelope
            # for the same model (advisory; never blocks the write).
            prior_env = profile.embedding_calibration or {}
            if prior_env:
                # RR38-41: the envelope's identity field IS the
                # EMBEDDINGS model (stamped at calibration) — the
                # floor and the score distributions depend on it, and
                # the old LLM-axis-only gate passed an embeddings swap
                # under a constant LLM profile, feeding the comparison
                # a baseline from a DIFFERENT embedding space (drift
                # attributed to calibration instability instead of the
                # swap). Skip and NAME the swap.
                _base_embed = prior_env.get("model")
                # a legacy envelope stamped the LLM name in this field
                # (before it meant the embeddings axis) — those still
                # compare (today's behavior); only a name that is
                # NEITHER the current embeddings model NOR the legacy
                # LLM spelling is a true swap.
                if _base_embed and _base_embed != \
                        config.memory.embeddings_model \
                        and _base_embed != config.model.model:
                    drift = None
                    drift_skip = (
                        f"embeddings model changed ({_base_embed} -> "
                        f"{config.memory.embeddings_model}); baseline "
                        "from a different space")
                else:
                    try:
                        baseline = EmbeddingCalibration.from_dict(prior_env)
                        drift = compare_calibration(cal, baseline)
                    except Exception:  # noqa: BLE001 - best-effort; a bad envelope is no-drift
                        drift = None
        if not dry_run and not placeholder:
            profile.model = config.model.model  # keep the match key current
            profile.embedding_min_similarity = cal.min_similarity
            env = cal.to_dict()
            if drift is not None:
                env["drift"] = drift.to_dict()
            profile.embedding_calibration = env
            profile.save(resolved)
            written = True
        elif not dry_run:
            # No VALID profile existed (missing / corrupt / invalid knobs):
            # save the sane-placeholder profile carrying the calibrated
            # floor — an explicit calibrate command is a profile-creation
            # action, and the atomic save cannot leave a torn file.
            profile.model = config.model.model
            profile.embedding_min_similarity = cal.min_similarity
            env = cal.to_dict()
            if drift is not None:
                env["drift"] = drift.to_dict()
            profile.embedding_calibration = env
            profile.save(resolved)
            written = True

    if json_output:
        payload = cal.to_dict()
        payload["_written"] = written
        payload["_ok"] = cal.ok
        if drift is not None:
            payload["drift"] = drift.to_dict()
        if drift_skip:
            payload["drift_skip"] = drift_skip
        print(json.dumps(payload, indent=2), file=out)
    else:
        text = _format_embeddings_report(
            cal, resolved, written=written, prev_floor=prev_floor, drift=drift
        )
        if drift_skip:
            # RR38-41 (review pass): the human report said NOTHING when
            # the comparison was skipped — the operator read the drift
            # section's absence as "no drift" instead of "not compared"
            text += (f"\ndrift comparison skipped: {drift_skip}")
        if dry_run:
            text += "\n(dry-run: profile not written)"
        elif not cal.ok:
            text += "\nembeddings endpoint unreachable — profile NOT written"
        print(text, file=out)
    return 0 if cal.ok else 1


def _run_check(
    config: Config,
    repo: str,
    *,
    provider: str | None = None,
    profile: str | None = None,
    config_dir: "str | None" = None,
    out=sys.stdout,
    client_factory: Callable[[ModelConfig], object] | None = None,
) -> int:
    """Pre-flight confidence check: is this repo ready to ``capybase rebase``?

    Runs the full rebase preflight (including an LLM ping — the highest-value
    check), plus calibration-presence and tooling availability. Prints a
    readable report and exits 0 ("ready to rebase") or 1 (blocking failure;
    WARN rows are informational only — there is no --strict mode). A
    calibration profile that does not resolve, or resolves and fails to
    apply, is a blocking failure: `run` refuses to start on it.
    ``client_factory`` lets tests inject a fake LLM client; when None the
    real client is built.
    """
    import shutil

    from capybase.git_backend import GitBackend
    from capybase.preflight import run_rebase_preflight, TARGET_DEPENDENT_CHECKS

    lines: list[str] = ["capybase check", "=" * 40]

    # Config source (informational).
    src = getattr(config, "source_path", None) or "<built-in defaults>"
    lines.append(f"config source : {src}")

    # Calibration presence — through the RUN's own resolution chain
    # (RR33-02): when a provider resolves, apply it to config so the
    # printed model line and LLM reachability ping test the resolved
    # provider endpoint rather than the template default. A profile that
    # does not resolve, or resolves and fails to apply, is a state `run`
    # refuses to start on — the verdict below treats it as blocking (the
    # line itself already names the failure); the git-state WARN rows
    # stay informational.
    blocking_fail = False
    _profile_line = ""
    try:
        from capybase.provider_config import apply_to_config, resolve_provider
        _rp = resolve_provider(
            provider=provider, profile=profile,
            # R35FU/RR35-34: --config DIR honored at the check's own
            # chain (the run path's derivation, threaded as a param —
            # the first draft read `args` here and the NameError fell
            # into the never-blocks blanket; RR33-02's pin caught it)
            config_dir=config_dir)
    except Exception as _pexc:  # noqa: BLE001 — blocking, not a crash
        _profile_line = (
            f"profile       : (no calibration resolves — `run` will "
            f"refuse: {_pexc})")
        blocking_fail = True
    else:
        try:
            apply_to_config(config, _rp)
            _profile_line = (
                f"profile       : {_rp.profile_path} (present — loaded by "
                f"`run` via provider {_rp.provider.name or '<env>'})")
        except Exception as _aexc:  # noqa: BLE001 — blocking, not a crash
            # A failed apply must not print "loaded": the model line and
            # the LLM ping below then test the UN-applied config while
            # the profile line claims the opposite. Name the failure.
            _profile_line = (
                f"profile       : {_rp.profile_path} (present — NOT "
                f"applied: {_aexc})")
            blocking_fail = True
    lines.append(f"model         : {config.model.model!r} @ {config.model.base_url}")
    lines.append(_profile_line)

    # Tools (informational; a missing optional tool never blocks).
    tools = []
    for name in ("pyright", "rust-analyzer", "cargo", "rustc", "pytest"):
        tools.append((name, shutil.which(name) is not None))
    tool_line = ", ".join(f"{n}: {'yes' if ok else 'no'}" for n, ok in tools)
    lines.append(f"tools         : {tool_line}")

    # Git-state preflight (no target, no LLM — those are handled separately
    # below). The target-dependent checks are meaningless for `check` since
    # there's no target yet, so we run only the git-state checks.
    git = GitBackend(repo)
    report = run_rebase_preflight(git, config, "HEAD", autostash=False, llm_ping=False)
    lines.append("-" * 40)
    lines.append("preflight:")
    # Skip the target-dependent checks (there's no target yet); preflight
    # owns the one spelling of their names.
    for c in report.checks:
        if c.name in TARGET_DEPENDENT_CHECKS:
            continue
        tag = "ok  " if c.ok else ("WARN " if not c.blocking else "FAIL ")
        lines.append(f"  [{tag}] {c.name}: {c.detail}")
        if c.blocking and not c.ok:
            blocking_fail = True

    # LLM ping — honor client_factory so tests can fake reachability without a
    # server. Done here (not in preflight) so we control the client exactly.
    from capybase.probes import probe_reachability
    try:
        client = (
            client_factory(config.model)
            if client_factory is not None
            else _real_client(config.model)
        )
        result = probe_reachability(client, config.model)
        if result.ok:
            lines.append(f"  [ok  ] llm-reachable: {result.detail}")
        else:
            lines.append(f"  [FAIL ] llm-reachable: {result.detail}")
            blocking_fail = True
    except Exception as exc:  # noqa: BLE001
        lines.append(f"  [FAIL ] llm-reachable: {exc}")
        blocking_fail = True

    lines.append("=" * 40)
    if blocking_fail:
        lines.append("NOT ready to rebase — fix the FAIL items above.")
    else:
        lines.append("ready to rebase (warnings are informational).")
    print("\n".join(lines), file=out)
    return 1 if blocking_fail else 0


def _run_status(
    config: Config,
    repo: str,
    session_id: str | None = None,
    *,
    out=sys.stdout,
) -> int:
    """Read-only report of the current repo's rebase state.

    Shows whether a git operation is in progress, the latest (or ``--session``)
    capybase session's outcome, and any leftover backup branches with delete
    hints. Never mutates anything.
    """
    from capybase.git_backend import GitBackend
    from capybase.session import SESSIONS_DIR, SessionPaths
    from capybase.journal import Journal

    git = GitBackend(repo)
    lines: list[str] = ["capybase status", "=" * 40]

    # Live repo state.
    op = git.operation_in_progress()
    branch = git.current_branch()
    lines.append(f"branch        : {branch or '<detached HEAD>'}")
    lines.append(f"op in progress: {op or 'none'}")
    lines.append(f"head          : {git.head_oid()[:8]}")

    # Session: explicit --session, else the latest under .rebase-agent/sessions.
    repo_root = git.repo
    sessions_dir = repo_root / SESSIONS_DIR
    sid = session_id
    if sid is None:
        def _safe_mtime(s: str) -> float:
            # RR39-49: the ledger's own law (cost_ledger._safe_mtime,
            # RR17-28) — a session dir can vanish between iterdir and
            # the key's stat (a clean sweep racing the read): a
            # vanished entry sorts OLDEST and drops out of the
            # "latest" pick instead of taking the whole read-only
            # report down through the error wrapper.
            try:
                return (sessions_dir / s).stat().st_mtime
            except OSError:
                return 0.0

        sids = sorted(
            (p.name for p in sessions_dir.iterdir() if p.is_dir()),
            key=_safe_mtime,
        ) if sessions_dir.exists() else []
        sid = sids[-1] if sids else None
    if sid is None:
        lines.append("session       : <none> (no capybase sessions in this repo)")
    else:
        paths = SessionPaths(sid, repo_root)
        isolated = not paths.journal.exists() and paths.repo.is_dir()
        if isolated:
            # The session-ODB shape: a retained isolated candidate (the
            # scratch repo — the journal lived in the discarded worktree).
            events = []   # no journal to read below; the facts block skips
            lines.append(
                f"session       : {sid} (retained isolated candidate)")
            lines.append(f"  scratch     : {paths.repo}")
            lines.append("  inspect     : git -C "
                         f".rebase-agent/sessions/{sid}/repo log --all")
            lines.append("  promote with `capybase promote`; clean removes it")
        else:
            # RR20-36: the events line is the NON-isolated branch's own —
            # the old unconditional append printed the session header
            # twice back-to-back with contradictory labels ('retained
            # isolated candidate' then '(0 events)'), breaking the
            # status scrapers.
            events = Journal(paths).read_events()
            lines.append(f"session       : {sid} ({len(events)} events)")
        if events:
            # Pull key facts from the journal events.
            target = ""
            backup_ref = ""
            escalated_reason = ""
            completed = False
            for ev in events:
                if ev.event_type == "rebase_started":
                    target = ev.payload.get("target", target)
                    backup_ref = ev.payload.get("backup_ref", backup_ref)
                elif ev.event_type == "session_completed":
                    completed = True
                elif ev.event_type == "escalated":
                    escalated_reason = ev.payload.get("reason", escalated_reason)
                elif ev.event_type == "rebase_aborted":
                    backup_ref = ev.payload.get("backup_ref", backup_ref or "")
            status = "completed" if completed else ("escalated" if escalated_reason else "stopped/unknown")
            lines.append(f"  target      : {target or '(n/a)'}")
            lines.append(f"  status      : {status}")
            if escalated_reason:
                lines.append(f"  reason      : {escalated_reason}")
            if backup_ref:
                lines.append(f"  backup      : {backup_ref}")
            last = events[-1]
            lines.append(f"  last event  : {last.event_type}")
            bundle = paths.final / "review-bundle.md"
            if bundle.exists():
                lines.append(f"  review bundle: {bundle}")

    # Backup branches.
    backups = git.list_backup_refs()
    if backups:
        lines.append("-" * 40)
        lines.append(f"backup branches ({len(backups)}):")
        for b in backups:
            lines.append(f"  {b}  (delete: git branch -D {b})")
    print("\n".join(lines), file=out)
    return 0



def _config_key_index() -> dict[str, tuple[str, str]]:
    """Every explainable dotted key path -> (section attr, field name).

    Includes the mechanisms./experimental. aliases for the [future]-model
    fields (the schema-v2 toml section split).
    """
    from capybase.config import (
        FUTURE_EXPERIMENTAL_FIELDS, FUTURE_MECHANISMS_FIELDS,
    )
    index: dict[str, tuple[str, str]] = {}
    root = Config()
    for name in Config.model_fields:
        if name == "source_path":  # set by load(), not a toml key
            continue
        if name == "policy_v1_snapshot":  # programmatic (the
            # harness sets it; a path, not a toml section key)
            continue
        section = getattr(root, name)
        for field in type(section).model_fields:
            index[f"{name}.{field}"] = (name, field)
    for f in FUTURE_MECHANISMS_FIELDS:
        index[f"mechanisms.{f}"] = ("future", f)
    for f in FUTURE_EXPERIMENTAL_FIELDS:
        index[f"experimental.{f}"] = ("future", f)
    return index


def _field_default(config: "Config", section: str, field: str):
    """The built-in default for section.field (from the pydantic model)."""
    info = type(getattr(config, section)).model_fields[field]
    if info.default is not pydantic.fields.PydanticUndefined:
        return info.default
    if info.default_factory is not None:
        return info.default_factory()
    return None


def _run_config_explain(args, config: "Config", out=None) -> int:
    """`capybase config explain`: effective value + source layer + default.

    Read-only; never touches the provider/calibration gate. Sources come
    from the loader's provenance map (files, migration) plus post-load
    stamps (calibration profile, provider config, CLI flags).
    """
    import difflib
    import json as _json

    out = out or sys.stdout
    index = _config_key_index()
    keys = list(args.keys)
    if args.all:
        # The v2 section split is the canonical presentation: skip the
        # bare future.* aliases (every mechanism key would otherwise show
        # three times — future.X + mechanisms.X + experimental.X).
        from capybase.config import (
            FUTURE_EXPERIMENTAL_FIELDS, FUTURE_MECHANISMS_FIELDS,
        )
        partitioned = FUTURE_MECHANISMS_FIELDS | FUTURE_EXPERIMENTAL_FIELDS
        keys = sorted(
            k for k in index
            if not (k.startswith("future.")
                    and k[len("future."):] in partitioned))
    elif not keys:
        print("capybase: error: provide dotted key paths or --all",
              file=sys.stderr)
        return 2

    for key in keys:
        if key not in index:
            matches = difflib.get_close_matches(
                key, sorted(index), n=3, cutoff=0.4)
            hint = (f" — did you mean: {', '.join(matches)}?"
                    if matches else "")
            print(f"capybase: error: unknown config key {key!r}{hint}",
                  file=sys.stderr)
            return 2

    records = []
    for key in keys:
        section, field = index[key]
        value = getattr(getattr(config, section), field)
        default = _field_default(config, section, field)
        source = config.value_sources.get(key, "default (built-in)")
        notes = [d for d in config.load_diagnostics
                 if f"{section}.{field}" in d]
        records.append({
            "key": key,
            "value": value,
            "source": source,
            "default": default,
            "notes": notes,
        })

    if args.format == "json":
        print(_json.dumps(records, indent=2, default=str), file=out)
        return 0

    if args.all:
        print(f"schema version: {config.loaded_schema_version}", file=out)
        print(f"config source:  {config.source_path or 'defaults only'}",
              file=out)
        print(file=out)
    for rec in records:
        print(rec["key"], file=out)
        print(f"  effective: {rec['value']!r}", file=out)
        print(f"  source:    {rec['source']}", file=out)
        print(f"  default:   {rec['default']!r}", file=out)
        for note in rec["notes"]:
            print(f"  note:      {note}", file=out)
    if args.all:
        diags = config.load_diagnostics
        print(file=out)
        if diags:
            print("loader diagnostics:", file=out)
            for line in diags:
                print(f"  - {line}", file=out)
        else:
            print("loader diagnostics: none", file=out)
    return 0


def _run_provider(args) -> int:
    """`capybase provider list|show` — inspect provider configs.

    Provider configs are the canonical host+model identity for live runs
    (completion endpoint, optional separate embeddings endpoint, and the
    REQUIRED calibration profile). They live under <config-dir>/providers/,
    outside any repository. `show` fully resolves the config (including the
    profile) — a provider that does not resolve is an error, not a warning.
    """
    import dataclasses
    import json as _json
    import shlex

    from capybase.provider_config import ProviderError, providers_dir, resolve_provider

    if args.provider_cmd == "list":
        d = providers_dir(config_dir=getattr(args, "config", None))
        found = sorted(d.glob("*.json")) if d.is_dir() else []
        if not found:
            print(f"no provider configs in {d}")
            print("create one (schema in src/capybase/provider_config.py):")
            print(f'  {{"profile": "<name>", "llm": {{"base_url": ..., "model": ...}}}}')
            return 0
        for f in found:
            print(f.stem)
        return 0

    assert args.provider_cmd == "show"
    try:
        resolved = resolve_provider(
            provider=args.name,
            config_dir=getattr(args, "config", None))   # R35FU/RR35-34
    except ProviderError as exc:
        print(f"capybase: error: {exc}", file=sys.stderr)
        return 2
    p = resolved.provider
    if args.shell:
        # RR21-28: the key exports ride the module's own only-when-
        # configured doctrine (the M15-1 comment: exporting empty
        # strings 'would look like a configured-but-broken override')
        # — a provider resolved without its api_key_env populated
        # used to emit `export CAPYBASE_API_KEY=''`, and the env
        # MAPPING (which var the subshell must populate) never rode
        # the output at all.
        lines = [
            f"export CAPYBASE_BASE_URL={shlex.quote(p.base_url)}",
            f"export CAPYBASE_MODEL={shlex.quote(p.model)}",
            f"export CAPYBASE_PROFILE={shlex.quote(p.profile)}",
        ]
        if p.api_key:
            lines.append(
                f"export CAPYBASE_API_KEY={shlex.quote(p.api_key)}")
        if p.api_key_env:
            lines.append(
                "export CAPYBASE_API_KEY_ENV="
                + shlex.quote(p.api_key_env))
        if resolved.profile_path is not None:
            lines.append(
                f"export CAPYBASE_PROFILE_PATH={shlex.quote(str(resolved.profile_path))}"
            )
        if p.embeddings_base_url:
            lines.append(
                f"export CAPYBASE_EMBEDDINGS_BASE_URL={shlex.quote(p.embeddings_base_url)}"
            )
        if p.embeddings_model:
            lines.append(
                f"export CAPYBASE_EMBEDDINGS_MODEL={shlex.quote(p.embeddings_model)}"
            )
        # Decisions endpoint (M15-1): exported only when configured —
        # absent means off, and exporting empty strings would look like a
        # configured-but-broken override.
        if p.systemone_base_url:
            lines.append(
                "export CAPYBASE_SYSTEMONE_BASE_URL="
                + shlex.quote(p.systemone_base_url)
            )
        if p.systemone_model:
            lines.append(
                f"export CAPYBASE_SYSTEMONE_MODEL={shlex.quote(p.systemone_model)}"
            )
        if p.systemone_api_key:
            lines.append(
                "export CAPYBASE_SYSTEMONE_API_KEY="
                + shlex.quote(p.systemone_api_key)
            )
        if p.systemone_api_key_env:
            lines.append(
                "export CAPYBASE_SYSTEMONE_API_KEY_ENV="
                + shlex.quote(p.systemone_api_key_env)
            )
        # RR43-07 (RF-890): the emitted vocabulary is the SHARED
        # constant — the live harness's unknown-env gate consumes the
        # same tuple (the gate's scan cannot see interpolated export
        # forms), so a name added here without the constant bricks the
        # documented shell flow at the gate. Fail loudly at emit time
        # instead of silently at run time.
        from capybase.provider_config import SHELL_EXPORT_ENV_NAMES
        for _ln in lines:
            _name = _ln.split(" ", 2)[1].split("=", 1)[0]
            if _name not in SHELL_EXPORT_ENV_NAMES:  # pragma: no cover
                raise ProviderError(
                    f"shell export {_name} is missing from "
                    "SHELL_EXPORT_ENV_NAMES — update the shared "
                    "constant (the harness's env gate refuses "
                    "unknown CAPYBASE_* names)")
        print("\n".join(lines))
        return 0
    out = dataclasses.asdict(p)
    out["profile_model"] = resolved.profile.model if resolved.profile else None
    # s27-82: mask every secret in the JSON view (real keys in terminal
    # scrollback / CI logs are the leak class); `--shell` still emits the
    # real values because sourcing them is the point. Covers the LLM key
    # AND the Decisions endpoint key (M15-1).
    for _key_field in ("api_key", "systemone_api_key"):
        if out.get(_key_field):
            out[_key_field] = _mask_secret(str(out[_key_field]))
    print(_json.dumps(out, indent=2))
    return 0


def _mask_secret(key: str) -> str:
    """Partial mask for JSON views: head + tail, or full hide when short."""
    return (key[:4] + "***" + key[-2:]) if len(key) > 8 else "***"


def _run_metrics(config: Config, repo: str, *, out=sys.stdout) -> int:
    """Per-mechanism quality metrics from the experience store (#9 step 9).

    Aggregates accepted/escalated/later-failure counts by resolution mechanism
    (deterministic structural, exact reuse, history-augmented LLM, plain LLM,
    etc.). Read-only; never mutates. Prints "no experience store configured"
    when memory isn't enabled.
    """
    from capybase.git_backend import GitBackend
    from capybase.memory.store import ExperienceStore

    git = GitBackend(repo)
    # graduated (zero-flags purge): rag is unguarded; the store is
    # always constructed (retrieval stays inert until it holds
    # min_examples_for_retrieval examples).
    store = ExperienceStore.for_repo(str(git.repo), config.memory.store_path)
    from capybase.metrics import compute_metrics

    report = compute_metrics(store)
    print(report.render_table(), file=out)
    return 0


def _resolved_color(args) -> bool:
    """What --color means for this invocation: forced on or off by the
    flag, else auto-detected from the stream."""
    from capybase.color import color_enabled

    color = getattr(args, "color", None)
    if color is None:
        color = color_enabled(sys.stdout)
    return color


def _dispatch_rebase(args, config, orch, calibration_report=None):
    """The rebase command's mode dispatch (candidate default,
    --dry-run rehearsal, --in-place legacy).

    --color and --log-prompts are passed to each mode's own orchestrator:
    the candidate mode and the rehearsal build theirs inside, and the
    flags used to stop at the in-place constructor."""
    # P2 default flip: the candidate mode is the default (the design's
    # "never mutate the source branch"); --in-place opts back into the
    # legacy mutate-and-abort path; --dry-run stays the throwaway
    # rehearsal; an explicit --candidate is still accepted (no-op
    # equivalent of the new default).
    # P21: the consolidated coarse kill switch — --no-patch-map
    # disables the WHOLE patch-map layer (the shadow passes, the
    # transport rescue, partial transport, the bridge evidence), not
    # just the rescue. Set before the mode dispatch so every path
    # (candidate / dry-run / in-place) honors it.
    if getattr(args, "no_patch_map", False):
        import os

        os.environ["CAPYBASE_PATCH_MAP"] = "0"
    if not getattr(args, "in_place", False) and not (
            getattr(args, "dry_run", False)):
        from capybase.candidate_ref import run_candidate_rebase
        report = run_candidate_rebase(
            config, repo=args.repo, target=args.target,
            autostash=args.autostash,
            reuse=not getattr(args, "fresh", False),
            abort_on_escalation=getattr(args, "abort_on_escalation", True),
            interactive=getattr(args, "interactive", True),
            # RR35-24: the candidate session's journal carries the
            # calibration fact (the report a harvest reads).
            calibration_report=calibration_report,
            color=_resolved_color(args),
            log_prompts_dir=getattr(args, "log_prompts", None),
        )
        print(report.summary())
        return 0 if report.would_succeed else 1
    if getattr(args, "dry_run", False):
        # Rehearse in a throwaway worktree: never moves the branch pointer.
        # Uses real LLM calls (the point of a rehearsal); no orchestrator
        # against the real repo is constructed.
        from capybase.dryrun import rehearse_rebase
        report = rehearse_rebase(
            config, repo=args.repo, target=args.target, autostash=args.autostash,
            abort_on_escalation=getattr(args, "abort_on_escalation", True),
            interactive=getattr(args, "interactive", True),
            calibration_report=calibration_report,   # RR35-24
            color=_resolved_color(args),
            log_prompts_dir=getattr(args, "log_prompts", None),
        )
        # History-aware report (#9 step 10) when a plan was active; else the
        # terse summary (summary_history falls back to summary itself).
        print(report.summary_history())
        return 0 if report.would_succeed else 1
    result = orch.rebase(
        args.target,
        autostash=args.autostash,
        abort_on_escalation=args.abort_on_escalation,
        interactive=args.interactive,
    )
    return 1 if result.escalated else 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # s27-84: normalize the repo to the worktree's TOPLEVEL — invoked from
    # a subdirectory, every repo-relative conflict path misresolved
    # (extraction errors -> "all conflicted paths are unsupported") and
    # .rebase-agent/ landed in the subdir where `status` never finds it.
    if getattr(args, "repo", None):
        try:
            from capybase.git_backend import session_git_env
            top = subprocess.run(
                ["git", "-C", str(args.repo), "rev-parse", "--show-toplevel"],
                capture_output=True, text=True, timeout=10,
                stdin=subprocess.DEVNULL, env=session_git_env(),
            )
            if top.returncode == 0 and top.stdout.strip():
                args.repo = top.stdout.strip()
        except Exception:  # noqa: BLE001 — not a repo / git absent: let the
            pass           # downstream handlers produce their clean errors
    # Startup sweep of stale build processes from prior (killed/timed-out)
    # runs — defense-in-depth under _run_shell_tree's group-kill teardown
    # (sprint-20 S20.5b: every entry point shares the same net). Best-effort,
    # 5s budget, never raises.
    from capybase.process_hygiene import kill_stale_build_processes
    kill_stale_build_processes()
    # Configure the cross-session operational logger early. Verbose mirrors
    # debug output to stderr; quiet mutes the console. The rotating file log
    # (always on) is best-effort and never breaks a run.
    from capybase.logging_setup import configure_logging
    configure_logging(verbose=args.verbose, quiet=args.quiet)
    # --config is a DIRECTORY (the shared config dir), not a file. capybase reads
    # capybase.toml + calibration artifacts from it, so the user repo need not
    # carry any capybase config. A repo-local ./capybase.toml still wins (per-repo
    # overrides); see Config.load for the full precedence.
    try:
        config = Config.load(config_dir=args.config)
    except NotADirectoryError as exc:
        print(f"capybase: error: {exc}", file=sys.stderr)
        return 2
    except ValidationError as exc:
        # RR30-20: an invalid value in the toml (e.g. a mistyped
        # diff_algorithm) used to escape as a raw pydantic traceback
        # and brick every command — the house convention is a clean
        # error line and rc 2 (the same contract as NotADirectoryError
        # above). The Literal stays fail-loud: config errors surface
        # at load, never as silent runtime fallbacks.
        print(f"capybase: error: invalid capybase config: {exc}",
              file=sys.stderr)
        return 2
    except tomllib.TOMLDecodeError as exc:
        # The same contract for a toml that does not parse (an
        # unterminated table header, a bare value): it escaped as a raw
        # traceback on every command, since every command loads the
        # config.
        print(f"capybase: error: invalid capybase config: {exc}",
              file=sys.stderr)
        return 2

    # Comment jury CLI override (mutually exclusive group). --no-jury is the
    # one-action opt-out; --jury-mode sets an explicit mode. Both override the
    # [future] jury_mode from capybase.toml for this invocation only.
    if getattr(args, "no_jury", False):
        config.future.jury_mode = "off"
        config.record_source("future.jury_mode", "--no-jury flag")
    elif getattr(args, "jury_mode", None):
        config.future.jury_mode = args.jury_mode
        config.record_source(
            "future.jury_mode", f"--jury-mode {args.jury_mode} flag")

    # The global --profile overrides the profile location for BOTH reading
    # (provider resolution / explicit path) and writing (calibrate writes it
    # here). When unset, calibrate writes to the config-dir artifact (there
    # is no repo-local ambient default anymore).
    # Both calibrators write to the config-dir artifact (no repo-local
    # ambient default); resolution commands never reach this block (they
    # resolve the provider path instead).
    if args.profile:
        # RR35-34: ONE resolver for both seats — the run path maps a
        # bare --profile name to <config_dir>/model_profile.<name>.json
        # (provider_config.profile_path_for) while calibrate wrote the
        # LITERAL value repo-relatively: `calibrate --profile markdown`
        # + `run --profile markdown` hard-refused on the profile the
        # user just wrote ('Shared by all commands' — one value, two
        # interpretations). Path-like values are used as-is, as before.
        from capybase.provider_config import profile_path_for
        _dir = Path(args.config) if args.config else None
        profile_path = str(profile_path_for(args.profile, _dir))
    elif args.command in ("calibrate", "calibrate-embeddings"):
        from capybase.config import default_config_dir
        _cfg_dir = Path(args.config) if args.config else default_config_dir()
        profile_path = str(_cfg_dir / "model_profile.json")

    # calibrate doesn't need an orchestrator or a git repo session.
    if args.command == "calibrate":
        # --list-tasks: print available task families + corpus sizes, then exit.
        if getattr(args, "list_tasks", False):
            from capybase.calibration_corpus import ALL_CONFLICTS_BY_TASK
            lines = ["available task families:"]
            for family, corpus in sorted(ALL_CONFLICTS_BY_TASK.items()):
                lines.append(f"  {family:30s}  ({len(corpus)} conflicts)")
            print("\n".join(lines))
            return 0
        try:
            return _run_calibrate(
                config,
                repo=args.repo,
                profile_path=profile_path,
                json_output=getattr(args, "json", False),
                dry_run=getattr(args, "dry_run", False),
                calibrate_reps=getattr(args, "calibrate_reps", 1),
                calibrate_phase1_only=getattr(args, "calibrate_phase1_only", False),
                enable_factors=tuple(getattr(args, "enable_factor", []) or []),
                task=getattr(args, "task", None),
            )
        except (OSError, ValueError) as exc:
            # RR39-50: the house error wrapper — an unwritable config
            # dir, ENOSPC mid-save (the AGENTS.md headroom failure
            # mode), or a save-time ValueError surfaced as a raw
            # traceback from the dispatch (no capybase: error: line,
            # rc 1 by Python convention instead of the house rc 2).
            # The atomic save cannot tear; this is the error SURFACE.
            print(f"capybase: error: {exc}", file=sys.stderr)
            return 2

    if args.command == "calibrate-embeddings":
        try:
            return _run_calibrate_embeddings(
                config,
                repo=args.repo,
                profile_path=profile_path,
                json_output=getattr(args, "json", False),
                dry_run=getattr(args, "dry_run", False),
            )
        except (OSError, ValueError) as exc:  # RR39-50 (the twin seat)
            print(f"capybase: error: {exc}", file=sys.stderr)
            return 2

    # check / status don't need an orchestrator (they use the git backend
    # directly and never drive a resolution loop).
    # s27-84: degenerate-repo guards — a non-repo path or an unborn HEAD
    # crashed these read-only commands with a raw traceback (the Orchestrator
    # path below has always had this try/except).
    if args.command in ("check", "status", "metrics"):
        try:
            if args.command == "check":
                return _run_check(
                    config, repo=args.repo,
                    provider=getattr(args, "provider", None),
                    profile=getattr(args, "profile", None),
                    config_dir=getattr(args, "config", None))
            if args.command == "status":
                return _run_status(config, repo=args.repo,
                                   session_id=args.session)
            return _run_metrics(config, repo=args.repo)
        except Exception as exc:  # noqa: BLE001 — read-only commands: report, don't trace
            from capybase.git_backend import GitError
            if isinstance(exc, (GitError, OSError)):
                print(f"capybase: error: {exc}", file=sys.stderr)
                return 2
            raise
    if args.command == "provider":
        return _run_provider(args)
    if args.command == "config":
        return _run_config_explain(args, config)
    # promote/publish: pure git operations over retained candidate state —
    # no resolution, no LLM, so the calibration gate does not apply (they
    # run offline; the policy consent lives in the state file + --approve).
    if args.command == "repair-census":
        # Offline journal mining — no repo, no resolution, no LLM (the
        # calibration gate does not apply, the promote/publish doctrine).
        import json as _json

        from capybase.repair_census import census, render
        report = census(args.paths)
        if args.json_output:
            print(_json.dumps(report, indent=2, sort_keys=True))
        else:
            print(render(report))
        return 0
    if args.command == "tier-a":
        # Offline journal mining — same doctrine (no repo, no LLM).
        import json as _json
        from pathlib import Path as _Path

        from capybase.tier_a import consider_from_roots, record_tier_a
        kwargs = {}
        if args.min_judged is not None:
            kwargs["min_judged"] = args.min_judged
        if args.rate_bar is not None:
            kwargs["rate_bar"] = args.rate_bar
        # RR35-39 (RF-722): the bar intake wall at the CLI — a
        # non-finite/non-positive rate bar or a non-positive
        # min_judged made the two-bars gate VACUOUS (``x < nan`` is
        # False: READY required nothing, then the record round-
        # tripped the NaN). The gate's own doctrine: name the bar,
        # never pass vacuously.
        import math as _math
        _rb = kwargs.get("rate_bar")
        if _rb is not None and not (_math.isfinite(_rb) and _rb > 0):
            print(f"tier-a: --rate-bar must be a positive finite "
                  f"number (got {_rb!r}) — the two-bars gate refuses "
                  f"to run vacuous")
            return 2
        _mj = kwargs.get("min_judged")
        if _mj is not None and _mj <= 0:
            print(f"tier-a: --min-judged must be a positive integer "
                  f"(got {_mj!r})")
            return 2
        decision = consider_from_roots(args.paths, **kwargs)
        if args.record:
            record_tier_a(decision, _Path(args.record))
            print(f"recorded: {_Path(args.record)}")
        print(_json.dumps(decision.to_dict(), indent=2))
        mark = "TIER-A: READY" if decision.decision == "ready" \
            else "TIER-A: NOT NOW"
        rate = (None if decision.correctness_rate is None
                else round(decision.correctness_rate, 4))
        print(f"{mark} (rate {rate}, {decision.judged} judged, "
              f"bars {decision.rate_bar}/{decision.min_judged})")
        return 0
    if args.command == "semantic-enforcement":
        # Offline journal mining — same doctrine (no repo, no LLM).
        import json as _json
        from pathlib import Path as _Path

        from capybase.semantic_enforcement import (
            ENFORCE,
            NOT_NOW,
            SHADOW_ONLY,
            consider_from_roots,
            record_enforcement_decision,
        )
        kwargs = {}
        if args.min_shadowed is not None:
            kwargs["min_shadowed"] = args.min_shadowed
        if args.rate_bar is not None:
            kwargs["rate_bar"] = args.rate_bar
        # RR35-39 (RF-722, the review pass's sibling seat): the
        # named refusal BEFORE any work — `rate <= nan` is False, so
        # a garbage --rate-bar fell through BOTH gates to the
        # ENFORCE branch (the flip gate opened on a mis-typed flag);
        # a negative --min-shadowed made the corpus bar vacuous.
        import math as _math2
        _rb = kwargs.get("rate_bar")
        if _rb is not None and not (_math2.isfinite(_rb) and _rb > 0):
            print(f"semantic-enforcement: --rate-bar must be a "
                  f"positive finite number (got {_rb!r}) — the "
                  f"flip gate refuses to run vacuous")
            return 2
        _msx = kwargs.get("min_shadowed")
        if _msx is not None and _msx <= 0:
            print(f"semantic-enforcement: --min-shadowed must be a "
                  f"positive integer (got {_msx!r})")
            return 2
        decision = consider_from_roots(args.paths, **kwargs)
        if args.record:
            record_enforcement_decision(decision, _Path(args.record))
            print(f"recorded: {_Path(args.record)}")
        print(_json.dumps(decision.to_dict(), indent=2))
        mark = {ENFORCE: "SEMANTIC ENFORCEMENT: FLIP EARNED",
                SHADOW_ONLY: "SEMANTIC ENFORCEMENT: SHADOW-ONLY",
                NOT_NOW: "SEMANTIC ENFORCEMENT: NOT NOW"}[
                    decision.decision]
        rate = (None if decision.swm_rate is None
                else round(decision.swm_rate, 4))
        print(f"{mark} (rate {rate}, {decision.shadowed} shadowed, "
              f"bars {decision.rate_bar}/{decision.min_shadowed}, "
              f"unreadable {decision.unreadable})")
        return 0
    if args.command == "costs":
        # Offline journal mining — same doctrine (no repo, no LLM).
        import json as _json

        from capybase.cost_ledger import fold_costs
        report = fold_costs(args.paths)
        print(_json.dumps(report["overall"], indent=2))
        if args.by_mechanism:
            print(_json.dumps(report["by_mechanism"], indent=2))
        print(f"sessions: {report['overall']['sessions']}, "
              f"unreadable rows: {report['unreadable']}")
        return 0
    if args.command == "policy-replay":
        # Offline journal mining — same doctrine (no repo, no
        # LLM, no compilers; the pure policy functions only).
        import json as _json
        from pathlib import Path as _Path

        from capybase.policy_replay import replay_policy
        # the house error convention (the review's probe: a
        # missing --snapshot file or a non-finite cost weight
        # escaped as a raw traceback): a caller error is a
        # clean `capybase: error:` line and rc 2, never a stack
        try:
            snapshot = None
            if args.snapshot:
                snapshot = _json.loads(_Path(
                    args.snapshot).read_text(encoding="utf-8"))
            report = replay_policy(
                args.paths, snapshot=snapshot,
                cost_weight=args.cost_weight)
        except (OSError, _json.JSONDecodeError,
                ValueError) as exc:
            print(f"capybase: error: {exc}", file=sys.stderr)
            return 2
        print(_json.dumps(report, indent=2))
        v0 = report["v0"]
        v1 = report["v1"]
        print(f"POLICY REPLAY: v1 {v1['replay_disagree']}/"
              f"{v1['selection_points']} selection points "
              f"disagree (recorded agree {v1['recorded_agree']}; "
              f"v0 {v0['disagree']}/{v0['selection_points']} "
              f"disagree; cost_weight {v1['cost_weight']}, "
              f"snapshot {v1['snapshot_source']}, unreadable "
              f"{report['unreadable']})")
        return 0
    if args.command == "harvest-report":
        # Offline journal mining — same doctrine (no repo, no
        # LLM, no compilers).
        import json as _json

        from capybase.harvest_metrics import fold_harvest_report
        rep = fold_harvest_report(args.paths)
        print(_json.dumps(rep, indent=2))
        ru = rep["resolution_universe"]
        w = rep["waste"]
        print(f"HARVEST REPORT: {rep['sessions']} sessions — "
              f"entry pre-cascade {ru['entry_pre_cascade']} / "
              f"cascade {ru['entry_cascade']}; "
              f"waste_ratio "
              f"{w['waste_ratio'] if w['waste_ratio'] is not None else 'n/a'}"
              f" ({w['wasted_cost_wall_ms']:.0f}ms wasted / "
              f"{w['total_mechanism_cost_wall_ms']:.0f}ms total); "
              f"shadow rows {rep['shadow_data_quality']['shadow_rows']} "
              f"(solved {rep['shadow_data_quality']['shadow_solved']}, "
              f"differs {rep['shadow_data_quality']['shadow_differs']}); "
              f"authoritative_effect "
              f"{rep['shadow_data_quality']['authoritative_effect']}")
        return 0
    if args.command == "evidence" and args.evidence_cmd == "replay":
        # Offline journal replay — same doctrine (no repo, no LLM).
        import json as _json
        from pathlib import Path as _Path

        from capybase.evidence_replay import (
            replay_decisions,
            render_replay,
        )
        journal = _Path(args.journal)
        if journal.is_dir():
            found = sorted(journal.rglob("journal.jsonl"))
            if not found:
                print(f"capybase: no journal.jsonl under "
                      f"{journal}", file=sys.stderr)
                return 2
            if len(found) > 1:
                # a session is ONE journal — silently replaying the
                # first of many would read as the whole tree's
                # verdict, which it is not
                print(f"capybase: {len(found)} journals under "
                      f"{journal} — replay ONE session, e.g. "
                      f"{found[0]}", file=sys.stderr)
                return 2
            journal = found[0]
        elif not journal.is_file():
            print(f"capybase: no journal at {journal}", file=sys.stderr)
            return 2
        report = replay_decisions(journal)
        if args.json_output:
            print(_json.dumps(report, indent=2, sort_keys=True))
        else:
            print(render_replay(report))
        return 0
    if args.command == "evidence" and args.evidence_cmd == "explain":
        # Offline journal render — same doctrine.
        # RR39-39: the replay twin's own refusal — the tolerant reader
        # folds an absent journal to [] and the report would read as
        # an all-agree session (the affirmative-by-default shape).
        if not Path(args.journal).is_file():
            print(f"capybase: no journal at {args.journal}",
                  file=sys.stderr)
            return 2
        from capybase.evidence_explain import explain_session
        print(explain_session(args.journal))
        return 0
    if args.command == "evidence" and args.evidence_cmd == "attribute":
        # Offline counterfactual — same doctrine.
        # RR39-39: an absent input must never forge the affirmative
        # exit-0 baseline_agreed verdict (RR19-70's own named
        # disease, at the absent-input extreme).
        if not Path(args.journal).is_file():
            print(f"capybase: no journal at {args.journal}",
                  file=sys.stderr)
            return 2
        import json as _json

        from capybase.evidence_attribution import (
            attribute,
            render_attribution,
        )
        report = attribute(args.journal)
        if args.json_output:
            print(_json.dumps(report, indent=2, sort_keys=True))
        else:
            print(render_attribution(report))
        return 0
    if args.command == "promote":
        from capybase.candidate_ref import promote_candidate
        from capybase.git_backend import GitError
        try:
            result = promote_candidate(
                args.repo, state_path=args.state, checkout=args.checkout,
                keep_ref=args.keep_ref, approve=args.approve)
        except GitError as exc:
            # The clean sibling's boundary: promote does real git
            # plumbing (a worktree-cleanliness probe, the ref update)
            # and a held index.lock raises — a raw traceback would
            # exit 1, the code the CLI uses for a refusal.
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(result.summary())
        return 0 if result.promoted else 1
    if args.command == "publish":
        from capybase.candidate_ref import publish_candidate
        from capybase.git_backend import GitError
        try:
            result = publish_candidate(
                args.repo, state_path=args.state, remote=args.remote,
                approve=args.approve, dry_run=args.dry_run)
        except GitError as exc:
            print(f"error: {exc}", file=sys.stderr)  # promote's twin
            return 2
        print(result.summary())
        return 0 if result.published else 1
    if args.command == "clean":
        # Pure git/filesystem operations over capybase's own namespaces —
        # no resolution, no LLM (same doctrine as promote/publish: the
        # calibration gate does not apply).
        from capybase.cleanup import clean_capybase_state
        from capybase.git_backend import GitError
        try:
            report = clean_capybase_state(
                args.repo, dry_run=args.dry_run,
                abort_in_progress=args.abort_in_progress)
        except GitError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(report.summary())
        return 1 if report.refused else 0

    # A calibration profile is REQUIRED for resolution runs — there is no
    # default and no ambient fallback. The provider mechanism is the
    # canonical source (endpoint + full calibration); refuse to start
    # without one (same contract as the endpoint: never guess).
    from capybase.provider_config import (
        ProviderError, apply_to_config, resolve_provider,
    )
    try:
        _resolved = resolve_provider(
            provider=getattr(args, "provider", None),
            # RR33-01: the global --profile flag was dead here — the
            # resolution saw only the provider file's calibration and
            # a user's explicit selection was silently ignored (the
            # precedence statute: flag → env → file, per field).
            profile=getattr(args, "profile", None),
            # R35 FOLLOW-UPS (RR35-34's residue): --config DIR is the
            # GLOBAL override for the shared config dir (the flag's
            # own help) — the calibrate seat's resolver honors it;
            # the run path resolved providers AND profiles from the
            # DEFAULT dir, so `--config D calibrate --profile n` +
            # `--config D run --profile n` still hard-refused on the
            # profile the user just wrote (the divergence RR35-34's
            # one-resolver fix left at the config-dir axis).
            config_dir=getattr(args, "config", None))
        config, _knobs, _report = apply_to_config(config, _resolved)
        # RR23-10: quiet is a CONTRACT (porcelain hooks capture stderr
        # and treat any byte as failure) — the calibration banner is
        # informational, so it only prints when the user did not ask
        # for quiet. Errors below stay unconditional: quiet mutes
        # chatter, never the failure paths.
        if not getattr(args, "quiet", False):
            print(
                f"calibration: {_report['profile_model']} @ "
                f"{_report['profile_path']} — sections "
                f"{','.join(_report['sections'])}, prompt "
                f"{_report['prompt_layout']}", file=sys.stderr)
    except ProviderError as exc:
        print(
            f"capybase: error: {exc}\n"
            "A calibration profile is required for resolution runs — there "
            "is no default. Pass --provider NAME (see `capybase provider "
            "list`) or set CAPYBASE_PROVIDER.",
            file=sys.stderr,
        )
        return 2
    try:
        session = getattr(args, "session", None) or getattr(args, "resume", None)
        # Color: --color forces on, --no-color forces off, default auto-detects
        # via color_enabled(stdout) honoring NO_COLOR/FORCE_COLOR/isatty - the
        # same resolution every rebase mode's orchestrator gets.
        color = _resolved_color(args)
        orch = Orchestrator(
            config, repo=args.repo, session_id=session, color=color,
            log_prompts_dir=getattr(args, "log_prompts", None),
        )
    except Exception as exc:  # noqa: BLE001 - top-level CLI guard
        print(f"capybase: error: {exc}", file=sys.stderr)
        return 2

    # RR33-06: WHICH calibration was in force is a journal fact, not
    # a stderr banner — quiet is a CONTRACT (RR23-10) and muted the
    # only record; the old model_profile_applied event died with the
    # ambient path. Emit at the entry, before any session work.
    from capybase.provider_config import calibration_applied_payload
    orch.journal.emit(
        "calibration_applied",
        calibration_applied_payload(
            _report, provider=getattr(args, "provider", None)))

    if args.command == "inspect":
        # The same GitError boundary its three siblings run under: inspect
        # gathers the unmerged paths through the backend's fail-closed
        # raises, and a plumbing failure left main as a traceback with
        # exit 1 — also the escalation code. It does not join the
        # siblings' block below: that try sits inside the mutating-run
        # lock, and inspect mutates nothing in the repo.
        from capybase.git_backend import GitError
        try:
            result = orch.inspect()
        except GitError as exc:
            print(f"capybase: error: {exc}", file=sys.stderr)
            return 2
        return 1 if result.escalated else 0
    from capybase.runlock import run_lock_guard
    if args.command in ("manual", "run", "rebase"):
        # The run lock: one live capybase run per repo (clean reads it to
        # refuse cleaning under an active run; a crash leaves it stale,
        # which reads as dead).
        # s27-86: the refusal raises in __enter__ (run_lock_guard's
        # constructor only stores the repo) — the s27-86 catch guarded the
        # constructor and the refusal still escaped as a traceback
        # (stillborn #9). Enter explicitly, catch, then run the body under
        # an explicit __exit__ (clearing the lock on any exit matches the
        # with-statement semantics).
        _lock_ctx = run_lock_guard(getattr(args, "repo", "."))
        try:
            _lock_ctx.__enter__()
        except RuntimeError as exc:
            print(f"capybase: error: {exc}", file=sys.stderr)
            return 2
        from capybase.git_backend import GitError
        try:
            if args.command == "manual":
                result = orch.manual()
                return 1 if result.escalated else 0
            if args.command == "run":
                result = orch.run()
                return 1 if result.escalated else 0
            return _dispatch_rebase(args, config, orch,
                                   calibration_report=_report)
        except GitError as exc:
            # The run's blocking git failures surface here: a dirty
            # worktree without --autostash, a refused preflight. The
            # orchestrator's rebase docstring promises this report. The
            # block had only the finally, so the error left main as a
            # traceback and the process exited 1, which is also the
            # escalation code.
            print(f"capybase: error: {exc}", file=sys.stderr)
            return 2
        finally:
            _lock_ctx.__exit__(None, None, None)
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
