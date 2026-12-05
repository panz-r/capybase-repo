"""A union of two halves that the lines after the conflict complete.

When both sides add a construct at one place and the constructs end with
the same lines — two option blocks that each close with ``#endif``, two
arms that each close with ``}`` — a merge takes those last lines as common
ground and moves them out of the conflict. What stays in the conflict is two
HALVES. Each opens a directive or a brace and leaves it open; each is a
complete construct only together with the lines that follow the conflict,
which are the same lines in both parents.

Every union of the two halves then puts the second inside the first one's
open construct. One closer stands for two open constructs: the file does not
preprocess, or does not compile — and where the counts happen to come out,
the second construct is nested in the first, which neither parent wrote.

What the halves share names the resolution. Each is completed by the same
closing lines, so the union is the current half, those lines, and the
replayed half. The step is justified by its inputs alone:

* a side, read on its own, only opens: it closes nothing, and it ends with
  something open;
* both sides end with the same amount open, kind by kind. Two complete
  parents force this, since the same lines follow the conflict in both;
* the lines after the conflict begin with closing lines and nothing else,
  and they close exactly what a side left open. A line that closed more
  would be closing what came before the conflict, and that belongs to
  neither half.

The candidate meets the validation every candidate meets. Whether the order
of the halves suits the file and whether two additions belong together is
for the flow to judge; this module derives and stops there.

Two kinds are read. A preprocessor conditional (``#if``, ``#ifdef``,
``#ifndef`` … ``#endif``) in C and its descendants; a brace in the C family
and the other brace languages — not Python, where a brace closes an
expression. Strings and comments are masked before anything is counted.

Not read, because the inputs do not settle them, and left to the model: a
side that closes something opened before the conflict; a closing run that
carries statements of its own (``break;`` before ``}``); a closing run that
closes more than the sides opened.

The derivation and the shape walk are pure: no I/O, no model, no git. The
last function is the cascade's seat, and it alone journals and reaches the
flow's validation.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

from capybase.brace_utils import masked_lines
from capybase.union_text import file_eol, file_lines, join_lines

#: The descendants of C, where a conditional-compilation directive bounds
#: a block of lines.
_DIRECTIVE_EXTS = frozenset({
    ".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx", ".ipp", ".inl",
})

#: The kind names, and where a unit keeps the answer once it is read (the
#: router asks for the shape at every mechanism's dispatch).
DIRECTIVE = "directive"
BRACE = "brace"
_SHAPE_KEY = "_framed_union_shape"

_DIRECTIVE_PATTERNS = None


def _directive_regexes():
    """What counts as a directive's opening and its close — the coherence
    check's own patterns, so the two never disagree (C23's ``#elifdef``
    arms ride the else: they neither open nor close)."""
    global _DIRECTIVE_PATTERNS
    if _DIRECTIVE_PATTERNS is None:
        from capybase.verification import _PP_CLOSE_RE, _PP_OPEN_RE
        _DIRECTIVE_PATTERNS = (_PP_OPEN_RE, _PP_CLOSE_RE)
    return _DIRECTIVE_PATTERNS


#: A line that closes a directive and does nothing else.
_PURE_DIRECTIVE_CLOSE = re.compile(r"\s*#\s*endif\b\s*")
#: A line that closes braces and does nothing else — the ``;`` of an
#: initializer's or a definition's end is part of the closing.
_PURE_BRACE_CLOSE = re.compile(r"\s*\}+\s*;?\s*")

#: A side with neither of these in its raw text opens nothing; the walk
#: needs no mask for it.
_OPENER = re.compile(r"[{]|(?m:^[ \t]*#[ \t]*(?:if|ifdef|ifndef)\b)")


@dataclass(frozen=True)
class Frame:
    """The lines after a conflict that complete each of its sides.

    ``closers`` are the frame's leading lines, verbatim, in their order.
    ``open`` is what each side leaves open, by kind.
    """

    closers: tuple[str, ...]
    open: dict[str, int]


def _kinds(path: str) -> frozenset[str]:
    """The block kinds a file is read in, by what its path ends with."""
    ext = os.path.splitext(path or "")[1].lower()
    if not ext:
        return frozenset()
    kinds = set()
    if ext in _DIRECTIVE_EXTS:
        kinds.add(DIRECTIVE)
    from capybase.verification import _STRUCTURAL_CODE_EXTS
    if ext in _STRUCTURAL_CODE_EXTS and ext not in (".py", ".pyi"):
        kinds.add(BRACE)
    return frozenset(kinds)


def _effects(masked: str, kinds: frozenset[str]) -> dict[str, int]:
    """What one masked line opens or closes, by kind."""
    out: dict[str, int] = {}
    if DIRECTIVE in kinds:
        opener, closer = _directive_regexes()
        if opener.match(masked):
            out[DIRECTIVE] = 1
        elif closer.match(masked):
            out[DIRECTIVE] = -1
    if BRACE in kinds:
        braces = masked.count("{") - masked.count("}")
        if braces:
            out[BRACE] = braces
    return out


def _pure_closer(masked: str, kinds: frozenset[str]) -> dict[str, int] | None:
    """A line that closes and does nothing else, or None."""
    if DIRECTIVE in kinds and _PURE_DIRECTIVE_CLOSE.fullmatch(masked):
        return {DIRECTIVE: -1}
    if BRACE in kinds and _PURE_BRACE_CLOSE.fullmatch(masked):
        return {BRACE: -masked.count("}")}
    return None


def _leaves_open(lines: list[str], kinds: frozenset[str]) -> dict[str, int] | None:
    """What a side leaves open at its end, kind by kind — nothing, when
    it leaves nothing open. None when it closes anything on the way: what
    it closes was open before the conflict began, and the conflict's
    lines do not say what should stand in its place."""
    depth = dict.fromkeys(kinds, 0)
    for line in lines:
        for kind, change in _effects(line, kinds).items():
            depth[kind] += change
            if depth[kind] < 0:
                return None
    return depth


def _shape(
    current: str, replayed: str, frame_lines: "list[str] | tuple[str, ...]",
    kinds: frozenset[str], language: str | None,
) -> "tuple[Frame | None, str]":
    """The walk: the frame when the shape holds, otherwise the condition
    that failed."""
    if not frame_lines:
        return None, "nothing follows the conflict"
    if not current.strip() or not replayed.strip():
        return None, "one side empty"
    if not (_OPENER.search(current) and _OPENER.search(replayed)):
        return None, "a side opens nothing"
    # The masker's rules when the unit names none: every file the kinds
    # read comments the C family's way. (The masker's own default is the
    # other family, and blanks a directive as a ``#`` comment.)
    mask = language or "c"
    opened = _leaves_open(masked_lines(current, mask), kinds)
    if opened is None:
        return None, "the current side closes what it did not open"
    if not any(opened.values()):
        return None, "the current side opens nothing"
    other = _leaves_open(masked_lines(replayed, mask), kinds)
    if other is None:
        return None, "the replayed side closes what it did not open"
    if not any(other.values()):
        return None, "the replayed side opens nothing"
    if other != opened:
        return None, "the sides leave different amounts open"
    # Each closing line closes at least one thing, so the run is no longer
    # than what the sides left open.
    head = [ln.rstrip("\r") for ln in frame_lines[:sum(opened.values())]]
    still_open = dict(opened)
    closers: list[str] = []
    for raw, masked in zip(head, masked_lines("\n".join(head), mask)):
        change = _pure_closer(masked, kinds)
        if change is None:
            break
        for kind, amount in change.items():
            still_open[kind] = still_open.get(kind, 0) + amount
        if any(amount < 0 for amount in still_open.values()):
            # The line closes more than the sides opened: it closes what
            # came before the conflict.
            return None, ("a line after the conflict closes more than the "
                          "sides left open")
        closers.append(raw)
        if not any(still_open.values()):
            return Frame(tuple(closers), dict(opened)), ""
    return None, "the lines after the conflict do not close what the sides left open"


def frame_completes_both(
    current: str,
    replayed: str,
    frame_lines: "list[str] | tuple[str, ...]",
    *,
    path: str = "",
    language: str | None = None,
) -> Frame | None:
    """Whether the lines after a conflict complete each of its two sides,
    and which lines those are. None when they do not, or when the inputs
    do not settle it.

    ``current`` and ``replayed`` are the conflict's two sides as the merge
    wrote them; ``frame_lines`` are the lines that follow the conflict in
    the file, in order. The kind walk goes by the path's extension and
    masks with ``language`` — the C family's comment rules when the unit
    names none, since every file the kinds reads comments that way.
    """
    kinds = _kinds(path)
    if not kinds:
        return None
    return _shape(current, replayed, frame_lines, kinds, language)[0]


def unit_frame(unit) -> list[str]:
    """The lines after a marker unit's block, in the file as the merge
    left it. No marker block, no frame."""
    span = getattr(unit, "marker_span", None)
    original = getattr(unit, "original_worktree_text", "") or ""
    if not span or not original:
        return []
    lines = file_lines(original)
    end = span[1]
    if not 0 <= end < len(lines):
        return []
    return lines[end + 1:]


def framed_shape(unit) -> tuple[Frame | None, str]:
    """The frame a marker unit's two sides borrow their closing lines from,
    or None and the condition that failed. Read once per unit and kept on
    it: the router asks at every mechanism's dispatch."""
    meta = getattr(unit, "structural_metadata", None)
    if isinstance(meta, dict) and _SHAPE_KEY in meta:
        kept = meta[_SHAPE_KEY]
        if "closers" in kept:
            return Frame(tuple(kept["closers"]), dict(kept["open"])), ""
        return None, kept["declined"]
    kinds = _kinds(getattr(unit, "path", "") or "")
    if not kinds:
        # Not a file whose blocks are read: nothing to keep.
        return None, "not a file whose blocks are read"
    frame, reason = _shape(
        getattr(getattr(unit, "current", None), "text", "") or "",
        getattr(getattr(unit, "replayed", None), "text", "") or "",
        unit_frame(unit), kinds, getattr(unit, "language", None))
    if isinstance(meta, dict):
        meta[_SHAPE_KEY] = (
            {"closers": list(frame.closers), "open": dict(frame.open)}
            if frame is not None else {"declined": reason})
    return frame, reason


@dataclass(frozen=True)
class FramedUnionResult:
    """The framed-union candidate for one unit, or the reason there is
    none. ``text`` is None on a decline (``reason`` says which condition
    failed); otherwise it is the text that replaces the conflict, a
    candidate like any other.
    """

    text: str | None
    reason: str | None = None
    #: the closing lines carried between the halves, and what each half
    #: left open (for the record).
    closers: tuple[str, ...] = ()
    open: dict[str, int] | None = None

    @property
    def resolved(self) -> bool:
        return self.text is not None


def propose_framed_union(unit) -> FramedUnionResult:
    """Derive the framed union for one marker unit.

    The current side's lines, then the closing lines the frame lends it —
    as they stand in the file — then the replayed side's lines. The
    current half leads: the order the union family keeps. An addition's
    shape only: the base the conflict is read against must be empty (a
    modification conflict is the model's), and the two sides must not be
    two versions of one text (their union repeats a definition).
    """
    if not getattr(unit, "marker_span", None):
        return FramedUnionResult(None, "not a marker unit")
    frame, reason = framed_shape(unit)
    if frame is None:
        return FramedUnionResult(None, reason)
    from capybase.sbcr import _effective_base, _replace_shaped
    if _effective_base(unit).strip():
        return FramedUnionResult(None, "modification conflict (non-empty base)")
    if _replace_shaped(unit.current.text or "", unit.replayed.text or ""):
        return FramedUnionResult(
            None, "replace-shaped sides (near-duplicate versions)")
    current = unit.current.text or ""
    replayed = unit.replayed.text or ""
    eol = file_eol(current, replayed)
    lines = file_lines(current) + list(frame.closers) + file_lines(replayed)
    text = join_lines(lines, eol)
    if current.endswith(("\n", "\r")) or replayed.endswith(("\n", "\r")):
        text += eol
    return FramedUnionResult(text, closers=frame.closers, open=dict(frame.open))


def shape_or_none(unit) -> Frame | None:
    """The unit's frame, or None — also when the shape cannot be read. For
    a seat that only stands a candidate down on the strength of it: an
    unreadable shape is no reason to drop one."""
    try:
        return framed_shape(unit)[0]
    except Exception:  # noqa: BLE001 — the guard fails open
        return None


def try_framed_union(orch, unit):
    """The cascade's seat: derive, hand the candidate to the flow's
    validation, and record what came of it. A decline is recorded like
    every seat's. The body is here and not a method of the orchestrator,
    which sits under a size tripwire; it reaches the flow through the
    orchestrator it is handed."""
    from capybase.conflict_model import CandidateResolution
    from capybase.unit_outcomes import UnitOutcome

    result = propose_framed_union(unit)
    if not result.resolved:
        orch._record_resolution_attempt(
            UnitOutcome(unit=unit), mechanism="framed_union",
            decision="skip", reason=result.reason)
        return None
    cur_lines = len(file_lines(unit.current.text or ""))
    rep_lines = len(file_lines(unit.replayed.text or ""))
    cand = CandidateResolution(
        candidate_id=f"{unit.unit_id}:framed_union",
        unit_id=unit.unit_id,
        model_name="framed_union",
        prompt_version="framed_union.v1",
        resolved_text=result.text,
        explanation=(
            f"framed union (cur {cur_lines} lines, "
            f"{len(result.closers)} closing line(s) lent by the frame, "
            f"rep {rep_lines} lines)"),
        provenance="deterministic_framed_union",
    )
    where = {"step_index": orch.step, "path": unit.path,
             "unit_id": unit.unit_id}
    validation = orch.verification.verify(unit, cand)
    orch.journal.emit(
        "framed_union_resolved",
        {"candidate_id": cand.candidate_id,
         "closers": list(result.closers),
         "open": result.open,
         "cur_lines": cur_lines,
         "rep_lines": rep_lines,
         "passed": validation.passed},
        **where)
    if not validation.passed:
        orch._record_resolution_attempt(
            UnitOutcome(unit=unit), mechanism="framed_union",
            candidate=cand, validation=validation,
            decision="skip", reason="failed validation")
        return None
    if orch._strictness_blocks_pre_llm(unit, cand, validation, "framed_union"):
        orch._record_resolution_attempt(
            UnitOutcome(unit=unit), mechanism="framed_union",
            candidate=cand, validation=validation,
            decision="skip", reason="strictness declined")
        return None
    outcome = UnitOutcome(unit=unit, validation=validation, attempts=[cand])
    outcome.accepted = cand
    orch._record_resolution_attempt(
        outcome, mechanism="framed_union", candidate=cand,
        validation=validation, decision="accept",
        reason="two halves completed by the lines after the conflict")
    orch.journal.emit(
        "candidate_accepted",
        {"candidate_id": cand.candidate_id, "via": "framed_union"}, **where)
    return outcome
