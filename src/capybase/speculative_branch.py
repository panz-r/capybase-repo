"""S30-84: THE SPECULATIVE BRANCH LIFECYCLE — the acting stages'
fork mechanics (M13-12's law): a speculative trajectory forks into
an INTERNAL REF (refs/capybase/spec/<sid>/NNNN — the speculation
journal's own monotone minting) plus an ISOLATED WORKTREE under
the session scratch; the authoritative repo is never touched (the
worktree borrows its objects; the ref is a BOOKMARK, not a branch
in the user's namespace). Events and charges ride the Bridged
SpeculationJournal (S30-83's namespace); a discarded branch's REAL
consumption stays charged; the teardown removes the worktree
(scratch hygiene) and deletes the bookmark (the EVENTS are the
record — the pointer is not).
"""

from __future__ import annotations

import math

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from capybase.escalation_snapshot import (
    BRANCH_ATTEMPTED,
    COUNTEREVIDENCE_FOUND,
    DISCARDED,
)


def _git(repo, *args):
    # RR42-06: the canonical runner (stdin, wall, replace-decode) —
    # this twin ran bare text=True: a hook ran unbounded inside the
    # fork and a raw-byte filename strict-decoded into a crash. The
    # scratch invariants come by construction now
    # (git_backend.scratch_git); NO identity pin — today's verbs
    # (update-ref, worktree) never commit, and identity=None keeps
    # that honest: a future committing verb fails loudly on a host
    # with no global identity instead of silently relying on it.
    from capybase.git_backend import scratch_git
    return scratch_git(repo, *args, identity=None)


def _teardown_git(repo, *args):
    """A teardown leg's git call: its outcome is REPORTED, never
    raised (the close contract) — a raise here used to skip the
    rmtree belt, the prune and the ref deletion (RR42-06)."""
    try:
        return _git(repo, *args)
    except Exception as exc:  # noqa: BLE001 — reported, never raised
        return subprocess.CompletedProcess(
            args=args, returncode=-1, stdout="", stderr=str(exc))


@dataclass
class SpeculativeBranch:
    """One forked trajectory's lifecycle handle."""

    ref: str                   # the minted bookmark
    origin_oid: str            # the rewind point
    worktree: str              # the isolated checkout's path
    charges: float = 0.0       # the acting driver's REAL tally
    closed: bool = False       # the double-close guard

    def charge(self, resources: float) -> None:
        """The acting driver's tally — REAL consumption only (the
        model calls / wall-time the driver measures); a fake zero
        for work that ran is a lie the ledger must not hold, and a
        NEGATIVE would silently un-charge it — the tally is
        monotone, append-only like the journal it feeds."""
        resources = float(resources)
        # RR27-12: NaN escapes every < comparison and poisoned the
        # tally permanently (every later charge stayed NaN); inf is
        # the same corruption. Non-finite refuses by name.
        if resources < 0 or not math.isfinite(resources):
            raise ValueError(
                f"charge {resources!r} refused — the charge tally "
                "is monotone and finite")
        self.charges += resources


def open_speculative_branch(repo, spec_journal, origin_oid: str,
                            worktree_root, detail: str = "",
                            ) -> SpeculativeBranch:
    """Fork: mint the ref, plant the isolated worktree AT THE
    origin_oid (the rewind point), journal branch_attempted.
    `detail` overrides the event's default "origin {oid}" — a
    caller whose fork point is NOT the origin (the counterfactual
    probe forks at the ONTO side) must name its own semantics,
    never let the event call an onto an origin (the S30-85b
    review: the default detail LIED for the probe's shape). The
    ref is planted before the worktree; a worktree failure
    REFUSES with the ref removed (leave-no-trace — the S30-79
    law, at the acting stage's door)."""
    ref = spec_journal.next_ref()
    r = _git(repo, "update-ref", ref, origin_oid)
    if r.returncode != 0:
        raise RuntimeError(
            f"could not plant the speculation ref {ref}: "
            f"{r.stderr.strip()[:120]}")
    wt = Path(worktree_root) / ref.rsplit("/", 1)[-1]

    def _teardown() -> None:
        _git(repo, "update-ref", "-d", ref)
        # RR19-08: a failed `worktree add` can leave the directory
        # (and the admin entry under .git/worktrees) behind — the
        # leave-no-trace law (S30-79) applies to the INIT failure
        # too, not just the branch's later close path.
        shutil.rmtree(wt, ignore_errors=True)
        _git(repo, "worktree", "prune")

    try:
        wt.parent.mkdir(parents=True, exist_ok=True)
        r = _git(repo, "worktree", "add", "--detach",
                 str(wt), ref)
        if r.returncode != 0:
            raise RuntimeError(
                "could not create the speculation worktree: "
                f"{r.stderr.strip()[:120]}")
    except BaseException:
        _teardown()
        raise
    branch = SpeculativeBranch(ref=ref, origin_oid=origin_oid,
                               worktree=str(wt))
    try:
        spec_journal.append(
            BRANCH_ATTEMPTED, branch_ref=ref,
            detail=detail or f"origin {origin_oid[:12]}")
    except BaseException:
        # No handle returns from here, so the caller's belt — which
        # closes what a handle names — never runs on this failure: the
        # fork leaves no trace before the error surfaces.
        _teardown()
        raise
    return branch


def close_speculative_branch(repo, spec_journal, branch, *,
                             counter_evidence: str = "",
                             keep_ref: bool = False) -> dict:
    """Teardown: journal the outcome FIRST (the record survives
    the teardown), then remove the worktree and delete the
    bookmark. counter_evidence non-empty -> COUNTEREVIDENCE_FOUND
    with the evidence text; empty -> DISCARDED — either way the
    branch's REAL charged total rides the event (charged even
    when discarded: M13-12's law). keep_ref=True (the changed
    counterfactual's shape) keeps the BOOKMARK — the trajectory
    survives as the adoption candidate. A DOUBLE CLOSE is refused
    loudly (the second event would double-charge the ledger).
    The worktree removal is forced (a speculative checkout may be
    dirty — it is scratch by construction); the teardown's own
    outcomes are REPORTED, never raised (the events — already
    journaled — are the record)."""
    if branch.closed:
        raise ValueError(
            f"the branch {branch.ref} is already closed — a "
            "double close would double-charge the ledger")
    # RR27-12: the flag flips ONLY on a completed close. It used to
    # flip BEFORE the journal append — a failed append (disk full,
    # a lock) then leaked the worktree and ref FOREVER: the caller's
    # belt retry (counterfactual_probe's except-BaseException close)
    # hit the already-closed ValueError and gave up. With the flag
    # late, a journal failure still tears down (the finally below),
    # re-raises with closed still False, and the retry re-journals
    # (the failed event never landed — no double charge) over an
    # idempotent teardown.
    try:
        if counter_evidence:
            spec_journal.append(
                COUNTEREVIDENCE_FOUND, branch_ref=branch.ref,
                detail=counter_evidence[:400],
                resources=branch.charges)
        else:
            spec_journal.append(
                DISCARDED, branch_ref=branch.ref,
                detail="no counter-evidence",
                resources=branch.charges)
        # RR33-24: the event has LANDED — flip now, BEFORE the
        # unwinding. An OS-level raise in the teardown below used to
        # escape with closed still False over a landed event, and
        # the caller's belt re-close re-journalled the same charges
        # (counterevidence_found and later discarded for one ref;
        # charge_summary double-counting — RR27-12's no-double-
        # charge reasoning held only for APPEND failures). RR27-12's
        # own law is preserved: a FAILED append still leaves closed
        # False (the event never landed — the retry re-journals over
        # the idempotent teardown).
        branch.closed = True
    finally:
        # RR27-12: teardown ALWAYS runs — the record-first doctrine
        # must not cost the resources when the record itself fails
        wt_rm = _teardown_git(repo, "worktree", "remove", "--force",
                              str(branch.worktree))
        # RR-N-50 — history.py's law (libuv-0020's ENOSPC run left
        # 288 capybase-futureprobe-* dirs behind: the registration
        # went, the directory stayed): a failed or partially-failed
        # `git worktree remove` must not leak the directory. ALWAYS
        # rmtree the path (a no-op when git succeeded), THEN prune —
        # prune only clears the admin entry once the directory is
        # gone from disk.
        import shutil
        shutil.rmtree(branch.worktree, ignore_errors=True)
        if wt_rm.returncode != 0:
            # the belt: a stale ADMIN entry (its directory already
            # gone) is exactly what prune exists for
            _teardown_git(repo, "worktree", "prune")
        # RR27-12 review residual: the REF deletion rides the finally
        # too — a journal failure cleaned the worktree but left the
        # bookmark until the caller's retry (probed: no update-ref
        # ran on the failed close); the teardown is complete at this
        # layer now, success or journal failure alike
        if keep_ref:
            # the ADOPTION-CANDIDATE shape (S30-87): a CHANGED
            # counterfactual's trajectory survives the teardown —
            # the bookmark stays naming the adopted-trajectory tip
            # (the worktree is still scratch and goes); the adoption
            # seat consumes the ref, the all-fail cleanup deletes it
            ref_rm = subprocess.CompletedProcess(
                args=(), returncode=0)
        else:
            ref_rm = _teardown_git(repo, "update-ref", "-d", branch.ref)
    if not Path(branch.worktree).exists():
        # RR27-12 re-claimed this parent rmdir as a shared-root
        # EVICTION and was REJECTED — rmdir cannot delete a non-empty
        # directory, so concurrent siblings were never evicted; the
        # prune IS the pinned leave-no-trace law (RR-N-50: "the
        # worktree AND its parent session dir leaked"; RR23-31's
        # belt freeze asserts the same). The empty-instant race with
        # a concurrent open is bounded by the opener's own
        # mkdir(parents=True, exist_ok=True) before its worktree add.
        try:
            Path(branch.worktree).parent.rmdir()
        except OSError:
            pass
    branch.closed = True
    return {"worktree_removed": not Path(branch.worktree).exists(),
            # RR20-69: the dummy success in the keep_ref shape must not
            # ALSO claim a deletion — the bookmark survives on disk, and
            # a reader trusting ref_deleted would prune the adoption
            # candidate's ref out from under the adoption seat.
            "ref_deleted": (not keep_ref) and ref_rm.returncode == 0,
            "ref_kept": keep_ref}
