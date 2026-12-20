"""Whole-file outcome reconciliation (RF-811): the better-buffer and oscillation trackers, the empty-side repair fallback, reconcile_whole_file_outcomes.

Moved VERBATIM from orchestrator.py (byte-identical
bodies; the 2,000,000-byte tracked-file cap forced the split).
Extraction only — no behavior, contract, or journaling change.
The names stay re-importable from capybase.orchestrator (the
compatibility surface for the test suite's imports and the
monkeypatch seams that resolve through orchestrator's globals).
"""

from __future__ import annotations

import re
import tempfile

from capybase.unit_outcomes import UnitOutcome
from capybase.verification import _parse_cc_error_path
from capybase.whole_file_sides import FRAGMENT_GUARD_FLOOR, _fragment_share


#: A compiler line that is not an error's: a note's or a warning's. The gate
#: collects every line carrying the word "error", and a note can carry it in
#: a name — GCC's "in expansion of macro 'UV_STRERROR_GEN'", pointing back
#: into the header that defines the macro.
_NOTE_OR_WARNING = re.compile(r"\b(?:note|warning):", re.I)


def _build_error_lines(failure) -> "list[str]":
    """A build failure's own text and the error lines its detail carries,
    without the notes and the warnings among them."""
    detail = getattr(failure, "detail", None)
    lines = [str(getattr(failure, "message", "") or "")]
    if isinstance(detail, dict):
        lines.extend(
            text for value in detail.values() if isinstance(value, list)
            for text in value if isinstance(text, str))
    return [text for text in lines if not _NOTE_OR_WARNING.search(text)]


def _located_files(text: str) -> "set[str]":
    """The files a text's coordinates name, each line by the one
    diagnostic-location grammar the gate and the stall fork read: the
    colon dialect, the paren dialect and the traceback form. A grammar of
    the tracker's own saw no paren dialect, and admitted any token shaped
    like a coordinate — a prose reference included, which then acquitted a
    round of its own file's failure."""
    files: set[str] = set()
    for line in (text or "").splitlines():
        named, _line = _parse_cc_error_path(line)
        if named:
            files.add(named.replace("\\", "/"))
    return files


class _BetterBufferTracker:
    """FU-RR45R-c (keep-the-better-buffer): the whole-file repair loop's
    anti-worsening guard. A repair round can leave the file WORSE than
    the round before (polars-0015: 1 cargo error before the shattered
    repair's splice, 5 after) — and mechanism_effect read REDUCED the
    whole time because it compares failure SIGNATURES, which cannot see
    counts. The tracker remembers the lowest-failure buffer; a round
    that fails harder than the best known reverts to it, so the next
    repair round and the exhaustion ship both operate on the better
    text. Pure: the caller owns the journal emit.

    The best round is remembered WHOLE — its unit pairs and the
    validation that judged it ride with its text (``state_to_carry``):
    php-history-0028 (2026-12-12) left the loop with the reverted text
    beside the discarded round's pairs and validation, and the door after
    it was asked to repair a diagnostic of a buffer nobody held. Only
    what leaves the loop is made whole; inside it the doors after a
    revert still start from the discarded round's pairs.

    A round fails harder when the gate found more faults in it
    (:meth:`severity`): the build's errors count, not the one failure the
    gate reports a failed build as (php-history-0028 again, 15:51) —
    among rounds that fail alike in the resolved file itself. A round
    whose resolved file is clean stands past every round whose file
    still fails, whatever either count says (:meth:`fails_in_file`):
    the count of a file the compiler stopped in is what it reached, not
    what the text has."""

    def __init__(self) -> None:
        self.best_buffer: str | None = None
        self.best_count: int = 0
        self.best_rank: tuple[bool, int] = (True, 0)
        self.best_in_file: bool = True
        self.best_accepted = None
        self.best_validation = None
        self._discarded = None

    @staticmethod
    def severity(file_validation) -> int:
        """How hard a failing round fails: one for each of its hard
        failures, except the whole-file build's, which counts the
        compiler's errors.

        The gate reports a failed build as ONE failure that carries the
        first errors in its detail and records their number as
        ``build_error_count``. Read by its failures alone such a round is
        as hard as any other. php-history-0028 (2026-12-12, 15:51): a
        round whose answer took the build from two errors to seven, adding
        a fault at another call, read as one failure before and one after
        and was kept; the surgical ask's right answer was then spliced into
        that buffer and declined for the fault the kept round had added.
        Without their number the build's errors are one."""
        failures = getattr(file_validation, "hard_failures", None) or []
        builds = [
            failure for failure in failures
            if isinstance(getattr(failure, "detail", None), dict)
            and failure.detail.get("source") == "whole_file_build"]
        count = len(failures) - len(builds)
        if builds:
            errors = (getattr(file_validation, "features", None) or {}).get(
                "build_error_count")
            count += errors or len(builds)
        return count

    @staticmethod
    def fails_in_file(file_validation, path: "str | None" = None) -> bool:
        """Whether the resolved file itself is among a failing round's
        failures.

        A failure of the flow's own validators judges that file, so it is
        the file's. A build's failure is read by where the compiler located
        its errors: the file's when one of them locates there, another
        file's when every one locates elsewhere. A note or a warning locates
        nothing here — it explains an error, and the first form of this rule
        read the notes of libuv-history-0082 as errors in the repaired
        header, and reverted its repair again. An error that locates nowhere
        the reader can tell, and a file the caller does not name, are not
        known to be another's, and count as the file's.

        libuv-history-0082 (2026-12-17): a header carrying a stray
        backslash reported one error — the compiler's stop in that header.
        The repair removed it, and one defect of the same header, two
        entries of a macro numbered alike, was reported four times by the
        four switches that read it. Four against one put the broken header
        back, and the step shipped the text it had already repaired."""
        failures = getattr(file_validation, "hard_failures", None) or []
        builds = [
            failure for failure in failures
            if isinstance(getattr(failure, "detail", None), dict)
            and failure.detail.get("source") == "whole_file_build"]
        if len(failures) > len(builds):
            return True
        want = (path or "").replace("\\", "/").strip()
        if not want:
            return True
        located: set[str] = set()
        for failure in builds:
            for text in _build_error_lines(failure):
                located.update(_located_files(text))
        if not located:
            return True
        return any(
            named == want or named.endswith("/" + want)
            for named in located)

    @staticmethod
    def rank(fail_count: int, file_validation,
             path: "str | None" = None) -> "tuple[bool, int]":
        """How hard a failing round fails: the resolved file's own failure
        first, the count among rounds that fail alike there. A clean file
        ranks below a failing one, so False sorts before True."""
        return (_BetterBufferTracker.fails_in_file(file_validation, path),
                fail_count)

    def observe(self, buffer: str, fail_count: int, accepted=None,
                file_validation=None, path: "str | None" = None) -> "str | None":
        """Feed one FAILING round; returns the buffer to CARRY (None =
        keep the given one). A strictly-better round adopts the given
        buffer; a strictly-worse one returns the remembered best.
        ``fail_count`` is the round's :meth:`severity`; with
        ``file_validation`` and ``path`` the round is weighed by
        :meth:`rank`, by the count alone without them."""
        self._discarded = None
        rank = (self.rank(fail_count, file_validation, path)
                if file_validation is not None else (True, fail_count))
        if self.best_buffer is None or rank < self.best_rank:
            self.best_buffer = buffer
            self.best_count = fail_count
            self.best_rank = rank
            self.best_in_file = rank[0]
            self.best_accepted = accepted
            self.best_validation = file_validation
            return None
        if rank > self.best_rank and buffer != self.best_buffer:
            self._discarded = (accepted, file_validation)
            return self.best_buffer
        return None

    def state_to_carry(self, buffer: str, accepted, file_validation):
        """``(accepted, file_validation)`` for the loop to hand on, or None
        when what it holds is one round's own.

        The loop's last round was reverted: its text went back, while the
        pairs and the validation in the loop's hands may still be the
        discarded round's. The pairs go back with the text while they are
        still that round's, and the validation with them; a newer one
        describes the text on hand and stays. Nothing is replaced once the
        text or the pairs have moved on."""
        if self._discarded is None or buffer != self.best_buffer:
            return None
        if accepted is not self._discarded[0]:
            return None
        return (self.best_accepted,
                self.best_validation
                if file_validation is self._discarded[1] else file_validation)

# RR40-17: tempfile's default naming ("tmp" + 8 chars of its random
# alphabet) under the temp roots — what NamedTemporaryFile/mkdtemp
# hand the standalone compiles. Trade-off: a STABLE path that happens
# to have that shape (…/tmp/tmpabcd1234) normalizes too — the blanket
# /tmp/\S+ rewrite the report suggested would have merged every
# distinct file of a harness repo under /tmp instead.
from capybase.process_hygiene import worktree_root as _wt_root

_TEMPFILE_NAME_RE = re.compile(
    r"(?:" + "|".join(
        re.escape(_r.rstrip("/")) for _r in sorted(
            {tempfile.gettempdir(), "/tmp", "/var/tmp", _wt_root()},
            key=len, reverse=True))
    + r")/tmp[a-z0-9_]{8}(?![a-z0-9_])")


class RepairOscillationTracker:
    """Detects deterministic repair cycles in the whole-file repair loop.

    A deterministic repair applied to a given failure state produces the
    same successor state every time — so if the loop returns to a failure
    signature whose repair round was already deterministic-only, the next
    pass repeats identically. The d40d105a flight (sqlite-0040): the
    symbol_inject line_replace and the derived-prototype path undid each
    other, A→B→A→B, for 1,221 iterations until the time budget died. The
    retry-count budget bounds the spin; this tracker stops it semantically
    (which matters for production configs with higher budgets).

    Model repairs are stochastic and deliberately NOT tracked: a second
    model attempt at the same signature may legitimately differ.
    """

    def __init__(self) -> None:
        self._deterministic_signatures: set[tuple[str, ...]] = set()

    @staticmethod
    def signature(hard_failures) -> tuple[str, ...]:
        """The failure state's identity: the sorted set of hard-failure
        messages (order-independent — validator order is not semantic).

        RR40-17: the standalone compiles name a FRESH NamedTemporaryFile
        per run (``/tmp/tmplhbux8qj.c:1:23: error: ...``) — the same
        diagnostic never repeated its signature, so the cycle check was
        blind for every syntax-path failure. The random name normalizes;
        stable paths (a harness repo under /tmp) stay distinct."""
        return tuple(sorted(
            _TEMPFILE_NAME_RE.sub("<tmpfile>", str(getattr(f, "message", f)))
            for f in hard_failures))

    def is_cycle(self, signature: tuple[str, ...]) -> bool:
        """True when this exact failure state was already repaired
        deterministically — the next deterministic pass is a repeat."""
        return signature in self._deterministic_signatures

    def record(self, accepted: list, signature: tuple[str, ...]) -> None:
        """Record a completed repair round. The signature is tracked only
        when the round's candidates were deterministic-only (no model
        call) — same provenance convention as the tiered-budget check."""
        if accepted and all(
            str(getattr(c, "provenance", "") or "").startswith("deterministic")
            for _u, c in accepted
        ):
            self._deterministic_signatures.add(signature)

def _empty_repair_side_fallback(
    accepted: list,
) -> list | None:
    """Whole-file majority-side replacement when a repair re-resolution dies.

    Only reached when ``_whole_file_repair`` escalated (typically: the model
    returned empty for the fault-attributed unit). Replaces every unit's
    resolution with the side the file's accepted resolutions predominantly
    chose (ties and no-votes → current, the conservative default), so the
    Phase 2 loop re-validates a coherent side instead of escalating on a
    missing model opinion. Returns None when the accepted list already IS
    that side (nothing to try — the caller escalates as before).
    """
    from capybase.conflict_model import CandidateResolution

    # M12-5c: THE FRAGMENT GUARD, third seat — this fallback builds
    # whole-file candidates from the units' side texts directly
    # (outside _whole_file_side_candidates), and the live m12-5c
    # trial caught it emitting a fragment for a synthetic span-None
    # unit (sqlite-0103: the 2-line buffer the scaffold floor blocked;
    # the {side}_only_fallback provenances are even in the collapse
    # tripwire's allowlist, so the alarm never fired). A span-None
    # unit whose side text is a fragment means the fallback's material
    # is corrupt: decline the rescue entirely — the caller escalates
    # as before (the honest terminal), never writing the fragment.
    for u, _c in accepted:
        if u.marker_span is None:
            for s in ("current", "replayed"):
                _so = getattr(u, s, None)
                _tx = (getattr(_so, "text", "") or "") if _so else ""
                if _tx.strip() and (
                        _share := _fragment_share(
                            u.original_worktree_text, _tx)
                ) is not None and _share < FRAGMENT_GUARD_FLOOR:
                    return None

    votes = {"current": 0, "replayed": 0}
    for _u, c in accepted:
        p = c.provenance or ""
        for s in ("current", "replayed"):
            if f"{s}_only" in p:
                votes[s] += 1
    side = "current" if votes["current"] >= votes["replayed"] else "replayed"
    out: list = []
    swapped = False
    for u, c in accepted:
        side_obj = getattr(u, side, None)
        text = (getattr(side_obj, "text", "") or "") if side_obj else ""
        if c.resolved_text != text:
            swapped = True
            out.append((u, CandidateResolution(
                candidate_id=f"{u.unit_id}:{side}_only_fallback",
                unit_id=u.unit_id,
                model_name="repair_side_fallback",
                prompt_version="side-fallback.v1",
                resolved_text=text,
                provenance=f"deterministic_source_{side}_only_fallback",
            )))
        else:
            out.append((u, c))
    return out if swapped else None

def reconcile_whole_file_outcomes(result, accepted_by_path: dict) -> int:
    """Make ``result.outcomes`` tell the truth about whole-file swaps.

    Whole-file mechanisms (true_side_portfolio, the phase1 fast path,
    midband takeover, deletion-respect swap) accept a synthetic
    ``whole_file`` unit and REPLACE the per-unit candidates that Phase 1
    recorded — but the per-unit ``UnitOutcome``s stayed in
    ``result.outcomes``, so `classify_resolution_bucket` attributed the
    file to the stale mechanism (or, on the phase1 fast path, saw no
    outcome at all — the bucket gap behind the s26 harvest's
    `--flights` fallback for ~77 cases).

    For every path whose final accepted pairs are all ``whole_file``
    units: mark the stale per-unit outcomes ``superseded`` (the
    classifier skips them) and append one fresh outcome per pair.
    Idempotent (deduped by candidate_id). Returns the number of fresh
    outcomes appended.
    """
    appended = 0
    for path, pairs in (accepted_by_path or {}).items():
        if not pairs:
            continue
        if not all(
                getattr(u, "unit_kind", "") == "whole_file"
                for u, _c in pairs):
            # Sync per-unit Phase-2 replacements (e.g. marker-scoped side-pick
            # or deterministic repair rungs) into existing non-superseded
            # outcomes so downstream rungs such as side_take_reopen and
            # provenance accounting see the shipped candidate.
            by_uid = {u.unit_id: c for u, c in pairs}
            for o in result.outcomes:
                if o.unit.path != path or getattr(o, "superseded", False):
                    continue
                new_c = by_uid.get(o.unit.unit_id)
                if new_c is not None and (
                        o.accepted is None
                        or o.accepted.candidate_id != new_c.candidate_id
                        or o.accepted.resolved_text != new_c.resolved_text):
                    o.accepted = new_c
            continue
        pair_ids = {c.candidate_id for _u, c in pairs}
        for o in result.outcomes:
            if o.unit.path == path and not getattr(o, "superseded", False):
                if o.accepted is not None and (
                        o.accepted.candidate_id in pair_ids):
                    continue  # a previously appended whole-file outcome
                o.superseded = True
        fresh_ids = {
            (o.accepted.candidate_id if o.accepted else None)
            for o in result.outcomes if o.unit.path == path}
        for u, c in pairs:
            if c.candidate_id in fresh_ids:
                continue
            outcome = UnitOutcome(
                unit=u, accepted=c, attempts=[c],
                validation=None, superseded=False)
            result.outcomes.append(outcome)
            appended += 1
    return appended
