"""Re-pose a resolution the suite rejected: one the flow composed, or took.

A deterministic seat — the combination search, a union rule, a structural
weave, the portfolio that takes a side — resolves without reading the
conflict. That is its contract: it derives a candidate, and the flow
judges it. The build passes most such candidates. When the suite then
fails one, the rungs before this each repair something else: micro-CEGIS
and the causal ladder work inside a cluster (and a failed test that names
no file gives them none), the context-fault round repairs the context
around the units, and the stall fork offers a whole side or abstains. The
side-take reopen does ask the model over a unit taken verbatim, but over
its two arms and a dozen lines around them. None gives the model the
conflict with its context.

So sqlite-history-0060's union kept two independent additions in one order
where the suite wanted the other, and no model was ever shown the conflict.

The build can reject a composition before the suite runs. A whole-file
repair round then re-resolves the unit with the compile error in view and
no word of the tests: sqlite-history-0080's union carried two versions of
a function body, the repair patched it into something that compiled, and
the suite then rejected that. The composition's provenance goes with it —
the shipped text carries the repair's — but the record stays: the outcome's
history still holds the composing seat's acceptance. A unit whose
composition was accepted and later replaced is posed again on that record,
exactly as a unit still carrying it is.

This rung stands last in the gate-failure ladder, before the honest
escalation. It poses each unit the deterministic class resolved and the
suite then rejected — a composition, or a side the flow took verbatim once
the side-take reopen, which stands before it, has declined (php-
history-0050: the suite failed on the taken region and nothing ever asked
the model about it) — those the suite's failing lines locate first, the
rest in file order, at most ``MAX_POSED`` per step. The step's asks are
shared by its files: a file a failing line locates a unit of is served
before the others, and a file served later gets what is left. A pose is
spent at the model call; a unit declined before it spends nothing. Each
unit is posed to the model with the resolve prompt the unit would get on a
fresh resolve (every annotation it carries) and, closing its data, the
block that shows what the flow shipped for the conflict: the resolution's
lines as the merged file holds them, the line the suite named marked, and
the suite's own words beside it — the failing lines as the gate read them
when the composition first failed, captured once at the seam. The ask is
to resolve the conflict again: the previous resolution is material, not
a text to patch, and the model may resolve differently. The answer is
coerced as any resolve answer is, spliced like any resolution, whole-file
verified, and judged by the same build-and-suite gate. A candidate lands
when the gate passes on it; one the gate still fails is kept when it is
progress — its failures a strict subset of the best tree's, none new — and
the rung goes on from the better tree, so a second unit is posed against
one failure where there were two. Every other decline restores the pre-rung
bytes, the unit's accepted candidate and the gate's verdict on that tree.
Latched once per step.

Before any model is asked, the mirror of a union of two additions goes
through the same gate. sqlite-history-0060's combination search shipped the
current side's lines and then the replayed side's, where both had only
added lines; the human's resolution is the other order. Nothing in the
inputs orders two such additions, so the other order is a candidate on the
same evidence and costs no model call (``mirror_union`` derives it, at
most ``MAX_MIRRORED`` per step, shared by the files the same way). The
mirrors walk every composed unit of a file in its located order, not only
the units the ask would pose: the mirror budget alone bounds them. A
mirror that fails leaves the union standing, and the model is asked as
before.

A line in the suite's words is read only in the file the suite judged:
marked there, and a unit located by it there. The seam hashes each merged
file when it takes the suite's words; a file that still hashes to that is
the one its line numbers were spoken about, and no other is read for
them. Without such a file no line is marked, and the order falls back to
the unit's range in a fresh composition of the accepted texts. A keep
moves the words and the file on together: the gate that kept the candidate
judged the kept tree, its words on that tree are the suite's words from
the keep on, and the kept file is the one they place lines in. The units
still to be mirrored or posed are ordered again by those words — a unit
already asked is not asked again, and the step's budgets bound the calls
as at entry.

Nothing here vets its own candidate: not whether the merge is right, not
whether it keeps a side. The previous resolution itself is refused as an
answer (the suite has rejected it), and so is a side verbatim (the other
side was the side-take reopen's first offer); beyond that the gauntlet and
the gate decide.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from capybase.adapters.parsers import (
    splice_all_resolutions,
    splice_all_resolutions_with_ranges,
)
from capybase.cross_unit import _SEED_PROXIMITY_TOLERANCE
from capybase.union_text import newline_lines
from capybase.conflict_model import estimate_tokens, reply_budget, window_fits
from capybase.reopen_common import (
    CandidateFile,
    emit as _emit,
    evidence_lines,
    file_order,
    file_spans,
    land,
    rung_paths,
    side_text,
    taken_side,
)
from capybase.test_execution import SUITE_FAILED

MECHANISM = "composition_reopen"
REOPENED = "composition_reopened"
DECLINED = "composition_reopen_declined"
ORDERED = "composition_reopen_ordered"
KEPT = "composition_reopen_kept"
WEAVE_PROVENANCE = "model_composition_reopen"

#: The heading of the block that shows the resolution the suite rejected;
#: the resolve prompt's intro names it by the same words
PREVIOUS_HEADING = "PREVIOUS RESOLUTION OF THIS CONFLICT"
#: what stands before a line the suite named
MARK = ">>>"
_AROUND_OUTSIDE = 3    # lines of the file shown around a failing line outside the resolution
_OUTSIDE_SHOWN = 3      # such lines shown with their neighbours; the rest by number only
_WORDS_PER_LINE = 2     # of the messages that name one line
_MAX_WORDS = 8          # entries of the suite's words, however they are grouped
_FULL_LINES = 30        # a resolution no longer than this is shown whole in either form
_NEAR_MARK = 12         # lines kept on either side of a marked line in the bounded form
_CONTEXT_CHARS = 240    # of a line shown as the file's context, never of the resolution's own

_HEADER = (
    f"{PREVIOUS_HEADING} — the suite failed on it.\n"
    "The flow resolved this conflict without a model; the merged file built and "
    "the\nproject's test suite then failed. Below is that resolution as the merged "
    "file\nholds it, each line numbered as it is in the merged file. C or R: the "
    "line is\nthe CURRENT's / the REPLAYED's, verbatim; -: neither's.\n")
_NOT_AT_HAND = ("(The file the suite judged is not at hand: its line numbers are "
                "not placed and no line is marked. The resolution's lines are "
                "numbered from its first.)")
_NOT_IN_FILE = ("(The resolution's lines could not be found in the file as the "
                "suite judged it; they are numbered from its first line, and no "
                "line of it is marked.)")
_GAP = " " * 10

#: The seats that compose lines of both sides without reading them. A unit
#: whose outcome history holds one of their ACCEPTED candidates is posed
#: again when a later round replaced it — as every unit the deterministic
#: class resolved is (``composed_units``).
COMPOSING_PROVENANCES = frozenset({
    "combination_search",
    "deterministic_framed_union",
    "deterministic_structural",
    "deterministic_docs_union",
    "deterministic_list_union",
    "ordered_splice",
    "deterministic_source_cur_rep",
    "deterministic_source_rep_cur",
    "deterministic_source_shared",
    "deterministic_source_union",
})

#: Composed units one step re-poses: those the suite's failing lines
#: locate go first, the rest in file order. Each pose is one model call
#: and, when its answer compiles, one gate.
MAX_POSED = 3
#: Unions one step mirrors, each at one gate when it compiles
MAX_MIRRORED = 2
#: Lines of the suite's words the rung reads: to locate a unit among the
#: composed ones, and to show beside the rejected resolution
_EVIDENCE_LINES = 8
#: The record of a landed model's ask
_MODEL_SEAT = {
    "candidate": "model", "provenance": WEAVE_PROVENANCE,
    "explanation": ("the suite rejected the resolution the flow produced; "
                    "the model's merge of both sides passes the gate"),
    "gauntlet": "the model's merge passes the whole-file gauntlet"}


def composed_units(outcomes) -> list[tuple]:
    """``(outcome, unit, candidate)`` for every active accepted marker unit
    whose shipped text the deterministic class resolved and that is not
    empty: a composing seat's text, a side the flow took verbatim, the
    empty-side rule's keep. The class is the provenance registry's own
    (a decorated stamp reads through its base); a unit the model resolved
    is not offered again. So is a unit one of the composing seats resolved
    and a later round replaced."""
    from capybase.provenance import provenance_mechanism
    out = []
    for ou in outcomes or ():
        if getattr(ou, "superseded", False):
            continue
        unit = getattr(ou, "unit", None)
        cand = getattr(ou, "accepted", None)
        if unit is None or cand is None or unit.marker_span is None:
            continue
        kind = provenance_mechanism(getattr(cand, "provenance", None))
        if not (kind == "deterministic" or _replaced_composition(ou, cand)):
            continue
        text = getattr(cand, "resolved_text", "") or ""
        if not text.strip():
            continue
        out.append((ou, unit, cand))
    return out


def _replaced_composition(ou, cand) -> bool:
    """The outcome's history holds a composing seat's ACCEPTED candidate and
    the shipped one is another text: a later round replaced the composition
    after the unit's own resolve had accepted it. A file-level repair reads
    a gate failure — a compile error, a cross-unit check — never the suite's
    words on the composition, which is what this rung adds."""
    for att in getattr(ou, "resolution_attempts", None) or ():
        if getattr(att, "decision", None) != "accept":
            continue
        was = getattr(att, "candidate", None)
        if was is None:
            continue
        if getattr(was, "provenance", None) not in COMPOSING_PROVENANCES:
            continue
        if (getattr(was, "candidate_id", None) != getattr(cand, "candidate_id", None)
                or (getattr(was, "resolved_text", "") or "")
                != (getattr(cand, "resolved_text", "") or "")):
            return True
    return False


def _gaps(accepted, posed, path, evidence,
          judged: "str | None" = None) -> "list[int | None]":
    """For each unit of ``posed``, the gap between its lines and the
    nearest evidence line that locates it; None for a unit no line locates.

    A line number in the suite's words is true of the file it judged, and
    the unit is located in that file as the marks locate it
    (``_located``, given as ``judged``). Without that file the unit's
    range in a fresh composition of the accepted texts stands in.

    An evidence line that names this file and a line of it locates the
    unit whose range holds that line (gap 0), or the one nearest to it
    within the repair seed's proximity (a compiler reports a construct's
    error at its use); a line another unit's range holds is that unit's.
    A line of another file, or one no unit lies near, locates nothing. A
    buffer that cannot be spliced locates nothing."""
    from capybase.resolution_engine import own_file_line
    lines = [n for n in (own_file_line(str(x), path) for x in evidence or ())
             if n]
    if not lines or not posed:
        return [None] * len(posed)
    try:
        ranges = _located(accepted[0][0].original_worktree_text or "",
                          accepted, judged)
    except Exception:  # noqa: BLE001 — a buffer that cannot be spliced
        return [None] * len(posed)      # locates nothing

    def _distance(unit):
        here = ranges.get(unit.unit_id)
        if not here:
            return None
        lo, hi = here
        best = None
        for n in lines:
            at = n - 1
            inside = lo <= at <= hi
            if not inside and any(o != here and o[0] <= at <= o[1]
                                  for o in ranges.values()):
                continue
            gap = 0 if inside else (lo - at if at < lo else at - hi)
            if gap <= _SEED_PROXIMITY_TOLERANCE:
                best = gap if best is None else min(best, gap)
        return best

    return [_distance(unit) for _ou, unit, _c in posed]


def located_first(accepted, posed, path, evidence,
                  judged: "str | None" = None) -> list:
    """``posed`` with the units the evidence locates first; the rest follow
    in their file order. Of the units a line locates, the nearest goes
    first. The step poses at most ``MAX_POSED`` units: in file order
    a located unit past that number would never be asked. ``judged`` is
    the file as the suite judged it (``_gaps``)."""
    gap = _gaps(accepted, posed, path, evidence, judged)
    # the located units by their distance to the nearest line, then the
    # rest; a sort on the index is stable, so each group keeps file order
    return [posed[i] for i in sorted(
        range(len(posed)),
        key=lambda i: (1, 0) if gap[i] is None else (0, gap[i]))]


def _accepted_in(result, path) -> list:
    """``(unit, candidate)`` for the path's active accepted marker units."""
    return [(ou.unit, ou.accepted) for ou in (result.outcomes or [])
            if not getattr(ou, "superseded", False)
            and ou.accepted is not None and ou.unit.path == path
            and ou.unit.marker_span is not None]


def path_order(result, here, evidence, judged_of=None) -> list:
    """The files of ``here``, each once: those an evidence line locates a
    composed unit of first, the rest in the order they came.

    The step's asks are few (``MAX_POSED``) and shared by its files, and a
    file served later gets what is left. So the located units go first
    here as they do within a file (``located_first``): in file order a
    located unit in the second file would never be asked. ``judged_of``
    gives each file as the suite judged it, or None."""
    first, rest = [], []
    for path in dict.fromkeys(unit.path for _ou, unit, _c in here):
        in_file = [(ou, unit, cand) for ou, unit, cand in here
                   if unit.path == path]
        try:
            gap = _gaps(_accepted_in(result, path), in_file, path, evidence,
                        judged_of(path) if judged_of is not None else None)
            found = any(g is not None for g in gap)
        except Exception:  # noqa: BLE001 — nothing located is file order
            found = False
        (first if found else rest).append(path)
    return first + rest


def _judged_file(orch, path) -> "str | None":
    """The file as the suite judged it, read where it stands: None when it
    was never hashed, cannot be read, or has moved on since."""
    sha = (getattr(orch, "_seam_entry_file_shas", None) or {}).get(path)
    if not sha:
        return None
    try:
        raw = (Path(str(orch.git.repo)) / path).read_bytes()
    except OSError:
        return None
    return judged_text(raw, sha)


# ---------------------------------------------------------------------------
# the block: the resolution the suite rejected, and where it failed
# ---------------------------------------------------------------------------


def judged_text(snapshot: "bytes | None", sha: "str | None") -> "str | None":
    """The file as the suite judged it, when those bytes are still the
    file's.

    The seam hashed each merged file when it took the suite's words. A line
    number in them is true of that file alone: a file that has moved on
    since — or was never hashed — places no line and marks nothing."""
    if snapshot is None or not sha:
        return None
    if hashlib.sha1(snapshot).hexdigest() != sha:
        return None
    return snapshot.decode("utf-8", "surrogateescape")


def mirror_union(unit, cand, base: "str | None") -> "tuple[str, str] | None":
    """The other order of a union of two additions, and the provenance of
    that order; None when the shipped text is not such a union.

    Both sides added lines where the base held none, and the shipped text
    is exactly the current side's lines and then the replayed side's — or
    the other way around (sqlite-history-0060: the combination search
    shipped one order and the human's resolution is the other). Nothing in
    the inputs orders the two additions, so the other order is as much a
    candidate as the one the suite rejected. A base region that is not
    known, one that holds a line — a line between the additions orders
    them — a side that added nothing, or a text that is anything else
    derives nothing. The gate judges the mirror; nothing here does."""
    if base is None or newline_lines(base):
        return None
    text = getattr(cand, "resolved_text", "") or ""
    shipped = newline_lines(text)
    cur = newline_lines(side_text(unit, "current"))
    rep = newline_lines(side_text(unit, "replayed"))
    if not cur or not rep:
        return None
    if shipped == cur + rep:
        order, lines = "deterministic_source_rep_cur", rep + cur
    elif shipped == rep + cur:
        order, lines = "deterministic_source_cur_rep", cur + rep
    else:
        return None
    mirror = "\n".join(lines) + ("\n" if text.endswith("\n") else "")
    return None if mirror == text else (mirror, order)


def _mirror_of(unit, cand, sides: dict):
    """``(text, provenance)`` of the unit's mirror when the region's own
    base is known — from the unit, or from the stage sides through a diff3
    — and the shipped text is a union of two additions."""
    from capybase.composition_guard import region_base_texts
    try:
        base_file = (getattr(getattr(unit, "base", None), "text", "") or "")
        (base,) = region_base_texts([unit], base_file, sides or None)
    except Exception:  # noqa: BLE001 — an underivable base derives nothing
        return None
    return mirror_union(unit, cand, base)


#: occurrences of a unit's lines examined in a file before the search for
#: them stops and the unit is left unplaced
_RUN_HITS = 2000


def _run_at(text: str, lines: list) -> "int | None":
    """The 1-based line of ``text`` at which ``lines`` stand as one
    contiguous run of its lines, when they stand there exactly once; None
    otherwise.

    The search is bounded. A short text is a fragment of many longer lines
    of a large file, and each occurrence is examined for being a line of
    its own; past ``_RUN_HITS`` of them the search stops and the unit is
    left unplaced — nothing is placed on a guess."""
    if not text or not lines:
        return None
    needle = "\n".join(lines)
    found: list = []
    seen = 0
    at = text.find(needle)
    while at >= 0 and len(found) < 2:
        seen += 1
        if seen > _RUN_HITS:
            return None
        end = at + len(needle)
        if ((at == 0 or text[at - 1] == "\n")
                and (end == len(text) or text[end] == "\n")):
            found.append(text.count("\n", 0, at) + 1)
        at = text.find(needle, at + 1)
    return found[0] if len(found) == 1 else None


def _located(original: str, accepted: list,
             judged: "str | None") -> dict:
    """``unit_id`` -> the unit's range of lines in the file the suite
    judged, 0-based and inclusive.

    A fresh composition of the accepted texts that IS that file gives each
    unit's range by construction. Any other file (a pass rewrote comments,
    a transport rebuilt it) is searched for the one run of the unit's lines:
    a unit whose lines stand there more than once, or not at all, is
    absent, and nothing of it is placed. Without the judged file the
    composition is all there is, and its ranges stand in."""
    out: dict = {}
    spans = [(u.marker_span, c.resolved_text) for u, c in accepted]
    try:
        composed, entries = splice_all_resolutions_with_ranges(original, spans)
    except Exception:  # noqa: BLE001 — a buffer that cannot be spliced
        composed, entries = None, []
    if judged is None or composed == judged:
        for (u, _c), (_span, rng) in zip(accepted, entries):
            if isinstance(rng, (tuple, list)) and len(rng) >= 2:
                out[u.unit_id] = (rng[0], rng[1])
        return out
    for u, c in accepted:
        rows = newline_lines(c.resolved_text)
        at = _run_at(judged, rows)
        if at is not None:
            out[u.unit_id] = (at - 1, at - 1 + len(rows) - 1)
    return out


def placements(original: str, accepted: list, judged: "str | None") -> dict:
    """``unit_id`` -> the 1-based line of the file the suite judged at
    which the unit's text stands (``_located``); nothing when that file
    is not at hand."""
    if judged is None:
        return {}
    return {unit_id: lo + 1
            for unit_id, (lo, _hi) in _located(original, accepted, judged).items()}


def _shown(count: int, marks: dict, bounded: bool) -> list:
    """The indexes of the resolution's lines the block shows: all of them.
    The bounded form, for a window that cannot hold the whole ask, keeps a
    resolution no longer than ``_FULL_LINES`` whole and a longer one around
    its marked lines (from its first line when none is marked)."""
    if not bounded or count <= _FULL_LINES:
        return list(range(count))
    if not marks:
        return list(range(_FULL_LINES))
    keep: set = set()
    for i in marks:
        keep.update(range(max(0, i - _NEAR_MARK), min(count, i + _NEAR_MARK + 1)))
    return sorted(keep)


def _flat(message: str) -> str:
    return str(message).replace("\n", " ")[:_CONTEXT_CHARS]


def _count(n: int) -> str:
    return "named once" if n == 1 else f"named {n} times"


def _around(file_lines: list, n: int) -> list:
    """The file's lines around its line ``n``, the line itself pointed out."""
    out = []
    for k in range(max(1, n - _AROUND_OUTSIDE), min(len(file_lines), n + _AROUND_OUTSIDE) + 1):
        text = file_lines[k - 1]
        cut = text[:_CONTEXT_CHARS] + ("…" if len(text) > _CONTEXT_CHARS else "")
        out.append(f"          {k:>6}| {'>> ' if k == n else '   '}{cut}")
    return out


def _where_it_lies(starts: dict, accepted: list, n: int, unit) -> str:
    """What the file's line ``n`` is, when it is not the posed unit's: a
    resolved conflict's line when one placed there holds it; otherwise a
    line the merge leaves as it is — said plainly only when every unit of
    the file was placed."""
    for other, cand in accepted:
        if other.unit_id == unit.unit_id:
            continue
        at = starts.get(other.unit_id)
        if at is not None and at <= n < at + len(newline_lines(cand.resolved_text)):
            return "inside another resolved conflict of this file"
    if all(u.unit_id in starts for u, _c in accepted):
        return "a line this merge leaves as it is"
    return "outside every resolved conflict of this file that could be placed in it"


def _framing(marked: bool) -> str:
    lead = ("Resolve the conflict again from the two sides above. The previous\n"
            "resolution is material to judge, not a text to patch, and it is not\n"
            "itself an answer: the suite has already failed on it. The cause may be\n")
    return lead + (
        "the marked line, another line of it, or the way the conflict was\n"
        "resolved as a whole, and a different resolution may never cause the\n"
        "failure. Keep of it what the sides support and resolve the rest your\n"
        "own way: a side's intent can be carried by other lines than the\n"
        "ones that side wrote.\n" if marked else
        "any line of it, or the way the conflict was resolved as a whole,\n"
        "and a different resolution may never cause the failure. Keep of it\n"
        "what the sides support and resolve the rest your own way: a side's\n"
        "intent can be carried by other lines than the ones that side wrote.\n")


def previous_resolution_block(unit, cand, *, start=None, judged=None,
                              evidence=(), accepted=(), starts=None,
                              bounded=False) -> str:
    """What the flow shipped for this conflict and what the suite said of it.

    The resolution's lines, numbered as the merged file holds them when
    ``start`` (its first line in the file the suite judged, see
    :func:`placements`) is known and from its own first line otherwise, each
    tagged with the side whose line it is; the line the suite named, marked,
    when ``judged`` places it inside the resolution; the suite's words, one
    entry per line they name, and a line they name outside the resolution
    shown where it lies. Last, the ask: to resolve the conflict again, with
    the previous resolution as material and not as a text to patch.

    ``bounded`` is the form for a model whose window cannot hold the whole
    ask (:func:`_shown`). Nothing here decides whether a line is at fault:
    a mark says that the suite's words named it."""
    from capybase.resolution_engine import own_file_line
    path = getattr(unit, "path", None)
    lines = newline_lines(getattr(cand, "resolved_text", "") or "")
    words = [str(x) for x in (evidence or ()) if str(x).strip()]
    named: dict = {}      # a line of this file -> the words naming it
    rest: list = []
    for raw in words:
        n = own_file_line(raw, path) if judged is not None else None
        if n is None:
            rest.append(raw)
        else:
            named.setdefault(n, []).append(raw)
    marks: dict = {}      # index of a line of the resolution -> the words naming it
    outside: dict = {}    # a line of the file, outside the resolution -> the words
    for n, msgs in named.items():
        if start is not None and start <= n < start + len(lines):
            marks[n - start] = msgs
        else:
            outside[n] = msgs

    out = [_HEADER]
    taken = taken_side(unit, "\n".join(lines))
    if taken is not None:
        out.append(f"That resolution is the {taken.upper()} side, verbatim.")
    out.append("")
    if start is None:
        out.append(_NOT_AT_HAND if judged is None else _NOT_IN_FILE)
    cur = set(newline_lines(side_text(unit, "current")))
    rep = set(newline_lines(side_text(unit, "replayed")))
    shown = _shown(len(lines), marks, bounded)
    if shown and shown[0] > 0:
        out.append(f"{_GAP}… ({shown[0]} lines not shown) …")
    last = None
    for i in shown:
        if last is not None and i != last + 1:
            out.append(f"{_GAP}… ({i - last - 1} lines not shown) …")
        tag = ("C" if lines[i] in cur else "") + ("R" if lines[i] in rep else "") or "-"
        num = start + i if start is not None else i + 1
        out.append(f"{tag:>2} {num:>6}| {MARK} {lines[i]}" if i in marks
                   else f"{tag:>2} {num:>6}| {lines[i]}")
        last = i
    if shown and shown[-1] < len(lines) - 1:
        out.append(f"{_GAP}… ({len(lines) - 1 - shown[-1]} lines not shown) …")
    if not lines:
        out.append("(the resolution is empty)")

    out.append("")
    if not words:
        out.append("The suite named no test: it died before reporting one.")
    else:
        out.append("The suite's words:" if named
                   else "The suite named no line of this file. Its words:")
        entries = []
        for n, msgs in outside.items():
            entries.append((n, f"at file line {n}, outside this resolution — "
                               f"{_where_it_lies(starts or {}, list(accepted), n, unit)} "
                               f"({_count(len(msgs))}):", msgs, n))
        for i, msgs in marks.items():
            entries.append((start + i, f"at file line {start + i}, inside this "
                                       f"resolution ({_count(len(msgs))}):", msgs, None))
        entries.sort(key=lambda e: e[0])
        entries += [(None, raw, [], None) for raw in rest]
        file_lines = newline_lines(judged)
        with_context = 0
        for _n, head, msgs, ctx in entries[:_MAX_WORDS]:
            out.append(f"  - {head}")
            for m in list(dict.fromkeys(msgs))[:_WORDS_PER_LINE]:
                out.append(f"      {_flat(m)}")
            if ctx is not None and file_lines and with_context < _OUTSIDE_SHOWN:
                out.extend(_around(file_lines, ctx))
                with_context += 1

    out.append("")
    out.append(_framing(bool(marks)))
    return "\n".join(out) + "\n\n"


def try_reopen_composed(orch, result) -> bool:
    """The run loop's rung. True only when the same gate passed on the
    model's merge; the composition then no longer stands."""
    reason = (getattr(orch, "_seam_entry_reason", None)
              or getattr(orch, "_last_gate_reason", None) or "")
    if not reason.startswith(SUITE_FAILED):
        return False
    latch = getattr(orch, "_composition_reopen_latch", None)
    if latch is None:
        latch = orch._composition_reopen_latch = set()
    if orch.step in latch:
        return False
    latch.add(orch.step)
    here = composed_units(getattr(result, "outcomes", None))
    if not here:
        _emit(orch, DECLINED, path=None, candidate=None, stage="entry",
              reason="no_composed_unit")
        return False
    evidence = evidence_lines(orch, _EVIDENCE_LINES)
    served = path_order(result, here, evidence,
                        judged_of=lambda p: _judged_file(orch, p))
    if served != file_order(here):
        # the file order would have spent the step's asks elsewhere
        _emit(orch, ORDERED, path=served[0], candidate=None, stage="entry",
              reason="a failing line lies in a unit of this file",
              units=[u.unit_id for _o, u, _c in here
                     if u.path == served[0]][:MAX_POSED])
    # The step's two budgets, shared by its files: what one file spends,
    # the next does not have. And the step's best tree so far, by the
    # gate's failures on it: a pose that removes failures and adds none
    # is kept against it, in whatever file the rung is. ``evidence`` is
    # one list for the step's files too, and a keep rewrites it in place
    # (``_progress``): the asks that follow, in any file, carry the gate's
    # words on the tree they stand on.
    left = {"posed": MAX_POSED, "mirrored": MAX_MIRRORED}
    best = {"lines": evidence_lines(orch, None)}
    return rung_paths(
        orch, here,
        lambda path, _here: _reopen_path(
            orch, result, path, here, evidence, left, best),
        declined=DECLINED, order=served,
        stop=lambda: left["posed"] <= 0 and left["mirrored"] <= 0)


def _reopen_path(orch, result, path, here, evidence, left, best) -> bool:
    """Pose the composed units of one file. ``left`` is the step's to spend
    — ``posed`` model calls and ``mirrored`` gates — which this path draws
    on; a later file gets what remains. ``best`` holds the gate's failures
    on the step's best tree so far."""
    from capybase.test_execution import gate_stash

    accepted = _accepted_in(result, path)
    from capybase.orchestrator import round_complete
    if not accepted:
        return False
    original = accepted[0][0].original_worktree_text or ""
    if not original.strip():
        return False
    language = accepted[0][0].language
    in_file_order = [(ou, unit, cand) for ou, unit, cand in here
                     if unit.path == path]
    target = Path(str(orch.git.repo)) / path

    # The file as the rung entered on it: its bytes go back on every
    # decline, and the gate's verdict on them with them. An absent file is
    # one case; any other read error declines the rung here.
    try:
        entered = CandidateFile(orch, target)
    except OSError as exc:
        _emit(orch, DECLINED, path=path, candidate=None, stage="snapshot",
              reason=f"{type(exc).__name__}: {exc}"[:160],
              units=[u.unit_id for _o, u, _c in in_file_order][:8])
        return False
    # A line number in the suite's words is true of the file it judged:
    # the order locates the units there, as the marks below do.
    judged = judged_text(entered.snapshot,
                         (getattr(orch, "_seam_entry_file_shas", None)
                          or {}).get(path))
    ordered = located_first(accepted, in_file_order, path, evidence, judged)

    def _regrid():
        """Read the file the gate judged and the units' places in it
        again, on the tree the rung stands on. A keep moves that tree on,
        and it is the keeping gate's file now — the one its words, the
        evidence from the keep on, place lines in. The asks that follow
        were numbering lines and marking the suite's in the file as it
        stood before."""
        nonlocal judged, starts
        judged = entered.snapshot.decode("utf-8", "surrogateescape")
        try:
            starts = placements(original, accepted, judged)
        except Exception:  # noqa: BLE001 — nothing placed is nothing marked
            starts = {}

    def _ids(items):
        return [u.unit_id for _o, u, _c in items]

    def _rest(items, tried):
        """The units of ``items`` not yet tried, the ones the evidence
        locates first. Called after a keep: the gate's words are the kept
        tree's now and the file they place lines in is the kept one,
        where a keep removes failures and the one left often lies in
        another unit. On the order derived at entry a unit past the
        first ``MAX_POSED`` that the words now locate went unasked. The
        step's budgets bound the calls, as at entry."""
        rest = [x for x in items if x[1].unit_id not in tried]
        return located_first(accepted, rest, path, evidence, judged)

    if _ids(ordered) != _ids(in_file_order):
        _emit(orch, ORDERED, path=path, candidate=None, stage="entry",
              reason="a failing line lies in a composed unit",
              units=_ids(ordered[:MAX_POSED]))
    posed = ordered[:MAX_POSED]

    def _decline(candidate, stage, why, unit=None, **extra):
        _emit(orch, DECLINED, path=path, candidate=candidate, stage=stage,
              reason=why,
              units=([unit.unit_id] if unit is not None
                     else [u.unit_id for _o, u, _c in posed][:8]),
              **extra)

    sides: dict = {}
    pristine = None
    try:
        sides = orch._stall_stage_sides(path) or {}
        pristine = [t for t in sides.values() if (t or "").strip()] or None
    except Exception:  # noqa: BLE001 — the sides are advisory evidence
        pristine = None
    # the gauntlet builds from disk: a candidate goes on the worktree first
    # and this file goes back when it has judged
    _restore = entered.restore
    _verify = entered.verify(
        path=path, language=language, original=original, pristine=pristine)

    def _progress():
        """The leave ``land`` asks for after a failed gate: the gate's
        failures on the candidate's tree against the best tree's so far.
        The gate's evidence is a set of failures, and a candidate that
        removes failures and adds none is progress — a mirror or a pose
        alike: kept, and the rung goes on from the better tree (two units
        break the suite, and no single re-posing could pass a gate that
        still judged the other). One that adds a failure, or that the
        gate's lines cannot place, is declined as any other failed
        candidate."""
        now = [str(x) for x in
               (getattr(orch, "_last_gate_error_lines", None) or []) if x]
        before = best["lines"]
        if not now or not before or not set(now) < set(before):
            return ""
        gone = len(set(before) - set(now))
        best["lines"] = now
        # the gate's words on this tree are the suite's words from here:
        # the entry's were true of a tree that still had the failures
        # this one no longer has
        evidence[:] = now[:_EVIDENCE_LINES]
        # the tree the rung stands on is this one now: a later decline
        # puts it back, not the tree the rung entered on
        entered.snapshot = target.read_bytes()
        entered._verdict = gate_stash(orch)
        return (f"{len(now)} failures where the tree before had "
                f"{len(before)}: none new, {gone} gone; the gate still fails")

    # Before any model is asked: the mirror of a union of two additions. The
    # suite rejected one order of lines the inputs do not order; the other
    # order is a candidate on the same evidence, and costs no model call.
    # The mirrors walk the whole order of the file: a union standing past
    # the units the ask would pose was never mirrored, with the step's
    # mirror gates unspent. The step's mirror budget alone bounds them.
    # The mirrors and the poses take their next unit from the front of a
    # list a keep derives again (``_rest``): a list reordered under an
    # index would skip units and try others twice.
    mirrors = list(ordered)
    mirrored: set[str] = set()
    while mirrors:
        ou, unit, cand = mirrors[0]
        mirrors = mirrors[1:]
        mirrored.add(unit.unit_id)
        if left["mirrored"] <= 0:
            break
        mirror = _mirror_of(unit, cand, sides)
        if mirror is None:
            continue
        left["mirrored"] -= 1
        text, order = mirror
        # The mirror's splice is the mirror's own to fail, as the model's
        # is below: one that raised ended every ask of the step.
        try:
            spans = file_spans(accepted, {unit.unit_id: text})
            buffer = splice_all_resolutions(original, spans)
        except Exception as exc:  # noqa: BLE001 — the model's ask follows
            _decline("mirror", "splice",
                     f"{type(exc).__name__}: {exc}"[:120], unit)
            continue
        val = _verify(spans, buffer)
        if not val.passed:
            _decline("mirror", "verify", str(
                (getattr(val, "hard_failures", None) or [""])[0])[:160]
                or "verify failed", unit)
            continue
        landed = _land(orch, result, path, buffer, ou, unit,
                       cand.model_copy(update={"resolved_text": text}),
                       text, val, _decline, _restore, seat=_mirror_seat(order),
                       progress=_progress)
        if landed is True:
            return True
        if landed == "kept":
            # the next mirror is spliced with this one standing in the
            # file, and is the one the kept tree's words locate
            accepted = _accepted_in(result, path)
            _regrid()
            mirrors = _rest(ordered, mirrored)
            continue
        _restore()

    from capybase.resolution_engine import build_resolve_prompt
    engine = orch.resolution_engine
    cfg = getattr(engine, "config", None)
    # a window the config does not state is no window: no ask is declined
    # over it, and nothing caps the reply
    window = int(getattr(cfg, "context_window", 0) or 0)
    model_max = int(getattr(cfg, "max_tokens", 0) or 0) or 2048
    budget = getattr(engine, "token_budget", None)
    try:
        starts = placements(original, accepted, judged)
    except Exception:  # noqa: BLE001 — nothing placed is nothing marked
        starts = {}

    def _ask(unit, cand, budget, bounded: bool) -> str:
        context = orch.context_builder.build(unit)
        return build_resolve_prompt(
            unit, context, budget=budget, previous=previous_resolution_block(
                unit, cand, start=starts.get(unit.unit_id), judged=judged,
                evidence=evidence, accepted=accepted, starts=starts,
                bounded=bounded))

    poses = list(posed)
    asked: set[str] = set()
    while poses:
        ou, unit, cand = poses[0]
        poses = poses[1:]
        asked.add(unit.unit_id)
        if left["posed"] <= 0:
            break
        out_tok = max(256, estimate_tokens(side_text(unit, "current"))
                      + estimate_tokens(side_text(unit, "replayed")))
        # The fitter makes room to its own number (the window less the
        # engine's reserve) and the guard below reads another (the window
        # less the reply). When the reply is the larger holdback, the ask is
        # fitted to the guard's number too: a unit whose context could give
        # way is then asked, not declined for want of that room.
        ask_budget = budget
        if budget is not None and budget.enabled:
            ask_budget = budget.model_copy(update={"reserved_for_completion": max(
                budget.reserved_for_completion, 256 + out_tok)})
        try:
            prompt = _ask(unit, cand, ask_budget, bounded=False)
        except Exception as exc:  # noqa: BLE001 — the prompt is this rung's
            _decline("model", "prompt",
                     f"prompt_failed: {type(exc).__name__}: {exc}"[:120], unit)
            continue
        prompt_tok = estimate_tokens(prompt)
        if not window_fits(prompt_tok, out_tok, window):
            # The whole ask does not fit this model's window: the resolution
            # around the lines the suite named, the count of what was left
            # out stated. The window is the smaller thing here, not the ask.
            try:
                shorter = _ask(unit, cand, ask_budget, bounded=True)
            except Exception as exc:  # noqa: BLE001 — as above
                _decline("model", "prompt",
                         f"prompt_failed: {type(exc).__name__}: {exc}"[:120], unit)
                continue
            if shorter != prompt:
                prompt, prompt_tok = shorter, estimate_tokens(shorter)
        if not window_fits(prompt_tok, out_tok, window):
            _decline("model", "prompt", "prompt_over_window", unit,
                     prompt_tokens=prompt_tok, output_tokens=out_tok,
                     window=window)
            continue
        left["posed"] -= 1      # spent at the call, not at the candidate
        try:
            resp = round_complete(orch, prompt, key=unit.unit_id,
                                  json_mode=False,
                                  max_tokens=reply_budget(
                                      prompt_tok, output_tokens=out_tok,
                                      window=window, model_max=model_max))
            raw = resp.text if hasattr(resp, "text") else str(resp)
        except Exception as exc:  # noqa: BLE001 — a failed call declines
            _decline("model", "prompt", "model_call_failed", unit,
                     error=f"{type(exc).__name__}: {exc}"[:120])
            continue
        try:
            merge = engine._candidate_from_response(
                unit, f"{MECHANISM}.model", resp)
        except Exception as exc:  # noqa: BLE001 — an unreadable reply declines
            _decline("model", "reply",
                     f"coerce_failed: {type(exc).__name__}: {exc}"[:120], unit)
            continue
        text = getattr(merge, "resolved_text", "") or ""
        kind = getattr(merge, "failure_kind", "") or ""
        if kind:
            _decline("model", "reply", kind, unit, reply_head=raw[:300])
            continue
        if getattr(merge, "needs_human", False):
            _decline("model", "reply", "needs_human", unit, reply_head=raw[:300])
            continue
        if not text.strip():
            _decline("model", "reply", "empty", unit, reply_head=raw[:300])
            continue
        if text.strip() == (getattr(cand, "resolved_text", "") or "").strip():
            _decline("model", "reply", "same_text", unit, reply_head=raw[:300])
            continue
        if taken_side(unit, text) is not None:
            _decline("model", "reply", "side_echo", unit, reply_head=raw[:300])
            continue
        # The unit's splice is the unit's own to fail, as its prompt, its
        # call and its coercion are: one span the candidate cannot be
        # placed in ended every remaining ask of the step.
        try:
            spans = file_spans(accepted, {unit.unit_id: text})
            buffer = splice_all_resolutions(original, spans)
        except Exception as exc:  # noqa: BLE001 — the next unit is still asked
            _decline("model", "splice",
                     f"{type(exc).__name__}: {exc}"[:120], unit,
                     reply_head=raw[:300])
            continue
        val = _verify(spans, buffer)
        if not val.passed:
            _decline("model", "verify", str(
                (getattr(val, "hard_failures", None) or [""])[0])[:160]
                or "verify failed", unit, reply_head=raw[:300])
            continue
        landed = _land(orch, result, path, buffer, ou, unit, merge,
                       text, val, _decline, _restore, progress=_progress)
        if landed is True:
            return True
        if landed == "kept":
            # the next pose is spliced with this answer standing in it,
            # and is the one the kept tree's words locate
            accepted = _accepted_in(result, path)
            _regrid()
            poses = _rest(ordered, asked)[:MAX_POSED]
            continue
        _restore()
    _restore()
    return False


def _mirror_seat(order: str) -> dict:
    return {"candidate": "mirror", "provenance": order,
            "explanation": ("the suite rejected one order of two additions; "
                            "the other order passes the gate"),
            "gauntlet": "the other order of the two additions passes the "
                        "whole-file gauntlet"}


def _land(orch, result, path, buffer: str, ou, unit, merge,
          text: str, val, _decline, _restore, *, seat=None,
          progress=None) -> "bool | str":
    """Land the unit's candidate (``reopen_common.land``) and let the same
    gate judge. On a failed gate the previous resolution stands again —
    unless ``progress`` keeps the candidate as an improvement, and then
    ``"kept"`` returns and nothing is restored.

    ``seat`` names the candidate being landed — the model's ask (the
    default) or the mirror — with the provenance and the words its record
    carries. A raise inside the landing puts the file, the outcome and the
    patched list back before it reaches the rung's belt. On a failed gate
    the caller restores: the previous resolution stands again on the tree
    the seam judged."""
    seat = seat or _MODEL_SEAT
    landed = land(
        orch, result, path, buffer, val,
        [(ou, merge.model_copy(update={
            "candidate_id": f"{unit.unit_id}:{MECHANISM}.{seat['candidate']}",
            "resolved_text": text,
            "provenance": seat["provenance"],
            "prompt_version": f"{MECHANISM}.{seat['candidate']}",
            "explanation": seat["explanation"],
        }))],
        mechanism=MECHANISM, candidate=seat["candidate"],
        gauntlet=seat["gauntlet"], restore=_restore, progress=progress)
    if landed is True:
        _emit(orch, REOPENED, path=path, candidate=seat["candidate"], stage="gate",
              reason=None, units=[unit.unit_id])
        return True
    if landed:
        _emit(orch, KEPT, path=path, candidate=seat["candidate"], stage="gate",
              reason=str(landed), units=[unit.unit_id])
        return "kept"
    _decline(seat["candidate"], "gate", "the gate still fails", unit, reply_head=None)
    return False
