"""A speculative branch's outcome — the record the recovery seats
exchange.

The counterfactual probe (``counterfactual_probe.py``) forks a
speculative worktree, realizes an alternative at an earlier item of the
series and replays the suffix to the failing item; the adoption seat
(``adoption.py``) moves the authoritative branch to that history only
when the prefix verifies. This module is what the two hand each other:
the outcome record — the verdict, its note and the per-item steps — and
the one verdict the adoption seat accepts on.

There is deliberately no vocabulary here for the ways a branch fails:
``verify_prefix`` owns the failing-item law, so a branch that did not
pass reads ``PREFIX_MISMATCH`` there, and the probe writes its own
reasons on the speculation journal. Dead vocabulary is removed, not
carried.
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: the one branch verdict the adoption seat reads
BRANCH_PASSED = "branch_passed"


@dataclass
class SpeculativeOutcome:
    """One speculative branch's outcome."""

    outcome: str = ""
    note: str = ""
    steps: list = field(default_factory=list)  # the per-item steps,
    #                                           # (sha, locally_valid)
