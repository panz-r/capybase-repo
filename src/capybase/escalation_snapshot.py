"""M13-12 (S30-63): PRESERVE THE ORIGINAL BRANCH — the immutable
OriginalEscalationSnapshot plus the append-only speculation journal.

THE SNAPSHOT pauses the authoritative branch at the first
non-backtracked escalation: HEAD/tree/index fingerprints (the
index fingerprint hashes the index FILE — no object is written
into the authoritative repo by the act of capturing), todo
position, candidate tree, verdict, root diagnostics, current
validation evidence, and the failure state. IMMUTABLE three ways:
a frozen dataclass (plain assignment raises), tuple-valued
collections, and a SELF-FINGERPRINT — verify() recomputes it, so
even object.__setattr__ tampering on any field is detected.

THE JOURNAL only ever APPENDS: the four registered event kinds
(started / branch attempted / counterevidence found / discarded),
each carrying REAL resource consumption — charged and summarized
EVEN FOR DISCARDED BRANCHES (a discarded speculation's cost never
vanishes from the ledger). Branch refs are minted under
refs/capybase/spec/<sid>/NNNN. Speculative telemetry is
NAMESPACED (namespace="speculation" on every event; purely
content-addressed caches stay shareable — the namespace marks
provenance, not secrecy).

THE REPORT LAW: "report exact original escalation" = the snapshot
state VERBATIM, with the speculative activity attached SEPARATELY
as audit metadata — speculation never merges into the original
escalation's fields. COMPLETE WHEN (pinned): injected failures at
several speculative stages leave the snapshot intact — verify()
still holds and the report's original half is unchanged.
"""

from __future__ import annotations

import hashlib
import subprocess
from dataclasses import dataclass
from pathlib import Path

#: the speculation event vocabulary (closed, append-only)
SPEC_STARTED = "spec_started"
BRANCH_ATTEMPTED = "branch_attempted"
COUNTEREVIDENCE_FOUND = "counterevidence_found"
DISCARDED = "discarded"

_SPEC_EVENT_KINDS = (SPEC_STARTED, BRANCH_ATTEMPTED,
                     COUNTEREVIDENCE_FOUND, DISCARDED)


@dataclass(frozen=True)
class SpeculationEvent:
    """One speculation journal entry — append-only telemetry."""

    kind: str
    branch_ref: str = ""
    detail: str = ""
    resources: float = 0.0        # REAL consumption — charged even
    #                              # when the branch is discarded
    namespace: str = "speculation"


@dataclass(frozen=True)
class OriginalEscalationSnapshot:
    """The authoritative branch's state at the first
    non-backtracked escalation — immutable, self-verifying."""

    session_id: str
    head_fingerprint: str
    tree_fingerprint: str
    index_fingerprint: str
    todo_position: int
    candidate_tree: str
    verdict: str
    root_diagnostics: tuple = ()
    validation_evidence: str = ""
    failure_state: str = ""
    snapshot_fingerprint: str = ""

    def _material(self) -> str:
        # RR19-02: length-prefixed framing — the old "|" join let a
        # pipe in the FREEFORM fields (validation_evidence,
        # failure_state — compiler text, table-formatted errors)
        # shift the field boundary: ('ERR|fatal', 'aborted') and
        # ('ERR', 'fatal|aborted') hashed IDENTICALLY, and a
        # substituted snapshot state verified True against the
        # original's fingerprint (probe pre-fix verbatim). The
        # <len>:<field> frames make the serialization injective —
        # no separator occurs in a length prefix, so distinct
        # field tuples always produce distinct preimages.
        fields = (
            self.session_id, self.head_fingerprint,
            self.tree_fingerprint, self.index_fingerprint,
            str(self.todo_position), self.candidate_tree,
            # RR24-83: the diagnostics JOIN is framed too — the
            # raw \x00 join made ('a\x00b','c') and ('a','b\x00c')
            # one preimage (probe: identical fingerprints), and a
            # substituted diagnostic split verified against the
            # original's fingerprint.
            self.verdict,
            "\x00".join(f"{len(d)}:{d}"
                         for d in self.root_diagnostics),
            self.validation_evidence, self.failure_state)
        return "\x1f".join(f"{len(f)}:{f}" for f in fields)

    def verify(self) -> bool:
        """The tamper check: the self-fingerprint recomputes over
        every content field — ANY post-capture mutation (even via
        object.__setattr__) breaks it."""
        from capybase.carrier import carrier_key
        want = hashlib.sha256(
            carrier_key(self._material())).hexdigest()[:16]
        return bool(self.snapshot_fingerprint) and \
            self.snapshot_fingerprint == want

    def report(self, journal: "SpeculationJournal") -> dict:
        """THE REPORT LAW: the original escalation VERBATIM, the
        speculative activity attached separately — never merged."""
        return {
            "original_escalation": {
                "session_id": self.session_id,
                "head": self.head_fingerprint,
                "tree": self.tree_fingerprint,
                "index": self.index_fingerprint,
                "todo_position": self.todo_position,
                "candidate_tree": self.candidate_tree,
                "verdict": self.verdict,
                "root_diagnostics": list(self.root_diagnostics),
                "validation_evidence": self.validation_evidence,
                "failure_state": self.failure_state,
                "snapshot_fingerprint": self.snapshot_fingerprint,
            },
            "speculative_activity": [
                {"kind": e.kind, "branch_ref": e.branch_ref,
                 "detail": e.detail, "resources": e.resources,
                 "namespace": e.namespace}
                for e in journal.events()],
        }


def capture_from_repo(repo, session_id: str, todo_position: int,
                      candidate_tree: str, verdict: str,
                      root_diagnostics, validation_evidence: str,
                      failure_state: str
                      ) -> OriginalEscalationSnapshot:
    """Capture the snapshot from the authoritative repo — plumbing
    reads only (rev-parse x2; the index fingerprint hashes the
    index FILE, so capturing writes nothing into the repo), under
    the SAME pinned/scrubbed git environment as the lookahead's
    plumbing (one source of truth: a planted GIT_DIR can never
    redirect the capture at another repository)."""
    from capybase.lookahead import plumbing_env

    def _git(*args):
        from capybase.git_backend import run_git_bytes
        r = run_git_bytes(repo, *args, env=plumbing_env(), timeout=60)
        r.stdout = r.stdout.decode("utf-8", errors="surrogateescape")
        return r

    def _resolve(spec: str) -> str:
        # --verify: prints the sha ONLY on success — a plain
        # rev-parse would echo an unresolvable spec to stdout (an
        # unborn branch's "HEAD"), and that garbage must never
        # enter the snapshot as a fingerprint
        r = _git("rev-parse", "--verify", spec)
        if r.returncode != 0:
            raise ValueError(
                f"{repo} cannot resolve {spec} — refusing to "
                "snapshot unresolved state as captured state")
        return r.stdout.strip()

    head = _resolve("HEAD")
    tree = _resolve("HEAD^{tree}")
    index_path = _git("rev-parse", "--git-path", "index").stdout.strip()
    # RR24-83: a RELATIVE --git-path answer is REPO-ROOT relative
    # ('.git/index'); in a linked worktree git answers ABSOLUTELY
    # (the worktree's own git dir) — both resolve without walking
    # the .git pointer file as a directory.
    index_file = None
    if index_path:
        ip = Path(index_path)
        index_file = ip if ip.is_absolute() else Path(repo, index_path)
    if index_file is None or not index_file.exists():
        raise ValueError(
            "no index file — the snapshot targets a session "
            "worktree, not a bare repository")
    snap = OriginalEscalationSnapshot(
        session_id=session_id,
        head_fingerprint=head,
        tree_fingerprint=tree,
        index_fingerprint=hashlib.sha256(
            index_file.read_bytes()).hexdigest()[:16],
        todo_position=todo_position,
        candidate_tree=candidate_tree,
        verdict=verdict,
        root_diagnostics=tuple(root_diagnostics),
        validation_evidence=validation_evidence,
        failure_state=failure_state)
    from capybase.carrier import carrier_key
    object.__setattr__(snap, "snapshot_fingerprint", hashlib.sha256(
        carrier_key(snap._material())).hexdigest()[:16])
    return snap


class SpeculationJournal:
    """Append-only. No edit, no removal — the vocabulary of
    revision does not exist on this class."""

    def __init__(self, session_id: str):
        self._session_id = session_id
        self._events: list[SpeculationEvent] = []
        self._minted = 0

    def next_ref(self) -> str:
        """Mint the next internal speculation ref — from a monotone
        counter, so consecutive calls without an intervening append
        can never collide."""
        self._minted += 1
        return (f"refs/capybase/spec/{self._session_id}/"
                f"{self._minted - 1:04d}")

    def append(self, kind: str, branch_ref: str = "",
               detail: str = "", resources: float = 0.0
               ) -> SpeculationEvent:
        if kind not in _SPEC_EVENT_KINDS:
            raise ValueError(
                f"unrecognized speculation event {kind!r} "
                f"(closed set: {_SPEC_EVENT_KINDS})")
        if kind != SPEC_STARTED and not branch_ref:
            # a ref-less DISCARDED would silently UN-discard its
            # branch in the charge roll-up — the branch-attributed
            # kinds require their branch
            raise ValueError(
                f"{kind} is branch-attributed — a branch_ref is "
                "required")
        # RR24-83: a charge is a REAL, FINITE, NON-NEGATIVE cost —
        # a negative entry unwound the append-only ledger (the
        # module's own 'a discarded speculation's cost never
        # vanishes'), NaN poisoned every summary, and bool charged
        # 1.0 for True silently.
        import math as _math
        if isinstance(resources, bool) or not _math.isfinite(
                resources) or resources < 0:
            raise ValueError(
                f"resources must be a finite non-negative number, "
                f"got {resources!r}")
        ev = SpeculationEvent(kind=kind, branch_ref=branch_ref,
                              detail=detail,
                              resources=float(resources))
        self._events.append(ev)
        return ev

    def events(self) -> tuple:
        return tuple(self._events)

    def charge_summary(self) -> dict:
        """REAL consumption, charged and summarized EVEN FOR
        DISCARDED BRANCHES — a discarded speculation's cost never
        vanishes from the ledger."""
        discarded_refs = {e.branch_ref for e in self._events
                          if e.kind == DISCARDED and e.branch_ref}
        total = sum(e.resources for e in self._events)
        discarded = sum(e.resources for e in self._events
                        if e.branch_ref in discarded_refs)
        return {"total": total, "discarded": discarded,
                "events": len(self._events)}


class BridgedSpeculationJournal(SpeculationJournal):
    """S30-83: THE NAMESPACED BRIDGE — every speculation event also
    rides a caller-supplied sink (the orchestrator's session
    journal) under the namespaced kind speculation_<kind>, so the
    primary session's readers (the funnel, the jury) filter
    speculative telemetry from the authoritative flow by ONE
    prefix. The sink is best-effort (telemetry-never-blocks — a
    sink failure never blocks the speculation it observes); the
    SpeculationJournal itself remains the append-only source of
    truth, and the closed vocabulary is enforced THROUGH the
    bridge (the subclass validates via super() first)."""

    def __init__(self, session_id: str, sink):
        super().__init__(session_id)
        self._sink = sink
        #: how many sink calls failed — the swallow is forced (a
        #: broken journal cannot journal its own brokenness), but
        #: it is COUNTED, so diagnostics can see the namespaced
        #: ride is incomplete (fail-open OBSERVABLE, within the
        #: constraint that the observation cannot ride the sink)
        self.sink_failures = 0
        # THE BIRTH EVENT: SPEC_STARTED is in the closed vocabulary and
        # the module's docstring calls it one of the four kinds, yet no
        # producer ever emitted it — a journal's first event was always
        # branch_attempted, so the started/attempted/counterevidence/
        # discarded arc the vocabulary promises could never be read
        # back. The bridged journal (the one a session actually has)
        # mints it ONCE per journal, here at open — directly onto the
        # source of truth (not through the overridable append: a
        # subclass that refuses appends must still be constructible),
        # with the sink ride this class's own best-effort contract.
        _birth = SpeculationEvent(kind=SPEC_STARTED,
                                  detail="speculation journal opened")
        self._events.append(_birth)
        try:
            self._sink(_birth)
        except Exception:  # noqa: BLE001 — the sink never blocks
            self.sink_failures += 1

    def append(self, kind: str, branch_ref: str = "",
               detail: str = "", resources: float = 0.0
               ) -> SpeculationEvent:
        ev = super().append(
            kind, branch_ref=branch_ref, detail=detail,
            resources=resources)
        try:
            self._sink(ev)
        except Exception:  # noqa: BLE001 — the sink never blocks
            self.sink_failures += 1
        return ev
