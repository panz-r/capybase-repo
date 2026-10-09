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
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from capybase.candidate_ref import (
    _create_session_odb,
    _delete_anchors,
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

    def fingerprint(self) -> str:
        blob = f"{self.exit_code}\x00{self.stdout}\x00" \
               f"{self.stderr}\x00{self.exception_class}"
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


_EXCEPTION_RE = re.compile(
    r"^(?:[\w.]+\.)?(?P<cls>[A-Za-z_][\w.]*(?:Error|Exception|"
    r"Interrupt|Exit|Killed|Fault))\s*(?::\s*(?P<msg>.*))?$",
    re.MULTILINE)


def _classify(vector: BehaviorVector) -> ResultKind:
    """The v1 classification: deterministic, surface-driven. The
    sentinels FIRST (a timeout WITH partial output is still a
    timeout — the review's catch: the empty-streams requirement
    let partial output escape to EXIT_STATUS/EXCEPTION); the
    infra sentinel (-2: the command never ran) => UNKNOWN — no
    behavioral observation happened, and an infra error is not a
    behavior. rc!=0 with a parsed traceback class => EXCEPTION;
    rc!=0 => EXIT_STATUS; rc=0 with stdout => OUTPUT; nothing
    captured => UNKNOWN. VALUE and STATE_DELTA are later layers'
    kinds (SA8's value probes, the state-delta hook) — the
    executor never guesses them."""
    if vector.exit_code == -1:
        return ResultKind.TIMEOUT
    if vector.exit_code == -2:
        return ResultKind.UNKNOWN
    if vector.exit_code != 0:
        if _EXCEPTION_RE.search(vector.stderr):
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
    blob = f"{sys.version_info[:3]}|{sys.platform}"
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def _input_fingerprint(command: list[str], cwd_rel: str) -> str:
    blob = "\x00".join(command) + f"\x00{cwd_rel}"
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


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
            shutil.rmtree(scratch_repo.parent, ignore_errors=True)
            sessions_dir = scratch_repo.parent.parent
            if sessions_dir.is_dir() \
                    and not any(sessions_dir.iterdir()):
                sessions_dir.rmdir()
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
        why = (rt.stderr or ci.stderr or cl.stderr or b"")[:400]
        return BehaviorObservation(
            probe_id, version, in_f, ResultKind.UNKNOWN,
            "version did not materialize cleanly",
            BehaviorVector(exit_code=-2, stderr=why), env_f)
    workdir = Path(scratch_repo) / cwd_rel \
        if cwd_rel else Path(scratch_repo)
    env = dict(os.environ)
    env.pop("GIT_DIR", None)
    env.pop("GIT_WORK_TREE", None)
    # the cross-version cache hazard (found live in the first
    # four-version run): version A's run writes __pycache__, and
    # version B's same-size same-mtime-second file validates that
    # stale bytecode — B imports A's code. Bytecode writing is OFF
    # by default (env_overrides may re-enable deliberately)
    env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    if env_overrides:
        env.update(env_overrides)
    try:
        proc = subprocess.run(
            command, cwd=str(workdir), capture_output=True,
            text=True, timeout=timeout, env=env)
        vector = BehaviorVector(
            exit_code=proc.returncode,
            stdout=proc.stdout[-4000:], stderr=proc.stderr[-4000:])
    except subprocess.TimeoutExpired as exc:
        vector = BehaviorVector(
            exit_code=-1,
            stdout=(exc.stdout or b"").decode("utf-8",
                                              "replace")[-2000:]
            if isinstance(exc.stdout, bytes) else
            (exc.stdout or "")[-2000:],
            stderr=(exc.stderr or b"").decode("utf-8",
                                              "replace")[-2000:]
            if isinstance(exc.stderr, bytes) else
            (exc.stderr or "")[-2000:])
    except OSError as exc:
        vector = BehaviorVector(exit_code=-2, stderr=str(exc)[:400])
    kind = _classify(vector)
    m = _EXCEPTION_RE.search(vector.stderr)
    if kind is ResultKind.EXCEPTION and m:
        vector = BehaviorVector(
            exit_code=vector.exit_code, stdout=vector.stdout,
            stderr=vector.stderr,
            exception_class=m.group("cls"))
    normalized = (f"{kind.value}:"
                  f"{vector.exception_class or ''}:"
                  f"{vector.fingerprint()}")
    return BehaviorObservation(
        probe_id, version, in_f, kind, normalized, vector, env_f)
