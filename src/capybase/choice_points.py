"""M13-9 (S30-60): RETAIN VALID SERIES CHOICE POINTS — the M13-B
arc's foundation (S30-7's registration). Backtracking is NOT "try
another earlier candidate": the original escalated branch stays
authoritative unless a speculative branch passes the SAME original
escalation point under normal correctness policy (M13-11+). This
module only RETAINS what normal resolution already validated.

THE RETENTION LAW: wherever normal resolution holds >= 2 candidates
at the SAME current correctness/acceptance level — the comparator's
TIE SET, exactly — the unused valid alternatives are retained as a
SeriesChoicePoint. Weaker-current-correctness candidates (the
comparator's rejected list) are NEVER retained — not stored, not
recoverable, structurally: only tie-set candidates even reach the
store. A single-candidate tie set retains nothing (no alternatives
exist to retain).

THE IDENTITY LAW: a choice point is (replay item, pre-commit
PARENT tree, accepted candidate TREE) — the SAME tree under a
DIFFERENT replay parent/context is NOT the same validated choice
point (its validation evidence was taken under that parent). Each
identity is recorded once; a re-derivation under a different parent
is a different point, and re-recording the same identity refuses.

IMPLICIT POINTS: a GIT-CLEAN commit (normal resolution produced
exactly one realization, no held alternatives) is an expandable
IMPLICIT point only — no alternatives are invented for it; a later
interaction may reopen one explicitly, with an ACCEPTANCE_FLOOR
taken from the originally accepted realization that any generated
alternative must MEET OR EXCEED. Alternatives are retained as
deterministic data (tree OIDs, rung traces) — rematerialized, never
stored as full commits.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# the registered ladder, from its ONE source of truth — a second
# copy here would drift (the exact recurring defect class)
from capybase.comparator import _LADDER

EXPLICIT = "explicit"     # a held-alternatives choice point
IMPLICIT = "implicit"     # a git-clean commit, expandable only


@dataclass
class SeriesAlternative:
    """One unused-but-valid alternative, retained as deterministic
    data (rematerialized when needed, never a stored commit)."""

    candidate_identity: str
    candidate_tree_oid: str
    material: str = ""           # the WHOLE-FILE buffer this
    #                             # alternative realizes at its
    #                             # step (S30-86: the counterfactual
    #                             # probe realizes it verbatim;
    #                             # empty = no material — the
    #                             # on-demand generation case)
    acceptance_tier: str = ""    # the verdict token it held — the
    #                             # tie set may mix equivalent tokens
    #                             # (S30-55b's caller-owned classes);
    #                             # the record keeps each one's own
    rung_values: dict = field(default_factory=dict)  # the ladder
    #                                               # trace (M13
    #                                               # ranking
    #                                               # evidence)


@dataclass
class SeriesChoicePoint:
    """One retained valid choice: what was accepted, under which
    parent, with which unused alternatives."""

    replay_item: str            # the original replay-item identity
    parent_tree_oid: str        # the pre-commit PARENT/candidate OID
    accepted_identity: str
    accepted_tree_oid: str      # the candidate TREE OID
    acceptance_tier: str        # the accepted candidate's verdict
    acceptance_floor: "float | None" = None   # what the accepted
    #                                           # realization
    #                                           # achieved; a
    #                                           # generated
    #                                           # alternative must
    #                                           # meet or exceed it
    validation_fingerprint: str = ""
    plan_fingerprint: str = ""
    alternatives: list[SeriesAlternative] = field(default_factory=list)
    preference: str = ""        # the comparator trace at retention
    separating: list[str] = field(default_factory=list)
    kind: str = EXPLICIT        # explicit | implicit

    def key(self) -> tuple:
        """THE IDENTITY LAW: (replay item, parent, accepted tree) —
        the same tree under a different parent is a DIFFERENT
        validated choice point."""
        return (self.replay_item, self.parent_tree_oid,
                self.accepted_tree_oid)


class ChoicePointStore:
    """Holds the retained valid choice points of the series."""

    def __init__(self):
        self._points: dict[tuple, SeriesChoicePoint] = {}

    def retain_from_ranking(
            self, replay_item: str, parent_tree_oid: str,
            ranking, tree_oids: dict,
            acceptance_floor: "float | None" = None,
            validation_fingerprint: str = "",
            plan_fingerprint: str = "",
            materials: dict = None,
            ) -> "SeriesChoicePoint | None":
        """Retain from a comparator RankingResult: the tie set IS
        the same-acceptance-level set. Returns None when fewer than
        two candidates shared the level (nothing to retain). The
        rejected list never reaches the store — structurally."""
        tie = ranking.tie_set
        if len(tie) < 2:
            return None           # no held alternatives — a git-clean
                                 # commit is an IMPLICIT point instead
        for c in tie:
            if c.identity not in tree_oids:
                raise ValueError(
                    f"no tree OID for tie-set candidate "
                    f"{c.identity!r}")
        accepted = tie[0]         # the ranked-first realization
        mats = materials or {}
        alts = [
            SeriesAlternative(
                candidate_identity=c.identity,
                candidate_tree_oid=tree_oids[c.identity],
                material=mats.get(c.identity, ""),
                acceptance_tier=c.current_verdict,
                rung_values={name: getattr(c, name)
                             for name, _ in _LADDER})
            for c in tie[1:]]
        point = SeriesChoicePoint(
            replay_item=replay_item,
            parent_tree_oid=parent_tree_oid,
            accepted_identity=accepted.identity,
            accepted_tree_oid=tree_oids[accepted.identity],
            acceptance_tier=accepted.current_verdict,
            acceptance_floor=acceptance_floor,
            validation_fingerprint=validation_fingerprint,
            plan_fingerprint=plan_fingerprint,
            alternatives=alts,
            preference=ranking.preference,
            separating=list(ranking.separating))
        key = point.key()
        if key in self._points:
            raise ValueError(
                f"choice point {key} already recorded — an identity "
                "is recorded once; a re-derivation under a "
                "different parent is a different point")
        self._points[key] = point
        return point

    def expand_implicit(
            self, replay_item: str, parent_tree_oid: str,
            accepted_tree_oid: str, acceptance_tier: str,
            acceptance_floor: "float | None" = None,
            validation_fingerprint: str = "",
            plan_fingerprint: str = ""
            ) -> SeriesChoicePoint:
        """A GIT-CLEAN commit: no alternatives are invented — an
        expandable IMPLICIT point only."""
        point = SeriesChoicePoint(
            replay_item=replay_item,
            parent_tree_oid=parent_tree_oid,
            accepted_identity="",   # the git-clean realization has
            accepted_tree_oid=accepted_tree_oid,   # no candidate id
            acceptance_tier=acceptance_tier,
            acceptance_floor=acceptance_floor,
            validation_fingerprint=validation_fingerprint,
            plan_fingerprint=plan_fingerprint,
            kind=IMPLICIT)
        key = point.key()
        if key in self._points:
            raise ValueError(f"choice point {key} already recorded")
        self._points[key] = point
        return point

    def reopen_implicit(self, point: SeriesChoicePoint
                        ) -> SeriesChoicePoint:
        """A later interaction reopens an implicit point
        explicitly. The acceptance floor travels with it: any
        generated alternative must MEET OR EXCEED the originally
        accepted realization."""
        if point.kind != IMPLICIT:
            raise ValueError("only implicit points are reopened")
        key = point.key()
        stored = self._points.get(key)
        if stored is not point:
            raise ValueError("the point is not in this store")
        reopened = SeriesChoicePoint(
            replay_item=point.replay_item,
            parent_tree_oid=point.parent_tree_oid,
            accepted_identity=point.accepted_identity,
            accepted_tree_oid=point.accepted_tree_oid,
            acceptance_tier=point.acceptance_tier,
            acceptance_floor=point.acceptance_floor,
            validation_fingerprint=point.validation_fingerprint,
            plan_fingerprint=point.plan_fingerprint,
            alternatives=list(point.alternatives),
            preference=point.preference,
            separating=list(point.separating),
            kind=EXPLICIT)
        self._points[key] = reopened
        return reopened

    def alternative_meets_floor(self, point: SeriesChoicePoint,
                                alternative_floor: "float | None"
                                ) -> bool:
        """The floor law: a generated alternative must meet or
        exceed the originally accepted realization's floor (equal
        passes; below refuses; no floor recorded -> nothing to
        gate, the law is vacuous). An UNKNOWN alternative floor
        (None) cannot claim to meet anything — fail-closed False,
        never a crash."""
        if point.acceptance_floor is None:
            return True
        if alternative_floor is None:
            return False
        return alternative_floor >= point.acceptance_floor

    def attach_alternatives(
            self, point: SeriesChoicePoint,
            generated: list) -> tuple:
        """Attach GENERATED alternatives to a reopened (explicit)
        point — the flow reopen_implicit exists for. Each
        (alternative, floor) pair is gated by the floor law:
        meet-or-exceed attaches; below, or an unknown floor against a
        recorded floor, refuses. A point with NO floor recorded is
        the law's vacuous case (alternative_meets_floor's own
        precedence: nothing to gate) — an unknown alternative floor
        attaches there. Returns (attached, refused) — refused carries
        the reason per alternative; refusal is never silent."""
        if point.kind != EXPLICIT:
            raise ValueError(
                "generated alternatives attach to reopened "
                "(explicit) points only")
        stored = self._points.get(point.key())
        if stored is not point:
            raise ValueError("the point is not in this store")
        attached: list = []
        refused: list = []
        # RR21-12: tree-OID identity dedup — an alternative that
        # realizes the ACCEPTED tree (different prompt, same merge
        # output) or one already attached/in-batch is a redundant
        # permutation: exploring it re-runs the identical build and
        # test. Oid-less alternatives (getattr None — the RR17-25
        # vacuous-law fixtures attach plain strings) cannot be
        # tree-deduped and attach as before.
        # RR23-12: "already attached" is per-POINT state, not
        # per-batch — a second generation rung on the same reopened
        # point must see rung 1's trees (the seed below reads the
        # alternatives the point already carries, so the dedup
        # survives the batch boundary instead of resetting).
        existing_oids = {point.accepted_tree_oid} | {
            oid for oid in (
                getattr(a, "candidate_tree_oid", None)
                for a in point.alternatives)
            if oid is not None
        }
        for alt, floor in generated:
            if floor is None and point.acceptance_floor is not None:
                refused.append((alt, "unknown floor — cannot claim "
                                     "to meet the acceptance floor"))
                continue
            if not self.alternative_meets_floor(point, floor):
                refused.append(
                    (alt, f"floor {floor} below the accepted "
                          f"realization's "
                          f"{point.acceptance_floor}"))
                continue
            oid = getattr(alt, "candidate_tree_oid", None)
            if oid is not None and oid in existing_oids:
                refused.append(
                    (alt, "duplicate candidate tree OID — matches "
                          "the accepted realization or an existing "
                          "alternative"))
                continue
            if oid is not None:
                existing_oids.add(oid)
            attached.append(alt)
        point.alternatives.extend(attached)
        return attached, refused

    def all(self) -> "tuple[SeriesChoicePoint, ...]":
        """RR38-57: the retained points — the live select_origin seat
        passes them (without them, on_demand journaled True for every
        origin whose stored alternative was just used)."""
        return tuple(self._points.values())

    def get(self, key: tuple) -> "SeriesChoicePoint | None":
        return self._points.get(key)

    def points(self) -> tuple:
        return tuple(self._points.values())
