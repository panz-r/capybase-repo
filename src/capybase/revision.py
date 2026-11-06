"""M15-6: counterexample -> HYPOTHESIS-GRAPH revision.

A failed repair is a COUNTEREXAMPLE to the hypothesis that produced
its strategy — the graph itself revises: sub-hypotheses are confirmed
(frozen) or refuted, missing facts are ISOLATED, and a contradicted
correspondence RE-ENTERS the M15-3 successor search. This is not "a
failure classification appended to a prompt" — the revision changes
what the next strategy IS.

THE ATTRIBUTION LAW (how a failure maps onto claims):

- A failure signal (validator message, verbatim) that NAMES a claim's
  object symbol REFUTES that claim — positive counter-evidence: the
  build contradicted the correspondence the strategy was built on.
- An UNATTRIBUTED failure (no signal names any claim's object) refutes
  NOTHING: one failed attempt is weak evidence — the model may have
  failed the EXECUTION, not the hypothesis. The implicated strategy's
  SUPPORTED claims WEAKEN to INSUFFICIENT_EVIDENCE and the failure is
  ISOLATED as a missing fact for the next investigation round.
- Claims NOT implicated by the failure are FROZEN (verdicts unchanged)
  — M15-7's freeze-valid-changes component starts here.

THE RE-ENTRY LAW: a refuted correspondence queues its SUBJECT for the
M15-3 successor search with explicit negative feedback (the refuted
object + the signals that killed it) — the next investigation does
not re-offer the dead correspondence.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from capybase.hypothesis import (
    DETERMINISTIC,
    VERDICT_CONTRADICTED,
    VERDICT_INSUFFICIENT_EVIDENCE,
    VERDICT_SUPPORTED,
    ClaimVerdict,
    EvolutionHypothesis,
    HypothesisGraph,
)
from capybase.repair_strategy import RepairStrategy

#: The revision's evidence source tag (carried on refuted claims).
SOURCE_COUNTEREXAMPLE = "counterexample"


@dataclass
class Counterexample:
    """One failed repair attempt, as evidence against its hypothesis."""

    #: The strategy kind that failed (attribution anchor).
    strategy_kind: str
    #: Named failure signals, VERBATIM (validator/compiler messages).
    failure_signals: list[str] = field(default_factory=list)
    attempt_no: int = 1
    #: The claim identities (subject, predicate, obj_path, obj_symbol,
    #: subject_path) the failed strategy drew on — recomputed from the
    #: strategy's supporting evidence by :func:`claims_for_strategy`.
    implicated_identities: list[tuple] = field(default_factory=list)


@dataclass
class RevisionResult:
    """What one counterexample did to the investigation state."""

    revised: HypothesisGraph
    #: Verdict changes: (claim identity, before, after, why).
    changes: list[dict] = field(default_factory=list)
    #: Missing facts isolated for the next investigation round — named,
    #: never a bare "retry".
    missing_facts: list[str] = field(default_factory=list)
    #: Subjects queued for M15-3 successor re-entry with their negative
    #: feedback (the refuted object + the killing signals).
    successor_reentry: list[dict] = field(default_factory=list)
    #: Claim identities FROZEN by this revision (unimplicated).
    frozen: list[tuple] = field(default_factory=list)

    @property
    def refuted_any(self) -> bool:
        return any(c["after"] == VERDICT_CONTRADICTED for c in self.changes)


def _signal_names(signal: str, symbol: str) -> bool:
    """A signal NAMES a symbol (word-boundary; qualified names match by
    their bare segment too — error messages usually use one or the other)."""
    if not signal or not symbol:
        return False
    # RR16-19: both qualifier families — '::' (Rust/C++) and '.'
    # (Python/Go/TS) — app.models.User's bare segment is User.
    bare = symbol.replace("::", ".").split(".")[-1]
    if not bare:   # RR37-52: a trailing-separator symbol ('std::')
        bare = symbol   # yields '' — and ''.find matches EVERYWHERE
    for tok, is_bare in ((symbol, False), (bare, True)):
        idx = signal.find(tok)
        while idx != -1:
            before = signal[idx - 1] if idx > 0 else ""
            before_ok = not (before.isalnum() or before == "_")
            # A bare-segment match MUST NOT sit inside a QUALIFIED name:
            # "'Wrap::bar'" in a signal is about Wrap::bar, never about
            # Baz::bar — a preceding qualifier separator means the token
            # belongs to a different qualified symbol (RR16-19: '.' joins
            # ':' — app.models.bar is not bar either).
            if is_bare and before in (":", "."):
                before_ok = False
            after = idx + len(tok)
            # RR16-19: the TRAILING side too — a match followed by a
            # qualifier continuation ('bar::Baz', 'bar.Baz') names a
            # LONGER symbol, never the bare token alone.
            after_char = signal[after] if after < len(signal) else ""
            after_ok = after >= len(signal) or not (
                after_char.isalnum()
                or after_char in ("_", ":", "."))
            if before_ok and after_ok:
                return True
            idx = signal.find(tok, idx + 1)
    return False


def revise(graph: HypothesisGraph,
           counterexample: Counterexample) -> RevisionResult:
    """Apply the attribution law to every claim the failed strategy
    drew on. Returns the revised graph (a NEW graph; the input graph's
    hypotheses are shared, claim verdicts mutated in place like every
    other graph operation) plus the revision record."""
    revised = HypothesisGraph(list(graph.hypotheses))
    res = RevisionResult(revised=revised)
    implicated = set(counterexample.implicated_identities)

    # RR24-46: hypotheses SHARE claim verdict objects — the same
    # identity revisited through a second hypothesis re-mutated the
    # already-CONTRADICTED verdict (a false CONTRADICTED ->
    # CONTRADICTED change record), double-queued the successor
    # re-entry, and double-froze unimplicated claims. Each identity
    # revises exactly once.
    seen_identities: set[tuple] = set()
    for h in revised.hypotheses:
        for cv in h.claims:
            ident = cv.identity
            if ident in seen_identities:
                continue
            seen_identities.add(ident)
            if ident not in implicated:
                if cv.verdict == VERDICT_SUPPORTED:
                    res.frozen.append(ident)
                continue
            obj = cv.claim.obj.symbol
            naming = [s for s in counterexample.failure_signals
                      if _signal_names(s, obj)]
            if naming:
                # Positive counter-evidence: the build contradicted this
                # correspondence BY NAME — refuted from ANY prior live
                # verdict (the law does not require the claim to have
                # been supported first; an unresolved claim contradicted
                # by name is just as dead).
                before = cv.verdict
                cv.verdict = VERDICT_CONTRADICTED
                cv.source = SOURCE_COUNTEREXAMPLE
                cv.evidence["counterexample_signals"] = list(naming)
                cv.evidence["attempt_no"] = counterexample.attempt_no
                res.changes.append({
                    "identity": ident, "before": before,
                    "after": VERDICT_CONTRADICTED,
                    "why": f"failure signals name {obj!r}",
                })
                res.successor_reentry.append({
                    "subject": cv.claim.subject.symbol,
                    "subject_path": cv.claim.subject.repo_path,
                    "refuted_object": obj,
                    "negative_feedback": list(naming),
                })
            elif cv.verdict == VERDICT_SUPPORTED:
                # Unattributed failure: WEAKEN, never refute — the model
                # may have failed the execution, not the hypothesis.
                cv.verdict = VERDICT_INSUFFICIENT_EVIDENCE
                cv.evidence["weakened_by_attempt"] = counterexample.attempt_no
                res.changes.append({
                    "identity": ident, "before": VERDICT_SUPPORTED,
                    "after": VERDICT_INSUFFICIENT_EVIDENCE,
                    "why": "unattributed failure (execution vs hypothesis unknown)",
                })
                res.missing_facts.append(
                    f"did the strategy {counterexample.strategy_kind} fail "
                    f"on execution or on the {cv.claim.predicate} claim "
                    f"about {obj!r}? (attempt {counterexample.attempt_no})")
    # RR35-32: an EMPTY implicated set is the STRONGEST missing-fact
    # shape (the strategy's evidence matched no live claim) — the old
    # `and implicated` guard isolated exactly nothing for it, and the
    # failure vanished from the revision audit.
    if not res.changes:
        res.missing_facts.append(
            f"failure of {counterexample.strategy_kind} attributed to no "
            f"live claim (attempt {counterexample.attempt_no})")
    return res


def claims_for_strategy(strategy: RepairStrategy,
                        graph: HypothesisGraph) -> list[tuple]:
    """The claim identities a strategy drew on — matched from its
    evidence entries (subject/object/predicate) against the graph.

    BOTH classes count: supporting evidence AND unresolveds — after a
    revision the weakened claims live in unresolveds, and the model
    still saw them in the brief; a later failure naming one must be
    able to refute it (the revision loop must not go deaf on attempt
    2). Pseudo-entries (REINVESTIGATE / MISSING_FACT) match no live
    claim triple and are skipped naturally.
    """
    idents: list[tuple] = []
    entries = list(strategy.supporting_evidence) + list(
        getattr(strategy, "unresolveds", []) or [])
    for ev in entries:
        for h in graph.hypotheses:
            for cv in h.claims:
                if (cv.claim.predicate == ev.get("predicate")
                        and cv.claim.subject.symbol == ev.get("subject")
                        and cv.claim.obj.symbol == ev.get("object")):
                    # RR16-19 leg 3: order-preserving dedupe — the same
                    # claim matches once per referencing ENTRY (a claim
                    # present in both supporting_evidence and unresolveds
                    # appended twice, duplicating successor_reentry and
                    # re-applying the same mutation).
                    if cv.identity not in idents:
                        idents.append(cv.identity)
    return idents
