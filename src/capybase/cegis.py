"""M9 / SA11 (S29-313f, M9-J) + SA12 (M9-K): THE CEGIS ORDER and
the COUNTEREXAMPLESET — the exact counterexample RERUNS FIRST,
broader validation only after; every subsequent candidate passes
ALL previously discovered witnesses, and the reintroduction is
immediately rejected.

THE DOCTRINE (the registration's, verbatim in spirit): when a
repaired candidate C2 arrives, the witness that drove the
repair reruns BEFORE anything broader — the compiler gate, the
test suite, the structural verifiers. A candidate that fails
its own witness is rejected in one probe run, not after a full
validation pass; a candidate that passes it moves on to SA12's
CounterexampleSet (every candidate passes ALL previously
discovered witnesses) and the broader gates. C0 fails x1, C1
fixes x1 but fails x2, C2 reintroduces x1 => immediately
rejected.

WHAT 'FIXED' MEANS (honest and narrow): the fresh four-version
run of the witness's reproducer (the counterexample's
minimal_input command — SA7 may have shrunk it; the shrink
invariant guarantees it reproduces the same violation)
classifies, and C2 PRESERVES the derived expectation. S/R/T are
the same anchors, so the class cannot legitimately change — a
class flip means the rerun is unstable (a flaky probe or
changed anchors), and an unstable rerun is NOT a fix: passed is
False with the flip named. UNKNOWN flips likewise — no
authority, no claim.

THE GATE: cegis_gate reruns the witnesses IN THE ORDER GIVEN
(the exact counterexample first — the caller's order is the
registration's order) and SHORT-CIRCUITS on the first failure:
every witness after a failing one is not run, because the
candidate is already rejected. Duplicate witness ids in the
gate are a producer bug and raise (one id, one witness — the
same lesson SA9's stream and SA10's portfolio taught).
"""

from __future__ import annotations

import math

from dataclasses import dataclass

from capybase.counterexample import Counterexample
from capybase.semantic_assurance import _input_fingerprint
from capybase.semantic_assurance import (
    BehaviorClass,
    BehaviorVersion,
    classify_behavior,
    run_behavior_probe,
)


@dataclass(frozen=True)
class WitnessCheck:
    """One exact witness rerun against one candidate: the
    counterexample id, whether the candidate now PRESERVES the
    expectation the witness pinned, the fresh classification,
    and the note when it does not."""

    witness_id: str
    passed: bool
    classification: str          # the fresh BehaviorClass value
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "witness_id": self.witness_id,
            "passed": self.passed,
            "classification": self.classification,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "WitnessCheck":
        if not isinstance(d, dict):
            raise ValueError(
                f"witness check must be a dict, got "
                f"{type(d).__name__}")
        for field in ("witness_id", "classification", "note"):
            if not isinstance(d.get(field, ""), str):
                raise ValueError(
                    f"witness check {field} must be a string, "
                    f"got {type(d.get(field)).__name__}")
        if not isinstance(d.get("passed"), bool):
            raise ValueError(
                "witness check passed must be a bool, got "
                f"{type(d.get('passed')).__name__}")
        try:
            BehaviorClass(d["classification"])
        except (KeyError, ValueError):
            raise ValueError(
                f"witness check classification "
                f"{d.get('classification')!r} is not a "
                f"BehaviorClass value")
        return cls(witness_id=d["witness_id"],
                   passed=d["passed"],
                   classification=d["classification"],
                   note=d.get("note", ""))


def rerun_witness(git, cx: Counterexample, *, versions: dict,
                  candidate_oid: str,
                  timeout: float = 60.0) -> WitnessCheck:
    """Rerun ONE exact witness against ONE candidate: the
    counterexample's reproducer (minimal_input's command) runs
    against the S/R/T anchors plus the candidate as C, and the
    candidate passes when the fresh classification derives the
    same expectation AND the candidate now preserves it. A class
    flip (S/R/T are the same anchors — it cannot legitimately
    change) or an UNKNOWN rerun is NOT a fix."""
    # RR27-03: the probe ref is the witness's IDENTITY — the
    # tamper-check architecture below and the rerun's probe_id both
    # dereference it. A hand-built or synthetic counterexample
    # without one cannot be bound to its reproducer at all; refuse
    # EARLY with a named error (scattered hasattr guards would only
    # move the crash to the probe_id read). from_dict always builds
    # a real ProbeRef — this is the duck-typed door.
    if cx.probe is None:
        raise ValueError(
            f"the witness {cx.counterexample_id} carries no probe "
            f"ref — its reproducer cannot be identity-bound; a "
            f"witness without identity is a story, not a check")
    # RR27-03: a non-positive or non-finite timeout crashes the
    # subprocess probe downstream (NaN in communicate) or kills
    # every valid run at once (0/negative) — loud at this door,
    # matching the garbled-reproducer refusals below
    if (isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout) or timeout <= 0):
        raise ValueError(
            f"witness rerun timeout must be a finite positive "
            f"number, got {timeout!r}")
    command = cx.minimal_input.get("command") \
        if isinstance(cx.minimal_input, dict) else None
    if not isinstance(command, (list, tuple)) or not command:
        raise ValueError(
            f"the witness {cx.counterexample_id} carries no "
            f"runnable reproducer (minimal_input.command) — a "
            f"witness whose reproducer is unknown is a story, "
            f"not a check")
    cwd_rel = cx.minimal_input.get("cwd_rel", "")
    if not isinstance(cwd_rel, str):
        raise ValueError(
            f"the witness {cx.counterexample_id} carries a "
            f"non-string cwd_rel — a garbled reproducer is not "
            f"silently re-aimed at the repo root")
    # the reproducer must BE the run: hash it against the probe
    # ref's input fingerprint (the identity SA6's probe_ref_from
    # validated) — a tampered or badly-shrunk minimal_input would
    # otherwise silently rerun a DIFFERENT probe and judge the
    # wrong witness (the review's live find: the class-flip guard
    # only catches this by accident, when the wrong probe happens
    # to read differently on S/R/T)
    # RR20-64: WHICH fingerprint the reproducer must match — the
    # probe's names the ORIGINAL command; a legitimately-SHRUNK
    # reproducer (SA7 delta debugging) never matches it, and the
    # old unconditional comparison made every minimized witness
    # raise 'tampered with or badly shrunk', killing the CEGIS
    # round the moment minimization SUCCEEDED. The shrunk input
    # carries its OWN stamp (minimize stamps input_fingerprint at
    # shrink time); an UNSTAMPED minimal_input falls back to the
    # probe comparison only when the command is UNCHANGED (the
    # shapes the probe fingerprint was meant to bind).
    _min_fp = cx.minimal_input.get("input_fingerprint") \
        if isinstance(cx.minimal_input, dict) else None
    if _min_fp:
        if _input_fingerprint(list(command), cwd_rel) != _min_fp:
            raise ValueError(
                f"the witness {cx.counterexample_id}'s reproducer "
                f"does not match its minimal_input fingerprint — "
                f"the stored reproducer was tampered with; "
                f"refusing to judge the wrong witness")
    elif list(command) == list(cx.probe.command):
        if (cx.probe.input_fingerprint
                and _input_fingerprint(list(command), cwd_rel)
                != cx.probe.input_fingerprint):
            raise ValueError(
                f"the witness {cx.counterexample_id}'s reproducer "
                f"does not match its probe identity (input "
                f"fingerprint mismatch) — the stored minimal_input "
                f"was tampered with or badly shrunk; refusing to "
                f"judge the wrong witness")
    elif cx.probe.input_fingerprint:
        # a DIFFERENT command with no minimal stamp and a recorded
        # probe fingerprint: neither the original nor a stamped
        # shrunk reproducer — the tamper shape.
        raise ValueError(
            f"the witness {cx.counterexample_id}'s reproducer is "
            f"neither its recorded command nor a stamped shrunk "
            f"input — refusing to judge the wrong witness")
    for anchor in (BehaviorVersion.SOURCE, BehaviorVersion.REPLAY,
                   BehaviorVersion.TARGET):
        if anchor not in versions:
            raise ValueError(
                f"a witness rerun needs the {anchor.value} "
                f"anchor")
    run_versions = dict(versions)
    run_versions[BehaviorVersion.CANDIDATE] = candidate_oid
    observations = run_behavior_probe(
        git, probe_id=f"{cx.probe.probe_id}#cegis",
        command=list(command), versions=run_versions,
        timeout=timeout, cwd_rel=cwd_rel)
    fresh = classify_behavior(
        observations[BehaviorVersion.SOURCE],
        observations[BehaviorVersion.REPLAY],
        observations[BehaviorVersion.TARGET],
        observations[BehaviorVersion.CANDIDATE])
    # RR27-03: compare by CANONICAL VALUE, not `is` — the stored
    # classification may be a string (a hand-built or differently-
    # serialized counterexample), and `enum is not string` read as a
    # false flip whose note then crashed on the string's missing
    # .value. For genuine enum members value equality IS identity
    # (BehaviorClass values are unique), so behavior is unchanged.
    _fresh_val = (fresh.classification.value
                  if hasattr(fresh.classification, "value")
                  else str(fresh.classification))
    _cx_val = (cx.classification.value
               if hasattr(cx.classification, "value")
               else str(cx.classification))
    if _fresh_val != _cx_val:
        return WitnessCheck(
            witness_id=cx.counterexample_id, passed=False,
            classification=fresh.classification.value,
            note=(f"the class flipped from "
                  f"{_cx_val} to "
                  f"{_fresh_val} — S/R/T are "
                  f"the same anchors, so the rerun is unstable "
                  f"(a flaky probe); an unstable rerun is not "
                  f"a fix"))
    passed = fresh.candidate_preserved is True
    return WitnessCheck(
        witness_id=cx.counterexample_id, passed=passed,
        classification=fresh.classification.value,
        note="" if passed else
        "the candidate still violates the expectation this "
        "witness pinned")


def cegis_gate(git, witnesses, *, versions: dict,
               candidate_oid: str,
               timeout: float = 60.0):
    """The CEGIS order pinned: the exact witnesses rerun FIRST,
    in the order given, and the FIRST failure stops the gate —
    every witness after a failing one is not run, because the
    candidate is already rejected and broader validation is
    unreached. Returns ``(passed_all, checks)``; the caller
    proceeds to the broader gates only on a full pass."""
    witnesses = list(witnesses)
    seen: set = set()
    for cx in witnesses:
        if not isinstance(cx, Counterexample):
            raise ValueError(
                "cegis_gate witnesses must be Counterexamples, "
                f"got {type(cx).__name__}")
        if cx.counterexample_id in seen:
            raise ValueError(
                f"duplicate witness id {cx.counterexample_id!r} "
                f"— one id, one witness")
        seen.add(cx.counterexample_id)
    checks: list = []
    for cx in witnesses:
        check = rerun_witness(git, cx, versions=versions,
                              candidate_oid=candidate_oid,
                              timeout=timeout)
        checks.append(check)
        if not check.passed:
            return False, tuple(checks)
    return True, tuple(checks)


# ---------------------------------------------------------------------------
# M9 / SA12 (S29-313f, M9-K): THE COUNTEREXAMPLESET — the repair
# loop's retained witnesses. Every subsequent candidate passes ALL
# previously discovered witnesses; a full pass is REMEMBERED, and
# the candidate that breaks a remembered witness again is a
# REINTRODUCTION — immediately rejected, by name. C0 fails x1,
# C1 fixes x1 but fails x2, C2 reintroduces x1 => rejected.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SetVerdict:
    """One candidate's judgment against the set: the gate's
    short-circuited checks, and the failing witness classified —
    a REINTRODUCTION (a witness some earlier candidate had
    passed, broken again — the regression the set exists to
    catch) or merely UNFIXED (never yet passed by anyone)."""

    candidate: str
    passed_all: bool
    checks: tuple = ()               # WitnessCheck, gate order
    reintroduced: tuple = ()         # witness ids, reintroduced
    unfixed: tuple = ()              # witness ids, never passed

    def to_dict(self) -> dict:
        return {
            "candidate": self.candidate,
            "passed_all": self.passed_all,
            "checks": [c.to_dict() for c in self.checks],
            "reintroduced": list(self.reintroduced),
            "unfixed": list(self.unfixed),
        }


class CounterexampleSet:
    """The retained witnesses, in discovery order. ``add`` is
    idempotent (the content-derived counterexample_id makes
    rediscovery a no-op — the P73 duplicate law; first wins, and
    the caller minimizes BEFORE adding since the id does not
    cover minimal_input). ``validate`` reruns every witness
    through SA11's short-circuiting gate; a FULL pass is
    remembered per witness (the next candidate that breaks a
    remembered witness is a reintroduction). The set only
    grows within a repair loop's lifetime."""

    def __init__(self):
        self._witnesses: dict = {}       # id -> Counterexample
        self._last_passed_by: dict = {}  # id -> candidate label

    def add(self, cx) -> bool:
        """Retain a witness. Returns True when NEW; a duplicate
        id is a no-op returning False (rediscovery, not an
        error)."""
        if not isinstance(cx, Counterexample):
            raise ValueError(
                "the set retains Counterexamples, got "
                f"{type(cx).__name__}")
        if cx.counterexample_id in self._witnesses:
            return False
        self._witnesses[cx.counterexample_id] = cx
        return True

    def ids(self) -> tuple:
        return tuple(self._witnesses)

    def __len__(self) -> int:
        return len(self._witnesses)

    def witness_order(self) -> tuple:
        """The witnesses in discovery order — the gate's order."""
        return tuple(self._witnesses.values())

    def validate(self, git, *, versions: dict,
                 candidate: str, candidate_oid: str,
                 timeout: float = 60.0) -> SetVerdict:
        """Every witness against one candidate: SA11's gate over
        the discovery order, short-circuiting on the first
        failure. EVERY PASSED CHECK is remembered (the label
        rides) — witness-level evidence survives a candidate's
        overall failure, which is what makes the registration's
        C1-fixes-x1-but-fails-x2 story reachable; the verdict
        classifies the failing witness as a reintroduction (a
        remembered pass, broken again) or merely unfixed."""
        if not isinstance(candidate, str) or not candidate:
            raise ValueError(
                "validate requires a non-empty candidate label")
        passed_all, checks = cegis_gate(
            git, self.witness_order(), versions=versions,
            candidate_oid=candidate_oid, timeout=timeout)
        # remember EVERY passed check — witness-level evidence is
        # real regardless of the candidate's overall fate (the
        # review's live find: C1 fixes x1 but fails x2 must still
        # remember x1, or C2's reintroduction of x1 reads as
        # merely unfixed and the registration's story is
        # unreachable). A full pass's checks cover every witness,
        # so the same loop handles that case.
        for check in checks:
            if check.passed:
                self._last_passed_by[check.witness_id] = candidate
        reintroduced: tuple = ()
        unfixed: tuple = ()
        if not passed_all:
            failed = checks[-1].witness_id
            if failed in self._last_passed_by:
                # RR27-03 re-claimed a forget-on-failure and was
                # REJECTED — the sticky memory is the PINNED design:
                # _last_passed_by is SERIALIZED state (to_dict/
                # from_dict), and the roundtrip pin demands that
                # re-evaluating the SAME breaking candidate against
                # the restored store still reads reintroduced
                # (validate is deterministic per candidate). The
                # docstring's own words define the sticky reading:
                # "a remembered pass, broken again" — the pass IS
                # remembered, the witness IS broken.
                reintroduced = (failed,)
            else:
                unfixed = (failed,)
        return SetVerdict(candidate=candidate,
                          passed_all=passed_all,
                          checks=checks,
                          reintroduced=reintroduced,
                          unfixed=unfixed)

    def to_dict(self) -> dict:
        return {
            "witnesses": [cx.to_dict()
                          for cx in
                          self._witnesses.values()],
            "last_passed_by": dict(self._last_passed_by),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "CounterexampleSet":
        if not isinstance(d, dict):
            raise ValueError(
                f"counterexample set must be a dict, got "
                f"{type(d).__name__}")
        witnesses_raw = d.get("witnesses", [])
        passes_raw = d.get("last_passed_by", {})
        if not isinstance(witnesses_raw, list) \
                or not isinstance(passes_raw, dict):
            raise ValueError(
                "counterexample set witnesses must be a list "
                "and last_passed_by a dict")
        out = cls()
        for entry in witnesses_raw:
            out.add(Counterexample.from_dict(entry))
        for witness_id, label in passes_raw.items():
            if not isinstance(witness_id, str) \
                    or not isinstance(label, str):
                raise ValueError(
                    "last_passed_by entries must be string -> "
                    "string")
            if witness_id not in out._witnesses:
                raise ValueError(
                    f"last_passed_by names unknown witness "
                    f"{witness_id!r} — a pass for a witness the "
                    f"set does not retain is garbled")
            out._last_passed_by[witness_id] = label
        return out
