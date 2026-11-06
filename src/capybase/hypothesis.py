"""M15-3(a): the compositional EvolutionHypothesis — the hypothesis graph.

An EvolutionHypothesis is a COMPOSITION of tiny independently-evaluated
claims (METHOD_MOVED + RECEIVER_CHANGED + ARGUMENT_ADDED), combined
DETERMINISTICALLY with contradiction checks and explicit unresolveds —
never one mutually-exclusive label. This module is the graph structure
and the deterministic combiners; the search-expansion machinery (M15-3b)
feeds it candidates, and the decision-guided loop (M15-3c) chooses among
them. Both later halves sit ON TOP of this file's types.

THE LAWS ENCODED HERE:

- INDEPENDENT EVALUATION: every component claim carries its own verdict
  (SUPPORTED / CONTRADICTED / INSUFFICIENT_EVIDENCE) with its own named
  evidence signals, carried VERBATIM (the S29-253 retention law: evidence
  is a tuple of named signals, never a flattened confidence).
- CONTRADICTION IS STRUCTURAL, NOT JUDGED: two live claims asserting
  different objects for the same subject+predicate, or DELETED vs
  MOVED_TO for the same subject, split the graph into COMPETING
  hypotheses — surfaced, never silently resolved by a score.
- PRECEDENCE IS DETERMINISTIC: CONFIRMED > PARTIAL > UNRESOLVED >
  REFUTED; ties break by more-supported-claims, then fewer-unresolved,
  then lexicographic claim identity. No confidence number ever picks a
  hypothesis (confidence-is-never-authority, M15-9).
- FAIL-OPEN AT THE GRAPH LEVEL: a decision endpoint that never answered
  leaves the claim INSUFFICIENT_EVIDENCE (source ``decision_unavailable``)
  — the graph composes whatever evidence exists and never blocks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from capybase.decisions import (
    CLAIM_PREDICATES,
    CLAIM_VERDICTS,
    VERDICT_CONTRADICTED,
    VERDICT_INSUFFICIENT_EVIDENCE,
    VERDICT_SUPPORTED,
    ComponentClaim,
)

#: Where a verdict came from — provenance travels with the evidence.
DETERMINISTIC = "deterministic"
DECISION = "decision"
DECISION_UNAVAILABLE = "decision_unavailable"

# Hypothesis statuses (the deterministic precedence ladder).
STATUS_CONFIRMED = "CONFIRMED"        # every claim SUPPORTED
STATUS_PARTIAL = "PARTIAL"            # some SUPPORTED, rest INSUFFICIENT
STATUS_REFUTED = "REFUTED"            # any claim CONTRADICTED
STATUS_UNRESOLVED = "UNRESOLVED"      # all INSUFFICIENT

_PRECEDENCE = {STATUS_CONFIRMED: 0, STATUS_PARTIAL: 1,
               STATUS_UNRESOLVED: 2, STATUS_REFUTED: 3}


@dataclass
class ClaimVerdict:
    """One component claim + its independent verdict + named evidence."""

    claim: ComponentClaim
    verdict: str
    source: str = DETERMINISTIC
    #: Named evidence signals, carried verbatim (retention law). Keys are
    #: evaluator-specific (e.g. {"target_symbol_found": "src/new.cpp:88"});
    #: consumers read them, never a flattened score.
    evidence: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.verdict not in CLAIM_VERDICTS:
            raise ValueError(f"verdict {self.verdict!r} outside the "
                             f"fixed vocabulary {CLAIM_VERDICTS}")

    @property
    def identity(self) -> tuple[str, str, str, str, str]:
        """Dedup identity: subject+predicate+object, PATHS INCLUDED on
        both ends — a declaration (.h) and a definition (.cpp) of the
        same evolved symbol are TWO claims (corroborating twins that
        compose), not duplicates that silently collapse."""
        return (self.claim.subject.repo_path,
                self.claim.subject.symbol, self.claim.predicate,
                self.claim.obj.repo_path, self.claim.obj.symbol)


def _claim_key(c: ComponentClaim) -> tuple[str, str, str]:
    return (c.subject.repo_path, c.subject.symbol, c.predicate)


class EvolutionHypothesis:
    """A composition of claim-verdicts about ONE evolution story.

    Status is DERIVED (never stored): REFUTED if any claim is
    CONTRADICTED; CONFIRMED if all SUPPORTED; PARTIAL if some SUPPORTED;
    UNRESOLVED otherwise. Explicit unresolveds are the
    INSUFFICIENT_EVIDENCE claims — listed, not hidden.
    """

    def __init__(self, claims: list[ClaimVerdict],
                 label: str = "") -> None:
        # dedup by identity, first verdict wins (deterministic)
        seen: dict[tuple, ClaimVerdict] = {}
        for cv in claims:
            seen.setdefault(cv.identity, cv)
        self.claims = list(seen.values())
        self.label = label

    # --- derived status ------------------------------------------------
    @property
    def n_supported(self) -> int:
        return sum(1 for c in self.claims if c.verdict == VERDICT_SUPPORTED)

    @property
    def n_refuted(self) -> int:
        return sum(1 for c in self.claims if c.verdict == VERDICT_CONTRADICTED)

    @property
    def unresolved(self) -> list[ClaimVerdict]:
        """The explicit unresolveds — INSUFFICIENT_EVIDENCE claims."""
        return [c for c in self.claims
                if c.verdict == VERDICT_INSUFFICIENT_EVIDENCE]

    @property
    def status(self) -> str:
        if self.n_refuted:
            return STATUS_REFUTED
        if self.claims and self.n_supported == len(self.claims):
            return STATUS_CONFIRMED
        if self.n_supported:
            return STATUS_PARTIAL
        return STATUS_UNRESOLVED

    def sort_key(self) -> tuple:
        """Deterministic precedence (see module laws). Never a score."""
        return (_PRECEDENCE[self.status],
                -self.n_supported,
                len(self.unresolved),
                tuple(sorted(str(c.identity) for c in self.claims)))

    def describe(self) -> str:
        bits = [f"{c.claim.predicate}({c.claim.subject.symbol}"
                f" -> {c.claim.obj.symbol})={c.verdict}"
                for c in self.claims]
        return f"[{self.status}] " + (" + ".join(bits) if bits else "(empty)")


def _contradicts(a: ClaimVerdict, b: ClaimVerdict) -> bool:
    """Structural contradiction between two LIVE claims.

    Same subject+predicate but different objects (RENAMED_TO X vs
    RENAMED_TO Y), or DELETED vs a migration predicate on the same
    subject. A REFUTED claim contradicts nothing (it is already dead).
    """
    live = (a.verdict != VERDICT_CONTRADICTED
            and b.verdict != VERDICT_CONTRADICTED)
    if not live:
        return False
    ka, kb = _claim_key(a.claim), _claim_key(b.claim)
    if ka == kb:
        # RR24-71: object identity is (file, symbol) — 'helper' in
        # io.cpp and 'helper' in net.cpp are DIFFERENT objects
        # (incompatible architectural choices), and the symbol-only
        # comparison let both ride one hypothesis.
        return (a.claim.obj.repo_path, a.claim.obj.symbol) != \
               (b.claim.obj.repo_path, b.claim.obj.symbol)
    # DELETED(subject) vs <migration>(subject, *): deletion contradicts
    # migration when the subjects match and one predicate is DELETED.
    subja = (a.claim.subject.repo_path, a.claim.subject.symbol)
    subjb = (b.claim.subject.repo_path, b.claim.subject.symbol)
    if subja == subjb and {a.claim.predicate, b.claim.predicate} == {
            "DELETED", "MOVED_TO"}:
        return True
    return False


class HypothesisGraph:
    """The competing-hypotheses state (M15-4 retains this explicitly).

    ``split_competing`` partitions live contradictory claims into one
    hypothesis per competing alternative (deterministic grouping); the
    graph NEVER resolves the competition by judgment — that is what the
    discriminating-evidence acquisition (M15-4) is for.
    """

    def __init__(self, hypotheses: list[EvolutionHypothesis] | None = None):
        self.hypotheses: list[EvolutionHypothesis] = list(hypotheses or [])

    def add(self, hypothesis: EvolutionHypothesis) -> None:
        self.hypotheses.append(hypothesis)

    def best(self) -> EvolutionHypothesis | None:
        """Deterministic precedence pick (ties by sort_key; None if empty)."""
        if not self.hypotheses:
            return None
        return min(self.hypotheses, key=lambda h: h.sort_key())

    def best_for(self, symbol: str | None) -> EvolutionHypothesis | None:
        """RR-F-09: the deterministic precedence pick among the hypotheses
        whose claims involve ``symbol`` (subject or object). The
        CentralInvestigator's graph is SHARED across every unit's
        investigations — synthesizing unit N's brief from the global
        ``best()`` hands unit N whatever story outranks its own symbol's
        (a 2-claim Foo hypothesis beats a 1-claim Bar one and the Bar
        unit's prompt gets Foo's migration instructions). ``None`` when
        no hypothesis involves the symbol (or the graph is empty) — no
        cross-symbol invention."""
        if not self.hypotheses:
            return None
        if symbol is None:
            return self.best()
        scoped = [
            h for h in self.hypotheses
            if any(cv.claim.subject.symbol == symbol
                   or cv.claim.obj.symbol == symbol
                   for cv in h.claims)]
        if not scoped:
            return None
        return min(scoped, key=lambda h: h.sort_key())

    def unresolved_differences(self) -> list[dict]:
        """The live claim groups the graph has NOT resolved (M15-4).

        A group is (subject, predicate) with MORE THAN ONE distinct live
        object, plus the DELETED-vs-MOVED_TO shape on one subject. Each
        difference names its competing objects — this is what
        discriminating-evidence acquisition exists to separate.
        Deterministic; never a judgment.
        """
        groups: dict[tuple, dict[str, str]] = {}
        subj_pred: dict[tuple, set[str]] = {}
        for h in self.hypotheses:
            for cv in h.claims:
                if cv.verdict == VERDICT_CONTRADICTED:
                    continue
                k = _claim_key(cv.claim)
                # RR34-21: the FILE-QUALIFIED object key
                # (split_competing's own law, four seats below) —
                # the bare symbol collapsed two live claims for the
                # same helper in different files, len(objs) > 1
                # never fired, and no competing_objects difference
                # was emitted while the splitter split the identical
                # pair: the discriminating-evidence acquisition was
                # never told a competition exists.
                groups.setdefault(k, {})[
                    f"{cv.claim.obj.repo_path}:"
                    f"{cv.claim.obj.symbol}"] = (
                    cv.claim.obj.repo_path)
                subj = (cv.claim.subject.repo_path,
                        cv.claim.subject.symbol)
                subj_pred.setdefault(subj, set()).add(cv.claim.predicate)
        diffs = []
        for (sub_path, sub_sym, pred), objs in sorted(groups.items()):
            if len(objs) > 1:
                diffs.append({
                    "kind": "competing_objects",
                    "subject": f"{sub_path}:{sub_sym}",
                    "predicate": pred,
                    "candidates": sorted(objs.items()),
                })
        for (sub_path, sub_sym), preds in sorted(subj_pred.items()):
            if "DELETED" in preds and "MOVED_TO" in preds:
                diffs.append({
                    "kind": "deleted_vs_migrated",
                    "subject": f"{sub_path}:{sub_sym}",
                    "candidates": sorted(preds),
                })
        return diffs

    def split_competing(self, claims: list[ClaimVerdict]) -> None:
        """Group LIVE claims into competing hypotheses along structural
        contradictions, so that NO two live claims within one hypothesis
        contradict. Two contradiction shapes split:

        - same subject+predicate, different objects (RENAMED_TO X vs
          RENAMED_TO Y) — one hypothesis per object;
        - same subject, DELETED vs MOVED_TO — deletion vs migration.

        Everything non-competing joins the shared base hypothesis.
        REFUTED-verdict claims are NOT hypothesis content (they would
        poison every composed status) — the caller retains them in the
        investigation state for M15-6's revision machinery.
        """
        live = [cv for cv in claims if cv.verdict != VERDICT_CONTRADICTED]
        assigned: set[int] = set()
        emitted: list[tuple[str, list[ClaimVerdict]]] = []
        base: list[ClaimVerdict] = []

        # shape 1: same subject+predicate, distinct live objects
        by_key: dict[tuple, dict[str, list[int]]] = {}
        for i, cv in enumerate(live):
            k = _claim_key(cv.claim)
            # RR24-71: the object KEY is file-qualified — the same
            # target symbol in two files is a competition; the bare
            # symbol collapsed them into the base hypothesis.
            obj_key = (f"{cv.claim.obj.repo_path}:"
                       f"{cv.claim.obj.symbol}")
            by_key.setdefault(k, {}).setdefault(
                obj_key, []).append(i)
        for k, by_obj in by_key.items():
            if len(by_obj) > 1:
                for obj_symbol, idxs in sorted(by_obj.items()):
                    emitted.append((f"competing:{k[1]}:{obj_symbol}",
                                    [live[i] for i in idxs]))
                    assigned.update(idxs)

        # shape 2: DELETED vs MOVED_TO on the same subject (deletion
        # contradicts migration); other predicates on that subject are
        # compatible with either side and join the base.
        by_subj: dict[tuple, list[int]] = {}
        for i, cv in enumerate(live):
            if i not in assigned:
                by_subj.setdefault(
                    (cv.claim.subject.repo_path, cv.claim.subject.symbol),
                    []).append(i)
        for subj, idxs in by_subj.items():
            preds = {live[i].claim.predicate for i in idxs}
            if "DELETED" in preds and "MOVED_TO" in preds:
                for i in idxs:
                    p = live[i].claim.predicate
                    if p == "DELETED":
                        emitted.append(
                            (f"competing:{subj[1]}:DELETED", [live[i]]))
                        assigned.add(i)
                    elif p == "MOVED_TO":
                        emitted.append(
                            (f"competing:{subj[1]}:migration", [live[i]]))
                        assigned.add(i)

        for i, cv in enumerate(live):
            if i not in assigned:
                base.append(cv)
        if base:
            emitted.append(("base", base))
        for label, cvs in emitted:
            self.add(EvolutionHypothesis(cvs, label=label))


def claim_from_strings(subject_path: str, subject_symbol: str,
                       predicate: str, obj_path: str, obj_symbol: str,
                       statement: str = "",
                       *, subject_line: int | None = None,
                       obj_line: int | None = None) -> ComponentClaim:
    """Convenience builder (validates predicate against the vocabulary)."""
    from capybase.decisions import SourceAnchor
    if predicate not in CLAIM_PREDICATES:
        raise ValueError(f"predicate {predicate!r} outside the vocabulary")
    return ComponentClaim(
        subject=SourceAnchor(repo_path=subject_path, symbol=subject_symbol,
                             line=subject_line),
        predicate=predicate,
        obj=SourceAnchor(repo_path=obj_path, symbol=obj_symbol,
                         line=obj_line),
        statement=statement,
    )
