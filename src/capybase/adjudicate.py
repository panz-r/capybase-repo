"""M9 / SA10 (S29-313f, M9-L): CANDIDATE PORTFOLIO ADJUDICATION —
A/B/C all compile and satisfy every structural obligation, so
structure cannot choose; BEHAVIORAL PROBES DECIDE
DETERMINISTICALLY (B preserves both wins). A deterministic
winner needs no model call — this is the P63 portfolio's
arbiter hook, the cheaper and better tiebreaker than the model
chooser for candidate sets that tie structurally.

THE DECISION (deterministic, fully explainable): each candidate
runs the SAME probe stream (SA8's ranked probes, top_k — the
ranking decides what the budget buys) against the S/R/T anchors
through SA1's executor, and SA9's oracle names each probe's
verdict. Candidates then order by a three-part key:
  1. TOTAL LOSSES (fewer better) — a loss is any of the four
     loss shapes;
  2. AGREED LOSSES (fewer better) — R==T broken is the
     strongest regression, the worst single loss to carry;
  3. NOT-RELATABLE COUNT (fewer better) — a candidate whose
     probes answered UNKNOWN/interaction has less EXECUTED
     authority; proven-clean beats unknown-clean, which might
     merely be hiding its losses behind flaky probes.
A UNIQUE minimum wins; anything else is a TIE and the model
chooser's case (the arbiter REDUCES model calls, it does not
promise to eliminate them). A winner that still carries losses
is named with them — best of the field, not blessed.

THE HONESTY RULES: every candidate's full verdict profile rides
the report (the caller sees the authority, not just the crown);
each loss builds its SA6 counterexample exactly as SA9's driver
does (the per-candidate run IS differential_run — one driver,
one drift surface), so the loser's evidence is auditable and
SA11's loop can consume it; an empty portfolio and a CANDIDATE
anchor passed in versions are producer bugs and raise; the S/R/T
anchors are required (the scratch borrows the ODB; the
candidates SUPPLY the Cs).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from capybase.counterexample import Counterexample
from capybase.differ import (
    LossShape,
    _LOSS_SHAPES,
    differential_run,
)
from capybase.semantic_assurance import BehaviorVersion


class Adjudication(Enum):
    """The two outcomes: a unique deterministic winner, or a tie
    (the model chooser's case)."""

    WINNER = "winner"
    TIE = "tie"


#: the shapes that count as losses (the four loss shapes)
_LOSS_TOTAL = _LOSS_SHAPES


@dataclass(frozen=True)
class CandidateVerdicts:
    """One candidate's behavioral profile: the per-probe verdict
    shapes in stream order, from which the loss counts and the
    authority metric derive (never stored beside what they
    summarize)."""

    candidate: str                 # the caller's label
    shapes: tuple = ()             # LossShape values, stream order

    @property
    def losses_total(self) -> int:
        return sum(1 for s in self.shapes
                   if s in _LOSS_TOTAL)

    @property
    def agreed_losses(self) -> int:
        return sum(1 for s in self.shapes
                   if s is LossShape.AGREED_BEHAVIOR_LOST)

    @property
    def not_relatable(self) -> int:
        return sum(1 for s in self.shapes
                   if s is LossShape.NOT_RELATABLE)

    def losses_by_shape(self) -> dict:
        out: dict = {}
        for s in self.shapes:
            if s in _LOSS_TOTAL:
                out[s.value] = out.get(s.value, 0) + 1
        return out

    def to_dict(self) -> dict:
        return {"candidate": self.candidate,
                "shapes": [s.value for s in self.shapes]}

    @classmethod
    def from_dict(cls, d: dict) -> "CandidateVerdicts":
        if not isinstance(d, dict) or not isinstance(
                d.get("candidate"), str):
            raise ValueError(
                "candidate verdicts must carry a string "
                "'candidate' label")
        shapes_raw = d.get("shapes", [])
        if not isinstance(shapes_raw, list):
            raise ValueError("candidate shapes must be a list")
        shapes = []
        for raw in shapes_raw:
            try:
                shapes.append(LossShape(raw))
            except (TypeError, ValueError):
                raise ValueError(
                    f"candidate shape {raw!r} is not a LossShape "
                    f"value")
        return cls(candidate=d["candidate"],
                   shapes=tuple(shapes))


@dataclass(frozen=True)
class AdjudicationReport:
    """The arbiter's answer: the decision, the winner's label
    (empty on a tie), the deterministic reason, every
    candidate's profile, and the counterexamples the losers'
    losses produced (SA11's inputs — the winner stands on the
    losers' evidence)."""

    decision: Adjudication
    reason: str
    candidates: tuple = ()         # CandidateVerdicts
    winner: str = ""
    counterexamples: tuple = ()    # Counterexample

    def to_dict(self) -> dict:
        return {
            "decision": self.decision.value,
            "reason": self.reason,
            "winner": self.winner,
            "candidates": [c.to_dict() for c in self.candidates],
            "counterexamples": [c.to_dict()
                                for c in self.counterexamples],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "AdjudicationReport":
        if not isinstance(d, dict):
            raise ValueError(
                f"adjudication report must be a dict, got "
                f"{type(d).__name__}")
        try:
            decision = Adjudication(d["decision"])
        except (KeyError, ValueError):
            raise ValueError(
                "adjudication report requires a valid "
                "'decision' (winner or tie)")
        candidates_raw = d.get("candidates", [])
        counterexamples_raw = d.get("counterexamples", [])
        if not isinstance(candidates_raw, list) \
                or not isinstance(counterexamples_raw, list):
            raise ValueError(
                "adjudication report candidates/counterexamples "
                "must be lists")
        reason = d.get("reason", "")
        winner = d.get("winner", "")
        for field, value in (("reason", reason),
                             ("winner", winner)):
            if not isinstance(value, str):
                _reject(field)
        # the decision/winner consistency: a WINNER always names
        # its candidate, a TIE never does
        if (decision is Adjudication.WINNER) != bool(winner):
            raise ValueError(
                "adjudication report is inconsistent: a winner "
                f"decision must name the candidate and a tie "
                f"must not (decision={decision.value}, "
                f"winner={winner!r})")
        return cls(
            decision=decision,
            reason=reason,
            winner=winner,
            candidates=tuple(CandidateVerdicts.from_dict(x)
                             for x in candidates_raw),
            counterexamples=tuple(Counterexample.from_dict(x)
                                  for x in counterexamples_raw))


def _reject(field: str):
    raise ValueError(
        f"adjudication report {field} must be a string")


def _decision_key(profile: CandidateVerdicts) -> tuple:
    return (profile.losses_total, profile.agreed_losses,
            profile.not_relatable)


def decide(profiles) -> AdjudicationReport:
    """The pure decision over candidate profiles: order by the
    three-part key; a UNIQUE minimum wins, anything else ties.
    Deterministic and order-independent — the profiles' order
    never matters, only their keys. Duplicate labels are a
    producer bug (one label, one profile) and raise."""
    profiles = list(profiles)
    if not profiles:
        raise ValueError(
            "an empty portfolio has nothing to adjudicate")
    labels = [p.candidate for p in profiles]
    if len(set(labels)) != len(labels):
        raise ValueError(
            f"duplicate candidate labels {sorted(set(labels))} "
            f"— one label, one profile")
    ordered = sorted(profiles, key=_decision_key)
    best = ordered[0]
    key = _decision_key(best)
    tied = [p.candidate for p in ordered
            if _decision_key(p) == key]
    if len(tied) > 1:
        return AdjudicationReport(
            decision=Adjudication.TIE,
            reason=f"no candidate is distinguished on "
                   f"(losses, agreed losses, not-relatable): "
                   f"{tied} all sit at {key}",
            candidates=tuple(profiles))
    worst = ordered[-1]
    reason = (
        f"candidate {best.candidate!r} is the unique minimum at "
        f"{key} ({best.losses_total} loss(es), "
        f"{best.agreed_losses} agreed, {best.not_relatable} "
        f"not-relatable); the next profile sits at "
        f"{_decision_key(ordered[1]) if len(ordered) > 1 else key}")
    if best.losses_total:
        reason += (f" — best of the field, still carrying "
                   f"{best.losses_by_shape()}")
    return AdjudicationReport(
        decision=Adjudication.WINNER, reason=reason,
        candidates=tuple(profiles), winner=best.candidate)


def adjudicate(git, probes, *, versions: dict,
               candidates: dict, top_k: int = 8,
               timeout: float = 60.0) -> AdjudicationReport:
    """Run the SAME probe stream against every candidate (the
    S/R/T anchors shared, each candidate supplying the C side)
    and decide deterministically. The per-candidate run IS
    SA9's differential_run — one driver, one drift surface: it
    validates the anchors, enforces the one-id-one-run rule,
    and builds every loss's counterexample exactly as SA9
    does. Raises on an empty portfolio or a CANDIDATE anchor
    passed in versions (the candidates supply the Cs)."""
    if not candidates:
        raise ValueError("an empty portfolio has nothing to "
                         "adjudicate")
    if BehaviorVersion.CANDIDATE in versions:
        raise ValueError(
            "adjudication supplies the candidate side itself — "
            "pass only the S/R/T anchors")
    # materialize the stream ONCE: probes may be a one-shot
    # iterator (a generator of ranked probes), and a per-candidate
    # consumption would give the first candidate the evidence and
    # every later one an empty stream — a spurious tie that
    # throws away a deterministic winner (the review's live find)
    # RR20-63: dedup FIRST, cap AFTER — the old slice-then-dedup
    # (differential_run dedups internally) starved the budget
    # whenever duplicates sat inside the first top_k of the ranked
    # stream: top_k bought fewer DISTINCT probes while candidates
    # waited behind them (RR19-12's disease in the adjudication
    # seat). A cap of 0 buys nothing (the a896532 law).
    _cap = max(0, top_k)
    _seen_ids: set = set()
    stream = []
    for _p in probes:
        if len(stream) >= _cap:      # checked BEFORE the append: a cap
            break                    # of 0 buys nothing (a896532's law)
        _pid = getattr(_p, "probe_id", None)
        # RR24-49: an UNKEYED probe (no/None probe_id) must not
        # collapse into a single sentinel entry — None in _seen_ids
        # starved every later unkeyed probe out of the stream
        # (probe pre-fix through the real adjudicate: two distinct
        # unkeyed probes, one fed to the differential run). A
        # probe with no identity dedups only against ITSELF (the
        # same object twice); distinct unkeyed probes are distinct
        # evidence. Production ProbeSpecs validate a real string
        # probe_id and never take this leg.
        if _pid:              # review catch: "" is unkeyed too —
            # ProbeSpec validates a STRING, not a non-empty one, so
            # an empty id is production-reachable and keying on it
            # re-collapsed every empty-id probe into one sentinel.
            if _pid in _seen_ids:
                continue
            _seen_ids.add(_pid)
        else:
            if id(_p) in _seen_ids:
                continue
            _seen_ids.add(id(_p))
        stream.append(_p)
    profiles: list = []
    # RR17-51: collect per-label; the WINNER is only known after
    # decide, and its residual losses are NOT the losers' evidence —
    # the module's own law ('each loss builds its SA6 counterexample
    # ... so the loser's evidence is auditable and SA11's loop can
    # consume it'). Feeding the accepted candidate's minimum back to
    # the repair loop spends budget repairing what the arbiter
    # already stood behind ('best of the field, not blessed' — the
    # reason line still NAMES the winner's losses for the audit).
    # A TIE (winner '' — the report's empty default) keeps every
    # label's evidence.
    by_label: dict = {}
    for label in candidates:
        run_versions = dict(versions)
        run_versions[BehaviorVersion.CANDIDATE] = candidates[label]
        run = differential_run(git, stream, versions=run_versions,
                               top_k=len(stream),
                               timeout=timeout)
        shapes = tuple(LossShape(record.shape)
                       for record in run.records)
        by_label[label] = list(run.candidates)
        profiles.append(CandidateVerdicts(candidate=label,
                                          shapes=shapes))
    report = decide(profiles)
    counterexamples: list = []
    for label, cxs in by_label.items():
        if label == report.winner:
            continue      # the winner stands; its losses are named
            # in the reason, not fed to the repair loop
        # RR15-17: dedup by content-derived id — two candidates
        # failing the same probe with the same observable produce
        # IDENTICAL counterexample ids, and cegis_gate's
        # one-id-one-witness law (the store integrity guard) raises
        # on the report's own witnesses. First stands: the second is
        # the same evidence twice.
        for cx in cxs:
            if not any(e.counterexample_id == cx.counterexample_id
                       for e in counterexamples):
                counterexamples.append(cx)
    return AdjudicationReport(
        decision=report.decision, reason=report.reason,
        candidates=report.candidates, winner=report.winner,
        counterexamples=tuple(counterexamples))
