"""M9 / SA15 (S29-313f, M9-R): THE DETERMINISM PROFILE —
unstable probes run MULTIPLE times before any semantic
authority; v1: unstable -> UNKNOWN (the causal flaky-gate
doctrine, P22's, carried over to the semantic side).

THE PROFILES (the registration's four, verbatim):
  DETERMINISTIC  every repeat produced the identical raw
                 behavior — the strongest authority
  NORMALIZABLE   the raws differ (surface noise: serialized
                 results, state deltas — the fields OUTSIDE
                 SA1's stable digest) but the normalized
                 observations agree — the normalized form is
                 the authority
  VARIABLE       the NORMALIZED observations differ across
                 repeats — flaky; never authority
  UNUSABLE       any repeat answered UNKNOWN (infra, the
                 command never ran) — no observation happened

THE V1 FLAKY GATE: VARIABLE and UNUSABLE observations are
REPLACED by an UNKNOWN observation (kind unknown, normalized
'unstable-probe::<profile>', the last raw riding as evidence)
— a drop-in for SA2's table, whose UNKNOWN-poison rule then
refuses authority to the whole classification. The gate rides
the existing poison rule instead of duplicating it: one
doctrine, one implementation.

THE REPEAT RUNNER: profile_probe runs SA1's executor
``repeats`` times (each pass covers every version; the scratch
discards between passes) and classifies per version. A single
repeat verifies nothing — repeats >= 2 is required at the
door (a DETERMINISTIC verdict from one run is an overclaim).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from capybase.semantic_assurance import (
    BehaviorObservation,
    BehaviorVector,
    BehaviorVersion,
    ResultKind,
    run_behavior_probe,
)


class DeterminismProfile(Enum):
    """The four profiles (the registration's, verbatim)."""

    DETERMINISTIC = "deterministic"
    NORMALIZABLE = "normalizable"
    VARIABLE = "variable"
    UNUSABLE = "unusable"


#: the profiles that must never carry semantic authority
_UNSTABLE = frozenset({DeterminismProfile.VARIABLE,
                       DeterminismProfile.UNUSABLE})


def classify_determinism(observations: list) \
        -> DeterminismProfile:
    """The pure profile table over one version's repeated
    observations: any UNKNOWN -> UNUSABLE; all normalized
    equal (raws identical -> DETERMINISTIC, raws differing in
    the non-digest fields -> NORMALIZABLE); normalized
    differing -> VARIABLE. The observations must belong to ONE
    probe's ONE version — a mix would profile garbage as
    confidence (SA2's identity doctrine, mirrored)."""
    observations = list(observations)
    if not observations:
        raise ValueError(
            "a determinism profile needs at least one "
            "observation")
    identities = {(o.probe_id, o.version, o.input_fingerprint,
                   o.environment_fingerprint)
                  for o in observations}
    if len(identities) != 1:
        raise ValueError(
            "classify_determinism requires the repeats of ONE "
            "probe's ONE version (probe_id, version, and the "
            f"fingerprints must all agree); got "
            f"{len(identities)} distinct identities")
    # RR25-36: a probe that timed out on EVERY repeat never
    # completed at all — "the same timeout" is not determinism,
    # it is the absence of an observation; certifying it
    # DETERMINISTIC handed the strongest authority to a probe
    # that never answered
    if any(o.result_kind in (ResultKind.UNKNOWN,
                             ResultKind.TIMEOUT)
           for o in observations):
        return DeterminismProfile.UNUSABLE
    normalized = {o.normalized_observation
                  for o in observations}
    if len(normalized) > 1:
        return DeterminismProfile.VARIABLE
    if all(o.raw_observation == observations[0].raw_observation
           for o in observations):
        return DeterminismProfile.DETERMINISTIC
    return DeterminismProfile.NORMALIZABLE


@dataclass(frozen=True)
class ProfiledObservation:
    """One version's profiled behavior: the AUTHORITATIVE
    observation (the first run's, when the profile is stable)
    or the UNKNOWN replacement (unstable — the flaky gate),
    plus the profile and the repeat evidence."""

    observation: BehaviorObservation
    profile: DeterminismProfile
    repeats: int
    distinct_normalized: int

    def to_dict(self) -> dict:
        return {
            "observation": self.observation.to_dict(),
            "profile": self.profile.value,
            "repeats": self.repeats,
            "distinct_normalized": self.distinct_normalized,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "ProfiledObservation":
        if not isinstance(d, dict):
            raise ValueError(
                f"profiled observation must be a dict, got "
                f"{type(d).__name__}")
        raw_profile = d.get("profile")
        try:
            profile = DeterminismProfile(raw_profile)
        except (TypeError, ValueError):
            raise ValueError(
                f"profiled observation profile {raw_profile!r} "
                f"is not a DeterminismProfile value")
        repeats = d.get("repeats")
        distinct = d.get("distinct_normalized")
        if isinstance(repeats, bool) \
                or not isinstance(repeats, int):
            raise ValueError(
                "profiled observation repeats must be an "
                f"integer, got {type(repeats).__name__}")
        if isinstance(distinct, bool) \
                or not isinstance(distinct, int):
            raise ValueError(
                "profiled observation distinct_normalized must "
                f"be an integer, got "
                f"{type(distinct).__name__}")
        observation = d.get("observation")
        if not isinstance(observation, dict):
            raise ValueError(
                "profiled observation requires an observation "
                "dict (SA1's to_dict form)")
        # the observation's identity set is REQUIRED — a
        # truncated dict must not silently fabricate a full
        # UNKNOWN candidate observation (the standing
        # garbled-not-defaulted lesson)
        for required in ("probe_id", "version", "result_kind",
                         "normalized_observation",
                         "input_fingerprint",
                         "environment_fingerprint"):
            if required not in observation:
                raise ValueError(
                    f"profiled observation's observation dict "
                    f"is missing {required!r} — a truncated "
                    f"entry is garbled, not defaulted")
        # RR25-36: "raw": null is a garbled entry, never a crash
        raw = observation.get("raw")
        raw = raw if isinstance(raw, dict) else {}
        vector = BehaviorVector(
            exit_code=raw.get("exit_code", 0),
            stdout=raw.get("stdout", ""),
            stderr=raw.get("stderr", ""),
            exception_class=raw.get("exception_class", ""),
            serialized_result=raw.get("serialized_result", ""),
            state_delta=raw.get("state_delta", ""))
        try:
            kind = ResultKind(
                observation.get("result_kind", "unknown"))
            version = BehaviorVersion(
                observation.get("version", "candidate"))
        except ValueError:
            raise ValueError(
                "profiled observation carries an invalid "
                "result_kind or version")
        rebuilt = BehaviorObservation(
            probe_id=observation.get("probe_id", ""),
            version=version,
            input_fingerprint=observation.get(
                "input_fingerprint", ""),
            result_kind=kind,
            normalized_observation=observation.get(
                "normalized_observation", ""),
            raw_observation=vector,
            environment_fingerprint=observation.get(
                "environment_fingerprint", ""))
        # RR25-36: the door invariants the live profiler enforces
        # (profile_probe's own law) — repeats >= 2 (a DETERMINISTIC
        # verdict from one run is an overclaim), distinct within
        # [1, repeats], and the V1 FLAKY GATE: an _UNSTABLE profile
        # (variable/unusable) rides ONLY as an UNKNOWN observation
        # (SA2's poison rule then refuses it authority) — a
        # deserialized VARIABLE-with-VALUE carried FULL authority
        if repeats < 2:
            raise ValueError(
                "profiled observation repeats must be >= 2 — "
                "a single repeat verifies nothing")
        if not 1 <= distinct <= repeats:
            raise ValueError(
                "profiled observation distinct_normalized must "
                f"be in [1, repeats]; got {distinct} of "
                f"{repeats}")
        if profile in (DeterminismProfile.VARIABLE,
                       DeterminismProfile.UNUSABLE) \
                and kind is not ResultKind.UNKNOWN:
            raise ValueError(
                "an unstable profile rides only as an UNKNOWN "
                "observation (the V1 flaky gate — a VALUE "
                "observation would carry full authority)")
        return cls(observation=rebuilt, profile=profile,
                   repeats=repeats, distinct_normalized=distinct)

    #: ABOUT observations, not a pytest test
    __test__ = False


def _unknown_replacement(last: BehaviorObservation,
                         profile: DeterminismProfile) \
        -> BehaviorObservation:
    """The flaky gate's replacement: the observation becomes
    UNKNOWN (no authority), named for the instability, with
    the last raw riding as evidence."""
    return BehaviorObservation(
        probe_id=last.probe_id,
        version=last.version,
        input_fingerprint=last.input_fingerprint,
        result_kind=ResultKind.UNKNOWN,
        normalized_observation=f"unstable-probe::"
                               f"{profile.value}",
        raw_observation=last.raw_observation,
        environment_fingerprint=last.environment_fingerprint)


def profile_probe(git, *, probe_id: str, command: list,
                  versions: dict, repeats: int = 3,
                  timeout: float = 60.0,
                  cwd_rel: str = "") -> dict:
    """Run ONE probe ``repeats`` times across the versions and
    profile each version's determinism. Stable versions keep
    their (first) observation; unstable ones get the UNKNOWN
    replacement — SA2's poison rule then refuses authority to
    any classification built on them. ``repeats >= 2`` is
    required: one run verifies nothing."""
    if isinstance(repeats, bool) or not isinstance(repeats, int) \
            or repeats < 2:
        raise ValueError(
            f"repeats must be an integer >= 2 (one run "
            f"verifies nothing), got {repeats!r}")
    for version in versions:
        if not isinstance(version, BehaviorVersion):
            raise ValueError(
                "versions must be keyed by BehaviorVersion, got "
                f"{type(version).__name__}")
    passes: list = []
    for index in range(repeats):
        observations = run_behavior_probe(
            git, probe_id=probe_id, command=list(command),
            versions=versions, timeout=timeout,
            cwd_rel=cwd_rel)
        passes.append(observations)
    out: dict = {}
    for version in versions:
        # RR18-62: run_behavior_probe SKIPS falsy version values (a
        # caller's optional/absent state, e.g. a cherry-pick with no
        # replay tree) — the observations carry no such key, and the
        # direct index raised KeyError through the profiler. Mirror
        # the producer's own skip: no oid, no profile.
        if not versions.get(version):
            continue
        runs = [p[version] for p in passes]
        profile = classify_determinism(runs)
        distinct = len({r.normalized_observation for r in runs})
        if profile in _UNSTABLE:
            observation = _unknown_replacement(runs[-1],
                                               profile)
        else:
            observation = runs[0]
        out[version] = ProfiledObservation(
            observation=observation, profile=profile,
            repeats=repeats, distinct_normalized=distinct)
    return out
