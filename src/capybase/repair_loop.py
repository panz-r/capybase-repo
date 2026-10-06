"""P37 (S29-235's order): the bounded causal CEGIS loop — the pure
progress/novelty controller.

Every repaired candidate re-runs causal validation; progress is
LEXICOGRAPHIC on (root new diagnostic count, severity weight of new
diagnostics, unsatisfied obligations, unresolved residuals) — ROOT-based
per S29-234 (raw diagnostic counts lie by wrapper output) — plus
candidate-fingerprint novelty: no identical candidate twice. Bounded at
~2 rounds; no observable progress -> escalate (the fix-A/create-B/
recreate-A cycle cannot masquerade as productivity).

The orchestrator supplies the I/O; this module is the arithmetic and
the state machine, pinned at the pure level.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

#: Severity weights for the progress key's second component.
SEVERITY_WEIGHT = {"fatal": 2, "nonfatal": 1}

DEFAULT_MAX_ROUNDS = 2

#: Loop decisions.
CONTINUE = "continue"      # progress observed; another round is earned
STALL = "stall"            # no lexicographic progress; escalate
EXHAUSTED = "exhausted"    # rounds cap reached
NOVELTY = "novelty"        # the candidate was already attempted
DECLINED = "declined"      # no repair application this round


def progress_key(*, root_new: int, severity_weight: int,
                 unsatisfied_obligations: int = 0,
                 unresolved_residuals: int = 0) -> tuple:
    """The lexicographic progress measure — LOWER is better."""
    return (root_new, severity_weight,
            unsatisfied_obligations, unresolved_residuals)


def delta_progress_key(delta, ) -> tuple:
    """The key for a causal DeltaReport (the orchestrator's form). The
    obligation/residual slots fill from the repair loop's ledger when
    integrated; zero means 'no accounting signal available this round'."""
    weight = sum(SEVERITY_WEIGHT.get(
        "fatal" if (getattr(d, "severity", "error") != "warning")
        else "nonfatal", 1) for d in delta.root_new_diagnostics)
    return progress_key(root_new=len(delta.root_new_diagnostics),
                        severity_weight=weight)


def candidate_fingerprint(candidate_texts: dict[str, str]) -> str:
    """Stable identity of a candidate STATE (sorted path+content hash):
    the novelty guard's unit — the same tree twice is not two tries."""
    blob = "\x00".join(f"{p}\x00{candidate_texts[p]}"
                       for p in sorted(candidate_texts))
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


@dataclass
class LoopState:
    max_rounds: int = DEFAULT_MAX_ROUNDS
    rounds: int = 0
    seen: set[str] = field(default_factory=set)
    best_key: tuple | None = None

    def record(self, fingerprint: str, key: tuple) -> None:
        self.rounds += 1
        self.seen.add(fingerprint)
        if self.best_key is None or key < self.best_key:
            self.best_key = key

    def verdict(self, fingerprint: str,
                applications: int) -> str:
        """The PRE-apply round gate: 0 applications declines; a
        candidate already attempted is not a second try; otherwise the
        round may proceed. (The progress and caps verdicts live in
        :meth:`post_repair_verdict` — the repaired candidate's key is
        only knowable AFTER the re-gate.)"""
        if applications == 0:
            return DECLINED
        if fingerprint in self.seen:
            return NOVELTY
        return "proceed"

    def post_repair_verdict(self, new_key: tuple,
                            prev_key: tuple) -> str:
        """The POST-re-gate round gate: STRICT lexicographic
        improvement earns another round; equality or regression is a
        stall (the fix-A/create-B cycle cannot masquerade as
        productivity); the rounds cap is exhaustion."""
        if self.rounds >= self.max_rounds:
            return EXHAUSTED
        if not (new_key < prev_key):
            return STALL
        return CONTINUE
