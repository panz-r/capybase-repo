"""S30-85: THE COUNTERFACTUAL PROBE — M13-13's within-horizon
disposition made real: given a selected origin (an earlier series
item with a stored alternative — the WHOLE-FILE realized buffer
of that step, the choice-point buffer semantics: it CARRIES the
prefix's content), fork the speculative worktree AT THE ONTO SIDE
(S30-84's lifecycle), replay the clean prefix,
realize the ALTERNATIVE at the origin's step,
replay the suffix to the focal commit as a REBASE in the fork,
and observe whether the downstream FAILURE materially changed.

THE COMPARISON RULE (conservative, first wiring): unchanged iff
the focal STILL stops in conflict, at the SAME conflicted path
set, with the same per-path marker-HUNK COUNTS — the counts are
structural (never the marker text), and every other state
component (the built tree, the ours/base stage blobs) is EXPECTED
to differ: the alternative rode through the prefix. The failure
vanishing (a clean completion), a different path set, or a
different hunk structure reads CHANGED. An INTERMEDIATE commit
conflicting is a DEAD END — the counterfactual is NOT RUN (M13-11:
"" — never a guessed outcome), the branch discarded with the
reason.

The events and the REAL wall-time charge ride the speculation
journal (S30-83's bridge); changed -> COUNTEREVIDENCE_FOUND (the
alternative counters the authoritative path's failure), unchanged
-> DISCARDED (the failure persisted — the strongest negative
evidence for the attribution).
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass

from capybase.lookahead import plumbing_env
from capybase.rewind_replay import capture_stopped_state
from capybase.speculative_branch import (
    close_speculative_branch,
    open_speculative_branch,
)

#: the counterfactual outcomes (M13-11's closed set)
CHANGED = "changed"
UNCHANGED = "unchanged"


def _git(worktree, *args):
    """RR37-39: s27-85's stdin law and the replace-decode law, carried
    by the git_backend runner this twin never had — a rebase reading
    stdin hung a non-interactive run, and one non-UTF-8 byte in a
    replayed commit's subject strict-decoded into a crash that killed
    the whole counterfactual attribution. RR42-05: the third leg — the
    wall — was never ported (a repo-local hook parked the escalation
    tail forever); the twin now IS the canonical runner (run_git)."""
    from capybase.git_backend import run_git
    return run_git(
        worktree, "-c", "rerere.enabled=false",
        "-c", "user.email=spec@capybase",
        "-c", "user.name=capybase-spec", *args, env=plumbing_env())


@dataclass
class CounterfactualOutcome:
    """One probe's result."""

    outcome: str = ""          # changed | unchanged | "" (not run)
    reason: str = ""
    ref: str = ""              # the fork's bookmark
    charged: float = 0.0       # the REAL wall-time seconds
    # THE ADOPTION-CANDIDATE FACTS (S30-87, the vanished-failure
    # shape only): the trajectory's tip (the kept ref names it)
    # and the per-ITEM steps verify_prefix consumes — the PLAN's
    # commit identities (the replay ITEMS, not the realized
    # commits), each locally valid (the focal's clean completion
    # IS the originally-failing item now accepted)
    trajectory_tip: str = ""
    steps: tuple = ()          # ((item_sha, locally_valid), ...)


def marker_counts(worktree, paths) -> dict:
    """Per path: the marker-hunk count (structural, never the
    marker text); -1 for an ABSENT file (the delete class — a
    distinguishable structural value, never a crash).

    RR42-04 (RF-873): the count was raw.count(b"<<<<<<<") — bytes
    anywhere, so a doc literal ("uses a <<<<<<< marker") counted
    like a real conflict and an alternative differing only by one
    read CHANGED: fabricated counter-evidence at the
    PROVEN_INTERACTION rung. Hunks are now the conflict blocks the
    repo's own parser finds (column-0, exact-7 markers in block
    grammar); a malformed file counts its boundary-anchored opener
    LINES — still structure, never prose."""
    from capybase.adapters.parsers import is_marker_line, parse_marker_blocks
    counts = {}
    for path in sorted(paths):
        try:
            with open(os.path.join(str(worktree), path),
                      "rb") as fh:
                raw = fh.read()
        except OSError:
            counts[path] = -1
            continue
        text = raw.decode("utf-8", "surrogateescape")
        try:
            counts[path] = len(parse_marker_blocks(text))
        except ValueError:
            counts[path] = sum(
                1 for ln in text.split("\n")
                if is_marker_line(ln) == "<<<<<<<")
    return counts


def run_counterfactual(repo, spec_journal, plan, origin_position,
                       through_position, onto_oid: str,
                       base_oid: str, path: str,
                       alternative_text: str,
                       authoritative_state,
                       authoritative_counts: dict,
                       worktree_root) -> CounterfactualOutcome:
    """The probe. `authoritative_counts` is the per-path marker
    count AT THE AUTHORITATIVE STOP — captured when the state was
    (the repo's worktree may have moved on since; the counts are
    part of the captured evidence, never re-read from a worktree
    that no longer holds the stop). The fork goes to THE ONTO
    SIDE (upstream) — the authoritative replay's own base — then the clean prefix
    (base..origin) replays, the ALTERNATIVE realizes at the
    origin's step, and the suffix (origin..through) replays onto
    it: the focal conflict then reproduces through the SAME
    three-way structure as the authoritative stop, with the
    alternative riding in the prefix. `authoritative_repo`/
    `authoritative_state` are the authoritative repo and its
    captured stopped state at the focal escalation (the same
    reader the recovery seat uses)."""
    if not 0 <= origin_position < through_position < len(
            plan.commits):
        raise ValueError(
            "the counterfactual needs an origin strictly before "
            "the focal position")
    origin_oid = plan.commits[origin_position].sha
    through_oid = plan.commits[through_position].sha
    t0 = time.monotonic()
    branch = open_speculative_branch(
        repo, spec_journal, onto_oid, worktree_root,
        detail=(f"onto {onto_oid[:12]} origin {origin_oid[:12]} "
                f"through {through_oid[:12]} "
                f"(the counterfactual probe)"))
    try:
        # the clean prefix (base..origin) onto the fork's base —
        # clean authoritatively, clean here (same onto, same picks)
        pre = _git(branch.worktree, "rebase", "--onto", "HEAD",
                   base_oid, origin_oid)
        if pre.returncode != 0:
            close_speculative_branch(
                repo, spec_journal, branch, counter_evidence="")
            return CounterfactualOutcome(
                outcome="", ref=branch.ref,
                reason="the clean prefix did not replay in the "
                       "fork — the counterfactual is not run",
                charged=round(time.monotonic() - t0, 3))
        # realize the ALTERNATIVE at the origin's step
        target = os.path.join(str(branch.worktree), path)
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
        # RR16-46: explicit UTF-8 — a bare open() follows the locale,
        # and LC_ALL=C CI runners resolved it to ASCII, crashing the
        # speculative fork on the first non-ASCII byte in the
        # alternative (a copyright symbol, an author's name).
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(alternative_text)
        if _git(branch.worktree, "add", "-A").returncode != 0:
            raise RuntimeError(
                "the alternative could not be staged in the fork")
        c = _git(branch.worktree, "commit", "-qm",
                 "speculative alternative at the origin")
        if c.returncode != 0:
            # RR19-08: an alternative IDENTICAL to the fork state is
            # a no-op commit ("nothing to commit, working tree
            # clean" — rc 1) and used to RAISE straight through the
            # probe. It is not an error: an identical tree replays
            # the authoritative trajectory identically, so the focal
            # conflict cannot vanish under it — DECLINE with the
            # named class (cheaper and more exact than --allow-empty
            # re-running the whole suffix to rediscover the same
            # conflict). Any OTHER commit failure stays an error.
            if "nothing to commit" in (c.stdout + c.stderr):
                close_speculative_branch(
                    repo, spec_journal, branch,
                    counter_evidence="")
                return CounterfactualOutcome(
                    outcome="", ref=branch.ref,
                    reason="the alternative is identical to the "
                           "fork state — not a distinct "
                           "alternative, the counterfactual is "
                           "not run",
                    charged=round(time.monotonic() - t0, 3))
            raise RuntimeError(
                "the alternative could not be committed in the "
                f"fork: {c.stderr.strip()[:120]}")
        # replay the suffix (origin..through) onto the alternative
        r = _git(branch.worktree, "rebase", "--onto", "HEAD",
                 origin_oid, through_oid)
        fork_state = capture_stopped_state(branch.worktree)
        charged = round(time.monotonic() - t0, 3)
        if r.returncode == 0:
            # the focal NEVER conflicted — the failure vanished:
            # THE ADOPTION CANDIDATE — the bookmark survives the
            # teardown naming the trajectory's tip, and the steps
            # (the plan's item identities, all locally valid — the
            # focal's clean completion is the failing item now
            # accepted) ride the outcome for verify_prefix
            tip = _git(branch.worktree, "rev-parse",
                       "HEAD").stdout.strip()
            close_speculative_branch(
                repo, spec_journal, branch,
                counter_evidence=(
                    "the focal commit applied cleanly under the "
                    "alternative — the downstream failure "
                    "vanished"),
                keep_ref=True)
            rr = _git(repo, "update-ref", branch.ref, tip)
            if rr.returncode != 0:
                # THE REF/OUTCOME DISAGREEMENT GUARD (the S30-87b
                # review): the kept bookmark still points at the
                # ONTO — the adoption seat would switch the
                # authoritative branch to the WRONG commit while
                # the outcome names the tip. Delete the stale
                # bookmark and WITHHOLD the candidate facts (the
                # CHANGED observation itself stands)
                _git(repo, "update-ref", "-d", branch.ref)
                return CounterfactualOutcome(
                    outcome=CHANGED, ref="",
                    reason=("the focal conflict vanished under the "
                            "alternative; the candidate bookmark "
                            "could not be planted — the adoption "
                            "facts are withheld"),
                    charged=charged)
            return CounterfactualOutcome(
                outcome=CHANGED, ref=branch.ref,
                reason="the focal conflict vanished under the "
                       "alternative",
                charged=charged, trajectory_tip=tip,
                steps=tuple(
                    (plan.commits[i].sha, True)
                    for i in range(origin_position,
                                   through_position + 1)))
        if fork_state is None or fork_state.rebase_head != \
                through_oid:
            # an INTERMEDIATE commit conflicted — not run
            close_speculative_branch(
                repo, spec_journal, branch, counter_evidence="")
            return CounterfactualOutcome(
                outcome="", ref=branch.ref,
                reason="an intermediate suffix commit conflicted "
                       "— the counterfactual is not run",
                charged=charged)
        # the focal stopped: compare the FAILURE's structure
        auth_paths = {p for (p, _s, _m, _b)
                      in authoritative_state.stages}
        fork_paths = {p for (p, _s, _m, _b) in fork_state.stages}
        if fork_paths != auth_paths:
            detail = ("the conflicted path set changed: "
                      f"{sorted(auth_paths)} -> "
                      f"{sorted(fork_paths)}")
            outcome = CHANGED
        else:
            auth_counts = {
                p: authoritative_counts.get(p, -2)
                for p in sorted(auth_paths)}
            if -2 in auth_counts.values():
                # MISSING authoritative evidence: declaring CHANGED
                # would assert a material change on NO evidence —
                # M13-11's law: the outcome is NOT RUN, never
                # guessed (fail-closed, not fail-loud-lying)
                close_speculative_branch(
                    repo, spec_journal, branch, counter_evidence="")
                return CounterfactualOutcome(
                    outcome="", ref=branch.ref,
                    reason="the authoritative hunk-count evidence "
                           "is incomplete for a path — the "
                           "counterfactual is not run",
                    charged=round(time.monotonic() - t0, 3))
            fork_counts = marker_counts(
                branch.worktree, fork_paths)
            if auth_counts == fork_counts:
                detail = ("the focal failure is structurally "
                          "unchanged (the same paths, the same "
                          "hunk counts)")
                outcome = UNCHANGED
            else:
                detail = (f"the hunk structure changed: "
                          f"{auth_counts} -> {fork_counts}")
                outcome = CHANGED
        close_speculative_branch(
            repo, spec_journal, branch,
            counter_evidence=detail if outcome == CHANGED else "")
        return CounterfactualOutcome(
            outcome=outcome, ref=branch.ref, reason=detail,
            charged=charged)
    except BaseException:
        # leave-no-trace on a crash: the branch closes discarded
        try:
            close_speculative_branch(
                repo, spec_journal, branch, counter_evidence="")
        except Exception:  # noqa: BLE001 — the teardown is a belt
            pass
        raise
