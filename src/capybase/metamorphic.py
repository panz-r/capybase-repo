"""M9 / SA13 (S29-313f, M9-N): METAMORPHIC OBLIGATIONS —
relations between executions, represented SEPARATELY from exact
behavior, catching regressions when no branch provides a
precise oracle (sort preserves length; decode(encode(x)) == x;
the renamed API preserves behavior; the new optional default
preserves old calls).

THE ENCODING (honest and narrow): every registration example
is expressible as EQUALITY of two probe observations WITHIN one
version, with the COMMAND PAIR carrying the semantics — the
producer writes primary vs follow-up argv whose equality IS the
property (rename: the new name vs the alias; the optional
default: with vs without; the round trip: repr(x) vs
repr(decode(encode(x))); sort-length: len(input list) vs
len(output)). The relation family v1 is EQUAL; the IR never
guesses a property it cannot check.

THE STATUS VOCABULARY (the honest untestable rule): a relation
is HELD on a version when both sides ran as real behavior and
their normalized observations are equal; ABSENT when either
side is UNKNOWN, or the sides disagree about error-ness (one
errors, one succeeds — the surface exists on only one side),
or both error (two identical failures are not evidence the
property holds); FAILED when both sides ran as behavior and
differ.

THE CONSERVATIVE MINING DISCIPLINE: the relation is an
OBLIGATION only if it HELD on at least one anchor (S/R/T) and
FAILED on none — a FAILED anchor means the relation was
wrongly mined (a MINING ERROR, recorded, never an obligation).
A candidate VIOLATES only when it EXECUTED both sides and they
differ: an ABSENT candidate (it lost the surface, or the probe
went UNKNOWN) makes NO claim — the honest no-guess, because a
deliberate removal is the branch's own intent.

Represented separately: the verdict is its own IR — never a
BehaviorClass, never a Counterexample classification. On the
M9-T authority ladder this is METAMORPHIC_EVIDENCE, below
test evidence, above nothing until executed.
"""

from __future__ import annotations

import hashlib
import posixpath
from dataclasses import dataclass
from enum import Enum

from capybase.semantic_assurance import (
    BehaviorVersion,
    ResultKind,
    run_behavior_probe,
)

#: where a relation may be mined from (the registration's
#: conservative list, closed)
SOURCES = ("test", "assertion", "branch_example", "api_evolution",
           "structural_contract")

#: the result kinds that count as a real behavior (not an
#: error, not the unknown sentinel, and NOT a timeout — RR15-51: a
#: timed-out probe observes nothing; two empty observations are two
#: identical NON-observations, and 'two identical failures are not
#: evidence — all read ABSENT' is this module's own law. With TIMEOUT
#: counted as behavior, two hangs compared ''=='' and manufactured a
#: binding HELD obligation that flagged every HEALTHY candidate as a
#: violation.)
_BEHAVIOR_KINDS = frozenset({
    ResultKind.VALUE, ResultKind.OUTPUT, ResultKind.STATE_DELTA,
})
_ERROR_KINDS = frozenset({
    ResultKind.EXCEPTION, ResultKind.EXIT_STATUS,
})


class RelationFamily(Enum):
    """How the follow-up observation must relate to the
    primary. v1: equality of the normalized observations (every
    registration example is expressible; the producer's command
    pair carries the semantics)."""

    EQUAL = "equal"


def _require_str(value, what: str) -> str:
    if not isinstance(value, str):
        raise ValueError(
            f"metamorphic {what} must be a string, got "
            f"{type(value).__name__}: {value!r}")
    return value


def _require_str_tuple(value, what: str) -> tuple:
    if not isinstance(value, (list, tuple)):
        raise ValueError(
            f"metamorphic {what} must be a list of strings, got "
            f"{type(value).__name__}")
    return tuple(_require_str(item, f"{what} entry")
                 for item in value)


@dataclass(frozen=True)
class MetamorphicRelation:
    """One relation as DATA: the primary and follow-up argv
    (their equality within a version IS the property), where it
    was mined from, and the entity it targets. Probes are data;
    execution is the executor's."""

    primary: tuple                  # argv
    followup: tuple                 # argv
    family: RelationFamily = RelationFamily.EQUAL
    source: str = ""                # the SOURCES vocabulary
    entity: str = ""
    cwd_rel: str = ""
    note: str = ""
    relation_id: str = ""           # content-derived when empty

    def __post_init__(self) -> None:
        primary = _require_str_tuple(self.primary, "primary")
        followup = _require_str_tuple(self.followup, "followup")
        object.__setattr__(self, "primary", primary)
        object.__setattr__(self, "followup", followup)
        # RR26-10: the tautology guard compares the EFFECTIVE
        # commands — ('echo','x','') and ('echo','x') execute
        # identically, passed the raw equality, and manufactured a
        # relation that can never fail (artificial assurance)
        clean_primary = tuple(
            x.strip() for x in primary if x.strip())
        clean_followup = tuple(
            x.strip() for x in followup if x.strip())
        # RR26-10: cwd_rel NORMALIZES — './dir' and 'dir/' hashed
        # as two identities for one directory and fragmented the
        # relation cache (normpath('') is '.', so empty stays '')
        norm_cwd = (posixpath.normpath(self.cwd_rel.strip())
                    if self.cwd_rel.strip() else "")
        object.__setattr__(self, "cwd_rel", norm_cwd)
        for what, value in (("source", self.source),
                            ("entity", self.entity),
                            ("cwd_rel", self.cwd_rel),
                            ("note", self.note),
                            ("relation_id", self.relation_id)):
            _require_str(value, what)
        if not primary or not followup:
            raise ValueError(
                "a metamorphic relation requires both a primary "
                "and a follow-up command")
        if clean_primary == clean_followup:
            raise ValueError(
                "the primary and the follow-up are the same "
                "command — a relation that compares a command "
                "to itself asserts nothing and can never fail "
                "(a tautology masquerading as an obligation)")
        if not isinstance(self.family, RelationFamily):
            raise ValueError(
                f"metamorphic family must be a RelationFamily, "
                f"got {type(self.family).__name__}")
        if self.source and self.source not in SOURCES:
            raise ValueError(
                f"metamorphic source {self.source!r} is outside "
                f"the conservative vocabulary {SOURCES}")
        if not self.relation_id:
            # RR19-10: the outer frame uses \x1f against the inner
            # \x00 — the old all-NUL join collapsed to one flat
            # sequence, and shifting args between primary and
            # followup preserved it (('cmd1','arg1')/('cmd2','arg2')
            # == ('cmd1','arg1','cmd2')/('arg2',) — the report's
            # exact mr-991571ce8f58b623); and cwd_rel was omitted
            # entirely, colliding same-command relations in
            # different directories.
            object.__setattr__(
                self, "relation_id",
                "mr-" + hashlib.sha256(
                    "\x1f".join((
                        "\x00".join(primary),
                        "\x00".join(followup),
                        self.family.value,
                        norm_cwd))
                    .encode("utf-8")).hexdigest()[:16])

    def to_dict(self) -> dict:
        return {
            "relation_id": self.relation_id,
            "primary": list(self.primary),
            "followup": list(self.followup),
            "family": self.family.value,
            "source": self.source,
            "entity": self.entity,
            "cwd_rel": self.cwd_rel,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "MetamorphicRelation":
        if not isinstance(d, dict):
            raise ValueError(
                f"metamorphic relation must be a dict, got "
                f"{type(d).__name__}")
        for required in ("primary", "followup"):
            if required not in d:
                raise ValueError(
                    f"metamorphic relation is missing the "
                    f"required field {required!r} — a truncated "
                    f"entry is garbled, not defaulted")
        try:
            family = RelationFamily(d.get("family", "equal"))
        except ValueError:
            raise ValueError(
                f"metamorphic family {d.get('family')!r} is not "
                f"a RelationFamily value")
        return cls(
            primary=_require_str_tuple(d["primary"], "primary"),
            followup=_require_str_tuple(d["followup"],
                                        "followup"),
            family=family,
            source=_require_str(d.get("source", ""), "source"),
            entity=_require_str(d.get("entity", ""), "entity"),
            cwd_rel=_require_str(d.get("cwd_rel", ""), "cwd_rel"),
            note=_require_str(d.get("note", ""), "note"),
            relation_id=_require_str(
                d.get("relation_id", ""), "relation_id"),
        )

    #: the class is ABOUT relations, not a pytest test
    __test__ = False


#: one version's status for a relation
HELD = "held"
ABSENT = "absent"
FAILED = "failed"


def relation_status(primary_obs, followup_obs) -> str:
    """The honest untestable rule, as a pure function of the two
    observations: UNKNOWN on either side, a one-sided error
    (the surface exists on only one side), or two errors (two
    identical failures are not evidence) all read ABSENT; both
    sides as real behavior read HELD when the normalized
    observations are equal and FAILED when they differ."""
    p_kind = primary_obs.result_kind
    f_kind = followup_obs.result_kind
    if ResultKind.UNKNOWN in (p_kind, f_kind):
        return ABSENT
    p_real = p_kind in _BEHAVIOR_KINDS
    f_real = f_kind in _BEHAVIOR_KINDS
    if p_real != f_real:
        return ABSENT          # one side errored, one behaved
    if not p_real:
        return ABSENT          # both errored: not evidence
    return HELD if primary_obs.normalized_observation == \
        followup_obs.normalized_observation else FAILED


@dataclass(frozen=True)
class MetamorphicVerdict:
    """The relation's evaluation across the versions — its own
    IR, never a BehaviorClass. ``statuses`` maps the version
    names to held/absent/failed; ``mining_error`` names a
    relation that FAILED on an anchor (wrongly mined — never an
    obligation); the candidate violates only when the relation
    is an obligation AND the candidate EXECUTED both sides and
    they differed (an absent candidate makes no claim)."""

    relation_id: str
    statuses: dict               # version value -> status
    mining_error: bool
    is_obligation: bool
    candidate_status: str = ""   # "" when no candidate was given
    violation: bool = False
    evidence: tuple = ()         # (version, primary_norm,
    #                            #  followup_norm) triples

    def to_dict(self) -> dict:
        return {
            "relation_id": self.relation_id,
            "statuses": dict(self.statuses),
            "mining_error": self.mining_error,
            "is_obligation": self.is_obligation,
            "candidate_status": self.candidate_status,
            "violation": self.violation,
            "evidence": [
                {"version": v, "primary": p, "followup": f}
                for v, p, f in self.evidence],
        }


def evaluate_relation(git, relation: MetamorphicRelation, *,
                      versions: dict,
                      timeout: float = 60.0) -> MetamorphicVerdict:
    """Run the relation's command pair across the given versions
    (S and T required — the scratch borrows the ODB; R and the
    candidate optional) and judge conservatively: an obligation
    only when HELD on an anchor and FAILED on none; a violation
    only when the obligation is real and the candidate's sides
    EXECUTED and differed. The two commands run as two probe
    sessions, each covering every version."""
    anchors = [BehaviorVersion.SOURCE, BehaviorVersion.TARGET]
    if BehaviorVersion.SOURCE not in versions \
            or BehaviorVersion.TARGET not in versions:
        raise ValueError(
            "evaluate_relation needs the source and target "
            "anchors")
    for version in versions:
        if not isinstance(version, BehaviorVersion):
            raise ValueError(
                f"versions must be keyed by BehaviorVersion, got "
                f"{type(version).__name__}")
    primary_obs = run_behavior_probe(
        git, probe_id=f"{relation.relation_id}#primary",
        command=list(relation.primary), versions=versions,
        timeout=timeout, cwd_rel=relation.cwd_rel)
    followup_obs = run_behavior_probe(
        git, probe_id=f"{relation.relation_id}#followup",
        command=list(relation.followup), versions=versions,
        timeout=timeout, cwd_rel=relation.cwd_rel)

    statuses: dict = {}
    for version in versions:
        # RR26-10: a version the runner never materialized reads
        # ABSENT — the honest no-claim, never a KeyError out of
        # the evaluator
        if version not in primary_obs \
                or version not in followup_obs:
            statuses[version.value] = ABSENT
            continue
        statuses[version.value] = relation_status(
            primary_obs[version], followup_obs[version])
    anchor_statuses = [statuses[v.value] for v in anchors]
    if BehaviorVersion.REPLAY in versions:
        anchor_statuses.append(statuses[
            BehaviorVersion.REPLAY.value])
    mining_error = any(s == FAILED for s in anchor_statuses)
    is_obligation = (not mining_error
                     and any(s == HELD for s in anchor_statuses))
    candidate_status = ""
    if BehaviorVersion.CANDIDATE in versions:
        candidate_status = statuses[
            BehaviorVersion.CANDIDATE.value]
    violation = bool(is_obligation
                     and candidate_status == FAILED)
    evidence = tuple(
        (version.value,
         (primary_obs[version].normalized_observation
          if version in primary_obs else ""),
         (followup_obs[version].normalized_observation
          if version in followup_obs else ""))
        for version in versions)
    return MetamorphicVerdict(
        relation_id=relation.relation_id,
        statuses=statuses,
        mining_error=mining_error,
        is_obligation=is_obligation,
        candidate_status=candidate_status,
        violation=violation,
        evidence=evidence)
