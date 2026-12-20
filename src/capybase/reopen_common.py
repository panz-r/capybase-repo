"""What the two reopen rungs share.

side_take_reopen poses a unit the flow took from one side, over its two
arms and a dozen lines around them. composition_reopen poses a composition
the flow derived, with the unit's whole context and the resolution the
suite rejected. Both land a candidate the same way, and both decline the
same way:

- the journal record of a pose (``emit``) — each rung's model ask goes
  through the orchestrator's ``round_complete``, which keeps the ask and
  its reply under the unit;
- the suite's words about the composition that stalled, taken once at the
  seam (``evidence_lines``);
- the file as the rung entered on it (``CandidateFile``): its bytes and the
  gate's verdict on that tree go back together on every decline, and the
  whole-file gauntlet judges a candidate from disk with that restore behind
  it;
- the readings of a unit's sides that neither rung owns (``side_text``,
  ``taken_side``, ``other_side``, ``file_spans``);
- the landing (``land``): the write, the re-point, the two records, the
  patched list and the gate, with a rung's own step inside it and what
  puts that step back;
- the entry walk (``file_order``, ``rung_paths``): the files in the order
  first seen, each visited once behind the rung's decline.

The two differ on purpose in one thing. The side-take weave is asked once
more, with the compiler's words, when its first reply parses cleanly and
fails whole-file verification. The re-pose is not: its ask already carries
the whole context of the conflict — the resolve prompt, and the block that
shows the rejected resolution — and a step's asks are few
(``composition_reopen.MAX_POSED``), so a unit whose answer fails the
gauntlet gives its place to the next.

Nothing here vets a candidate. The rungs derive candidates, the gauntlet
and the gate judge them; this module keeps only what the two share.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from capybase.test_execution import gate_restore, gate_stash


def emit(orch, event: str, *, path, candidate, stage: str, reason=None,
         **extra) -> None:
    """One line of the rung's record. The journal never breaks a rung."""
    try:
        orch.journal.emit(
            event,
            {"path": path, "candidate": candidate, "stage": stage,
             "reason": reason, **extra},
            step_index=orch.step, **({"path": path} if path else {}))
    except Exception:  # noqa: BLE001 — the journal never breaks the rung
        pass


def evidence_lines(orch, limit) -> "list[str]":
    """The suite's words about the composition that stalled: captured once
    at the seam, before any repair's re-gate could overwrite them. A run
    without that capture reads the gate's last lines, as its siblings do.
    ``limit`` None takes them all."""
    lines = getattr(orch, "_seam_entry_error_lines", None)
    if lines is None:  # no capture was made: the gate's last lines stand in
        lines = getattr(orch, "_last_gate_error_lines", None) or []
    return [str(x) for x in lines if x][:limit]


def side_text(unit, side: str) -> str:
    """One side's text of the unit."""
    return getattr(unit, side).text or ""


def taken_side(unit, text) -> "str | None":
    """Which pristine side a resolution text IS, verbatim: ``"current"``,
    ``"replayed"``, or None. Both arms must be non-blank and differ; a text
    that is neither arm is a weave, not a take."""
    cur = (getattr(getattr(unit, "current", None), "text", "") or "").strip()
    rep = (getattr(getattr(unit, "replayed", None), "text", "") or "").strip()
    got = (text or "").strip()
    if not cur or not rep or cur == rep or not got:
        return None
    if got == cur:
        return "current"
    if got == rep:
        return "replayed"
    return None


def other_side(side: str) -> str:
    return "replayed" if side == "current" else "current"


def file_spans(accepted: list, new_texts: dict) -> list:
    """``(marker_span, text)`` for the whole file: the units named in
    ``new_texts`` (unit_id -> text) take the new text, every other unit
    keeps its accepted text."""
    return [(u.marker_span, new_texts.get(u.unit_id, c.resolved_text))
            for u, c in accepted]


class CandidateFile:
    """One file as a reopen rung entered on it: its bytes — None when the
    file was absent — and the gate's verdict on the tree that held them.

    A candidate the rung judges is written over this file, and the rung's
    gauntlet builds from disk. On every decline the bytes go back, and the
    verdict goes back with them (``test_execution.gate_stash``): the one
    left standing described a candidate's tree, and the rungs and the
    reason composed after read the verdict as standing on the tree that is
    here. A landed candidate keeps its own passing gate's verdict.

    Any read error but an absent file raises ``OSError`` for the rung to
    decline with: a candidate would go through the gate on a file nothing
    could put back."""

    def __init__(self, orch, target: Path) -> None:
        self.orch = orch
        self.target = target
        self.path = target.relative_to(orch.git.repo)
        try:
            self.snapshot: "bytes | None" = target.read_bytes()
        except FileNotFoundError:
            # absent before the rung: a candidate the gate wrote leaves with
            # the decline
            self.snapshot = None
        self._verdict = gate_stash(orch)

    def restore(self) -> None:
        """The pre-rung bytes and the gate's verdict on them."""
        if self.snapshot is not None:
            # atomic like the landings: the interrupted handback must
            # not leave a truncated file in the stopped rebase's worktree
            self.orch.git.write_worktree_file(self.path, self.snapshot)
        else:
            self.target.unlink(missing_ok=True)
        gate_restore(self.orch, self._verdict)

    def verify(self, *, path, language, original, pristine):
        """The whole-file gauntlet over a candidate buffer. It builds from
        disk: the candidate is written for it, and this file goes back when
        it has judged — passed, failed, or raised. The write is inside that
        try: one that failed half-way left a truncated file standing."""

        def _verify(spans, buffer):
            try:
                self.orch.git.write_worktree_file(
                    self.path, buffer.encode("utf-8", "surrogateescape"))
                return self.orch.verification.verify_file(
                    path, language, original, spans,
                    repo_root=str(self.orch.git.repo), whole_text=buffer,
                    pristine_side_texts=pristine)
            except Exception as exc:  # noqa: BLE001 — a failed gauntlet declines
                return SimpleNamespace(
                    passed=False,
                    hard_failures=[f"{type(exc).__name__}: {exc}"[:160]],
                    resolved_text=None)
            finally:
                self.restore()

        return _verify


def land(orch, result, path: str, buffer: str, val,
         landings: list, *, mechanism: str, candidate: str,
         gauntlet: str, restore=None, before=None, undo=None,
         progress=None) -> "bool | str":
    """Write the validated buffer, re-point each landing's outcome, and
    let the same gate judge. True when the gate passed; the kept
    candidate's reason — a truthy string — when the gate failed and
    ``progress`` kept it; False otherwise.

    ``landings`` are ``(outcome, candidate)`` pairs: each outcome's
    accepted candidate becomes the pair's and it is un-superseded, the
    accept is recorded with ``gauntlet`` as its reason, the path joins the
    patched list, and the gate that judged the step judges the candidate.
    The buffer written is the one the gauntlet validated when it hands one
    back (a coherence repair of the candidate's), the splice otherwise.

    ``before`` is a rung's own step inside the try — the side-take's
    takeover — and ``undo`` puts it back. ``restore`` puts the file's
    pre-rung bytes and the gate's verdict on them back.

    ``progress`` is a rung's leave to keep a candidate the gate still
    fails. A callable, called after the gate with its verdict standing on
    the candidate's tree; it returns the reason the candidate is an
    improvement to keep, or nothing to decline it as usual. A kept
    candidate's outcomes stay re-pointed, the path stays in the patched
    list, the gate's verdict on its tree stands, and the callable's reason
    returns. The outcome's own record of the accept takes that reason in
    place of the gauntlet's; the journal keeps both lines.

    The write, a landing step, the gate itself or the ``progress``
    callable can raise; nothing then judged the candidate, so the file,
    the outcomes, the rung's own step and the patched list all go back
    before the error surfaces, and the rung's belt journals it as a
    decline. On a failed gate the outcomes,
    the rung's own step and the patched list go back, each landing is
    recorded as skipped, and False returns: the caller restores (the
    previous resolution stands again on the tree the seam judged) and
    journals its decline."""
    validated = getattr(val, "resolved_text", None)
    write_buf = validated if isinstance(validated, str) and validated else buffer
    prev = [(ou, ou.accepted, getattr(ou, "superseded", False))
            for ou, _new in landings]
    prev_patched = list(getattr(orch, "_micro_patched_paths", None) or [])

    def _unland() -> None:
        for ou, accepted, superseded in prev:
            ou.accepted, ou.superseded = accepted, superseded
        if undo is not None:
            undo()
        orch._micro_patched_paths = prev_patched

    try:
        # the resolved-file write is atomic (write_worktree_file's
        # tmp+replace): a crash or ENOSPC mid-write must not leave a
        # truncated resolved file in the stopped rebase's worktree
        orch.git.write_worktree_file(
            path, write_buf.encode("utf-8", "surrogateescape"))
        if before is not None:
            before()
        for ou, new in landings:
            ou.superseded = False
            ou.accepted = new
            orch._record_resolution_attempt(
                ou, mechanism=mechanism, candidate=new, decision="accept",
                reason=gauntlet)
        orch._micro_patched_paths = (
            prev_patched if path in prev_patched else prev_patched + [path])
        passed = orch._micro_re_gate(result)
    except Exception:
        _unland()
        if restore is not None:
            restore()
        raise
    if progress is not None and not passed:
        try:
            kept = progress() or ""
        except Exception:
            # the callable raised with the candidate's bytes on the file
            # and the outcomes re-pointed: everything goes back before the
            # error surfaces, as for a raising landing step
            _unland()
            if restore is not None:
                restore()
            raise
        if kept:
            # the record above was written before the gate judged; the gate
            # did not pass and the candidate stayed as progress, so the
            # outcome's own record says that (the journal keeps both lines)
            for ou, _new in landings:
                if ou.resolution_attempts:
                    ou.resolution_attempts[-1].reason = kept
            return kept
    if passed:
        return True
    _unland()
    for ou, _accepted, _superseded in prev:
        orch._record_resolution_attempt(
            ou, mechanism=mechanism, candidate=None, decision="skip",
            reason=f"{candidate}: the gate still fails")
    return False


def file_order(entries: list) -> list:
    """The files of ``entries``, each once, in the order first seen. An
    entry is a rung's unit — the unit at index 1."""
    paths: list = []
    for entry in entries:
        if entry[1].path not in paths:
            paths.append(entry[1].path)
    return paths


def rung_paths(orch, entries: list, visit, *, declined: str,
               order: "list | None" = None, stop=None) -> bool:
    """Walk the files of ``entries`` once each and return True at the
    first file ``visit(path, here)`` lands on.

    ``here`` are the entries of one file. The files go in the order first
    seen, or in ``order`` when the rung chose one. ``stop`` is asked
    before each file: True ends the walk with nothing tried further (a
    step's asks are spent). What a visit raises is journaled as the
    rung's ``declined`` event with the file's units, and the walk returns
    False: the rung never breaks the ladder, and no later file is
    visited."""
    paths = list(order) if order is not None else file_order(entries)
    for path in paths:
        here = [entry for entry in entries if entry[1].path == path]
        if stop is not None and stop():
            break
        try:
            if visit(path, here):
                return True
        except Exception as exc:  # noqa: BLE001 — the rung never breaks the ladder
            # A splice raises on a span it cannot place, and a landing can
            # raise after it wrote the file (the landing puts that back
            # itself). The rung declines here, as the ladder's other doors do.
            emit(orch, declined, path=path, candidate=None, stage="error",
                 reason=f"{type(exc).__name__}: {exc}"[:160],
                 units=[entry[1].unit_id for entry in here][:8])
            return False
    return False
