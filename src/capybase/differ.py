"""M9 / SA9 (S29-313f, M9-G): DIFFERENTIAL/PROPERTY FUZZING —
the same input stream against S/R/T/C with one objective: FIND
RELATIONSHIP CHANGES. Focused, not coverage-driven — the stream
is SA8's ranked probes, taken top-K; nothing is explored for
coverage's own sake.

THE RELATIONSHIP ORACLE — the three loss shapes (the
registration's, verbatim), which are SA2's classification table
read through the differ's vocabulary:
  REPLAY_BEHAVIOR_LOST   S==T != R and C != R — the replayed
                         branch's contribution vanished
  TARGET_BEHAVIOR_LOST   S==R != T and C != T — the evolved
                         target's contribution vanished
  AGREED_BEHAVIOR_LOST   R==T and C differs — BOTH histories
                         agree and the candidate broke it (the
                         strongest regression)
plus the fourth honest shape SA2 already owns:
  UNCHANGED_BEHAVIOR_LOST  S==R==T and C differs — no branch
                         introduced anything; the candidate
                         changed an unchanged behavior on its
                         own
Preserved expectations answer PRESERVED; the interaction class
and UNKNOWN answer NOT_RELATABLE (the witness rides SA2's
semantic residual — the differ never guesses).

ANY RELATIONSHIP CHANGE => A COUNTEREXAMPLE CANDIDATE: the
driver builds the SA6 artifact for each loss (via SA3's
obligation and the probe ref validated against the run), with
minimal_input defaulting to the probe's own command — SA7's
minimizer shrinks it from there, and SA11's loop reruns the
exact witness first.

THE STREAM DRIVER runs SA1's executor per probe — the same
four versions for every input, session-ODB scratch, teardown
always discarding. THE BUDGET: top_k probes, the ranked order
the caller provides (SA8's rank_probes output — the
information-gain ordering decides what the budget buys).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from capybase.counterexample import (
    Counterexample,
    counterexample_from,
    probe_ref_from,
)
from capybase.semantic_assurance import (
    BehaviorClass,
    BehaviorClassification,
    BehaviorVersion,
    behavioral_obligation_from,
    classify_behavior,
    run_behavior_probe,
)


class LossShape(Enum):
    """The relationship-change vocabulary: the three loss shapes
    the registration names, the fourth SA2 owns, and the two
    non-verdicts (preserved / not relatable)."""

    REPLAY_BEHAVIOR_LOST = "replay_behavior_lost"
    TARGET_BEHAVIOR_LOST = "target_behavior_lost"
    AGREED_BEHAVIOR_LOST = "agreed_behavior_lost"
    UNCHANGED_BEHAVIOR_LOST = "unchanged_behavior_lost"
    PRESERVED = "preserved"
    NOT_RELATABLE = "not_relatable"


#: the expectation classes that name a loss when violated
_LOSS_FOR_CLASS = {
    BehaviorClass.REPLAY_ONLY: LossShape.REPLAY_BEHAVIOR_LOST,
    BehaviorClass.TARGET_ONLY: LossShape.TARGET_BEHAVIOR_LOST,
    BehaviorClass.BOTH_AGREE: LossShape.AGREED_BEHAVIOR_LOST,
    BehaviorClass.NO_BEHAVIOR: LossShape.UNCHANGED_BEHAVIOR_LOST,
}

#: the shapes that produce a counterexample candidate
_LOSS_SHAPES = frozenset({
    LossShape.REPLAY_BEHAVIOR_LOST,
    LossShape.TARGET_BEHAVIOR_LOST,
    LossShape.AGREED_BEHAVIOR_LOST,
    LossShape.UNCHANGED_BEHAVIOR_LOST,
})


@dataclass(frozen=True)
class DifferentialVerdict:
    """One input's relationship verdict: the loss shape plus the
    FULL SA2 classification (the witness rides in it — the
    differ names, the table explains)."""

    shape: LossShape
    classification: BehaviorClassification


def diff_observations(s_obs, r_obs, t_obs,
                      c_obs) -> DifferentialVerdict:
    """The oracle: classify (SA2's table — identity-validated,
    UNKNOWN-poisoned, interaction-recorded) and name the loss
    shape. A pure function of the four observations."""
    cls = classify_behavior(s_obs, r_obs, t_obs, c_obs)
    if cls.classification in (BehaviorClass.INTERACTION,
                              BehaviorClass.UNKNOWN):
        shape = LossShape.NOT_RELATABLE
    elif cls.candidate_preserved is False:
        shape = _LOSS_FOR_CLASS[cls.classification]
    else:
        # preserved, or no verdict derivable — nothing was lost
        shape = LossShape.PRESERVED
    return DifferentialVerdict(shape=shape, classification=cls)


@dataclass(frozen=True)
class DifferentialRecord:
    """One probe's row in the report: the shape, the class, and
    the candidate id when a loss fired (empty otherwise)."""

    probe_id: str
    shape: str                     # LossShape value
    classification: str            # BehaviorClass value
    candidate_id: str = ""
    #: per-version SA1 result kinds ({"source": "output", ...})
    #: — THE JOURNALED OBSERVATION DETAIL (S29-350): the four-
    #: version objects live in the discarded scratch ODB, so
    #: the record (and the journal it rides) is the ONLY
    #: survivor; kinds distinguish "the test RAN" from "the
    #: test errored uniformly" where the shape alone cannot
    kinds: dict = field(default_factory=dict)
    #: per-version exception CLASS names ("" when the
    #: observation raised nothing) — S29-352, the kinds'
    #: second half: an ImportError (the environment limit)
    #: versus an AssertionError (real behavioral evidence) is
    #: the distinction the corpus's zero-witness rate needs,
    #: and it dies with the scratch unless journaled
    exc: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "probe_id": self.probe_id,
            "shape": self.shape,
            "classification": self.classification,
            "candidate_id": self.candidate_id,
            "kinds": dict(self.kinds),
            "exc": dict(self.exc),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "DifferentialRecord":
        if not isinstance(d, dict):
            raise ValueError(
                f"differential record must be a dict, got "
                f"{type(d).__name__}")
        # required fields are PRESENCE-checked — a truncated row
        # is garbled, not a KeyError waiting for the caller
        for field in ("probe_id", "shape", "classification"):
            if field not in d:
                raise ValueError(
                    f"differential record is missing the "
                    f"required field {field!r} — a truncated "
                    f"entry is garbled, not defaulted")
        for field in ("probe_id", "shape", "classification",
                      "candidate_id"):
            if not isinstance(d.get(field, ""), str):
                raise ValueError(
                    f"differential record {field} must be a "
                    f"string, got "
                    f"{type(d.get(field)).__name__}")
        # the vocabulary is closed — a garbled shape/class is
        # rejected, not carried
        try:
            LossShape(d["shape"])
        except ValueError:
            raise ValueError(
                f"differential record shape {d['shape']!r} is "
                f"not a LossShape value")
        try:
            BehaviorClass(d["classification"])
        except (KeyError, ValueError):
            raise ValueError(
                f"differential record classification "
                f"{d['classification']!r} is not a "
                f"BehaviorClass value")
        # the kinds ride TOLERANTLY (a pre-S29-350 record has
        # none — an empty dict, never garbled): the values must
        # be strings when present
        kinds_raw = d.get("kinds") or {}
        if not isinstance(kinds_raw, dict):
            raise ValueError(
                f"differential record kinds must be a dict, "
                f"got {type(kinds_raw).__name__}")
        kinds = {}
        for version, kind in kinds_raw.items():
            if not isinstance(kind, str):
                raise ValueError(
                    f"differential record kinds[{version!r}] "
                    f"must be a string, got "
                    f"{type(kind).__name__}")
            kinds[str(version)] = kind
        # the exception classes ride TOLERANTLY beside the
        # kinds (a pre-S29-352 record has none): string values
        # or never garbled
        exc_raw = d.get("exc") or {}
        if not isinstance(exc_raw, dict):
            raise ValueError(
                f"differential record exc must be a dict, got "
                f"{type(exc_raw).__name__}")
        exc = {}
        for version, cls_name in exc_raw.items():
            if not isinstance(cls_name, str):
                raise ValueError(
                    f"differential record exc[{version!r}] must "
                    f"be a string, got "
                    f"{type(cls_name).__name__}")
            exc[str(version)] = cls_name
        return cls(probe_id=d["probe_id"], shape=d["shape"],
                   classification=d["classification"],
                   candidate_id=d.get("candidate_id", ""),
                   kinds=kinds, exc=exc)


@dataclass(frozen=True)
class DifferentialReport:
    """The stream's outcome: one record per probe run, the
    counterexample candidates the losses produced, and the
    per-shape counts (derived — never stored beside the records
    they summarize)."""

    records: tuple = ()            # DifferentialRecord
    candidates: tuple = ()         # Counterexample

    @property
    def counts(self) -> dict:
        out: dict = {}
        for record in self.records:
            out[record.shape] = out.get(record.shape, 0) + 1
        return out

    def to_dict(self) -> dict:
        return {
            "records": [r.to_dict() for r in self.records],
            "candidates": [c.to_dict() for c in self.candidates],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "DifferentialReport":
        if not isinstance(d, dict):
            raise ValueError(
                f"differential report must be a dict, got "
                f"{type(d).__name__}")
        records_raw = d.get("records", [])
        candidates_raw = d.get("candidates", [])
        if not isinstance(records_raw, list) \
                or not isinstance(candidates_raw, list):
            raise ValueError(
                "differential report records/candidates must be "
                "lists")
        return cls(
            records=tuple(DifferentialRecord.from_dict(x)
                          for x in records_raw),
            candidates=tuple(Counterexample.from_dict(x)
                             for x in candidates_raw))


def differential_run(git, probes, *, versions: dict,
                     top_k: int = 8,
                     timeout: float = 60.0) -> DifferentialReport:
    """Run the input stream against S/R/T/C and collect the
    relationship changes: SA8's ranked probes in order, the
    first ``top_k`` of them (focused, not coverage-driven — the
    ranking decided what the budget buys), each through SA1's
    executor (session-ODB scratch, teardown always discarding).
    Every loss shape builds an SA6 counterexample candidate via
    SA3's obligation and a probe ref validated against the run;
    minimal_input defaults to the probe's own command (SA7
    shrinks from there). Raises when the versions do not carry
    all four anchors — a differential run without C is
    meaningless, and one without S or T cannot even borrow the
    ODB."""
    for anchor in BehaviorVersion:
        if anchor not in versions:
            raise ValueError(
                f"a differential run needs all four version "
                f"anchors; missing {anchor.value}")
    # RR19-12: dedup FIRST, cap AFTER — the old slice-then-dedup
    # starved the budget whenever duplicates sat inside the first
    # top_k of the ranked stream (8 slots carrying [A,A,B,B,...]
    # ran 4 probes while distinct candidates waited behind them).
    # The cap check runs BEFORE the append: top_k <= 0 buys NOTHING
    # (the old slice's [:0] law), never one probe — the check placed
    # after the append let the first distinct probe through (review
    # catch on the round's own fix).
    cap = max(0, top_k)
    seen_ids: set = set()
    deduped = []
    for spec in probes:
        if len(deduped) >= cap:
            break
        # RR24-49 (the adjudicate loop's twin, same law): an
        # unkeyed probe (probe_id None) dedups only against ITSELF
        # — the None sentinel collapsed every later unkeyed probe.
        _key = spec.probe_id if spec.probe_id else id(spec)
        if _key not in seen_ids:
            seen_ids.add(_key)
            deduped.append(spec)
    stream = deduped

    records: list = []
    candidates: list = []
    for spec in stream:
        observations = run_behavior_probe(
            git, probe_id=spec.probe_id,
            command=list(spec.command), versions=versions,
            timeout=timeout, cwd_rel=spec.cwd_rel)
        s = observations[BehaviorVersion.SOURCE]
        r = observations[BehaviorVersion.REPLAY]
        t = observations[BehaviorVersion.TARGET]
        c = observations[BehaviorVersion.CANDIDATE]
        verdict = diff_observations(s, r, t, c)
        candidate_id = ""
        if verdict.shape in _LOSS_SHAPES:
            obligation = behavioral_obligation_from(
                verdict.classification)
            probe = probe_ref_from(
                list(spec.command), (s, r, t, c),
                cwd_rel=spec.cwd_rel)
            # an EMPTY focus names nothing — no entities, so the
            # candidate's diagnostic falls back to the probe id
            # instead of carrying a falsy '' symbol
            entities = (spec.focus,) if spec.focus else ()
            candidate = counterexample_from(
                verdict.classification, obligation, probe=probe,
                involved_entities=entities)
            if candidate is not None:
                candidates.append(candidate)
                candidate_id = candidate.counterexample_id
        records.append(DifferentialRecord(
            probe_id=spec.probe_id,
            shape=verdict.shape.value,
            classification=verdict.classification
            .classification.value,
            candidate_id=candidate_id,
            # RR19-12: the field's own type is dict | None —
            # the live classifier always fills it, but a
            # deserialized or future-constructed classification
            # may carry None; kinds is telemetry, never a crash.
            kinds=dict((verdict.classification.witness or {})
                       .get("result_kinds", {})),
            exc={v.value: (o.raw_observation.exception_class
                           or "")
                 for v, o in observations.items()}))
    return DifferentialReport(records=tuple(records),
                              candidates=tuple(candidates))
