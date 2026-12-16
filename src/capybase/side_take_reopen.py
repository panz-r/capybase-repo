"""Re-open a side-taken unit when the gate fails on the take.

The source portfolio orders its side candidates by the file's era and
accepts the first the build passes. On php-history-0050 the third of three
add/add blocks went to current's three lines; the fifteen-line null-safe
rewrite the replayed commit carried is what one test checks. The suite
failed, and the repair ladder had nowhere to go: its cluster is the failing
test's file, and a test file is never the repair.

This rung sits in the run loop's gate-failure ladder, after micro-CEGIS and
the causal loop and before the context-fault round, and fires when the gate
failed and indicted the candidate, whichever stage failed. The seam captures
that indictment before any rung runs, with the failing stage's own reason; a
build stage that failed without indicting (the environment's failure) holds
the rung back as before. The gate is one gate with two stages: a composition
the build rejects has its own door (the whole-file repair round re-resolves
it with the compile error in view), and a take has none but this one — a
link error names no line for the marker-scoped side pick, so a take that
failed the build was offered nowhere (php-history-0036). The cluster is the
step's side-taken units —
marker units whose accepted text IS one side verbatim — and the candidates,
each judged by the same build-and-suite gate, are:

1. the other side, for every side-taken unit of the file at once (a pure
   flip: no model);
2. one bounded model weave over the side-taken units with the failing
   stage's words named, spliced like any resolution and whole-file verified.

Behind a whole-file side takeover (``takeover_side_taken_units``) the file
on the tree is the side the takeover wrote, and both candidates are composed
on that text: each taken region is found in it by its own lines, once. A
takeover that replaced resolved units leaves their outcomes behind it; one
that resolved no unit (the phase-1 fast path) leaves none, and the regions
are then the step's own units. The
marker text's composition is the buffer the takeover replaced, and a
takeover taken because that buffer did not build hands every candidate
composed on it the same build error, on a line no region holds
(sqlite-history-0091). A re-merged take is not the marker text's composition
either, so it lands as the takeover did: on the whole-file outcome.

A whole-file repair leaves the same shape behind it — the units it replaced
superseded, the file on the tree its text — and its text is no side's whole
file (php-history-0028: an arity repair fixed a call the build had rejected,
in a file whose two blocks had each taken a side; both rungs declined for
want of an active unit). There each unit goes on its own record: one whose
accepted text is an arm verbatim, and whose arm still stands in the repaired
text once, takes both candidates composed on that text — the repair's own
edits stay in each. An arm the repair rewrote names no region and the unit
stays behind it.

A candidate lands only when the gate passes on it. Every decline restores
the pre-rung worktree bytes, the units' accepted candidates and the gate's
verdict on that tree, and journals ``side_take_reopen_declined`` with its
reason. Latched once per step. Nothing here vets its own candidate beyond
the splice checks every resolution passes through the whole-file gauntlet;
the gate decides.

The empty-side rule's units are side-taken too. When exactly one arm of a
block is blank, that rule keeps one option of ``{"", the other arm}``, so a
side was taken either way — the blank arm's deletion, or the survivor's
content — and a suite failure on that take had nowhere to go here (php-
history-0120: the replayed side deleted a block the current side had
fixed; the causal plans only edited test files and were refused). Those
units are recognised by the provenance the rule records
(:data:`EMPTY_SIDE_PROVENANCE`), never by the text's shape, and they take
both candidates like any others: the flip is the rule's OTHER option, and
the weave is told which arm is the deletion.
"""
from __future__ import annotations

from pathlib import Path
from capybase.adapters.llm_openai import TRUNCATED_FINISH
from capybase.adapters.parsers import (
    _iter_fenced_blocks,
    fence_run_for,
    normalize_model_nbsp,
    splice_all_resolutions,
)
from capybase.adjudication_prompts import _fence_safe
from capybase.composition_guard import region_base_texts
from capybase.conflict_model import estimate_tokens, reply_budget, window_fits
from capybase.diagnostic_text import _failure_summary
from capybase.reopen_common import (
    CandidateFile,
    emit as _emit,
    evidence_lines,
    file_spans,
    land,
    other_side,
    rung_paths,
    side_text,
    taken_side,
)
from capybase.union_text import newline_lines
from capybase.test_execution import SUITE_FAILED

MECHANISM = "side_take_reopen"
REOPENED = "side_take_reopened"
DECLINED = "side_take_reopen_declined"
WEAVE_PROVENANCE = "model_side_take_reopen"


#: The provenance the empty-side rule mints when it takes a side
#: (``empty_side._accept_empty_side_winner``): the session's own record
#: that a side was taken, as against a shape read off the text.
EMPTY_SIDE_PROVENANCE = "deterministic_empty_side"


def empty_side_taken_units(outcomes) -> list[tuple]:
    """``(outcome, unit, candidate, side)`` for every active marker unit the
    empty-side rule resolved by keeping one arm.

    The rule's own precondition is that exactly one arm is blank, and its
    winner is either the surviving arm verbatim or the empty string. Either
    way ONE SIDE WAS TAKEN: the blank arm's deletion, or the survivor's
    content. ``taken_side`` cannot see this — it requires both arms
    non-blank, rightly, so that no unit which merely resolved to empty is
    read as a take — so these units never reached the reopen, and a suite
    failure on one had nowhere to go (php-history-0120: the replayed side
    deleted a block the current side had fixed).

    Keyed on the candidate's recorded provenance, never on the text's
    shape: a unit that resolved to empty by any other route is not offered.
    ``side`` is the side whose content stands: the surviving arm's side
    when the winner is that arm, the blank arm's side when the winner is
    empty (nothing of the other arm survives, so the deletion is the take).
    """
    out = []
    for ou in outcomes or ():
        if getattr(ou, "superseded", False):
            continue
        unit = getattr(ou, "unit", None)
        cand = getattr(ou, "accepted", None)
        if unit is None or cand is None or unit.marker_span is None:
            continue
        if getattr(cand, "provenance", None) != EMPTY_SIDE_PROVENANCE:
            continue
        cur_arm = side_text(unit, "current").strip()
        rep_arm = side_text(unit, "replayed").strip()
        if bool(cur_arm) == bool(rep_arm):
            continue  # the rule's precondition: exactly one arm blank
        got = (cand.resolved_text or "").strip()
        if not got:
            # the deletion won: the blank arm is the side that was taken
            out.append((ou, unit, cand, "current" if not cur_arm else "replayed"))
        elif got == cur_arm:
            out.append((ou, unit, cand, "current"))
        elif got == rep_arm:
            out.append((ou, unit, cand, "replayed"))
    return out


def side_taken_units(outcomes) -> list[tuple]:
    """``(outcome, unit, candidate, side)`` for every active accepted marker
    unit whose text is one of its sides verbatim."""
    out = []
    for ou in outcomes or ():
        if getattr(ou, "superseded", False):
            continue
        unit = getattr(ou, "unit", None)
        cand = getattr(ou, "accepted", None)
        if unit is None or cand is None or unit.marker_span is None:
            continue
        side = taken_side(unit, cand.resolved_text)
        if side is not None:
            out.append((ou, unit, cand, side))
    return out


def _whole_file_taken_side(text: str, sides: dict | None) -> str | None:
    """Which pristine whole-file stage side ``text`` IS, verbatim: ``"current"``,
    ``"replayed"``, or None. Both stage sides must be non-blank and differ."""
    cur = ((sides or {}).get("current") or "").strip()
    rep = ((sides or {}).get("replayed") or "").strip()
    got = (text or "").strip()
    if not cur or not rep or cur == rep or not got:
        return None
    if got == cur:
        return "current"
    if got == rep:
        return "replayed"
    return None


def take_region(take: str, arm: str):
    """The inclusive line span a taken side's arm occupies in the text the
    takeover wrote, or why none can be named: ``"absent"`` or
    ``"ambiguous"``.

    The arm is that side's own lines of one conflict, and in the side's
    whole file they stand together, verbatim. Found once, the span is
    known. Found twice or nowhere, no line of the take says which is the
    region, and the caller declines by name: nothing is derived.
    """
    lines = newline_lines(take)
    want = newline_lines(arm)
    if not want:
        return "absent"
    hits = [i for i in range(len(lines) - len(want) + 1)
            if lines[i] == want[0] and lines[i:i + len(want)] == want]
    if len(hits) != 1:
        return "ambiguous" if hits else "absent"
    return (hits[0], hits[0] + len(want) - 1)


def shipped_text(orch, path: str) -> "str | None":
    """The file as the gate last judged it — the text on the worktree — or
    None when it cannot be read."""
    try:
        return (Path(str(orch.git.repo)) / path).read_bytes().decode(
            "utf-8", "surrogateescape")
    except OSError:
        return None


def repaired_side_taken_units(orch, path: str, markers: list) -> list[tuple]:
    """The marker units a whole-file candidate that is no side's whole file
    replaced — a repair's text, a weave's — offered again on their own
    takes.

    The whole-file text is not a take, so nothing of it says which side a
    region took: each unit's own accepted candidate does. A unit is offered
    when that candidate is one of its arms verbatim — or the empty-side
    rule's keep of the surviving arm — and that arm still stands in the
    shipped text once, by its own lines: the repair kept the take, and a
    candidate composed on the shipped text can find its region. An arm the
    repair rewrote, or one that stands twice, names no region: the unit
    stays behind the repair, and the line is journaled with its units.

    ``(outcome, unit, candidate, side)`` as ``side_taken_units`` gives them.
    """
    shipped = shipped_text(orch, path)
    if shipped is None:
        return []
    entries: list[tuple] = []
    missing: dict = {"absent": [], "ambiguous": []}
    for mou in markers:
        unit, accepted = mou.unit, mou.accepted
        if accepted is None:
            continue
        side = taken_side(unit, accepted.resolved_text)
        if side is None and getattr(accepted, "provenance", None) == EMPTY_SIDE_PROVENANCE:
            side = _kept_arm_side(unit, accepted.resolved_text)
        if side is None:
            continue  # a composition the repair replaced: the re-pose's
        found = take_region(shipped, side_text(unit, side))
        if not isinstance(found, tuple):
            missing[found].append(unit.unit_id)
            continue
        entries.append((mou, unit, accepted, side))
    for why, unit_ids in missing.items():
        if unit_ids:
            _emit(orch, DECLINED, path=path, candidate=None, stage="entry",
                  reason=f"repaired_region_{why}", units=unit_ids[:8])
    return entries


def _kept_arm_side(unit, text) -> "str | None":
    """The empty-side rule's keep of the surviving arm: the side whose arm
    IS ``text``, verbatim, when the other arm is blank."""
    cur_arm = side_text(unit, "current").strip()
    rep_arm = side_text(unit, "replayed").strip()
    got = (text or "").strip()
    if not got or bool(cur_arm) == bool(rep_arm):
        return None
    if got == cur_arm:
        return "current"
    if got == rep_arm:
        return "replayed"
    return None


def takeover_side_taken_units(
    orch, outcomes, already_paths: set[str], units_by_path: dict | None = None,
) -> tuple[list[tuple], dict]:
    """Recover the marker units behind an active whole-file outcome whose
    accepted text IS one stage side verbatim — the side takeover
    (``f1_tier1``, ``true_side_portfolio``, the phase-1 fast path).

    A takeover that replaced resolved units leaves their outcomes
    superseded. One that resolved no unit — the phase-1 fast path takes the
    side before any unit is asked — leaves none, and the regions are then
    the step's own units for the path (``units_by_path``), with no outcome
    to record on.

    A whole-file outcome that is no side's whole file replaced the units
    too, and its text stands on the tree: the marker units behind it that
    took a side go back on their own takes
    (``repaired_side_taken_units``) when their arms still stand in it.

    Returns ``(entries, takeover_by_path)`` where ``entries`` has the same
    ``(outcome, unit, base_cand, side)`` shape as ``side_taken_units``
    (the outcome None behind a take that resolved no unit) and
    ``takeover_by_path[path] = (wf_outcome, wf_side)`` — ``wf_side`` None
    behind a whole-file text that is no take.
    """
    entries: list[tuple] = []
    takeover_by_path: dict = {}
    wf_by_path: dict[str, tuple] = {}
    superseded_markers: dict[str, list] = {}
    for ou in outcomes or ():
        unit = getattr(ou, "unit", None)
        if unit is None or unit.path in already_paths:
            continue
        if getattr(ou, "superseded", False):
            if unit.marker_span is not None:
                superseded_markers.setdefault(unit.path, []).append(ou)
        elif unit.marker_span is None and getattr(ou, "accepted", None) is not None:
            wf_by_path[unit.path] = (ou, ou.accepted)
    for path, (wf_ou, wf_cand) in wf_by_path.items():
        markers = superseded_markers.get(path) or []
        step_units = [u for u in (units_by_path or {}).get(path) or []
                      if u.marker_span is not None]
        if not markers and not step_units:
            continue
        try:
            sides = orch._stall_stage_sides(path) or {}
        except Exception:  # noqa: BLE001 — unreadable stages decline
            sides = {}
        wf_side = _whole_file_taken_side(wf_cand.resolved_text, sides)
        if wf_side is None:
            # no side's whole file: a repair's text, or a weave's. The units
            # it replaced are offered again on their own record
            repaired = repaired_side_taken_units(orch, path, markers)
            if repaired:
                entries.extend(repaired)
                takeover_by_path[path] = (wf_ou, None)
            continue
        behind = [(mou, mou.unit, mou.accepted) for mou in markers]
        if not behind:
            behind = [(None, u, None) for u in step_units]
        path_entries = []
        for mou, u, accepted in behind:
            cur_arm = side_text(u, "current").strip()
            rep_arm = side_text(u, "replayed").strip()
            if not cur_arm or not rep_arm or cur_arm == rep_arm:
                continue
            base_cand = accepted or wf_cand.model_copy(update={
                "unit_id": u.unit_id,
                "resolved_text": side_text(u, wf_side),
            })
            path_entries.append((mou, u, base_cand, wf_side))
        if path_entries:
            entries.extend(path_entries)
            takeover_by_path[path] = (wf_ou, wf_side)
    return entries, takeover_by_path


_MARKER_PREFIXES = ("<<<<<<<", "|||||||", "=======", ">>>>>>>")


def _surrounding_context(
    original: str,
    marker_span: tuple[int, int] | None,
    radius: int = 12,
) -> tuple[str, str]:
    """Bounded read-only lines immediately before and after ``marker_span``
    in ``original``, stopping at any neighboring conflict marker.

    The lines are the newline-separated ones, the axis ``marker_span``
    indexes and the splice works on. ``str.splitlines`` splits on more
    than newlines, and a form feed or a line separator above the region
    shifted every index after it: the context read the region itself."""
    if not original or marker_span is None or radius <= 0:
        return "", ""
    lines = newline_lines(original)
    start, end = marker_span
    if start < 0 or end >= len(lines) or start > end:
        return "", ""
    before_lines: list[str] = []
    for ln in reversed(lines[max(0, start - radius):start]):
        if ln.startswith(_MARKER_PREFIXES):
            break
        before_lines.append(ln)
    before_lines.reverse()
    after_lines: list[str] = []
    for ln in lines[end + 1:min(len(lines), end + 1 + radius)]:
        if ln.startswith(_MARKER_PREFIXES):
            break
        after_lines.append(ln)
    before = "\n".join(before_lines)
    after = "\n".join(after_lines)
    return (before if before.strip() else ""), (after if after.strip() else "")


def weave_prompt(path: str, lang: str, taken: list, bases: list,
                 failing: list, *, original: str = "",
                 flip_error: str = "", stage: str = "suite") -> str:
    """The merge ask for the side-taken units: both arms, the region's base
    when known, bounded surrounding lines, what the failing stage said of
    the take, and any compiler diagnostic from the verbatim flip.

    The suite's words are not called "the failing tests": a suite command
    that builds its tests first can fail in the build, and its lines are
    then a compiler's. What is known at this rung is which stage failed
    (``stage``: the suite's, or the build's); the prompt says that and
    nothing more."""
    lang = lang or ""
    parts = [
        f"You are re-merging {len(taken)} git conflict region(s) in "
        f"`{path}` after a failed merge. In every region the first merge "
        "took one side VERBATIM; the build passed but the project's test "
        "suite failed. For EACH region below, merge CURRENT and REPLAYED "
        "into one correct region that preserves BOTH sides' changes and "
        "makes the test suite pass. Output ONE fenced code block per "
        "region (replacing ONLY the conflict region, NOT the surrounding "
        "context), in order, nothing else."]
    said = ("What the test suite said of the take (the evidence "
            "that the verbatim take lost work):")
    if stage != "suite":
        parts[0] = (
            f"You are re-merging {len(taken)} git conflict region(s) in "
            f"`{path}` after a failed merge. In every region the first "
            "merge took one side VERBATIM; the project's build then "
            "failed. For EACH region below, merge CURRENT and REPLAYED "
            "into one correct region that preserves BOTH sides' changes "
            "and makes the build and the test suite pass. Output ONE "
            "fenced code block per region (replacing ONLY the conflict "
            "region, NOT the surrounding context), in order, nothing "
            "else.")
        said = ("What the build said of the take (the evidence "
                "that the verbatim take lost work):")
    if failing:
        parts.append("\n" + said)
        parts += [f"- {name}" for name in failing]
    if flip_error and flip_error.strip():
        parts.append(
            "\nTaking the other side verbatim failed verification/build:\n"
            f"```\n{_fence_safe(flip_error.strip())}\n```\n"
            "Adapt any identifier, variable, or call from the other side that "
            "no longer compiles in the current file.")
    for i, ((unit, side), base) in enumerate(zip(taken, bases), 1):
        cur_a = side_text(unit, "current")
        rep_a = side_text(unit, "replayed")
        before, after = _surrounding_context(
            original, getattr(unit, "marker_span", None))
        # The region's arms and its context are the merge's source — the
        # weave copies their lines — so each is fenced by a run longer
        # than any it carries: a doc comment with a fenced doctest rides
        # byte-identical instead of closing its arm there, and nothing is
        # rewritten into the line the model may copy.
        before_sec = (
            "SURROUNDING CONTEXT BEFORE (read-only — do not repeat in output):\n"
            f"{fence_run_for(before)}{lang}\n{before}\n"
            f"{fence_run_for(before)}\n"
            if before else "")
        base_sec = (
            f"BASE (the region's common ancestor):\n"
            f"{fence_run_for(base)}{lang}\n{base}\n{fence_run_for(base)}\n"
            if base else "")
        after_sec = (
            "\nSURROUNDING CONTEXT AFTER (read-only — do not repeat in output):\n"
            f"{fence_run_for(after)}{lang}\n{after}\n{fence_run_for(after)}"
            if after else "")
        depth_note = ""
        try:
            from capybase.brace_depth import net_brace_depth
            d_cur = net_brace_depth(cur_a, lang)
            d_rep = net_brace_depth(rep_a, lang)
            if d_cur == d_rep and d_cur != 0:
                depth_note = (
                    f"\nNote: both CURRENT and REPLAYED leave this region at "
                    f"net brace depth {d_cur:+d} (the surrounding lines close "
                    f"or balance what this region opens) — preserve net brace "
                    f"depth {d_cur:+d}.")
        except Exception:  # noqa: BLE001 — depth note is advisory
            depth_note = ""
        # An empty-side unit's blank arm is not "content that happened to be
        # empty": that side DELETED the region. Rendered as a bare fence it
        # reads as a formatting slip, and the first merge's mistake was
        # exactly to take the deletion (or the survivor) as the whole
        # answer. Say what the arm is, so the weave knows what it is
        # weighing. Ordinary units, both arms non-blank, are unchanged.
        cur_blank = not cur_a.strip()
        rep_blank = not rep_a.strip()
        empty_note = ""
        if cur_blank or rep_blank:
            which = "CURRENT (upstream)" if cur_blank else "REPLAYED"
            kept = "REPLAYED" if cur_blank else "CURRENT (upstream)"
            empty_note = (
                f"\nNote for this region: {which} is EMPTY — that side "
                f"deleted this region — and the first merge kept {kept}. "
                "Weigh the deletion against the other side's content: keep "
                "the other side's lines only if they are work the deletion "
                "did not mean to remove, and keep the deletion otherwise.")
        parts.append(
            f"\n--- REGION {i} ({unit.unit_id}) --- first taken verbatim "
            f"from {side.upper()}\n{empty_note}{before_sec}{base_sec}"
            f"CURRENT (upstream):\n{fence_run_for(cur_a)}{lang}\n{cur_a}\n"
            f"{fence_run_for(cur_a)}\n"
            f"REPLAYED (the commit being applied):\n"
            f"{fence_run_for(rep_a)}{lang}\n{rep_a}\n{fence_run_for(rep_a)}"
            f"{after_sec}{depth_note}")
    return "\n".join(parts) + (
        f"\n\nOutput exactly {len(taken)} fenced ```{lang} block(s), "
        "region 1 first.")


def parse_weave(raw: str, taken: list, reference: str = ""
                ) -> tuple[list | None, str | None]:
    """The weave text per side-taken unit, in order; ``(None, reason)``
    when the reply is not one closed non-JSON fence per unit or a fence is
    an arm verbatim (that is a take again, and the flip already offered it).

    Nothing is asked about what a fence keeps. A fence that shares no whole
    line with its unit's arms is not thereby swapped: a sound weave of two
    one-line arms carries both changes on a line of its own and so shares
    one with neither, and a weave that reformats a one-line arm shares none
    with that arm. Asked only of replies with several regions, that question
    refused exactly those weaves (sea-orm-history-0019 lost its call site
    and its signature that way). A reply that did come back swapped is
    spliced and judged like any other: the gate fails it, and the rung's
    one retry with the compiler's words follows.

    The reply's model-space fold happens here, once, before any comparison:
    a fence that is an arm with its spaces turned non-breaking is that arm,
    and must decline as an echo instead of becoming the arm at a later fold
    and re-splicing the take the gate already failed. The fold applies
    unless ``reference``, the file's original text, carries a non-breaking
    space of its own."""
    raw = normalize_model_nbsp(raw, reference)
    fences = [body for _lang, body, is_code in _iter_fenced_blocks(raw)
              if is_code]
    torn = sum(1 for ln in raw.splitlines()
               if ln.strip().startswith(("```", "~~~"))) > 2 * len(fences)
    if len(fences) != len(taken) or torn:
        return None, (f"block_count_mismatch ({len(fences)} blocks for "
                      f"{len(taken)} regions)")
    out = []
    for body, (unit, _side) in zip(fences, taken):
        text = (body or "").strip("\n")
        if not text.strip():
            return None, "empty_region"
        if text.strip() in (side_text(unit, "current").strip(),
                            side_text(unit, "replayed").strip()):
            return None, "arm_echo"
        out.append(text)
    return out, None


def failing_stage(orch) -> str:
    """Which stage of the gate failed: ``"suite"`` when the seam's reason
    is the suite stage's, ``"build"`` for any other. The words the rung
    shows the model and writes in its records name that stage."""
    reason = (getattr(orch, "_seam_entry_reason", None)
              or getattr(orch, "_last_gate_reason", None) or "")
    return "suite" if reason.startswith(SUITE_FAILED) else "build"


def try_reopen_side_taken(orch, result) -> bool:
    """The run loop's rung. True only when the same gate passed on a
    reopened candidate; the take then no longer stands."""
    reason = (getattr(orch, "_seam_entry_reason", None)
              or getattr(orch, "_last_gate_reason", None) or "")
    # The gate is one gate with two stages: a failure that indicts the
    # candidate opens this door whichever stage failed. The seam's capture
    # is read first; a caller without it stands on the suite's reason.
    if not (getattr(orch, "_seam_entry_indicted", False)
            or reason.startswith(SUITE_FAILED)):
        return False
    latch = getattr(orch, "_side_take_reopen_latch", None)
    if latch is None:
        latch = orch._side_take_reopen_latch = set()
    if orch.step in latch:
        return False
    latch.add(orch.step)
    outcomes = getattr(result, "outcomes", None)
    taken = side_taken_units(outcomes)
    taken += empty_side_taken_units(outcomes)
    already_paths = {unit.path for _ou, unit, _c, _s in taken}
    takeover_entries, takeover_by_path = takeover_side_taken_units(
        orch, outcomes, already_paths,
        getattr(result, "units_by_path", None))
    taken = taken + takeover_entries
    if not taken:
        _emit(orch, DECLINED, path=None, candidate=None, stage="entry",
              reason="no_side_taken_unit")
        return False
    # the seam's own words, taken before any rung ran: what the suite said
    # of the take. Six of them; the re-pose shows the block eight.
    failing = evidence_lines(orch, 6)
    return rung_paths(
        orch, taken,
        lambda path, _here: _reopen_path(
            orch, result, path, taken, failing,
            takeover_info=takeover_by_path.get(path)),
        declined=DECLINED)


def _reopen_path(orch, result, path, taken, failing,
                 takeover_info=None) -> bool:
    takeover_ou = takeover_info[0] if takeover_info else None
    # a whole-file text that is no take: a repair's, with the units it
    # replaced behind it
    repaired = takeover_info is not None and takeover_info[1] is None
    here = [(ou, unit, cand, side) for ou, unit, cand, side in taken
            if unit.path == path]
    if takeover_ou is not None:
        # the regions behind the take, whether or not an outcome stands
        # behind each: the candidates are composed on the take, not on the
        # marker text, so only the units themselves are read here
        accepted = [(unit, cand) for _ou, unit, cand, _side in here]
    else:
        accepted = [(ou.unit, ou.accepted) for ou in (result.outcomes or [])
                    if not getattr(ou, "superseded", False)
                    and ou.accepted is not None and ou.unit.path == path
                    and ou.unit.marker_span is not None]
    if not accepted:
        return False
    original = accepted[0][0].original_worktree_text or ""
    if not original.strip():
        return False
    language = accepted[0][0].language
    target = Path(str(orch.git.repo)) / path

    def _decline(candidate, stage, why, **extra):
        _emit(orch, DECLINED, path=path, candidate=candidate, stage=stage,
              reason=why, units=[u.unit_id for _o, u, _c, _s in here][:8],
              **extra)

    # The file as the rung entered on it: its bytes go back on every
    # decline, and the gate's verdict on them with them. An absent file is
    # one case; any other read error declines the rung here, since a
    # candidate would go through the gate on a file nothing could restore.
    try:
        entered = CandidateFile(orch, target)
    except OSError as exc:
        _decline(None, "snapshot", f"{type(exc).__name__}: {exc}"[:160])
        return False
    sides: dict = {}
    pristine = None
    try:
        sides = orch._stall_stage_sides(path) or {}
        pristine = [t for t in sides.values() if (t or "").strip()] or None
    except Exception:  # noqa: BLE001 — the sides are advisory evidence
        sides = {}
        pristine = None
    # the gauntlet builds from disk: a candidate goes on the worktree first
    # and this file goes back when it has judged
    _restore = entered.restore
    _verify = entered.verify(
        path=path, language=language, original=original, pristine=pristine)

    # Behind a whole-file takeover the file on the tree is the side the
    # takeover wrote. The marker text's composition is the buffer that take
    # replaced — it did not build — and a candidate composed on it fails
    # the build on a line no region holds. Behind a whole-file repair the
    # file is the repaired text, and a candidate composed on the marker
    # text would carry back the very fault the repair fixed. The candidates
    # are composed on the text on the tree: each taken region is found
    # there by its own lines, once.
    take_text = ""
    take_spans: dict = {}
    if takeover_ou is not None:
        if entered.snapshot is None:
            _decline(None, "entry", "take_absent")
            return False
        take_text = entered.snapshot.decode("utf-8", "surrogateescape")
        for _o, unit, _c, side in here:
            found = take_region(take_text, side_text(unit, side))
            if not isinstance(found, tuple):
                _decline(None, "entry", f"take_region_{found}")
                return False
            take_spans[unit.unit_id] = found

    def _compose(new_texts: dict) -> tuple[list, str]:
        """``(spans, buffer)`` of a candidate: the units named take the new
        text and every other line keeps its own — in the take behind a
        whole-file takeover, in the marker text's composition otherwise."""
        if takeover_ou is not None:
            spans = [(take_spans[u.unit_id], new_texts[u.unit_id])
                     for _o, u, _c, _s in here]
            return spans, splice_all_resolutions(take_text, spans)
        spans = file_spans(accepted, new_texts)
        return spans, splice_all_resolutions(original, spans)

    # 1. the other side
    flips = {unit.unit_id: side_text(unit, other_side(side))
             for _ou, unit, _c, side in here}
    spans, buffer = _compose(flips)
    val = _verify(spans, buffer)
    flip_error = ""
    if val.passed:
        if _land(orch, result, path, buffer, here, flips,
                 "other_side", val, _decline, takeover_ou=takeover_ou,
                 _restore=_restore, repaired=repaired):
            return True
    else:
        hard = getattr(val, "hard_failures", None) or []
        flip_error = _failure_summary(val)
        _decline("other_side", "verify",
                 str((hard or [""])[0])[:160]
                 or "verify failed")
    _restore()

    # 2. the model weave
    taken_arms = [(unit, side) for _ou, unit, _c, side in here]
    from capybase.orchestrator import round_complete
    _weave_units = [unit.unit_id for unit, _side in taken_arms]
    base_file = (getattr(getattr(taken_arms[0][0], "base", None), "text", "")
                 or "")
    if not base_file and hasattr(orch.git, "read_blob"):
        try:
            raw_base = orch.git.read_blob("REBASE_HEAD^", path)
            if raw_base:
                base_file = raw_base.decode("utf-8", "surrogateescape")
        except Exception:  # noqa: BLE001 — base blob is advisory
            base_file = ""
    try:
        bases = region_base_texts(
            [u for u, _s in taken_arms], base_file, sides or None)
    except Exception:  # noqa: BLE001 — the base is optional in the prompt
        bases = [None] * len(taken_arms)
    _stage = failing_stage(orch)
    prompt = weave_prompt(
        path, language, taken_arms, bases, failing, stage=_stage,
        original=original, flip_error=flip_error)
    arms_tok = sum(
        estimate_tokens(side_text(u, "current"))
        + estimate_tokens(side_text(u, "replayed"))
        + (estimate_tokens(b) if b else 0)
        for (u, _s), b in zip(taken_arms, bases))
    engine = orch.resolution_engine
    cfg = getattr(engine, "config", None)
    # a window the config does not state is no window: no weave is declined
    # over it, and nothing caps the reply
    window = int(getattr(cfg, "context_window", 0) or 0)
    prompt_tok = estimate_tokens(prompt)
    out_tok = max(256, arms_tok // 2 + 64)
    if not window_fits(prompt_tok, out_tok, window) and original:
        prompt = weave_prompt(
            path, language, taken_arms, bases, failing, stage=_stage,
            original="", flip_error=flip_error)
        prompt_tok = estimate_tokens(prompt)
    if not window_fits(prompt_tok, out_tok, window):
        _decline("model_weave", "prompt", "prompt_over_window",
                 prompt_tokens=prompt_tok, output_tokens=out_tok,
                 window=window)
        return False
    model_max = int(getattr(cfg, "max_tokens", 0) or 0) or 2048
    ask = reply_budget(prompt_tok, output_tokens=out_tok, window=window,
                       model_max=model_max)
    try:
        resp = round_complete(orch, prompt, key=_weave_units,
                              json_mode=False, max_tokens=ask)
        finish = str(getattr(resp, "finish_reason", "") or "").lower()
        raw = resp.text if hasattr(resp, "text") else str(resp)
    except Exception as exc:  # noqa: BLE001 — a failed call declines
        _decline("model_weave", "prompt", "model_call_failed",
                 error=f"{type(exc).__name__}: {exc}"[:120])
        return False
    if finish in TRUNCATED_FINISH:
        _decline("model_weave", "prompt", "truncated_reply",
                 finish_reason=finish)
        return False
    blocks, why = parse_weave(raw, taken_arms, reference=original)
    if blocks is None:
        _decline("model_weave", "prompt", why, reply_head=raw[:300])
        return False
    weaves = {unit.unit_id: body + "\n"
              for (_ou, unit, _c, _s), body in zip(here, blocks)}
    spans, buffer = _compose(weaves)
    val = _verify(spans, buffer)
    if val.passed:
        if _land(orch, result, path, buffer, here, weaves,
                 "model_weave", val, _decline, takeover_ou=takeover_ou,
                 _restore=_restore, repaired=repaired):
            return True
        _restore()
        return False

    # One bounded compiler-feedback retry when the first weave parsed cleanly
    # but failed whole-file verification (e.g. an undeclared identifier carried
    # over from the other arm).
    retried = False
    err1 = _failure_summary(val)
    # The previous output is quoted, not restated: inside one fence
    # longer than any run it carries, so the prose the model wrote
    # around its block does not stand at the prompt's own level
    _prev = fence_run_for(raw)
    retry_prompt = (
        f"{prompt}\n\n"
        f"Your previous merged output:\n{_prev}\n{raw.strip()}\n{_prev}\n\n"
        f"Failed verification/build with:\n"
        f"```\n{_fence_safe(err1 or 'verify failed')}\n```\n"
        f"Fix the error (remove or adapt any undeclared or incompatible "
        f"identifier) and output ONLY the corrected {len(taken_arms)} fenced "
        f"```{language or ''} block(s).")
    retry_tok = estimate_tokens(retry_prompt)
    if not window_fits(retry_tok, out_tok, window):
        _decline("model_weave_retry", "prompt", "prompt_over_window",
                 prompt_tokens=retry_tok, window=window)
    else:
        call_failed = ""
        try:
            resp2 = round_complete(orch, retry_prompt, key=_weave_units,
                                   attempt=1, json_mode=False,
                                   max_tokens=reply_budget(
                                       retry_tok, output_tokens=out_tok,
                                       window=window,
                                       model_max=model_max))
            finish2 = str(getattr(resp2, "finish_reason", "") or "").lower()
            raw2 = resp2.text if hasattr(resp2, "text") else str(resp2)
        # a failed call falls through to the decline with attempt 1
        except Exception as exc:  # noqa: BLE001
            finish2, raw2 = "", ""
            call_failed = f"{type(exc).__name__}: {exc}"[:120]
            _decline("model_weave_retry", "call", "model_call_failed",
                     error=call_failed)
        blocks2 = None
        if raw2 and finish2 not in TRUNCATED_FINISH:
            blocks2, _why2 = parse_weave(raw2, taken_arms, reference=original)
            if blocks2 is not None and blocks2 != blocks:
                retried = True
                weaves2 = {unit.unit_id: body + "\n"
                           for (_ou, unit, _c, _s), body in zip(here, blocks2)}
                spans2, buffer2 = _compose(weaves2)
                val2 = _verify(spans2, buffer2)
                if val2.passed:
                    if _land(orch, result, path, buffer2, here, weaves2,
                             "model_weave", val2, _decline,
                             takeover_ou=takeover_ou, _restore=_restore,
                             repaired=repaired):
                        return True
                    _restore()
                    return False
                val, raw = val2, raw2
        # A retry that came to nothing is journaled at its own end. The final
        # decline below says only that the weave was not retried; on
        # sea-orm-history-0019 a 24-second ask left no line saying whether the
        # call raised, or the reply was empty or cut off.
        if not call_failed and not retried:
            if not raw2.strip():
                _decline("model_weave_retry", "reply", "empty_reply",
                         finish_reason=finish2)
            elif finish2 in TRUNCATED_FINISH:
                _decline("model_weave_retry", "reply", "truncated_reply",
                         finish_reason=finish2)
            elif blocks2 is None:
                _decline("model_weave_retry", "parse", _why2)
            else:
                _decline("model_weave_retry", "parse", "same_reply")

    _decline("model_weave", "verify",
             str((getattr(val, "hard_failures", None) or [""])[0])[:160]
             or "verify failed",
             reply_head=raw[:300],
             has_base=any(bool(b) for b in bases),
             had_flip_error=bool(flip_error.strip()),
             retried=retried)
    _restore()
    return False


def _region_record(cand, unit, side, text: str, candidate: str,
                   stage: str = "suite"):
    """The record of one re-merged region, under the rung's own name: the
    other side's lines verbatim for the flip, the model's weave for the
    weave. ``stage`` is the gate's stage that failed on the take."""
    return cand.model_copy(update={
        "candidate_id": f"{unit.unit_id}:{MECHANISM}.{candidate}",
        "resolved_text": text,
        "provenance": (
            f"deterministic_source_{other_side(side)}_only"
            if candidate == "other_side" else WEAVE_PROVENANCE),
        "prompt_version": f"{MECHANISM}.{candidate}",
        "explanation": (
            f"the {stage} failed on the {side} take; "
            + ("the other side passes the gate" if candidate
               == "other_side" else
               "the model's weave of both arms passes the gate")),
    })


def _land(orch, result, path, buffer: str, here: list,
          new_texts: dict, candidate: str, val, _decline,
          *, takeover_ou=None, _restore=None, repaired=False) -> bool:
    """Land a candidate and let the same gate judge. On a failed gate the
    take stands again: the caller restores the bytes, and the landing has
    put every outcome back.

    The two compositions land differently. A marker unit's take lands on
    its own outcome, which stands again with the new text. Behind a
    whole-file takeover the buffer is the take's text with its regions
    re-merged, which the marker units' composition cannot hold: it lands
    on the whole-file outcome, as the takeover did (``_land_on_take``).
    So it does behind a whole-file repair (``repaired``): the buffer is
    the repaired text with its regions re-merged."""
    if takeover_ou is not None:
        landed = _land_on_take(
            orch, result, path, buffer, here, new_texts, candidate,
            val, _restore, takeover_ou=takeover_ou, repaired=repaired)
    else:
        _stage = failing_stage(orch)
        landings = [
            (ou, _region_record(cand, unit, side, new_texts[unit.unit_id],
                                candidate, _stage))
            for ou, unit, cand, side in here]
        landed = land(orch, result, path, buffer, val, landings,
                      mechanism=MECHANISM, candidate=candidate,
                      gauntlet=f"{candidate} passes the whole-file gauntlet",
                      restore=_restore)
    if landed:
        _emit(orch, REOPENED, path=path, candidate=candidate, stage="gate",
              reason=None, units=[u.unit_id for _o, u, _c, _s in here][:8])
        return True
    _decline(candidate, "gate", "the gate still fails")
    return False


def _land_on_take(orch, result, path, buffer: str, here: list,
                  new_texts: dict, candidate: str, val, _restore, *,
                  takeover_ou, repaired=False) -> bool:
    """Land a re-merged take: the file is the take's text with its regions
    re-merged, which the marker units' composition cannot hold. It lands as
    the takeover did, on the whole-file outcome: that outcome is re-pointed
    to the buffer and stays the file's resolution, and the marker units stay
    superseded, each with its region's text for the record where an outcome
    stands behind it. The step's accepted map is told too, as the takeover
    told it. Behind a repair (``repaired``) the text re-merged is the
    repaired file's, and the record says so.

    The whole-file candidate keeps the takeover's provenance when no model
    wrote it: the flip is side lines verbatim, a candidate of the take's
    own kind. A raise inside the landing, or a failed gate, puts the
    outcome, the records and the map back before the bytes are."""
    validated = getattr(val, "resolved_text", None)
    write_buf = validated if isinstance(validated, str) and validated else buffer
    _stage = failing_stage(orch)
    # what the gate judged and failed: a side's whole file, or the file as
    # a later whole-file repair left it
    stood = ("the repaired file holding the {side} take" if repaired
             else "the {side} take").format(side=here[0][3])
    update = {
        "candidate_id": f"{takeover_ou.unit.unit_id}:{MECHANISM}.{candidate}",
        "resolved_text": write_buf,
        "prompt_version": f"{MECHANISM}.{candidate}",
        "explanation": (
            f"the {_stage} failed on {stood}; "
            + ("the other side passes the gate at its region" if candidate
               == "other_side" else
               "the model's weave of both arms passes the gate")),
    }
    if candidate != "other_side":
        update["provenance"] = WEAVE_PROVENANCE
        update["model_name"] = MECHANISM
    whole = takeover_ou.accepted.model_copy(update=update)
    # a region whose unit has no outcome (a take that resolved no unit)
    # has nothing to record on: the whole-file outcome is its record
    regions = [(ou, _region_record(cand, unit, side, new_texts[unit.unit_id],
                                   candidate, _stage))
               for ou, unit, cand, side in here if ou is not None]
    saved = [(ou, ou.accepted) for ou, _c in regions]
    accepted_map = getattr(orch, "_step_accepted_by_path", None)
    had_pair = accepted_map is not None and path in accepted_map
    saved_pair = list(accepted_map.get(path) or []) if had_pair else None

    def _record():
        for ou, cand in regions:
            ou.accepted = cand          # superseded still: its region's text
        if accepted_map is not None:
            accepted_map[path] = [(takeover_ou.unit, whole)]

    def _unrecord():
        for ou, acc in saved:
            ou.accepted = acc
        if accepted_map is not None:
            if had_pair:
                accepted_map[path] = saved_pair
            else:
                accepted_map.pop(path, None)

    return land(orch, result, path, buffer, val,
                [(takeover_ou, whole)], mechanism=MECHANISM, candidate=candidate,
                gauntlet=f"{candidate} passes the whole-file gauntlet",
                restore=_restore, before=_record, undo=_unrecord)
