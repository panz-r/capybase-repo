"""JSONL event-sourced journal + on-disk artifact store.

The journal is the data spine for everything downstream: RAG, LoRA training,
offline eval, risk calibration, and replay. Every meaningful step emits a
``JournalEvent``; larger artifacts (prompts, raw responses, candidates,
snapshots) are written as separate files and referenced by path in the event
payload.
"""

from __future__ import annotations

from pydantic import ValidationError

import json
from pathlib import Path
from typing import Any

from capybase.conflict_model import (
    CandidateResolution,
    JournalEvent,
    VerificationResult,
)
from capybase.session import SessionPaths


def _demote_carriers(value: Any) -> Any:
    """Lone surrogates made visible. File text the pipeline carries holds
    non-UTF-8 bytes as surrogates, and no JSON serializer can encode one;
    each becomes its escape, ``\\xff`` for a byte, ``\\ud800`` for anything
    else a decoder minted. The exact bytes stay in the text artifacts this
    module writes beside every event."""
    if isinstance(value, str):
        out = []
        for ch in value:
            cp = ord(ch)
            if 0xDC80 <= cp <= 0xDCFF:
                out.append(f"\\x{cp - 0xDC00:02x}")
            elif 0xD800 <= cp <= 0xDFFF:
                out.append(f"\\u{cp:04x}")
            else:
                out.append(ch)
        return "".join(out)
    if isinstance(value, dict):
        return {
            _demote_carriers(k): _demote_carriers(v)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_demote_carriers(v) for v in value]
    return value


def exc_text(exc: BaseException, limit: int = 200) -> str:
    """An exception as one journalable line: its type, then its message,
    cut to ``limit``.

    A bare message lets an AttributeError from a refactor read as a
    plausible decline. The type is what tells a crash from a decision."""
    return f"{type(exc).__name__}: {exc}"[:limit]


def _model_json(model: Any, *, indent: int | None = None) -> str:
    """A model's JSON, with carrier-bearing text in it. The model's own
    serializer goes first: its bytes stay as they were for every model
    without a carrier, and it raises on one (the unit loop's candidate
    store took a resolvable step down with it)."""
    try:
        return model.model_dump_json(indent=indent)
    except ValueError:
        try:
            clean = _demote_carriers(model.model_dump(mode="python"))
            return type(model).model_validate(clean).model_dump_json(
                indent=indent)
        except Exception:  # noqa: BLE001 — fallback if a field validator rejects demoted text
            return json.dumps(
                _demote_carriers(model.model_dump(mode="json")),
                ensure_ascii=True, indent=indent)


def keeps_rounds(jcfg) -> bool:
    """Whether the journal is asked to keep an ask and its reply: it is
    enabled, and it stores prompts. A seat that records a round asks this;
    a configuration without the fields, or with none at all, keeps
    nothing."""
    return (bool(getattr(jcfg, "enabled", False))
            and bool(getattr(jcfg, "store_prompts", False)))


class Journal:
    def __init__(self, paths: SessionPaths) -> None:
        self.paths = paths
        # RR18-01: resume-safe seq — a fresh Journal on a RESUMED
        # session's paths used to restart at 1 and append events
        # whose (session_id, seq) identity collided with the prior
        # run's (harvest dedups on that key and silently dropped
        # the entire post-resume history; policy joins mislabeled).
        # Continue after the highest seq already on disk.
        self._seq = max(
            (e.seq for e in self.read_events()), default=0)
        # In-process event listeners (e.g. the progress spinner), invoked after
        # the event is appended. A listener raising is non-fatal (logged, not
        # propagated) so a UI glitch never breaks a rebase.
        self._listeners: list = []

    # ------------------------------------------------------------- subscribe

    def subscribe(self, callback) -> None:
        """Register an in-process listener invoked with each emitted event.

        The callback receives the :class:`JournalEvent`. Used by the progress
        spinner to map state transitions to a status message without the
        orchestrator scattering spinner calls across every code path. Exceptions
        in a listener are swallowed (a UI issue must not break a rebase).
        """
        self._listeners.append(callback)

    # ------------------------------------------------------------------ emit

    def emit(self, event_type: str, payload: dict[str, Any] | None = None, **fields: Any) -> JournalEvent:
        """Append a journal event. Extra ``fields`` populate top-level
        ``JournalEvent`` slots (step_index, path, unit_id, git_head_*)."""
        self._seq += 1
        event = JournalEvent(
            seq=self._seq,
            timestamp=JournalEvent.now(),
            session_id=self.paths.session_id,
            event_type=event_type,
            payload=payload or {},
            **fields,
        )
        self._append(event)
        # Notify in-process listeners (after the event is durably appended).
        for cb in list(self._listeners):
            try:
                cb(event)
            except Exception:  # noqa: BLE001 - a UI listener must not break a rebase
                pass
        return event

    def emit_advisory(
        self, event_type: str, reason: str, *, path: str | None = None,
        unit_id: str | None = None, **fields: Any
    ) -> JournalEvent:
        """Emit an ADVISORY event: a subsystem degraded silently and wants it
        recorded without crashing the rebase (#idea 4 — observability).

        The tag lives in ``payload`` (``{"advisory": True, "reason": ...}``) so
        the flat journal model needs no new field. Advisory events are kept out
        of normal terminal output (never printed via self.out) but surface in the
        dry-run report + escalation review bundle, so a silently-degraded history
        feature is observable rather than invisible. ``**fields`` carries extra
        detail (e.g. dropped_symbols, the exception message).
        """
        payload = {"advisory": True, "reason": reason, **fields}
        kw: dict[str, Any] = {}
        if path is not None:
            kw["path"] = path
        if unit_id is not None:
            kw["unit_id"] = unit_id
        return self.emit(event_type, payload, **kw)

    def emit_swallowed(self, exc: BaseException, *, seat: str,
                       path: str | None = None, **fields: Any) -> None:
        """Record an exception a seat caught in order to decline on.

        The seat's contract stands: it declines and the run goes on. The
        decline now has a reason to read, the exception's type and
        message, under one event type with the seat named. Eight seats
        of the orchestrator caught everything and wrote nothing, so an
        AttributeError inside a fast path read as the fast path's plain
        decline and the session silently took the slow path. Never
        raises: the note is not allowed to break the seat that swallowed.
        """
        try:
            self.emit_advisory("swallowed_exception", exc_text(exc),
                               path=path, seat=seat, **fields)
        except Exception:  # noqa: BLE001 — the note is itself best-effort
            pass

    def _append(self, event: JournalEvent) -> None:
        self.paths.journal.parent.mkdir(parents=True, exist_ok=True)
        line = _model_json(event)
        with open(self.paths.journal, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    # ------------------------------------------------------------------ artifacts

    def write_artifact(self, subdir: Path, name: str, data: bytes | str) -> Path:
        subdir.mkdir(parents=True, exist_ok=True)
        target = subdir / name
        # s27-85: atomic (tmp + rename) — a crash mid-write left torn
        # artifacts, sharpest on store_gate_buffer whose whole purpose is
        # crash forensics ("every gate stall was undebuggable past that
        # point" — a torn gate buffer on the crash it captures is the lost
        # evidence).
        import os as _os
        # RR23-23: the tmp name must be WRITER-UNIQUE — the shared
        # deterministic `<target>.tmp` collided between concurrent
        # writers of one target (shared gate buffers, retry attempts
        # overwriting an attempt buffer): one writer's os.replace
        # consumed the name and the other raised FileNotFoundError,
        # or worse a half-written payload replaced a finished one —
        # a torn forensic buffer, the exact loss s27-85 exists to
        # prevent. pid + monotonic_ns: unique per writer per call,
        # same directory (os.replace stays atomic).
        import time as _time
        tmp = target.with_name(
            f".{target.name}.{_os.getpid()}."
            f"{_time.monotonic_ns()}.tmp")
        # RR37-28: atomic_io's fsync leg — a namespace-atomic replace
        # without the content flush can graduate an unflushed page-cache
        # state, and a power loss in the write window lands an empty or
        # garbage buffer under the final name (atomic_write_json's own
        # words) — on the crash-forensics artifact the crash itself
        # writes. The tmp is cleaned in finally (ENOSPC must not litter
        # a rival's next write).
        try:
            if isinstance(data, bytes):
                payload = data
            else:
                try:
                    # RR58-22: str data encodes surrogateescape — the
                    # RR57-29 carriers reach the forensic artifacts and a
                    # strict encode loses the artifact (the contained
                    # sibling the report named).
                    payload = data.encode("utf-8", "surrogateescape")
                except UnicodeEncodeError:
                    # A lone surrogate outside the carrier class is no byte
                    # of any file: a broken \ud83d escape in a model reply,
                    # minted by json. surrogateescape has no byte for it
                    # and raised, and the artifact was lost on the very
                    # failure it exists to record, while the hash seats
                    # beside this write take the same text. It becomes its
                    # escape, as in every event: the artifact stays valid
                    # UTF-8.
                    payload = _demote_carriers(data).encode("utf-8")
            with open(tmp, "wb") as fh:
                fh.write(payload)
                fh.flush()
                _os.fsync(fh.fileno())
            _os.replace(tmp, target)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass   # a rival's replace already took it
        return target

    def store_prompt(self, unit_id: str, attempt: int, text: str) -> Path:
        return self._store_round_artifact(
            self.paths.prompts, unit_id, attempt, text
        )

    def store_response(self, unit_id: str, attempt: int, text: str) -> Path:
        return self._store_round_artifact(
            self.paths.responses, unit_id, attempt, text
        )

    def _store_round_artifact(
        self, root, unit_id: str, attempt: int, text: str
    ) -> Path:
        """S28-184(1): preserve every DISTINCT round for the same
        (unit, attempt) slot. Repair rounds and re-resolves reuse attempt
        indices, and overwriting them made repair edits unattributable
        (the duckdb-0093 paren: the recorded response had the `)`, the
        stored buffer did not, and which round wrote what was
        unknowable). Identical content dedupes to the same file;
        different content lands in an `.rN` sibling — the original file
        is never replaced.
        """
        base = root / f"{_safe(unit_id)}.attempt{attempt}.txt"
        if not base.exists():
            return self.write_artifact(root, base.name, text)
        # RR60-03: the dedupe reads reconstruct the carrier exactly —
        # write_artifact encodes str surrogateescape, so the strict
        # read here raised UnicodeDecodeError (a ValueError, NOT the
        # OSError this guard names) on the second store to a slot
        # whose first store carried RR57-29 carriers: the `.rN`
        # degrade never ran and the raise escaped store_prompt/
        # store_response into the unguarded resolve loop.
        try:
            if base.read_text(
                    encoding="utf-8",
                    errors="surrogateescape") == text:
                return base  # identical round — dedupe
        except OSError:
            pass
        seq = 1
        while True:
            alt = root / f"{_safe(unit_id)}.attempt{attempt}.r{seq}.txt"
            if not alt.exists():
                return self.write_artifact(root, alt.name, text)
            try:
                if alt.read_text(
                        encoding="utf-8",
                        errors="surrogateescape") == text:
                    return alt
            except OSError:
                pass
            seq += 1

    def store_candidate(self, candidate: CandidateResolution) -> Path:
        return self.write_artifact(
            self.paths.candidates, f"{_safe(candidate.candidate_id)}.json",
            _model_json(candidate, indent=2),
        )

    def store_validation(self, result: VerificationResult) -> Path:
        return self.write_artifact(
            self.paths.validations, f"{_safe(result.candidate_id)}.json",
            _model_json(result, indent=2),
        )

    def store_gate_buffer(
        self, path: str, wf_retry: int, buffer: str,
    ) -> tuple[str, Path]:
        """D0 (s27): the EXACT whole-file buffer a gate verdict applies to.

        The 0113 forensics: a stored-correct candidate, a balanced
        reconstruction, and a gate failure on a buffer nothing could
        re-derive — every gate stall was undebuggable past that point.
        Content-addressed (sha256[:16]); the hash also rides the
        file_validated event so divergence vs a locally reconstructed
        splice is detectable without opening the artifact.
        """
        import hashlib as _hl
        # RR58-22: the forensic hash takes carriers — a surrogate-
        # carrying buffer raised UnicodeEncodeError HERE and lost the
        # gate-buffer artifact on exactly the crash it exists to
        # capture (R66-IC1's surrogatepass hash law — injective on
        # text; the artifact WRITE rides write_artifact's
        # surrogateescape bytes path).
        key = _hl.sha256(
            buffer.encode("utf-8", "surrogatepass")).hexdigest()[:16]
        art = self.write_artifact(
            self.paths.snapshots,
            f"gate-buffer-{_safe(path)}.r{wf_retry}.{key}.txt", buffer)
        return key, art

    def store_snapshot(self, name: str, data: bytes | str) -> Path:
        return self.write_artifact(self.paths.snapshots, name, data)

    def store_comment_artifact(
        self, kind: str, content: bytes | str, *,
        key: str | None = None, ext: str = "txt",
    ) -> tuple[str, Path]:
        """Content-addressed store for comment-pass flight-recorder artifacts.

        Writes ``content`` under ``paths.comment_artifacts/<kind>/<key>.<ext>``
        and returns ``(key, path)``. ``key`` defaults to the sha256 of the
        content (first 16 hex chars) — content-addressed so identical content
        dedupes across attempts and the hash is the replay key for the shadow
        jury. ``kind`` ∈ {"prompt", "response", "ledger", "frontier",
        "candidate_before", "candidate_after", "frozen_code", "fingerprint",
        "verifier_results", "evidence_packet", "jury_verdict", ...}.

        Returns ``(key, path)`` so the caller can journal the key for replay.
        """
        import hashlib
        if isinstance(content, str):
            # RR60-03: the content hash surrogatepass-encodes — the
            # R66-IC1 injective-on-text law store_gate_buffer carries
            # one method over. The comment pass's frozen_code /
            # candidate_before/after artifacts embed non-UTF-8 file
            # content; the strict seat raised UnicodeEncodeError
            # inside the advisory guard and the flight-recorder
            # artifact was lost on exactly the crash it exists to
            # capture (the shadow jury's replay evidence gone).
            data_bytes = content.encode("utf-8", "surrogatepass")
        else:
            data_bytes = content
        if key is None:
            key = hashlib.sha256(data_bytes).hexdigest()[:16]
        subdir = self.paths.comment_artifacts / kind
        target = self.write_artifact(subdir, f"{key}.{ext}", content)
        return key, target

    # ------------------------------------------------------------------ read

    def read_events(self) -> list[JournalEvent]:
        if not self.paths.journal.exists():
            return []
        events: list[JournalEvent] = []
        # RR23-22: the exists()/read_bytes() window is a TOCTOU — a
        # concurrent eviction (scratch cleanup, log rotation) or a
        # permissions change between the two raises an unhandled
        # OSError through `capybase status` and the advisory
        # monitors. Parity with every external reader (and the
        # torn-line doctrine below): an unreadable journal reads as
        # no events, never a crash.
        try:
            raw = self.paths.journal.read_bytes()
        except OSError:
            return []
        text = raw.decode("utf-8", errors="replace")  # torn multi-byte tail
        # RR37-24: the PHYSICAL axis — one event per "\n"-terminated line.
        # splitlines() also cuts at U+2028/U+2029/U+0085, which pydantic
        # emits verbatim inside payload strings (not C0 controls, so no
        # escape), so one such character tore the line into fragments that
        # all failed to parse and the event became INVISIBLE to every
        # consumer — and the resume seed in __init__ read _seq back
        # beneath the file's max, re-using (session_id, seq) identities
        # (RR18-01's disease re-entering through this reader). The
        # torn-tail skip (s27-74) already covers a crash mid-line, the
        # case splitlines was presumably chosen for.
        for line in text.split("\n"):
            line = line.strip()
            if not line:
                continue
            # s27-74 (ninth pass): skip torn lines like every external
            # reader — _append writes through an 8KB-buffered handle, so a
            # crash mid-event leaves a partial line, and an unguarded
            # validate raised through `capybase status` and silently
            # dropped ALL advisories in _recent_advisories.
            try:
                events.append(JournalEvent.model_validate_json(line))
            except ValidationError:
                continue
        return events


def _safe(name: str) -> str:
    return name.replace("/", "__").replace(":", "-")


def journal_lines(path) -> "list[str] | None":
    """RF-844 (RR41-07): THE shared journal LINE reader — the writer's
    terminator is the record grid (one PHYSICAL line per event);
    ``str.splitlines()``'s separator superset (U+2028/U+2029/U+0085/
    \\f/\\v/\\x1c-\\x1e) cuts INSIDE payload strings and tears one
    valid event into two (RR37-24's law, landed at plan_funnel and
    this iterator's own axis; the fold readers that classify lines
    themselves ride this primitive instead of re-deriving the grid).
    Blank physical lines skip; OSError → None (the caller folds the
    session as absent/error, never a traceback)."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return [ln for ln in text.split("\n") if ln.strip()]


def iter_journal_events(path, *, with_seq=False, count_unreadable=False):
    """EF-M (S29-255): THE canonical tolerant journal reader —
    yields (session_id, event_type, payload) for every well-formed
    line; corrupt lines and wrong shapes skip, never a crash (the
    partial-states doctrine). EVERY journal consumer projects from
    this one iterator — a second tolerant parser is a defect (the
    five-iterator drift the retirement round consolidated).

    RR37-24: the line axis is PHYSICAL ("\\n") — splitlines() also cut
    at U+2028/U+2029/U+0085, and a payload string carrying one tore
    its event into unparseable fragments every consumer then skipped.
    RR37-27: ``with_seq`` yields ``(session_id, seq, event_type,
    payload, raw)`` with ``seq`` the event's INT seq or None
    (unkeyable) and ``raw`` the whole event dict (the envelope fields
    — step_index, path, timestamps — some projections need) — the
    journal-copies dedup and the routing rows need dimensions the
    original iterator dropped. ``count_unreadable``: the return
    becomes ``(rows, unreadable)`` — the non-blank physical lines
    that parsed to nothing (torn tails, non-JSON, wrong shapes), the
    number the crash-forensics and census consumers need; blank lines
    never count."""
    p = Path(path)
    empty = ([], 0) if count_unreadable else []
    if not p.is_file():
        return empty
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return empty
    out: list[tuple] = []
    unreadable = 0
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except Exception:  # noqa: BLE001 — wrong json skips, the
            unreadable += 1  # tolerance doctrine covers syntax
            continue
        if not isinstance(d, dict) or not d.get("event_type"):
            unreadable += 1
            continue
        payload = d.get("payload")
        if not isinstance(payload, dict):
            unreadable += 1  # and structure: a wrong-shaped payload skips
            continue
        row = (str(d.get("session_id") or ""),
               str(d["event_type"]), payload)
        if with_seq:
            seq = d.get("seq")
            row = (row[0],
                   None if isinstance(seq, bool) or not isinstance(seq, int)
                   else seq) + row[1:] + (d,)
        out.append(row)
    return (out, unreadable) if count_unreadable else out
