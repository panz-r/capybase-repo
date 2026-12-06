"""M13-16 (S30-67): SPECULATIVE FORWARD REPLAY WITH THE NOVELTY
GATE — a speculative branch over the suffix, composed from the
seeded pieces, under the registration's laws:

THE NOVELTY GATE runs BEFORE any replay: the alternative
realization must be GENUINELY NOVEL — a different tree/history
than the original. Explicit replay reproducing the original
(git-clean) tree, or two plans converging on one tree, is
NO_DISTINCT_ALTERNATIVE -> discard the origin, move on. Candidate
-tree novelty JOINS the visited-state machinery: every
novelty-checked tree enters the visited set, so convergent plans
refuse later. The alternative must ALSO pass the current
acceptance floor (M13-9's floor law composing).

THE REPLAY: the suffix replays in ORIGINAL ORDER under the
explicit mode (M13-14), every commit passing normally. The origin
alternative itself failing current validation is DEAD_END. A
LATER commit dead-ending mid-branch is SPECULATIVE_ESCALATION —
the branch FAILS and the search returns to the original
escalation: NO RECURSION, structurally (this driver never calls
origin selection; the vocabulary of nesting does not exist here).

SUCCESS = the ORIGINAL escalation commit passes its FULL normal
gate/acceptance policy — an injected gate (defaulting to local
validity) so an accepted SATISFIED/empty outcome counts when
normal policy permits: no new commit object is required merely
because the original conflicted. Otherwise ESCALATION_NOT_PASSED
— the branch rescued nothing and the search moves on.
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: the branch outcomes (closed)
BRANCH_PASSED = "branch_passed"
NO_DISTINCT_ALTERNATIVE = "no_distinct_alternative"
FLOOR_REFUSED = "floor_refused"
DEAD_END = "dead_end"
SPECULATIVE_ESCALATION = "speculative_escalation"
ESCALATION_NOT_PASSED = "escalation_not_passed"


@dataclass
class SpeculativeOutcome:
    """One speculative branch's outcome."""

    outcome: str = ""
    note: str = ""
    steps: list = field(default_factory=list)  # the per-commit
    #                                           # ReplayOutcomes
    visited_tree: str = ""      # the tree that joined the visited
    #                           # state (novelty-checked)


class SpeculativeForwardReplay:
    """Drives one speculative branch (never nested)."""

    def __init__(self, replay_mode, escalation_gate=None):
        self._mode = replay_mode
        self._gate = escalation_gate

    def run(self, plan, origin_position: int,
            escalation_position: int,
            alternative_tree: str, original_tree: str,
            alternative_floor: "float | None" = None,
            acceptance_floor: "float | None" = None,
            visited_trees=None) -> SpeculativeOutcome:
        visited = visited_trees if visited_trees is not None \
            else set()
        # trees are REQUIRED FACTS — empty strings would collide as
        # "reproduces the original tree" and silently discard
        # origins over missing data
        if not alternative_tree or not original_tree:
            raise ValueError(
                "alternative_tree and original_tree are required — "
                "an empty tree id is missing data, not a novelty "
                "verdict")
        # THE NOVELTY GATE — before any replay
        if alternative_tree == original_tree:
            return SpeculativeOutcome(
                outcome=NO_DISTINCT_ALTERNATIVE,
                note=("the alternative reproduces the original "
                      "tree — not a distinct alternative; discard "
                      "the origin, move on"))
        if alternative_tree in visited:
            return SpeculativeOutcome(
                outcome=NO_DISTINCT_ALTERNATIVE,
                note=("two plans converged on one tree — already "
                      "visited; discard the origin, move on"))
        # THE ACCEPTANCE FLOOR (M13-9's law composing) — checked
        # BEFORE the tree joins the visited set (RR17-59): the floor
        # is a property of the ALTERNATIVE REALIZATION, not of the
        # tree — a refused branch never replayed, so its tree must
        # not block a later sufficient-floor alternative converging
        # on the same tree
        if acceptance_floor is not None:
            if alternative_floor is None or \
                    alternative_floor < acceptance_floor:
                return SpeculativeOutcome(
                    outcome=FLOOR_REFUSED,
                    # RR22-43: visited_tree stays EMPTY — the field's
                    # own contract is 'the tree that JOINED the
                    # visited state', and a refused branch never
                    # joined (RR17-59); carrying the OID here let any
                    # reader that trusts the contract re-poison the
                    # novelty set. The refused tree is named in the
                    # note for attribution.
                    visited_tree="",
                    note=(f"the alternative (tree {alternative_tree}) "
                          "does not meet the acceptance floor of the "
                          "originally accepted realization"))
        visited.add(alternative_tree)   # candidate-tree novelty
        #                                   # joins the visited state
        #                                   # only once the branch
        #                                   # actually replays
        # THE SUFFIX REPLAY — original order, explicit mode
        outcomes = self._mode.replay_segment(
            plan, origin_position, escalation_position)
        branch = SpeculativeOutcome(
            steps=outcomes, visited_tree=alternative_tree)
        if not outcomes:
            branch.outcome = DEAD_END
            branch.note = "no commits replayed"
            return branch
        if not outcomes[0].locally_valid:
            # the origin alternative itself failed current
            # validation
            branch.outcome = DEAD_END
            branch.note = ("the alternative realization failed "
                           "current validation")
            return branch
        # the FIRST invalid outcome decides, judged against the
        # ESCALATION'S relative index: invalid AT the escalation
        # falls to the gate (the SATISFIED nuance); any earlier
        # invalid commit is a mid-branch escalation — robust even
        # against an injected mode that does not break at the first
        # failure (a dead-ender before the escalation is NEVER
        # "the last reached outcome" by definition)
        first_invalid = next(
            (i for i, o in enumerate(outcomes)
             if not o.locally_valid), None)
        if first_invalid is not None and \
                first_invalid < escalation_position - origin_position:
            branch.outcome = SPECULATIVE_ESCALATION
            branch.note = (
                "the branch escalated mid-flight — NO "
                "recursion: the branch fails and the search "
                "returns to the original escalation")
            return branch
        # SUCCESS = the original escalation commit passes its FULL
        # normal gate (an injected gate; SATISFIED/empty counts if
        # the policy permits)
        last = outcomes[-1]
        gate = self._gate if self._gate is not None \
            else (lambda o: o.locally_valid)
        if gate(last):
            branch.outcome = BRANCH_PASSED
            return branch
        branch.outcome = ESCALATION_NOT_PASSED
        branch.note = ("the original escalation commit still fails "
                       "its normal gate under this branch")
        return branch
