"""M9 / SA1 (S29-313f, M9-A + M9-S): SEMANTIC ASSURANCE's
foundation — the BehaviorObservation record and the FOUR-VERSION
EXECUTOR. The question the milestone answers: did the candidate
preserve the compatible behavior of BOTH histories? For one
replayed commit the system materializes FOUR VERSIONS — S (the
original parent), R (the original replayed result), T (the
evolved target), C (the candidate) — and the executor runs the
SAME probe against each, capturing what the surfaces tests
already expose. NO universal process tracing: the BehaviorVector
is stdout/stderr, the exit code, the exception class, a
serialized result, and a state-delta hook — nothing more.

THE CLASSIFICATION TABLE IS THE SEMANTIC ANALOGUE OF THE
PATCH-MAP (SA2's work, built on these observations): S(x)=A,
R(x)=B, T(x)=A => replay-only contribution, C(x) should = B;
S=A,R=A,T=B => target-only; R=T=B => both agree (strongest);
S=A,R=B,T=C,B!=C => BEHAVIORAL INTERACTION — do not guess,
record the witness (SA2).

THE PHILOSOPHY BOUNDARY: execution, differential observation,
counterexamples, obligations, and acceptance remain DETERMINISTIC
EVIDENCE — the LLM may propose probes and hypotheses but never
supplies the oracle. The executor is deterministic: the same
probe + the same versions => the same observations.

THE ISOLATION: the session-ODB scratch (the S29-200 machinery,
RP9's precedent) — each version materializes via read-tree +
checkout-index, the probe runs as a plain subprocess with a
timeout, and the teardown ALWAYS discards (zero persistent
objects in the user's ODB). The result kinds carry the flaky-
gate doctrine's seed: TIMEOUT is UNKNOWN-family in spirit but
recorded as its own kind (SA15's DeterminismProfile will govern
authority; v1 records honestly).

Version materialization accepts COMMIT or TREE oids (read-tree
takes both); the anchors (S, T) keep the borrowed objects alive
exactly as the candidate flow's anchors do.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from capybase.candidate_ref import (
    _create_session_odb, _delete_anchors, discard_session_scratch,
)
from capybase.git_backend import GitBackend
from capybase.session import new_session_id


class BehaviorVersion(Enum):
    """The four versions (the draft's, verbatim)."""

    SOURCE = "source"          # S — the original parent
    REPLAY = "replay"          # R — the original replayed result
    TARGET = "target"          # T — the evolved target
    CANDIDATE = "candidate"    # C — the candidate


class ResultKind(Enum):
    """The observation's result kinds (the draft's, verbatim)."""

    VALUE = "value"
    EXCEPTION = "exception"
    EXIT_STATUS = "exit_status"
    OUTPUT = "output"
    STATE_DELTA = "state_delta"
    TIMEOUT = "timeout"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class BehaviorVector:
    """The raw surfaces a probe run exposes (no process tracing):
    the exit code, the output streams, the exception class parsed
    from a traceback, an optional serialized result, and an
    optional state-delta (a filesystem/state summary the probe
    itself reports)."""

    exit_code: int = 0
    stdout: str = ""
    stderr: str = ""
    exception_class: str = ""
    serialized_result: str = ""
    state_delta: str = ""
    #: RR34-11: the timeout signal lives HERE, not in a -1 sentinel
    #: (subprocess reports signal deaths as -signum: SIGHUP is -1).
    timed_out: bool = False

    #: RR39-70: the volatile classes scrubbed before hashing — line
    #: numbers (compiler diagnostics), hex pointers/addresses, tempdir
    #: paths, and ISO-ish timestamps. Raw stdout/stderr differ on
    #: exactly these between semantically identical observations, so
    #: the raw hash flagged valid candidates as behavior-changing.
    _VOLATILE_RE = re.compile(
        r"[\w./\\ -]+\.[A-Za-z]{1,8}:\d+(?::\d+)?"  # path:line[:col]
        r"|(?<=\s):\d+(?::\d+)?"     # bare ":42" position ("at :42")
        r"|:\d+:\d+"                 # bare line:col pairs
        r"|0x[0-9a-fA-F]+"            # hex pointers (the 0x7f leg was
        r"|/tmp/[\w./-]+"            # tempdir paths
        r"|\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?\b")  # timestamps

    def fingerprint(self) -> str:
        scrub = self._VOLATILE_RE.sub("<vol>",
                                       f"{self.stdout}\x00{self.stderr}")
        from capybase.carrier import carrier_key
        blob = f"{self.exit_code}\x00{self.timed_out}\x00" \
               f"{scrub}\x00{self.exception_class}"
        return hashlib.sha256(carrier_key(blob)).hexdigest()[:16]


_EXCEPTION_RE = re.compile(
    r"^(?:[\w.]+\.)?(?P<cls>[A-Za-z_][\w.]*(?:Error|Exception|"
    r"Interrupt|Exit|Killed|Fault))\s*(?::\s*(?P<msg>.*))?$",
    re.MULTILINE)


def _classify(vector: BehaviorVector) -> ResultKind:
    """The v1 classification: deterministic, surface-driven. The
    explicit timed_out flag FIRST (a timeout WITH partial output is
    still a timeout — the review's catch: the empty-streams
    requirement let partial output escape to EXIT_STATUS/EXCEPTION);
    RR34-11: a NEGATIVE exit code is a signal death (subprocess
    reports -signum) or the internal never-ran sentinel — infra,
    never behavior, never authority (the old -1/-2 sentinels
    collided with SIGHUP/SIGINT deaths: a SIGHUP-killed probe set
    read as four TIMEOUT observations and the table derived
    authority from an infra crash). rc!=0 with a parsed traceback
    class => EXCEPTION; rc!=0 => EXIT_STATUS; rc=0 with stdout =>
    OUTPUT; nothing captured => UNKNOWN. VALUE and STATE_DELTA are
    later layers' kinds (SA8's value probes, the state-delta hook) —
    the executor never guesses them."""
    if vector.timed_out:
        return ResultKind.TIMEOUT
    if vector.exit_code < 0:
        return ResultKind.UNKNOWN
    if vector.exit_code != 0:
        # RR20-49: tracebacks ride EITHER stream — pytest/unittest
        # print failure tracebacks to STDOUT by default; a
        # stderr-only search normalized both to bare exit_status and
        # a KeyError->ValueError fix read as no behavioral change.
        if _EXCEPTION_RE.search(vector.stderr) \
                or _EXCEPTION_RE.search(vector.stdout):
            return ResultKind.EXCEPTION
        return ResultKind.EXIT_STATUS
    if vector.stdout:
        return ResultKind.OUTPUT
    return ResultKind.UNKNOWN


@dataclass(frozen=True)
class BehaviorObservation:
    """One probe run against one version (the draft's fields,
    verbatim). ``normalized_observation`` is v1's honest minimum —
    the kind + the stable surface digest; SA15's normalizer
    refines (unstable probes -> UNKNOWN, never authority)."""

    probe_id: str
    version: BehaviorVersion
    input_fingerprint: str
    result_kind: ResultKind
    normalized_observation: str
    raw_observation: BehaviorVector
    environment_fingerprint: str

    def to_dict(self) -> dict:
        return {
            "probe_id": self.probe_id,
            "version": self.version.value,
            "input_fingerprint": self.input_fingerprint,
            "result_kind": self.result_kind.value,
            "normalized_observation": self.normalized_observation,
            "raw": {
                "exit_code": self.raw_observation.exit_code,
                "stdout": self.raw_observation.stdout,
                "stderr": self.raw_observation.stderr,
                "exception_class":
                    self.raw_observation.exception_class,
                "serialized_result":
                    self.raw_observation.serialized_result,
                "state_delta": self.raw_observation.state_delta,
            },
            "environment_fingerprint":
                self.environment_fingerprint,
        }


def _env_fingerprint() -> str:
    from capybase.carrier import carrier_key
    blob = f"{sys.version_info[:3]}|{sys.platform}"
    return hashlib.sha256(carrier_key(blob)).hexdigest()[:12]


def _input_fingerprint(command: list[str], cwd_rel: str) -> str:
    from capybase.carrier import carrier_key
    blob = "\x00".join(command) + f"\x00{cwd_rel}"
    return hashlib.sha256(carrier_key(blob)).hexdigest()[:16]


def run_behavior_probe(git: GitBackend, *, probe_id: str,
                       command: list[str],
                       versions: dict,
                       timeout: float = 60.0,
                       cwd_rel: str = "",
                       env_overrides: "dict | None" = None) \
        -> "dict[BehaviorVersion, BehaviorObservation]":
    """Run ONE probe against the given versions (S/R/T/C by name
    -> a commit or TREE oid) and return one observation per
    version. The teardown ALWAYS discards — every outcome leaves
    the user's ODB byte-identical. A version whose materialization
    fails yields an UNKNOWN observation carrying the failure in
    stderr (honest, never a crash — a missing version is a real
    observation)."""
    observations: dict = {}
    session = new_session_id()
    scratch_git: GitBackend | None = None
    scratch_repo: Path | None = None
    if not command:
        raise ValueError("a probe requires a command")
    anchor_s = versions.get(BehaviorVersion.SOURCE)
    anchor_t = versions.get(BehaviorVersion.TARGET)
    if not anchor_s or not anchor_t:
        raise ValueError("the S and T anchors are required (the "
                         "scratch borrows the main ODB)")
    env_f = _env_fingerprint()
    in_f = _input_fingerprint(command, cwd_rel)
    try:
        scratch_git, scratch_repo = _create_session_odb(
            git, session, anchor_s, anchor_t)
        for version in BehaviorVersion:
            oid = versions.get(version)
            if not oid:
                continue      # a version the caller did not give
            obs = _run_one_version(scratch_git, scratch_repo,
                                   version, oid, probe_id, command,
                                   timeout, cwd_rel, env_overrides,
                                   in_f, env_f)
            observations[version] = obs
        return observations
    finally:
        if scratch_repo is not None:
            discard_session_scratch(scratch_repo)
        _delete_anchors(git, session)


def _run_one_version(scratch_git: GitBackend, scratch_repo: Path,
                     version: BehaviorVersion, oid: str,
                     probe_id: str, command: list[str],
                     timeout: float, cwd_rel: str,
                     env_overrides: "dict | None",
                     in_f: str, env_f: str) -> BehaviorObservation:
    """Materialize one version in the scratch and run the probe
    against it (deterministic; every failure an honest kind)."""
    rt = scratch_git._run(["read-tree", oid],
                          what="behavior probe: read the version")
    ci = scratch_git._run(["checkout-index", "-a", "-f"],
                          what="behavior probe: materialize")
    # the review's catch (found live): checkout-index WRITES but
    # never DELETES — a file present in an earlier version and
    # absent from this one LINGERS in the workdir, and the probe
    # imports it (cross-version contamination, the pycache
    # hazard's sibling). Clean the untracked/ignored residue
    # before the probe sees the version
    cl = scratch_git._run(["clean", "-fdxq"],
                          what="behavior probe: clean the residue")
    if not rt.ok or not ci.ok or not cl.ok:
        # the clean's success is LOAD-BEARING (a failed clean may
        # leave a previous version's residue in the workdir — the
        # contamination the clean exists to prevent), so a failed
        # clean is the materialization-failure treatment: an
        # honest UNKNOWN, never a probe over a foreign tree
        # RR24-35: the sentinel was a BYTES literal — a silent
        # failure (all three stderrs empty strings, the or-chain
        # falls through) handed BehaviorVector.stderr b"" and every
        # json.dumps of the observation died. GitBackend._run
        # always decodes stderr to str; the sentinel must match.
        why = (rt.stderr or ci.stderr or cl.stderr or "")[:400]
        return BehaviorObservation(
            probe_id, version, in_f, ResultKind.UNKNOWN,
            "version did not materialize cleanly",
            # -1000: the internal never-ran sentinel — not a possible
            # returncode (signals are -1..-64, exits 0..255), so it
            # can never collide with a real death (RR34-11)
            BehaviorVector(exit_code=-1000, stderr=why), env_f)
    workdir = Path(scratch_repo) / cwd_rel \
        if cwd_rel else Path(scratch_repo)
    # RR37-41: the probe env from the ONE scrub — the hand-rolled
    # 2-pop block left GIT_INDEX_FILE (and six more) reachable, and a
    # planted index flipped the semantic oracle from UNKNOWN (no
    # authority) to an affirmative PRESERVED verdict with a clean
    # environment fingerprint
    from capybase.lookahead import plumbing_env
    env = plumbing_env()
    # the cross-version cache hazard (found live in the first
    # four-version run): version A's run writes __pycache__, and
    # version B's same-size same-mtime-second file validates that
    # stale bytecode — B imports A's code. Bytecode writing is OFF
    # by default (env_overrides may re-enable deliberately)
    env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    if env_overrides:
        env.update(env_overrides)
    try:
        # RR58-18 (RF-973): the behavior probe runs candidate code —
        # the session-kill law (start_new_session + killpg on
        # expiry), not direct-child-only subprocess.run; the
        # DEVNULL stdin wall and the env ride unchanged.
        from capybase.process_hygiene import _run_bounded
        proc, _timed_out = _run_bounded(
            command, timeout=timeout, cwd=str(workdir), env=env)
        if _timed_out:
            raise subprocess.TimeoutExpired(
                command, timeout,
                output=proc.stdout, stderr=proc.stderr)
        vector = BehaviorVector(
            exit_code=proc.returncode,
            stdout=proc.stdout[-4000:], stderr=proc.stderr[-4000:])
    except subprocess.TimeoutExpired as exc:
        vector = BehaviorVector(
            exit_code=-1, timed_out=True,
            stdout=(exc.stdout or b"").decode("utf-8",
                                              "replace")[-2000:]
            if isinstance(exc.stdout, bytes) else
            (exc.stdout or "")[-2000:],
            stderr=(exc.stderr or b"").decode("utf-8",
                                              "replace")[-2000:]
            if isinstance(exc.stderr, bytes) else
            (exc.stderr or "")[-2000:])
    except OSError as exc:
        vector = BehaviorVector(exit_code=-1000, stderr=str(exc)[:400])
    kind = _classify(vector)
    m = (_EXCEPTION_RE.search(vector.stderr)
         or _EXCEPTION_RE.search(vector.stdout))
    if kind is ResultKind.EXCEPTION and m:
        vector = BehaviorVector(
            exit_code=vector.exit_code, stdout=vector.stdout,
            stderr=vector.stderr, timed_out=vector.timed_out,
            exception_class=m.group("cls"))
    normalized = (f"{kind.value}:"
                  f"{vector.exception_class or ''}:"
                  f"{vector.fingerprint()}")
    return BehaviorObservation(
        probe_id, version, in_f, kind, normalized, vector, env_f)


# ---------------------------------------------------------------------------
# M9 / SA2 (M9-C): the CLASSIFICATION TABLE — the semantic analogue
# of the patch-map. The four observations' normalized behaviors
# determine which branch introduced which observable behavior, and
# classes 1-3 (plus no-behavior) derive the candidate's expectation
# AUTOMATICALLY. The interaction class records the witness and
# infers NOTHING. Any UNKNOWN input poisons authority (the flaky-
# gate doctrine: unstable probes never authorize).
# ---------------------------------------------------------------------------


class BehaviorClass(Enum):
    """The table's classes (the registration's, verbatim in
    spirit): replay-only / target-only / both-agree /
    behavioral-interaction / no-behavior / unknown."""

    REPLAY_ONLY = "replay_only"      # S!=R, S==T -> expect R
    TARGET_ONLY = "target_only"      # S==R, S!=T -> expect T
    BOTH_AGREE = "both_agree"        # R==T -> expect that (strongest)
    INTERACTION = "interaction"      # all differ -> witness only
    NO_BEHAVIOR = "no_behavior"      # S==R==T -> expect the same
    UNKNOWN = "unknown"              # an UNKNOWN input -> no authority


@dataclass(frozen=True)
class BehaviorClassification:
    """One probe's place in the table. ``expected`` is the
    normalized behavior the candidate should preserve (None when
    the class derives none); ``candidate_preserved`` is the
    comparison verdict (None when the class derives no
    expectation or the inputs lack authority);
    ``semantic_residual`` marks the interaction/unknown classes'
    output — the witness goes to the resolver/model, nothing is
    inferred."""

    probe_id: str
    classification: BehaviorClass
    expected: str = ""
    candidate_preserved: "bool | None" = None
    semantic_residual: bool = False
    witness: "dict | None" = None
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "probe_id": self.probe_id,
            "classification": self.classification.value,
            "expected": self.expected,
            "candidate_preserved": self.candidate_preserved,
            "semantic_residual": self.semantic_residual,
            "witness": self.witness,
            "note": self.note,
        }


def classify_behavior(s_obs: BehaviorObservation,
                      r_obs: BehaviorObservation,
                      t_obs: BehaviorObservation,
                      c_obs: BehaviorObservation) \
        -> BehaviorClassification:
    """The table. Comparison basis: the NORMALIZED observation
    (kind + the stable surface digest) — equal normalized strings
    mean equal behavior. Determinism doctrine: any UNKNOWN input
    poisons the classification (UNKNOWN, no expectation, no
    verdict — never authority). The interaction class is the
    honest no-guess: all three of S/R/T differ, the witness rides,
    a SEMANTIC RESIDUAL marks it for the resolver/model."""
    by_version = {o.version: o for o in
                  (s_obs, r_obs, t_obs, c_obs)}
    # the observations must belong to ONE probe run: a mixed-probe
    # classification would launder garbage under one probe's name
    # (the review's probe: two probes' halves classified as one
    # clean verdict). The probe's identity is probe_id +
    # input_fingerprint + environment_fingerprint — all four must
    # agree
    identities = {(o.probe_id, o.input_fingerprint,
                   o.environment_fingerprint)
                  for o in (s_obs, r_obs, t_obs, c_obs)}
    if len(identities) != 1:
        raise ValueError(
            "classify_behavior requires four observations of ONE "
            "probe run (probe_id, input_fingerprint, and "
            "environment_fingerprint must all agree); got "
            f"{len(identities)} distinct identities")
    witness = {v.value: by_version[v].normalized_observation
               for v in BehaviorVersion}
    witness_kinds = {v.value: by_version[v].result_kind.value
                     for v in BehaviorVersion}
    witness_full = {
        "normalized": witness,
        "result_kinds": witness_kinds,
        "observations": [o.to_dict() for o in
                         (s_obs, r_obs, t_obs, c_obs)],
    }

    def norm(v: BehaviorVersion) -> str:
        return by_version[v].normalized_observation

    s, r, t = norm(BehaviorVersion.SOURCE), \
        norm(BehaviorVersion.REPLAY), \
        norm(BehaviorVersion.TARGET)
    c = norm(BehaviorVersion.CANDIDATE)
    unknowns = [o.version.value for o in
                (s_obs, r_obs, t_obs, c_obs)
                if o.result_kind is ResultKind.UNKNOWN]
    if unknowns:
        return BehaviorClassification(
            probe_id=s_obs.probe_id, classification=BehaviorClass.
            UNKNOWN,
            witness=witness_full,
            note=f"UNKNOWN inputs poison authority: {unknowns}")

    if s != r and s == t:
        cls, expected = BehaviorClass.REPLAY_ONLY, r
    elif s == r and s != t:
        cls, expected = BehaviorClass.TARGET_ONLY, t
    elif r == t:
        # both agree (strongest) — covers S==R==T too? No: S==R==T
        # is the no-behavior case (nothing introduced), kept
        # distinct so a candidate differing from an UNCHANGED
        # behavior reads as its own regression class
        cls = (BehaviorClass.BOTH_AGREE if s != r
               else BehaviorClass.NO_BEHAVIOR)
        expected = r
    else:
        # S!=R, S!=T, R!=T: the histories changed the same surface
        # in different ways — BEHAVIORAL INTERACTION. Do not
        # guess: the witness rides, a SEMANTIC RESIDUAL marks it
        return BehaviorClassification(
            probe_id=s_obs.probe_id,
            classification=BehaviorClass.INTERACTION,
            witness=witness_full, semantic_residual=True,
            note="behavioral interaction — the histories changed "
                 "the same surface differently; nothing inferred, "
                 "the witness goes to the resolver/model")

    preserved = (c == expected)
    return BehaviorClassification(
        probe_id=s_obs.probe_id, classification=cls,
        expected=expected, candidate_preserved=preserved,
        semantic_residual=not preserved,
        witness=witness_full,
        note="" if preserved else
        "the candidate's behavior diverges from the derived "
        "expectation — a semantic witness")


# ---------------------------------------------------------------------------
# M9 / SA3 (M9-B): the BEHAVIORAL OBLIGATION — extends, never
# replaces, the structural (P18) obligations. Created ONLY on
# observable evidence: a classification whose class derives an
# expectation AND whose candidate VIOLATED it. The violated
# expectation IS the observable evidence (the registration's O17
# shape: parse('') changed ValueError -> None because S!=R, S==T;
# expected relation: candidate == replay). A satisfied expectation
# needs no obligation (nothing to repair); UNKNOWN and the
# interaction class create NOTHING (no authority / no inferable
# relation — the witness is a residual, not an obligation).
# ---------------------------------------------------------------------------

#: the expected relation per class (the candidate's obligation,
#: stated as a comparison against the version whose behavior is
#: authoritative for this class)
RELATION_FOR_CLASS = {
    BehaviorClass.REPLAY_ONLY: "candidate == replay",
    BehaviorClass.TARGET_ONLY: "candidate == target",
    BehaviorClass.BOTH_AGREE: "candidate == the agreed behavior",
    BehaviorClass.NO_BEHAVIOR: "candidate == the unchanged behavior",
}


@dataclass(frozen=True)
class BehavioralObligation:
    """One behavior the candidate must preserve, derived from
    observable evidence. ``source_obligations`` carries the
    structural (P18) obligation ids whose surface the probe
    covers — this EXTENDS them (a second, behavioral account);
    it never replaces their structural accounting."""

    obligation_id: str
    probe_id: str
    expected_relation: str
    classification: BehaviorClass
    expected_behavior: str
    candidate_behavior: str
    source_obligations: tuple[str, ...] = ()
    witness: "dict | None" = None

    def to_dict(self) -> dict:
        return {
            "obligation_id": self.obligation_id,
            "probe_id": self.probe_id,
            "expected_relation": self.expected_relation,
            "classification": self.classification.value,
            "expected_behavior": self.expected_behavior,
            "candidate_behavior": self.candidate_behavior,
            "source_obligations": list(self.source_obligations),
            "witness": self.witness,
        }


def behavioral_obligation_from(classification:
                               BehaviorClassification,
                               *,
                               source_obligations=(),
                               obligation_id: str = "") \
        -> "BehavioralObligation | None":
    """The factory: an obligation ONLY on observable evidence —
    a class with a derived expectation whose candidate VIOLATED
    it. Everything else returns None: satisfied expectations need
    no obligation (nothing to repair), UNKNOWN has no authority,
    and the interaction class has no inferable relation (its
    witness is a semantic residual, not an obligation)."""
    relation = RELATION_FOR_CLASS.get(classification.classification)
    if relation is None:
        return None       # interaction/unknown: no relation to owe
    if classification.candidate_preserved is not False:
        return None       # preserved (or no verdict): nothing to do
    expected = classification.expected
    candidate = (classification.witness or {}).get(
        "normalized", {}).get("candidate", "")
    return BehavioralObligation(
        obligation_id=obligation_id
        or f"bo-{classification.probe_id}",
        probe_id=classification.probe_id,
        expected_relation=relation,
        classification=classification.classification,
        expected_behavior=expected,
        candidate_behavior=candidate,
        source_obligations=tuple(source_obligations),
        witness=classification.witness)
