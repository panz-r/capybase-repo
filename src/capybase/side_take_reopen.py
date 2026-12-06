"""Re-open a side-taken unit when the suite fails on the take.

The source portfolio orders its side candidates by the file's era and
accepts the first the build passes. On php-history-0050 the third of three
add/add blocks went to current's three lines; the fifteen-line null-safe
rewrite the replayed commit carried is what one test checks. The suite
failed, and the repair ladder had nowhere to go: its cluster is the failing
test's file, and a test file is never the repair.

This rung sits in the run loop's gate-failure ladder, after micro-CEGIS and
before the causal loop, and fires only when the indictment is the suite's
(the build stage passed). The cluster is the step's side-taken units —
marker units whose accepted text IS one side verbatim — and the candidates,
each judged by the same build-and-suite gate, are:

1. the other side, for every side-taken unit of the file at once (a pure
   flip: no model);
2. one bounded model weave over the side-taken units with the suite's
   words named, spliced like any resolution and whole-file verified.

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
from types import SimpleNamespace

from capybase.adapters.parsers import (
    _iter_fenced_blocks,
    normalize_model_nbsp,
    splice_all_resolutions,
)
from capybase.composition_guard import region_base_texts
from capybase.conflict_model import estimate_tokens
from capybase.test_execution import gate_restore, gate_stash

SUITE_FAILED = "suite gate failed"
MECHANISM = "side_take_reopen"
REOPENED = "side_take_reopened"
DECLINED = "side_take_reopen_declined"
WEAVE_PROVENANCE = "model_side_take_reopen"
_TRUNCATED = ("length", "max_tokens", "content_filter")


def taken_side(unit, text) -> str | None:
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


def side_text(unit, side: str) -> str:
    return getattr(unit, side).text or ""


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


def takeover_side_taken_units(
    orch, outcomes, already_paths: set[str],
) -> tuple[list[tuple], dict]:
    """Recover superseded marker units behind an active whole-file side
    takeover (e.g. ``f1_tier1`` / ``true_side_portfolio``) whose accepted text
    IS one stage side verbatim.

    Returns ``(entries, takeover_by_path)`` where ``entries`` has the same
    ``(outcome, unit, base_cand, side)`` shape as ``side_taken_units`` and
    ``takeover_by_path[path] = (wf_outcome, wf_side)``.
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
        if not markers:
            continue
        try:
            sides = orch._stall_stage_sides(path) or {}
        except Exception:  # noqa: BLE001 — unreadable stages decline
            sides = {}
        wf_side = _whole_file_taken_side(wf_cand.resolved_text, sides)
        if wf_side is None:
            continue
        path_entries = []
        for mou in markers:
            u = mou.unit
            cur_arm = side_text(u, "current").strip()
            rep_arm = side_text(u, "replayed").strip()
            if not cur_arm or not rep_arm or cur_arm == rep_arm:
                continue
            base_cand = mou.accepted or wf_cand.model_copy(update={
                "unit_id": u.unit_id,
                "resolved_text": side_text(u, wf_side),
            })
            path_entries.append((mou, u, base_cand, wf_side))
        if path_entries:
            entries.extend(path_entries)
            takeover_by_path[path] = (wf_ou, wf_side)
    return entries, takeover_by_path


def file_spans(accepted: list, new_texts: dict) -> list:
    """``(marker_span, text)`` for the whole file: the units named in
    ``new_texts`` (unit_id -> text) take the new text, every other unit
    keeps its accepted text."""
    return [(u.marker_span, new_texts.get(u.unit_id, c.resolved_text))
            for u, c in accepted]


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
    lines = original.split("\n")
    if lines and lines[-1] == "":
        lines.pop()   # a text ending in a newline: the tail is no line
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
                 flip_error: str = "") -> str:
    """The merge ask for the side-taken units: both arms, the region's base
    when known, bounded surrounding lines, what the test suite said of the
    take, and any compiler diagnostic from the verbatim flip.

    The suite's words are not called "the failing tests": a suite command
    that builds its tests first can fail in the build, and its lines are
    then a compiler's. What is known at this rung is that the build gate
    passed and the test suite did not."""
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
    if failing:
        parts.append("\nWhat the test suite said of the take (the evidence "
                     "that the verbatim take lost work):")
        parts += [f"- {name}" for name in failing]
    if flip_error and flip_error.strip():
        parts.append(
            "\nTaking the other side verbatim failed verification/build:\n"
            f"```\n{flip_error.strip()}\n```\n"
            "Adapt any identifier, variable, or call from the other side that "
            "no longer compiles in the current file.")
    for i, ((unit, side), base) in enumerate(zip(taken, bases), 1):
        cur_a = side_text(unit, "current")
        rep_a = side_text(unit, "replayed")
        before, after = _surrounding_context(
            original, getattr(unit, "marker_span", None))
        before_sec = (
            "SURROUNDING CONTEXT BEFORE (read-only — do not repeat in output):\n"
            f"```{lang}\n{before}\n```\n"
            if before else "")
        base_sec = (
            f"BASE (the region's common ancestor):\n```{lang}\n{base}\n```\n"
            if base else "")
        after_sec = (
            "\nSURROUNDING CONTEXT AFTER (read-only — do not repeat in output):\n"
            f"```{lang}\n{after}\n```"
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
            f"CURRENT (upstream):\n```{lang}\n{cur_a}\n```\n"
            f"REPLAYED (the commit being applied):\n```{lang}\n{rep_a}\n```"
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


def try_reopen_side_taken(orch, result) -> bool:
    """The run loop's rung. True only when the same gate passed on a
    reopened candidate; the take then no longer stands."""
    reason = (getattr(orch, "_seam_entry_reason", None)
              or getattr(orch, "_last_gate_reason", None) or "")
    if not reason.startswith(SUITE_FAILED):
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
        orch, outcomes, already_paths)
    taken = taken + takeover_entries
    if not taken:
        _emit(orch, DECLINED, path=None, candidate=None, stage="entry",
              reason="no_side_taken_unit")
        return False
    # The seam's own words, taken before any rung ran: they are what the
    # suite said of the take. The live lines say the same only while every
    # rung before this one puts its verdict back with its bytes.
    failing = [str(x) for x in (
        getattr(orch, "_seam_entry_error_lines", None)
        or getattr(orch, "_last_gate_error_lines", None) or []) if x][:6]
    paths: list = []
    for _ou, unit, _c, _s in taken:
        if unit.path not in paths:
            paths.append(unit.path)
    for path in paths:
        try:
            if _reopen_path(orch, result, path, taken, failing,
                            takeover_info=takeover_by_path.get(path)):
                return True
        except Exception as exc:  # noqa: BLE001 — the rung never breaks the ladder
            # The splice raises on a span it cannot place, and a landing can
            # raise after it wrote the file (the landing puts that back
            # itself). Nothing was journaled and the error reached the run
            # loop; it declines the rung here, as the ladder's other doors do.
            _emit(orch, DECLINED, path=path, candidate=None, stage="error",
                  reason=f"{type(exc).__name__}: {exc}"[:160],
                  units=[u.unit_id for _o, u, _c, _s in taken
                         if u.path == path][:8])
            return False
    return False


def _emit(orch, event: str, *, path, candidate, stage: str, reason=None,
          **extra) -> None:
    try:
        orch.journal.emit(
            event,
            {"path": path, "candidate": candidate, "stage": stage,
             "reason": reason, **extra},
            step_index=orch.step, **({"path": path} if path else {}))
    except Exception:  # noqa: BLE001 — the journal never breaks the rung
        pass


def _reopen_path(orch, result, path, taken, failing,
                 takeover_info=None) -> bool:
    takeover_ou = takeover_info[0] if takeover_info else None
    takeover_side = takeover_info[1] if takeover_info else None
    if takeover_ou is not None:
        wf_cand = takeover_ou.accepted
        accepted = [
            (ou.unit, wf_cand.model_copy(update={
                "unit_id": ou.unit.unit_id,
                "resolved_text": side_text(ou.unit, takeover_side),
            }))
            for ou in (result.outcomes or [])
            if getattr(ou, "superseded", False)
            and ou.unit.path == path
            and ou.unit.marker_span is not None
        ]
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
    here = [(ou, unit, cand, side) for ou, unit, cand, side in taken
            if unit.path == path]
    target = Path(str(orch.git.repo)) / path

    def _decline(candidate, stage, why, **extra):
        _emit(orch, DECLINED, path=path, candidate=candidate, stage=stage,
              reason=why, units=[u.unit_id for _o, u, _c, _s in here][:8],
              **extra)

    # The pre-rung bytes every decline puts back. An absent file is one
    # case: nothing is snapshotted, and a candidate the gate wrote is
    # removed again. Any other read error declines the rung here, since a
    # candidate would go through the gate on a file nothing could restore.
    try:
        snapshot: bytes | None = target.read_bytes()
    except FileNotFoundError:
        snapshot = None
    except OSError as exc:
        _decline(None, "snapshot", f"{type(exc).__name__}: {exc}"[:160])
        return False
    # What the gate said about those bytes goes back with them: a candidate
    # the gate judged and the rung then declined leaves the tree it judged
    # gone, and the verdict that stands after the rung must describe the
    # tree that is here.
    _gate_stash_entry = gate_stash(orch)
    sides: dict = {}
    pristine = None
    try:
        sides = orch._stall_stage_sides(path) or {}
        pristine = [t for t in sides.values() if (t or "").strip()] or None
    except Exception:  # noqa: BLE001 — the sides are advisory evidence
        sides = {}
        pristine = None

    def _restore():
        if snapshot is not None:
            target.write_bytes(snapshot)
        else:
            # absent before the rung: the gate's candidate leaves with it
            target.unlink(missing_ok=True)
        gate_restore(orch, _gate_stash_entry)

    def _verify(spans, buffer):
        # the gauntlet builds from disk: the candidate goes on the worktree
        # first and the snapshot goes back when it fails. The write is
        # inside the try: one that failed half-way left a truncated file
        # standing, and nothing put the snapshot back.
        try:
            target.write_bytes(buffer.encode("utf-8", "surrogateescape"))
            return orch.verification.verify_file(
                path, language, original, spans,
                repo_root=str(orch.git.repo), whole_text=buffer,
                pristine_side_texts=pristine)
        except Exception as exc:  # noqa: BLE001 — a failed gauntlet declines
            return SimpleNamespace(
                passed=False,
                hard_failures=[f"{type(exc).__name__}: {exc}"[:160]],
                resolved_text=None)
        finally:
            _restore()

    # 1. the other side
    flips = {unit.unit_id: side_text(unit, other_side(side))
             for _ou, unit, _c, side in here}
    spans = file_spans(accepted, flips)
    buffer = splice_all_resolutions(original, spans)
    val = _verify(spans, buffer)
    flip_error = ""
    if val.passed:
        if _land(orch, result, path, target, buffer, here, flips,
                 "other_side", val, _decline, takeover_ou=takeover_ou,
                 takeover_side=takeover_side, _restore=_restore):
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

    def _keep_round(attempt: int, *, asked: str | None = None,
                    reply: str | None = None) -> None:
        """The weave's prompt and reply under each taken unit's rounds, as
        every seat that asks the model keeps them. This seat kept neither: a
        weave declined at the parse left the record with its first 300
        characters and nothing of what the model was shown
        (sea-orm-history-0019). The journal gives a later round in the same
        slot an ``.rN`` sibling, so the unit's own rounds stand."""
        jcfg = getattr(getattr(orch, "config", None), "journal", None)
        store_p = getattr(orch.journal, "store_prompt", None)
        store_r = getattr(orch.journal, "store_response", None)
        if (jcfg is None or not getattr(jcfg, "enabled", False)
                or not getattr(jcfg, "store_prompts", False)
                or store_p is None or store_r is None):
            return
        for unit, _side in taken_arms:
            try:
                if asked is not None:
                    store_p(unit.unit_id, attempt, asked)
                if reply is not None:
                    store_r(unit.unit_id, attempt, reply)
            except Exception:  # noqa: BLE001 — the record never breaks the rung
                pass
    base_file = (sides.get("base")
                 or getattr(getattr(taken_arms[0][0], "base", None), "text", "")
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
    prompt = weave_prompt(
        path, language, taken_arms, bases, failing,
        original=original, flip_error=flip_error)
    arms_tok = sum(
        estimate_tokens(side_text(u, "current"))
        + estimate_tokens(side_text(u, "replayed"))
        + (estimate_tokens(b) if b else 0)
        for (u, _s), b in zip(taken_arms, bases))
    engine = orch.resolution_engine
    cfg = getattr(engine, "config", None)
    window = int(getattr(cfg, "context_window", 0) or 0) or 8192
    prompt_tok = estimate_tokens(prompt)
    out_tok = max(256, arms_tok // 2 + 64)
    if prompt_tok + out_tok > window - 256 and original:
        prompt = weave_prompt(
            path, language, taken_arms, bases, failing,
            original="", flip_error=flip_error)
        prompt_tok = estimate_tokens(prompt)
    if prompt_tok + out_tok > window - 256:
        _decline("model_weave", "prompt", "prompt_over_window",
                 prompt_tokens=prompt_tok, output_tokens=out_tok,
                 window=window)
        return False
    model_max = int(getattr(cfg, "max_tokens", 0) or 0) or 2048
    ask = min(window - prompt_tok, max(out_tok, model_max))
    _keep_round(0, asked=prompt)
    try:
        resp = engine.raw_complete(prompt, json_mode=False,
                                   max_tokens=max(256, ask))
        finish = str(getattr(resp, "finish_reason", "") or "").lower()
        raw = resp.text if hasattr(resp, "text") else str(resp)
    except Exception as exc:  # noqa: BLE001 — a failed call declines
        _decline("model_weave", "prompt", "model_call_failed",
                 error=f"{type(exc).__name__}: {exc}"[:120])
        return False
    _keep_round(0, reply=raw)
    if finish in _TRUNCATED:
        _decline("model_weave", "prompt", "truncated_reply",
                 finish_reason=finish)
        return False
    blocks, why = parse_weave(raw, taken_arms, reference=original)
    if blocks is None:
        _decline("model_weave", "prompt", why, reply_head=raw[:300])
        return False
    weaves = {unit.unit_id: body + "\n"
              for (_ou, unit, _c, _s), body in zip(here, blocks)}
    spans = file_spans(accepted, weaves)
    buffer = splice_all_resolutions(original, spans)
    val = _verify(spans, buffer)
    if val.passed:
        if _land(orch, result, path, target, buffer, here, weaves,
                 "model_weave", val, _decline, takeover_ou=takeover_ou,
                 takeover_side=takeover_side, _restore=_restore):
            return True
        _restore()
        return False

    # One bounded compiler-feedback retry when the first weave parsed cleanly
    # but failed whole-file verification (e.g. an undeclared identifier carried
    # over from the other arm).
    retried = False
    err1 = _failure_summary(val)
    retry_prompt = (
        f"{prompt}\n\n"
        f"Your previous merged output:\n{raw.strip()}\n\n"
        f"Failed verification/build with:\n```\n{err1 or 'verify failed'}\n```\n"
        f"Fix the error (remove or adapt any undeclared or incompatible "
        f"identifier) and output ONLY the corrected {len(taken_arms)} fenced "
        f"```{language or ''} block(s).")
    retry_tok = estimate_tokens(retry_prompt)
    if retry_tok + out_tok > window - 256:
        _decline("model_weave_retry", "prompt", "prompt_over_window",
                 prompt_tokens=retry_tok, window=window)
    else:
        _keep_round(1, asked=retry_prompt)
        call_failed = ""
        try:
            resp2 = engine.raw_complete(
                retry_prompt, json_mode=False,
                max_tokens=max(256, min(window - retry_tok, max(out_tok, model_max))))
            finish2 = str(getattr(resp2, "finish_reason", "") or "").lower()
            raw2 = resp2.text if hasattr(resp2, "text") else str(resp2)
        # a failed call falls through to the decline with attempt 1
        except Exception as exc:  # noqa: BLE001
            finish2, raw2 = "", ""
            call_failed = f"{type(exc).__name__}: {exc}"[:120]
            _decline("model_weave_retry", "call", "model_call_failed",
                     error=call_failed)
        if raw2:
            _keep_round(1, reply=raw2)
        blocks2 = None
        if raw2 and finish2 not in _TRUNCATED:
            blocks2, _why2 = parse_weave(raw2, taken_arms, reference=original)
            if blocks2 is not None and blocks2 != blocks:
                retried = True
                weaves2 = {unit.unit_id: body + "\n"
                           for (_ou, unit, _c, _s), body in zip(here, blocks2)}
                spans2 = file_spans(accepted, weaves2)
                buffer2 = splice_all_resolutions(original, spans2)
                val2 = _verify(spans2, buffer2)
                if val2.passed:
                    if _land(orch, result, path, target, buffer2, here, weaves2,
                             "model_weave", val2, _decline,
                             takeover_ou=takeover_ou,
                             takeover_side=takeover_side,
                             _restore=_restore):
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
            elif finish2 in _TRUNCATED:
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


def _failure_summary(val, *, limit: int = 600) -> str:
    """Format up to 4 hard failures, expanding detail['all_real_errors'] so
    retry/flip prompts see every conflict-file compiler diagnostic."""
    hard = getattr(val, "hard_failures", None) or []
    lines: list[str] = []
    for f in hard[:4]:
        detail = getattr(f, "detail", None)
        all_errs = detail.get("all_real_errors") if isinstance(detail, dict) else None
        if all_errs:
            for e in all_errs:
                s = str(e)
                if s and s not in lines:
                    lines.append(s)
        else:
            msg = getattr(f, "message", None) or str(f)
            if msg and msg not in lines:
                lines.append(msg)
    return "\n".join(lines)[:limit]


def _land(orch, result, path, target: Path, buffer: str, here: list,
          new_texts: dict, candidate: str, val, _decline,
          *, takeover_ou=None, takeover_side: str | None = None,
          _restore=None) -> bool:
    """Write the reopened buffer, re-point the units' accepted candidates,
    and let the same gate judge. On a failed gate the take stands again.

    ``_restore`` puts the file's pre-rung bytes and the gate's verdict on
    them back. A landing step or the gate itself can raise after the file
    was written and the outcomes re-pointed; nothing then judged the
    candidate, so all three go back before the error surfaces, and the
    rung's belt journals it as a decline. On a failed gate the caller
    restores: the take stands again on the tree the seam judged."""
    # R1: when verify_file repaired the candidate (e.g. brace coherence
    # repair), the buffer that actually compiled is val.resolved_text —
    # write that validated text, not the unrepaired splice.
    validated = getattr(val, "resolved_text", None)
    write_buf = validated if isinstance(validated, str) and validated else buffer
    target.write_bytes(write_buf.encode("utf-8", "surrogateescape"))
    saved = []
    saved_siblings = []
    saved_takeover_sup = (
        getattr(takeover_ou, "superseded", False)
        if takeover_ou is not None else None)
    prev_patched = list(getattr(orch, "_micro_patched_paths", None) or [])

    def _unland():
        """The take stands again: every outcome and the patched-path list
        as they were before the landing."""
        for ou, prev_acc, prev_sup in saved:
            ou.accepted = prev_acc
            ou.superseded = prev_sup
        for sib_ou, prev_acc, prev_sup in saved_siblings:
            sib_ou.accepted = prev_acc
            sib_ou.superseded = prev_sup
        if takeover_ou is not None:
            takeover_ou.superseded = saved_takeover_sup
        orch._micro_patched_paths = prev_patched

    try:
        if takeover_ou is not None:
            takeover_ou.superseded = True
            here_ids = {id(ou) for ou, _u, _c, _s in here}
            for sib_ou in (result.outcomes or []):
                if (id(sib_ou) not in here_ids
                        and getattr(sib_ou, "superseded", False)
                        and sib_ou.unit.path == path
                        and sib_ou.unit.marker_span is not None):
                    saved_siblings.append(
                        (sib_ou, sib_ou.accepted,
                         getattr(sib_ou, "superseded", False))
                    )
                    sib_ou.superseded = False
                    if (sib_ou.accepted is None
                            and takeover_ou.accepted is not None
                            and takeover_side):
                        sib_ou.accepted = takeover_ou.accepted.model_copy(
                            update={
                                "unit_id": sib_ou.unit.unit_id,
                                "resolved_text": side_text(
                                    sib_ou.unit, takeover_side),
                            })
        for ou, unit, cand, side in here:
            saved.append((ou, ou.accepted, getattr(ou, "superseded", False)))
            ou.superseded = False
            ou.accepted = cand.model_copy(update={
                "candidate_id": f"{unit.unit_id}:{MECHANISM}.{candidate}",
                "resolved_text": new_texts[unit.unit_id],
                "provenance": (
                    f"deterministic_source_{other_side(side)}_only"
                    if candidate == "other_side" else WEAVE_PROVENANCE),
                "prompt_version": f"{MECHANISM}.{candidate}",
                "explanation": (
                    f"the suite failed on the {side} take; "
                    + ("the other side passes the gate" if candidate
                       == "other_side" else
                       "the model's weave of both arms passes the gate")),
            })
            orch._record_resolution_attempt(
                ou, mechanism=MECHANISM, candidate=ou.accepted,
                decision="accept",
                reason=f"{candidate} passes the whole-file gauntlet")
        orch._micro_patched_paths = (
            prev_patched if path in prev_patched else prev_patched + [path]
        )
        passed = orch._micro_re_gate(result)
    except Exception:
        _unland()
        if _restore is not None:
            _restore()
        raise
    if passed:
        _emit(orch, REOPENED, path=path, candidate=candidate, stage="gate",
              reason=None, units=[u.unit_id for _o, u, _c, _s in here][:8])
        return True
    _unland()
    for ou, _prev_acc, _prev_sup in saved:
        orch._record_resolution_attempt(
            ou, mechanism=MECHANISM, candidate=None, decision="skip",
            reason=f"{candidate}: the gate still fails")
    _decline(candidate, "gate", "the gate still fails")
    return False
