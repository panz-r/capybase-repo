"""Full isolated dry-run rehearsal of a rebase.

The single most confidence-building feature for first real runs: run the
*entire* rebase — preflight, conflict detection, LLM resolution, validation,
tests, ``git rebase --continue`` — in a throwaway session-ODB scratch and
report whether it would succeed, **without ever touching the real repo**.

How it works (the same isolation the candidate mode runs under):

1. Run preflight against the *real* repo (git-only checks). Abort early on a
   blocking failure — never create anything on a bad state.
2. Snapshot: resolve the target to its OID in the real repo. Refs do not
   cross the alternates boundary, so the isolated rebase runs onto the OID
   (the report keeps the human-readable target).
3. Anchor the run in the real repo (``refs/capybase/anchors/<sid>/{source,
   target}`` — refs at already-existing objects, zero ODB growth), then build
   a per-session scratch repo whose object store starts empty and borrows the
   real ODB via alternates. ``git worktree add`` a worktree of THE SCRATCH at
   the snapshot HEAD on a throwaway branch ``capybase/dryrun/<session>``. The
   replayed commits and conflicts are genuine (they read the real objects),
   and every speculative object of the rehearsal — replayed commits,
   resolutions, in-run backups — lands in the scratch, never in the user's
   ODB.
4. Construct an :class:`~capybase.orchestrator.Orchestrator` pointed at the
   worktree path. capybase writes its ``.rebase-agent/`` session tree *inside*
   the worktree, so the real repo stays untouched.
5. Drive ``orch.rebase(target_oid, ...)`` exactly as the real command would.
6. Read the worktree session's journal to build a per-step report.
7. ``finally``: ALWAYS discard — ``rm`` the whole session dir (scratch +
   worktree; a discard is a plain rm, never gc against the real repo) and
   delete the anchor refs. The real repo's ODB is byte-identical, its branch
   list and worktree registrations untouched.

The user's branch pointer is never moved; the real repo's working tree is
never written; nothing capybase-named ever appears in the shared tempdir.
"""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from capybase.candidate_ref import (
    _create_session_odb, _delete_anchors, _resolve_oid,
    discard_session_scratch,
)
from capybase.git_backend import GitBackend, GitError
from capybase.config import Config
from capybase.orchestrator import Orchestrator
from capybase.preflight import run_rebase_preflight
from capybase.session import new_session_id

_log = logging.getLogger("capybase.dryrun")

#: Namespace for the throwaway dry-run branch. The branch is scratch-internal
#: (the real repo never sees it); the namespace keeps the rehearsal's branch
#: distinct within the scratch and matches the legacy ``capybase/dryrun/*``
#: sweep in ``clean`` for pre-isolation leftovers.
DRYRUN_BRANCH_PREFIX = "capybase/dryrun"


@dataclass
class RehearsalStep:
    """One rebase step (commit) as observed during the dry run."""

    step: int
    files: list[str] = field(default_factory=list)
    escalated: bool = False
    accepted: bool = False
    detail: str = ""
    # History-aware fields (#9 step 10): the mechanisms used + probe results in
    # this step, so the dry-run report can break resolutions down by provenance.
    mechanisms: list[str] = field(default_factory=list)
    future_probes_passed: int = 0
    future_probes_failed: int = 0


@dataclass
class RehearsalReport:
    """The outcome of a full dry-run rehearsal.

    ``would_succeed`` is True iff the rehearsal completed the whole rebase
    without escalating. ``steps`` is the per-commit breakdown. ``errors`` holds
    any blocking preflight failures or escalated reasons. The real branch's
    head is unchanged regardless.

    History-aware fields (#9 step 10): ``mechanism_counts`` tallies resolutions
    by provenance across the rehearsal; ``conflict_chains`` lists detected chains
    (from the orchestrator's detector); ``history_active`` flags whether a
    history plan was in play (gates the richer ``summary_history`` view).
    """

    would_succeed: bool = False
    steps: list[RehearsalStep] = field(default_factory=list)
    llm_calls: int = 0
    errors: list[str] = field(default_factory=list)
    target: str = ""
    head_before: str = ""
    head_after: str = ""
    session_id: str = ""
    mechanism_counts: dict[str, int] = field(default_factory=dict)
    conflict_chains: list[str] = field(default_factory=list)
    #: Structured chain objects (#idea 13): carry ConflictChain instances so
    #: _recommended_action can access commit_indices + escalated_count for
    #: specific strategy recommendations (the stringified conflict_chains list
    #: discards that data).
    conflict_chain_objects: list = field(default_factory=list)
    history_active: bool = False
    #: Advisory event counts (#idea 4): subsystems that degraded silently.
    #: Maps event_type → count. Surfaced in summary_history() so a silently-degraded
    #: history feature is observable in the dry-run report.
    advisory_counts: dict[str, int] = field(default_factory=dict)

    def summary(self) -> str:
        if self.errors and not self.would_succeed:
            head = f"DRY RUN: would NOT succeed — {self.errors[0]}"
        elif self.would_succeed:
            moved = "no change" if self.head_before == self.head_after else "would advance"
            head = f"DRY RUN: would succeed ({len(self.steps)} step(s), {moved})"
        else:
            head = "DRY RUN: would escalate"
        lines = [head]
        for s in self.steps:
            tag = "ACCEPT" if s.accepted else ("ESCALATE" if s.escalated else "?")
            lines.append(f"  step {s.step} [{tag}] {s.detail or ', '.join(s.files) or '(no conflicts)'}")
        if self.errors:
            for e in self.errors[1:]:
                lines.append(f"  error: {e}")
        lines.append(
            f"  target={self.target} head {self.head_before[:8]} -> "
            f"{self.head_after[:8]} | llm_calls={self.llm_calls}"
        )
        return "\n".join(lines)

    def summary_history(self) -> str:
        """The history-aware dry-run report (#9 step 10).

        A planning report: commits replayed, conflicts resolved per mechanism,
        probes, conflict chains, and a rule-based recommended action. Falls back
        to the terse :meth:`summary` when no history plan was active.
        """
        if not self.history_active:
            return self.summary()
        lines = ["History-aware dry run:"]
        # Commits replayed = number of steps that fired (step_started events).
        replayed = len(self.steps)
        lines.append(f"- {replayed} commit(s) replayed")
        # Conflicts encountered = steps with files.
        conflicts = sum(1 for s in self.steps if s.files)
        lines.append(f"- {conflicts} conflict(s) encountered")
        # Per-mechanism resolution breakdown.
        from capybase.provenance import provenance_label

        for prov, count in sorted(
            self.mechanism_counts.items(), key=lambda kv: -kv[1]
        ):
            label = provenance_label(prov) if prov else "(unknown)"
            lines.append(f"  - {count} resolved via {label}")
        # Escalations.
        escalations = sum(1 for s in self.steps if s.escalated)
        if escalations:
            lines.append(f"- {escalations} escalated")
        # Future probes.
        probes_passed = sum(s.future_probes_passed for s in self.steps)
        probes_failed = sum(s.future_probes_failed for s in self.steps)
        if probes_passed or probes_failed:
            lines.append(f"- {probes_passed} future probe(s) passed, {probes_failed} failed")
        # Conflict chains — render each with its specific strategy recommendation
        # (#idea 13): "squash commits 3-7", "resolve manually", etc.
        for i, chain_str in enumerate(self.conflict_chains):
            lines.append(f"- conflict chain: {chain_str}")
            if i < len(self.conflict_chain_objects):
                rec = self.conflict_chain_objects[i].recommendation()
                if rec:
                    lines.append(f"  → {rec}")
        # Advisory events (#idea 4): subsystems that degraded silently. Surfaced
        # here (not the terminal) so a degraded history feature is observable in
        # the dry-run report without being noisy.
        total_advisory = sum(self.advisory_counts.values())
        if total_advisory:
            parts = [f"{n} {et}" for et, n in sorted(self.advisory_counts.items())]
            lines.append(f"- {total_advisory} advisory event(s): {', '.join(parts)}")
        # Rule-based recommended action (not LLM — derived from the data).
        action = self._recommended_action()
        if action:
            lines.append(f"- recommended action: {action}")
        return "\n".join(lines)

    def _recommended_action(self) -> str:
        """A rule-based action recommendation from the chain/probe/escalation data.

        Uses the structured ConflictChain objects (#idea 13) when available so the
        recommendation names the specific commit range and strategy. Falls back to
        the string-based path for older reports without structured chains.
        Empty when the rebase would succeed cleanly (no action needed).
        """
        if self.would_succeed and not self.conflict_chains:
            return ""
        # Prefer the structured chain's recommendation (#idea 13).
        if self.conflict_chain_objects:
            return self.conflict_chain_objects[0].recommendation()
        # Fallback: the pre-stringified chain (older reports).
        if self.conflict_chains:
            first = self.conflict_chains[0]
            return f"squash the related commits or resolve the {first.split(' ::')[0]} chain manually"
        if not self.would_succeed and self.errors:
            return "review the escalation and resolve manually before rebasing"
        return ""


def _summarize_journal(journal_path: Path, report: RehearsalReport) -> None:
    """Fold the worktree session's journal into the report's steps/counts."""
    if not journal_path.exists():
        return
    import json

    # RR37-30: RR18-54's race tolerance — `capybase clean` force-removes
    # every owned worktree, a live dry-run's included, and the unlink can
    # land between exists() and read_text(); the rehearsal returns a
    # report without the journal's steps, never a traceback (the module's
    # own contract raises GitError ONLY on a blocking preflight failure).
    # The decode leg joins it (errors="replace", matching every journal
    # reader): a strict read raised UnicodeDecodeError, which the OSError
    # tolerance does not catch. RR37-24: the line axis is PHYSICAL —
    # splitlines() also cut at U+2028/U+2029 inside payload strings,
    # miscounting the fold.
    try:
        text = journal_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        et = ev.get("event_type", "")
        payload = ev.get("payload", {})
        # RR18-58: step_index 0 is a REAL step (the first commit of
        # every rebase) — the old `or 0` + `and step_idx` guards
        # were falsy traps that dropped step 0's RehearsalStep and,
        # with no step on the stack, every conflict/acceptance event
        # of the first commit.
        step_idx = ev.get("step_index")
        if step_idx is None:
            step_idx = payload.get("step", 0)
        if et == "candidate_generated":
            report.llm_calls += 1
        elif et == "step_started":
            report.steps.append(RehearsalStep(step=step_idx))
        elif et == "conflict_detected" and report.steps:
            report.steps[-1].files.extend(payload.get("paths", []) or [])
        elif et == "candidate_accepted" and report.steps:
            report.steps[-1].accepted = True
            # Record the resolution mechanism (#9 step 10): the LLM path carries
            # provenance in the payload; the pre-LLM paths carry a `via` label.
            prov = payload.get("provenance") or ""
            if not prov:
                via = payload.get("via", "")
                prov = _via_to_provenance(via)
            if prov:
                report.steps[-1].mechanisms.append(prov)
                report.mechanism_counts[prov] = report.mechanism_counts.get(prov, 0) + 1
        elif et == "exact_reuse_applied" and report.steps:
            # Exact reuse journals its own accept (no candidate_accepted), so
            # count it here too.
            report.steps[-1].accepted = True
            report.steps[-1].mechanisms.append("exact_history_reuse")
            report.mechanism_counts["exact_history_reuse"] = (
                report.mechanism_counts.get("exact_history_reuse", 0) + 1
            )
        elif et == "future_apply_probe" and report.steps:
            probed = payload.get("probed")
            applies = payload.get("applies")
            if probed:
                if applies:
                    report.steps[-1].future_probes_passed += 1
                else:
                    report.steps[-1].future_probes_failed += 1
        elif et == "patch_map_conflict" and report.steps:
            # The transport rescue's conflict row (S29-203): the conflict
            # HAPPENED — attribute its paths so a rescued step reads as the
            # conflict it resolved, never as "(no conflicts)". The
            # git-native conflict_detected emission never fires on the
            # rescued path (the rescue continues before the gather).
            paths = payload.get("paths") or []
            report.steps[-1].files.extend(
                p for p in paths if p not in report.steps[-1].files)
        elif et == "patch_map_rescued" and report.steps:
            # The step's resolution mechanism WAS the transport (zero model
            # calls) — count it in the provenance breakdown.
            report.steps[-1].accepted = True
            report.steps[-1].mechanisms.append("patch_map_transport")
            report.mechanism_counts["patch_map_transport"] = (
                report.mechanism_counts.get("patch_map_transport", 0) + 1
            )
        elif et in ("replay_plan_rescued", "replay_plan_skip") \
                and report.steps:
            # RP19 (the review's catch): the PLANNER's rescue/skip
            # folds the same way — the step's mechanism WAS the
            # planner (zero model calls); without this the step
            # folded mechanism-less with accepted=False (the
            # S29-203 class: the funnel/report undercounting the
            # rescued). The paths attribute from the payload.
            paths = payload.get("paths") or []
            report.steps[-1].files.extend(
                pth for pth in paths
                if pth not in report.steps[-1].files)
            report.steps[-1].accepted = True
            report.steps[-1].mechanisms.append("replay_planner")
            report.mechanism_counts["replay_planner"] = (
                report.mechanism_counts.get("replay_planner", 0) + 1
            )
        elif et == "escalated":
            # Attribute to the current step if any, else record globally.
            reason = payload.get("reason", "")
            if report.steps:
                report.steps[-1].escalated = True
                report.steps[-1].detail = reason
            if reason and reason not in report.errors:
                report.errors.append(reason)
        elif payload.get("advisory"):
            # Advisory events (#idea 4): a subsystem degraded silently. Count by
            # event_type so summary_history() can surface "3 advisory events: ...".
            report.advisory_counts[et] = report.advisory_counts.get(et, 0) + 1


def _via_to_provenance(via: str) -> str:
    """Map a journal ``via`` label to a provenance value (#9 step 10).

    The pre-LLM mechanisms (structural/sbcr/block_capture) journal a ``via``
    label rather than a provenance string; map them so the dry-run report's
    mechanism breakdown is consistent.
    """
    mapping = {
        "structural": "deterministic_structural",
        "sbcr": "combination_search",
        "block_capture": "block_capture",
        "exact_reuse": "exact_history_reuse",
    }
    return mapping.get(via, via)


def rehearse_rebase(
    config: Config,
    repo: str | Path,
    target: str,
    *,
    autostash: bool = False,
    resolution_engine=None,
    calibration_report: "dict | None" = None,
) -> RehearsalReport:
    """Rehearse a full rebase in an isolated session-ODB scratch; return a report.

    The real repo is untouched in every dimension: the branch pointer, the
    working tree, the object store (every speculative object lands in the
    scratch — a discard is a plain rm), the branch list, the worktree
    registrations, and the shared tempdir. Real LLM calls are made (that's the
    point of the rehearsal); pass a fake ``resolution_engine`` for hermetic
    tests.

    Raises nothing on a rebase escalation — that's a normal rehearsal outcome
    captured in the report. Raises :class:`~capybase.git_backend.GitError` only
    on a blocking preflight failure (so the caller can report it before any
    scratch exists).
    """
    git = GitBackend(repo)
    report = RehearsalReport(target=target, head_before=git.head_oid())

    # 1. Preflight the REAL repo. Never create a worktree on a bad state.
    preflight = run_rebase_preflight(git, config, target, autostash=autostash, llm_ping=False)
    fail = preflight.first_blocking_failure
    if fail is not None:
        report.errors.append(fail.detail)
        _log.warning("dry-run preflight blocked: %s", fail.detail)
        raise GitError(f"refusing to dry-run: {fail.detail}")

    # 2. SNAPSHOT: resolve the target to its OID in the REAL repo — refs do
    #    not cross the alternates boundary, so the isolated rebase runs onto
    #    the OID (the report keeps the human-readable target). The source
    #    side is the snapshot HEAD.
    source_oid = report.head_before
    target_oid = _resolve_oid(git, target)

    worktree_path: Path | None = None
    scratch_git: GitBackend | None = None
    scratch_repo: Path | None = None
    pre_sid: str | None = None
    # Install a SIGTERM/SIGHUP handler so a killed dry-run (e.g. `timeout`,
    # closing the terminal) still runs the `finally` cleanup below. Python's
    # default SIGTERM terminates immediately WITHOUT running finally, which
    # would orphan the worktree + throwaway branch. SIGINT (Ctrl-C) already
    # raises KeyboardInterrupt (so finally runs) — we only need to convert the
    # terminate-style signals. Restored in finally so we don't leak the handler.
    import signal
    from capybase.adapters.llm_openai import Interrupted

    _signals = (signal.SIGTERM, getattr(signal, "SIGHUP", signal.SIGTERM))
    _prev_handlers: dict[int, object] = {}

    def _interrupt(signum, _frame):
        raise Interrupted(f"capybase interrupted by signal {signum}")

    for _sig in _signals:
        try:
            _prev_handlers[_sig] = signal.signal(_sig, _interrupt)
        except (ValueError, OSError):
            pass  # not in main thread / unsupported — best effort

    try:
        # 3. The isolated run: anchor the run in the MAIN repo, then build
        #    the session-ODB scratch and worktree THE SCRATCH — every
        #    speculative object of the rehearsal (replayed commits,
        #    resolutions, in-run backups) lands in the scratch, never in
        #    the user's ODB; the replayed conflicts are genuine (the
        #    scratch reads the real objects through alternates).
        pre_sid = new_session_id()
        scratch_git, scratch_repo = _create_session_odb(
            git, pre_sid, source_oid, target_oid)
        # The worktree lives INSIDE the session dir (mirrors the candidate
        # flow): a crash leftover is cleanup-complete by construction — the
        # whole session dir is the sweep unit.
        worktree_path = scratch_repo.parent / "wt"
        dryrun_branch = f"{DRYRUN_BRANCH_PREFIX}/{pre_sid}"
        res = scratch_git.add_worktree(
            worktree_path, new_branch=dryrun_branch, start_point=source_oid)
        if not res.ok:
            report.errors.append(f"worktree add failed: {res.stderr.strip()}")
            _log.error("dry-run worktree add failed: %s", res.stderr.strip())
            return report

        # 4. Orchestrator pointed at the scratch worktree. Its .rebase-agent/
        #    tree lands inside the worktree, so the real repo's tree is
        #    untouched. candidate_mode: the in-run backup branches are
        #    scratch-internal — the orchestrator's backup hints would hand
        #    the user a command that fails against the main repo.
        kwargs = {"repo": str(worktree_path), "session_id": pre_sid,
                  "candidate_mode": True}
        if resolution_engine is not None:
            kwargs["resolution_engine"] = resolution_engine
        orch = Orchestrator(config, **kwargs)
        report.session_id = orch.session_id
        if calibration_report is not None:
            # RR35-24 (RF-719): the rehearsal's own session journal
            # carries the calibration fact (the same builder as the
            # main entry's RR33-06 emit).
            from capybase.provider_config import (
                calibration_applied_payload)
            orch.journal.emit(
                "calibration_applied",
                calibration_applied_payload(calibration_report))

        # 5. Drive the real rebase path against the scratch worktree. Refs
        #    do not cross the alternates boundary — rebase onto the
        #    resolved OID (the report keeps the human-readable target).
        result = orch.rebase(target_oid, autostash=autostash, abort_on_escalation=True)
        report.would_succeed = not result.escalated

        # 6. Fold the worktree journal into the report (steps, files, llm_calls).
        _summarize_journal(orch.paths.journal, report)
        # History-aware enrichment (#9 step 10): the orchestrator accumulated
        # conflict-chain observations during the rehearsal; surface the chains +
        # flag history activity so summary_history() produces the planning view.
        try:
            chain_report = orch.detect_conflict_chains()
            report.conflict_chains = [c.characterization() for c in chain_report.chains]
            report.conflict_chain_objects = list(chain_report.chains)
            report.history_active = orch._history_plan is not None
        except Exception:  # noqa: BLE001 - advisory
            pass

        # The orchestrator may escalate without emitting a journal "escalated"
        # event (e.g. a unit that exhausts its retry budget only writes a review
        # bundle + StepResult.reason). So take the escalation reason from the
        # StepResult directly — it's authoritative — and attribute it to the
        # last step (the journal has populated report.steps by now).
        if result.escalated and result.reason:
            # RR33-25: the sibling branch's own guard — the
            # orchestrator emits BOTH the journal event and the
            # StepResult with the same string, and the unconditional
            # append put the escalation reason in report.errors
            # twice (multiplicity miscounted downstream).
            if result.reason not in report.errors:
                report.errors.append(result.reason)
            if report.steps:
                report.steps[-1].escalated = True
                report.steps[-1].detail = result.reason
        # RR24-62: head_after is the SIMULATED evolution — the
        # worktree's final HEAD — because summary()'s arrow
        # (before -> after) and its no-change/would-advance verdict
        # read exactly that; pinning it to the real repo's HEAD
        # made both permanently degenerate (a1 -> a1, "no change"
        # after five replayed commits). The real repo's immobility
        # is the worktree teardown's guarantee (the finally below),
        # not this field's job.
        try:
            report.head_after = orch.git.head_oid()
        except Exception:  # noqa: BLE001 - advisory telemetry
            report.head_after = git.head_oid()
        return report
    finally:
        # 7. ALWAYS discard: the throwaway branch and the in-run backups are
        #    scratch-internal (they die with the rm — no branch deletion
        #    against the main repo), every speculative object dies with the
        #    scratch (a discard is a plain rm, never gc), and the anchors
        #    go with them. The real repo's ODB is byte-identical after any
        #    outcome. Idempotent: a failed worktree add still tears down the
        #    scratch the snapshot created. Runs even on a SIGTERM (the
        #    handler above converts it to an exception that flows here).
        if scratch_git is not None:
            if worktree_path is not None and worktree_path.exists():
                scratch_git.remove_worktree(worktree_path, force=True)
            scratch_git.prune_worktrees()
        if scratch_repo is not None:
            discard_session_scratch(scratch_repo)
        if pre_sid is not None:
            _delete_anchors(git, pre_sid)
        # Restore the prior signal handlers so we don't leak the interrupt hook.
        for _sig, _prev in _prev_handlers.items():
            try:
                signal.signal(_sig, _prev)  # type: ignore[arg-type]
            except (ValueError, OSError, TypeError):
                pass
        _log.info(
            "dry-run complete: target=%s would_succeed=%s steps=%d llm_calls=%d",
            target, report.would_succeed, len(report.steps), report.llm_calls,
        )
