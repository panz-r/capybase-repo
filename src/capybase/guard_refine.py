"""M9 / SA20 (S29-313f, M9-Z): RULE-LEARNING FEEDBACK —
repeated counterexamples refine DETERMINISTIC transformation
guards: signature adaptation preserves behavior only when
default=false => the miner refines the guard. M9-Z completing
the P74 flywheel (the counterexample is the flywheel's error
signal, not just a repair driver).

THE MODEL: a mined rule's APPLICABILITY starts unconditional
(the pattern + mechanism earned their support); every
counterexample that LINKS to the rule's surface adds a
GuardRefinement — the witness's identity (which probe, which
input, which side was lost) plus the CONSTRAINT TEXT the
promotion pipeline evaluates ('only when default=false'). The
guard only ever GROWS (the flywheel strengthens, never
weakens; there is no removal API); a refinement is idempotent
by counterexample id (the P73 law — the same witness refining
the same rule twice is one entry, not two).

THE LINKAGE DISCIPLINE: a counterexample refines a rule only
when it names the rule's SURFACE — the rule's callee (the
head token of pattern_old, the migrated API's constant) must
appear in the witness's involved entities. A witness about
'serialize' does not constrain a rule about 'parse'; applying
it anyway would be the same laundering the entity vocabulary
exists to prevent.

THE ENFORCEMENT CONTRACT: guard_witnesses(rule) returns the
counterexample ids a guarded rule carries — applying such a
rule triggers SA11's rerun of those exact witnesses before
the repair counts (the CEGIS tie: the guard is not a static
code-shape predicate, it is a REQUIRED WITNESS CHECK plus the
constraint text the promotion pipeline may later compile).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from capybase.counterexample import Counterexample
from capybase.mining import CandidateRule, RegistryEntry


@dataclass(frozen=True)
class GuardRefinement:
    """One counterexample-derived constraint on a rule's
    applicability: the witness's identity (probe, input
    fingerprint, which side was lost) plus the CONSTRAINT the
    pipeline evaluates. The condition is stated text because
    v1 does not guess a predicate vocabulary the evidence has
    not earned; the promotion pipeline compiles it or the
    witness rerun enforces it."""

    counterexample_id: str
    probe_id: str
    input_fingerprint: str
    classification: str         # which side was lost
    condition: str              # 'only when default=false'
    entity: str = ""            # the linked surface's name

    def to_dict(self) -> dict:
        return {
            "counterexample_id": self.counterexample_id,
            "probe_id": self.probe_id,
            "input_fingerprint": self.input_fingerprint,
            "classification": self.classification,
            "condition": self.condition,
            "entity": self.entity,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "GuardRefinement":
        if not isinstance(d, dict):
            raise ValueError(
                f"guard refinement must be a dict, got "
                f"{type(d).__name__}")
        for required in ("counterexample_id", "probe_id",
                         "condition"):
            if not isinstance(d.get(required), str) \
                    or not d.get(required):
                raise ValueError(
                    f"guard refinement {required!r} is "
                    f"required and must be a non-empty string")
        for optional in ("input_fingerprint", "classification",
                         "entity"):
            if not isinstance(d.get(optional, ""), str):
                raise ValueError(
                    f"guard refinement {optional} must be a "
                    f"string")
        return cls(
            counterexample_id=d["counterexample_id"],
            probe_id=d["probe_id"],
            input_fingerprint=d.get("input_fingerprint", ""),
            classification=d.get("classification", ""),
            condition=d["condition"],
            entity=d.get("entity", ""))

    #: ABOUT guards, not a pytest test
    __test__ = False


def _callee(pattern_old: str) -> str:
    """The rule's surface constant: the last word token before
    the first '(' — or '<', whichever opens first — in
    pattern_old (mine_patterns' head rule — the migrated API's
    callee; a generic's angle bracket opens its parameter list
    exactly as '(' opens the arguments). $vN variable markers
    are NOT callees: a pattern that is entirely a variable has
    no literal surface, links freely, and records an empty
    entity (the battery's freeform leg caught the marker
    counting as one)."""
    head = ""
    for token in re.findall(r"\W+|\w+", pattern_old):
        if re.match(r"\w", token) \
                and not re.fullmatch(r"v\d+", token):
            head = token
        # RR17-35: without the '<' leg the walk descended past the
        # type parameter into the argument names — the head became
        # 'ptr' for convert<Widget>(ptr) (and breaking at '(' in
        # token alone still returns 'Widget': the head must freeze
        # at the last word before the FIRST opener, whichever it is)
        if "(" in token or "<" in token:
            break
    return head


def refine_guard(rule: CandidateRule,
                 counterexample: Counterexample, *,
                 condition: str) -> CandidateRule:
    """The miner's refinement input: one counterexample
    constrains one rule. The LINKAGE discipline holds (the
    witness must name the rule's callee — an unrelated
    witness is refused, not smeared onto the rule); the
    refinement is idempotent by counterexample id (the same
    witness twice is one entry); the guard only GROWS. Returns
    the refined rule (the SAME object when the refinement is
    already present)."""
    if not isinstance(rule, CandidateRule):
        raise ValueError(
            "refine_guard refines CandidateRules, got "
            f"{type(rule).__name__}")
    if not isinstance(counterexample, Counterexample):
        raise ValueError(
            "the guard is refined by Counterexamples, got "
            f"{type(counterexample).__name__}")
    if not isinstance(condition, str) or not condition.strip():
        raise ValueError(
            "a refinement must STATE its condition — 'only "
            "when default=false'; an empty condition is no "
            "refinement")
    callee = _callee(rule.pattern_old)
    entities = set(counterexample.involved_entities)
    # RR24-69: the linkage demands POSITIVE entity proof — an
    # ANONYMOUS witness (involved_entities == ()) slipped the
    # falsy guard and was stamped onto the rule's callee
    # (entity laundering of exactly the kind the discipline
    # exists to prevent: a generic timeout counterexample
    # constraining a specific API's rule).
    if callee and (not entities or callee not in entities):
        raise ValueError(
            f"the counterexample "
            f"{counterexample.counterexample_id} does not "
            f"name this rule's surface {callee!r} (its "
            f"entities: {sorted(entities)}) — an unrelated "
            f"witness does not constrain the rule")
    if any(entry.get("counterexample_id")
            == counterexample.counterexample_id
            for entry in rule.guard):
        return rule               # idempotent (the P73 law)
    entry = GuardRefinement(
        counterexample_id=counterexample.counterexample_id,
        probe_id=counterexample.probe.probe_id,
        input_fingerprint=counterexample.probe.input_fingerprint,
        classification=counterexample.classification.value,
        condition=condition,
        entity=callee)
    import dataclasses
    return dataclasses.replace(
        rule, guard=tuple(rule.guard) + (entry.to_dict(),))


def guard_witnesses(rule) -> tuple:
    """The enforcement contract: the counterexample ids a
    guarded rule carries — applying the rule triggers SA11's
    rerun of exactly those witnesses before the repair
    counts. Works for CandidateRule and RegistryEntry alike
    (both carry the guard tuple)."""
    guard = getattr(rule, "guard", ())
    # RR35-30: refuse-don't-drop — RR25-10's doctrine at the LOAD
    # seat (mining.from_dict copies guard items RAW): an entry that
    # fails the shape check REFUSES here, never silently drops out
    # of the witness set (a weakened guard lets the rule apply
    # WITHOUT its counterexample check — the exact outcome the
    # doctrine's comment names as what the refusal prevents).
    for entry in guard:
        if not (isinstance(entry, dict)
                and isinstance(entry.get("counterexample_id"), str)):
            raise ValueError(
                f"guard entry {entry!r} is malformed — its "
                f"counterexample_id is missing or non-string; the "
                f"guarded rule must not execute without its guard")
    return tuple(entry["counterexample_id"] for entry in guard)
