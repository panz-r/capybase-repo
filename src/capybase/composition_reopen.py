"""Re-pose a composed unit when the suite rejects the composition.

A deterministic seat — the combination search, a union rule, a structural
weave — composes lines of both sides without reading them. That is its
contract: it derives a candidate, and the flow judges it. The build passes
most such candidates. When the suite then fails one, the rungs before this
each repair something other than the composition: micro-CEGIS and the
causal ladder work inside a cluster (and a failed test that names no file
gives them none), the side-take reopen is for a unit whose text is one side
verbatim, the context-fault round repairs the context around the units, and
the stall fork offers a whole side or abstains. None gives the model the
conflict to merge properly.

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
escalation. It poses each such unit — those the suite's failing lines
locate first, the rest in file order, at most ``MAX_POSED`` per step —
to the model with the resolve prompt the unit would get on a fresh
resolve (every annotation it carries) and the suite's own evidence: the
failing lines as the gate read them when the composition first failed,
captured once at the seam. The answer is coerced as any resolve answer
is, spliced like any resolution, whole-file verified, and judged by the
same build-and-suite gate. It lands only when the gate passes on it;
every decline restores the pre-rung bytes and the unit's accepted
candidate. Latched once per step.

Nothing here vets its own candidate: not whether the merge is right, not
whether it keeps a side. The composition itself is refused as an answer
(the suite has rejected it), and so is a side verbatim (the side-take
reopen's business); beyond that the gauntlet and the gate decide.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from capybase.adapters.parsers import (
    splice_all_resolutions,
    splice_all_resolutions_with_ranges,
)
from capybase.cross_unit import _SEED_PROXIMITY_TOLERANCE
from capybase.conflict_model import estimate_tokens
from capybase.side_take_reopen import file_spans, side_text, taken_side

SUITE_FAILED = "suite gate failed"
MECHANISM = "composition_reopen"
REOPENED = "composition_reopened"
DECLINED = "composition_reopen_declined"
ORDERED = "composition_reopen_ordered"
WEAVE_PROVENANCE = "model_composition_reopen"

#: The seats that compose lines of both sides without reading them. A unit
#: whose accepted candidate carries one of these — and whose text is not a
#: side verbatim (that is the side-take reopen's unit) — is posed again;
#: so is a unit one of them resolved and a later round replaced.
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

#: Composed units one step re-poses, in file order. Each pose is one model
#: call and, when its answer compiles, one gate.
MAX_POSED = 3


def composed_units(outcomes) -> list[tuple]:
    """``(outcome, unit, candidate)`` for every active accepted marker unit
    whose shipped text stands where a composing seat's answer once stood —
    the seat's own, or a later repair's — and is neither empty nor one of
    its sides verbatim."""
    out = []
    for ou in outcomes or ():
        if getattr(ou, "superseded", False):
            continue
        unit = getattr(ou, "unit", None)
        cand = getattr(ou, "accepted", None)
        if unit is None or cand is None or unit.marker_span is None:
            continue
        if not (getattr(cand, "provenance", None) in COMPOSING_PROVENANCES
                or _replaced_composition(ou, cand)):
            continue
        text = getattr(cand, "resolved_text", "") or ""
        if not text.strip() or taken_side(unit, text) is not None:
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


def located_first(accepted, posed, path, evidence) -> list:
    """``posed`` with the units the evidence locates first; the rest follow
    in their file order.

    An evidence line that names this file and a line of the composed buffer
    locates the unit whose range holds that line, or the one nearest to it
    within the repair seed's proximity (a compiler reports a construct's
    error at its use); a line another unit's range holds is that unit's. Of
    the units a line locates, the nearest goes first. A line of another
    file, or one no unit lies near, locates nothing and the file order
    stands. The step poses at most ``MAX_POSED`` units: in file order
    a located unit past that number would never be asked."""
    from capybase.resolution_engine import own_file_line
    lines = [n for n in (own_file_line(str(x), path) for x in evidence or ())
             if n]
    if not lines or len(posed) < 2:
        return posed
    try:
        _text, entries = splice_all_resolutions_with_ranges(
            accepted[0][0].original_worktree_text or "",
            [(u.marker_span, c.resolved_text) for u, c in accepted])
    except Exception:  # noqa: BLE001 — a buffer that cannot be spliced
        return posed      # locates nothing
    # entries[i] is (marker_span, composed_range) for accepted[i]
    ranges = {u.unit_id: (rng[0], rng[1])
              for (u, _c), (_span, rng) in zip(accepted, entries)
              if isinstance(rng, (tuple, list)) and len(rng) >= 2}

    def _distance(unit):
        """The gap between the unit's range and the nearest evidence line:
        0 for a line inside it. None when every line is farther than the
        proximity, or is held by another unit's range."""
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

    # the located units by their distance to the nearest line, then the
    # rest; a sort on the index is stable, so each group keeps file order
    gap = [_distance(unit) for _ou, unit, _c in posed]
    return [posed[i] for i in sorted(
        range(len(posed)),
        key=lambda i: (1, 0) if gap[i] is None else (0, gap[i]))]


def evidence_lines(orch) -> list[str]:
    """The suite's words about the composition that stalled: captured once
    at the seam, before any repair's re-gate overwrote them. A run without
    that capture reads the gate's last lines, as its siblings do."""
    lines = getattr(orch, "_seam_entry_error_lines", None)
    if lines is None:  # no capture was made: the gate's last lines stand in
        lines = getattr(orch, "_last_gate_error_lines", None) or []
    return [str(x) for x in lines if x][:8]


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
    evidence = evidence_lines(orch)
    paths: list = []
    for _ou, unit, _c in here:
        if unit.path not in paths:
            paths.append(unit.path)
    for path in paths:
        try:
            if _reopen_path(orch, result, path, here, evidence):
                return True
        except Exception as exc:  # noqa: BLE001 — the rung never breaks the ladder
            # A splice raises on a span it cannot place, and a landing can
            # raise after it wrote the file (the landing puts that back
            # itself). Nothing was journaled: the rung declines here, as
            # the ladder's other doors do.
            _emit(orch, DECLINED, path=path, candidate=None, stage="error",
                  reason=f"{type(exc).__name__}: {exc}"[:160],
                  units=[u.unit_id for _o, u, _c in here if u.path == path][:8])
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


def _reopen_path(orch, result, path, here, evidence) -> bool:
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
    in_file_order = [(ou, unit, cand) for ou, unit, cand in here
                     if unit.path == path]
    ordered = located_first(accepted, in_file_order, path, evidence)

    def _ids(items):
        return [u.unit_id for _o, u, _c in items]

    if _ids(ordered) != _ids(in_file_order):
        _emit(orch, ORDERED, path=path, candidate=None, stage="entry",
              reason="a failing line lies in a composed unit",
              units=_ids(ordered[:MAX_POSED]))
    posed = ordered[:MAX_POSED]
    target = Path(str(orch.git.repo)) / path

    def _decline(candidate, stage, why, unit=None, **extra):
        _emit(orch, DECLINED, path=path, candidate=candidate, stage=stage,
              reason=why,
              units=([unit.unit_id] if unit is not None
                     else [u.unit_id for _o, u, _c in posed][:8]),
              **extra)

    # The pre-rung bytes every decline puts back. An absent file is one
    # case: nothing is snapshotted, and a candidate the gate wrote is
    # removed again. Any other read error declines the rung here.
    try:
        snapshot: bytes | None = target.read_bytes()
    except FileNotFoundError:
        snapshot = None
    except OSError as exc:
        _decline(None, "snapshot", f"{type(exc).__name__}: {exc}"[:160])
        return False

    def _restore():
        if snapshot is not None:
            target.write_bytes(snapshot)
        else:
            target.unlink(missing_ok=True)

    pristine = None
    try:
        sides = orch._stall_stage_sides(path) or {}
        pristine = [t for t in sides.values() if (t or "").strip()] or None
    except Exception:  # noqa: BLE001 — the sides are advisory evidence
        pristine = None

    def _verify(spans, buffer):
        # the gauntlet builds from disk: the candidate goes on the worktree
        # first and the snapshot goes back when it fails
        target.write_bytes(buffer.encode("utf-8", "surrogateescape"))
        try:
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

    from capybase.resolution_engine import build_resolve_prompt
    engine = orch.resolution_engine
    cfg = getattr(engine, "config", None)
    window = int(getattr(cfg, "context_window", 0) or 0) or 8192
    model_max = int(getattr(cfg, "max_tokens", 0) or 0) or 2048
    budget = getattr(engine, "token_budget", None)

    for ou, unit, cand in posed:
        try:
            context = orch.context_builder.build(unit)
            prompt = build_resolve_prompt(
                unit, context, budget=budget, evidence=evidence)
        except Exception as exc:  # noqa: BLE001 — the prompt is this rung's
            _decline("model", "prompt",
                     f"prompt_failed: {type(exc).__name__}: {exc}"[:120], unit)
            continue
        prompt_tok = estimate_tokens(prompt)
        out_tok = max(256, estimate_tokens(side_text(unit, "current"))
                      + estimate_tokens(side_text(unit, "replayed")))
        if prompt_tok + out_tok > window - 256:
            _decline("model", "prompt", "prompt_over_window", unit,
                     prompt_tokens=prompt_tok, output_tokens=out_tok,
                     window=window)
            continue
        _keep_round(orch, unit, 0, asked=prompt)
        try:
            resp = engine.raw_complete(
                prompt, json_mode=False,
                max_tokens=max(256, min(window - prompt_tok,
                                        max(out_tok, model_max))))
            raw = resp.text if hasattr(resp, "text") else str(resp)
        except Exception as exc:  # noqa: BLE001 — a failed call declines
            _decline("model", "prompt", "model_call_failed", unit,
                     error=f"{type(exc).__name__}: {exc}"[:120])
            continue
        _keep_round(orch, unit, 0, reply=raw)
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
        spans = file_spans(accepted, {unit.unit_id: text})
        buffer = splice_all_resolutions(original, spans)
        val = _verify(spans, buffer)
        if not val.passed:
            _decline("model", "verify", str(
                (getattr(val, "hard_failures", None) or [""])[0])[:160]
                or "verify failed", unit, reply_head=raw[:300])
            continue
        if _land(orch, result, path, target, buffer, ou, unit, merge,
                 text, val, _decline, _restore):
            return True
        _restore()
    _restore()
    return False


def _keep_round(orch, unit, attempt: int, *, asked: str | None = None,
                reply: str | None = None) -> None:
    """The ask and its reply under the unit, as every seat that asks the
    model keeps them."""
    jcfg = getattr(getattr(orch, "config", None), "journal", None)
    store_p = getattr(orch.journal, "store_prompt", None)
    store_r = getattr(orch.journal, "store_response", None)
    if (jcfg is None or not getattr(jcfg, "enabled", False)
            or not getattr(jcfg, "store_prompts", False)
            or store_p is None or store_r is None):
        return
    try:
        if asked is not None:
            store_p(unit.unit_id, attempt, asked)
        if reply is not None:
            store_r(unit.unit_id, attempt, reply)
    except Exception:  # noqa: BLE001 — the record never breaks the rung
        pass


def _land(orch, result, path, target: Path, buffer: str, ou, unit, merge,
          text: str, val, _decline, _restore) -> bool:
    """Write the merged buffer, re-point the unit's accepted candidate, and
    let the same gate judge. On a failed gate the composition stands again.

    ``_restore`` puts the file's pre-rung bytes back. A landing step or the
    gate itself can raise after the file was written and the outcome
    re-pointed; nothing then judged the candidate, so both go back before
    the error surfaces, and the rung's belt journals it as a decline."""
    validated = getattr(val, "resolved_text", None)
    write_buf = validated if isinstance(validated, str) and validated else buffer
    target.write_bytes(write_buf.encode("utf-8", "surrogateescape"))
    prev_acc, prev_sup = ou.accepted, getattr(ou, "superseded", False)
    prev_patched = list(getattr(orch, "_micro_patched_paths", None) or [])

    def _unland():
        ou.accepted, ou.superseded = prev_acc, prev_sup
        orch._micro_patched_paths = prev_patched

    try:
        ou.superseded = False
        ou.accepted = merge.model_copy(update={
            "candidate_id": f"{unit.unit_id}:{MECHANISM}.model",
            "resolved_text": text,
            "provenance": WEAVE_PROVENANCE,
            "prompt_version": f"{MECHANISM}.model",
            "explanation": ("the suite rejected the composition; the model's "
                            "merge of both sides passes the gate"),
        })
        orch._record_resolution_attempt(
            ou, mechanism=MECHANISM, candidate=ou.accepted,
            decision="accept",
            reason="the model's merge passes the whole-file gauntlet")
        orch._micro_patched_paths = (
            prev_patched if path in prev_patched else prev_patched + [path])
        passed = orch._micro_re_gate(result)
    except Exception:
        _unland()
        _restore()
        raise
    if passed:
        _emit(orch, REOPENED, path=path, candidate="model", stage="gate",
              reason=None, units=[unit.unit_id])
        return True
    _unland()
    orch._record_resolution_attempt(
        ou, mechanism=MECHANISM, candidate=None, decision="skip",
        reason="model: the gate still fails")
    _decline("model", "gate", "the gate still fails", unit, reply_head=None)
    return False
