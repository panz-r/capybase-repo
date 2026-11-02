"""M13-17 (S30-68): ADOPT VIA INTERNAL CAS + SERIES-PREFIX
INTEGRITY CHECK — the speculative result either adopts atomically
or not at all; states never merge.

THE CAS PRECONDITION: before adoption, the authoritative ref must
STILL EQUAL the OriginalEscalationSnapshot's authoritative ref —
if the authoritative branch moved since the pause, adoption
aborts (CAS_MISMATCH): the speculative history is stale relative
to a world that changed, and merging states is unrepresentable.

THE SERIES-PREFIX INTEGRITY CHECK: the speculative prefix must
verify as the SAME replay sequence — same replay-item identities,
same ordering (the branch's steps match the plan's shas position
by position), same todo semantics (per-item fingerprints, equal
and present on both sides — a missing fingerprint is a mismatch,
fail closed), every reconstructed item accepted normally, and the
originally failing item now accepted (the branch passed).

THE ATOMIC SWITCH: an injected callable runs ONCE, only after
every check passes; its failure aborts with nothing changed (the
callable is contractually atomic — it moves the authoritative ref
to the speculative history or reports failure without partial
state).

ON SUCCESS: the target-relative state is invalidated — the fixed
closed set (the SeriesProjection anchor, the lineage proofs, the
routing state, the non-content-addressed caches); advance; resume
NORMAL git-first (recorded).

ON ALL-FAIL: every speculative ref/worktree is deleted (an
injected cleanup over the journal's minted refs), and the report
is the UNTOUCHED snapshot state (M13-12's report law — verbatim)
plus a backtracking audit appendix (the journal's events and REAL
charges, discarded branches included).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from capybase.speculative import BRANCH_PASSED

#: the adoption outcomes (closed). NOTE: there is deliberately NO
#: "branch_not_passed" outcome — verify_prefix's final check owns
#: the failing-item law, so a non-passing branch always reads
#: PREFIX_MISMATCH; dead vocabulary is removed, not carried.
ADOPTED = "adopted"
CAS_MISMATCH = "cas_mismatch"
PREFIX_MISMATCH = "prefix_mismatch"
SWITCH_FAILED = "switch_failed"

#: what adoption ALWAYS invalidates (closed — the target-relative
#: state that the world moved under)
INVALIDATIONS = (
    "series_projection_anchor",
    "lineage_proofs",
    "routing_state",
    "non_content_addressed_caches",
)


@dataclass
class PrefixIntegrity:
    ok: bool = False
    mismatch: str = ""


def verify_prefix(plan, origin_position: int,
                  escalation_position: int, branch,
                  todo_semantics=None,
                  expected_semantics=None) -> PrefixIntegrity:
    """The same-replay-sequence check: identities, ordering, todo
    semantics, per-item acceptance, and the failing item now
    accepted."""
    if isinstance(origin_position, bool) \
            or isinstance(escalation_position, bool):
        raise ValueError("positions are integers, not booleans")
    expected_shas = [plan.commits[p].sha
                     for p in range(origin_position,
                                    escalation_position + 1)]
    got_shas = [o.commit for o in branch.steps]
    if got_shas != expected_shas:
        i = next((k for k, (a, b) in enumerate(
            zip(got_shas, expected_shas)) if a != b),
            min(len(got_shas), len(expected_shas)))
        return PrefixIntegrity(
            False, f"replay-item identity/order mismatch at {i}")
    if todo_semantics is not None or expected_semantics is not None:
        spec = todo_semantics or {}
        orig = expected_semantics or {}
        for sha in expected_shas:
            # RR25-28: an EMPTY fingerprint ("" or None stored
            # under the key) is a MISSING fingerprint — "" == ""
            # passed the equality and an uncomputed semantics map
            # rode through as verified
            if sha not in spec or sha not in orig:
                return PrefixIntegrity(
                    False, f"todo-semantics mismatch at "
                           f"{sha[:8]} (missing fingerprints are "
                           f"mismatches — fail closed)")
            if not (isinstance(spec[sha], str) and spec[sha]
                    and isinstance(orig[sha], str) and orig[sha]
                    and spec[sha] == orig[sha]):
                return PrefixIntegrity(
                    False, f"todo-semantics mismatch at "
                           f"{sha[:8]} (missing fingerprints are "
                           f"mismatches — fail closed)")
    def _accepted(o) -> bool:
        # RR25-28: acceptance means a locally_valid outcome with a
        # non-blank realization — the prefix loop's bare
        # locally_valid let a blank ride, and the escalation step
        # was never checked AT ALL (only branch.outcome was). The
        # realization channel belongs to the explicit-replay
        # outcome vocabulary; the recovery seat's minimal steps
        # (commit + locally_valid) assert acceptance by the flag
        # alone — the blank law bites when the field is present
        realization = getattr(o, "realization", None)
        if realization is not None and not (
                isinstance(realization, str)
                and realization.strip()):
            return False
        return bool(o.locally_valid)

    if not all(_accepted(o) for o in branch.steps[:-1]):
        return PrefixIntegrity(
            False, "a reconstructed item was not accepted normally")
    if branch.outcome != BRANCH_PASSED:
        return PrefixIntegrity(
            False, "the originally failing item is not accepted")
    if not branch.steps or not _accepted(branch.steps[-1]):
        # RR25-28: BRANCH_PASSED with an unaccepted escalation
        # step is exactly the corrupted-branch shape — outcome
        # says passed, the step says otherwise; the step wins
        return PrefixIntegrity(
            False, "the escalation step itself was not accepted "
                   "(outcome says passed, the step does not)")
    return PrefixIntegrity(True)


@dataclass
class AdoptionResult:
    outcome: str
    reason: str = ""
    integrity: "PrefixIntegrity | None" = None
    invalidated: list = field(default_factory=list)
    resumed: str = ""        # "normal_git_first" on success


class SeriesAdoption:
    """The CAS + integrity + atomic-switch driver."""

    def __init__(self, snapshot, journal, switch=None,
                 cleanup=None):
        self._snapshot = snapshot
        self._journal = journal
        self._switch = switch
        self._cleanup = cleanup

    def adopt(self, authoritative_ref_now: str, plan,
              origin_position: int, escalation_position: int,
              branch, todo_semantics=None,
              expected_semantics=None) -> AdoptionResult:
        if isinstance(origin_position, bool) \
                or isinstance(escalation_position, bool):
            raise ValueError("positions are integers, not "
                             "booleans")
        if not 0 <= origin_position < len(plan.commits) or \
                not origin_position <= escalation_position \
                < len(plan.commits):
            raise ValueError(
                "adoption bounds outside the series — refusing "
                "loudly, not crashing mid-verification")
        # THE CAS PRECONDITION — states never merge. RR25-28: the
        # fingerprints must both be REAL — "" == "" passed the
        # comparison and an unrecorded snapshot adopted over an
        # unrecorded ref
        if not (isinstance(authoritative_ref_now, str)
                and authoritative_ref_now
                and isinstance(self._snapshot.head_fingerprint, str)
                and self._snapshot.head_fingerprint):
            return AdoptionResult(
                outcome=CAS_MISMATCH,
                reason=("the CAS precondition needs real "
                        "fingerprints — an empty ref or snapshot "
                        "fingerprint is a mismatch, never a pass"))
        if authoritative_ref_now != self._snapshot.head_fingerprint:
            return AdoptionResult(
                outcome=CAS_MISMATCH,
                reason=("the authoritative ref moved since the "
                        "snapshot — the speculative history is "
                        "stale; aborting, states never merge"))
        integrity = verify_prefix(
            plan, origin_position, escalation_position, branch,
            todo_semantics, expected_semantics)
        if not integrity.ok:
            return AdoptionResult(
                outcome=PREFIX_MISMATCH, reason=integrity.mismatch,
                integrity=integrity)
        # THE ATOMIC SWITCH — once, after every check
        if self._switch is not None:
            try:
                ok = self._switch()
            except Exception as exc:  # noqa: BLE001 — the switch's
                #                      # own failure aborts adoption
                return AdoptionResult(
                    outcome=SWITCH_FAILED,
                    reason=f"the atomic switch raised: {exc}",
                    integrity=integrity)
            if ok is not True:
                return AdoptionResult(
                    outcome=SWITCH_FAILED,
                    reason="the atomic switch reported failure — "
                           "nothing changed",
                    integrity=integrity)
        return AdoptionResult(
            outcome=ADOPTED, integrity=integrity,
            invalidated=list(INVALIDATIONS),
            resumed="normal_git_first")

    def all_fail_report(self) -> dict:
        """ON ALL-FAIL: delete every speculative ref/worktree (the
        injected cleanup over the journal's minted refs) and report
        the UNTOUCHED snapshot state verbatim plus the backtracking
        audit appendix (events and REAL charges — discarded
        branches included).

        RR19-01: the cleanup is ISOLATED — a teardown failure (a
        locked ref, a permission error) must not abort the report
        whose entire purpose is preserving the original snapshot;
        the failure is RECORDED in the audit (observable, never a
        silent swallow). The journal schema stays STRICT: the
        constructor's journal is the SpeculationJournal contract
        (the orchestrator's bridge subclasses it) — a getattr wall
        would fabricate 'unknown'-kind events for a journal shape
        nothing constructs."""
        deleted: list = []
        cleanup_error = ""
        if self._cleanup is not None:
            try:
                deleted = list(self._cleanup() or [])
            except Exception as exc:  # noqa: BLE001 — teardown
                # never aborts the all-fail report
                cleanup_error = f"{type(exc).__name__}: {exc}"[:200]
        report = self._snapshot.report(self._journal)
        report["backtracking_audit"] = {
            "speculative_refs_deleted": deleted,
            "cleanup_error": cleanup_error,
            "charges": self._journal.charge_summary(),
            "events": [
                {"kind": e.kind, "branch_ref": e.branch_ref,
                 "detail": e.detail, "resources": e.resources,
                 "namespace": e.namespace}
                for e in self._journal.events()],
        }
        return report
