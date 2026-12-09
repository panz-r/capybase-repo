"""The write-seat composition laws (extracted R31; the 2MB cap on
orchestrator.py forced the move — the code and its law text are
VERBATIM from the orchestrator floor block, behavior-neutral).

Two members:

1. ``scaffold_floor_bars`` — the M12-5b floor's bar taxonomy (the
   S30-142/S30-144 two-bar rule, the S30-175b context-merge exemption,
   R28-F1's whole-file deterministic class). Called by
   ``_write_and_stage`` exactly where the blocks used to live.

2. ``composition_fallback`` — R30-F1, THE BOTH-SIDES-LOSSY COMPOSITION
   GUARD (found on libuv-history-0054, TRIAL-R30): a STRUCTURAL-MIX
   buffer that carries under half of what BOTH sides added is a
   fragmentary splice, not a resolution — entity_disjoint's outputs on
   C declaration soup recombine side fragments (duplicated ``int err;``,
   mid-block cuts) while dropping most of both sides, and the assembled
   file scored BELOW both the do-nothing marker file (0.8202) and the
   in-hand current-alone wholesale take (0.8309) at 0.7849 — every gate
   green (union presence 0.5051 over its 0.5 bar; legal-C compile; the
   scaffold floor never approached — it judges ALIEN buffers, not lossy
   compositions). What a side added is counted in words
   (_side_keep_ratios): whole-line membership read every within-line
   merge as a loss on both sides, and on one- and two-line units
   replaced compositions equal to the human's with one side. The guard
   replaces such a buffer with the era vote's
   wholesale side construction before the floor judges it. MODEL merges
   are exempt by construction: a synthesis that drops both sides' exact
   lines is the model's judgment call (the false-positive class); takes
   are exempt by shape — a one-side take keeps its own side whole, so
   pooled keeps never sit under the bar on both sides at once.
"""

from __future__ import annotations

import re
from collections import Counter

from capybase.merge_intent import FULL_FILE_DOMINANCE_FRACTION

_DOMINANCE_FRACTION = FULL_FILE_DOMINANCE_FRACTION
_LOSSY_BAR = 0.5

#: R53-IC2: a wholesale add/add take needs at least this much of the
#: decision mass — below it the choice is a coin flip between the two
#: constructions (TRIAL-R53's cython-0110 took one at 0.5086 and
#: dropped the loser's content the human merge kept; the same trial's
#: prusaslier-0044 declined a flat distribution and passed on the
#: default path). At-or-above takes; below declines to the default.
_ADD_ADD_TAKE_CONFIDENCE_BAR = 0.60


def scaffold_floor_bars(accepted) -> tuple[float | None, bool]:
    """(floor_bar, context_merge) — the floor's bar taxonomy.

    S30-142/S30-144: THE TWO-BAR RULE. (1) FULL EXEMPTION for
    deletion_respect_swap/prune buffers (mirrors the side-
    collapse guard's EXTEND-95 rule, found on axum-0017): one-
    sided BY CONSTRUCTION, honoring the dropped side exactly,
    verified whole-file — the floor's premise (a SILENT alien
    buffer) doesn't apply. (2) THE ALIEN BAR (0.20) for
    designed one-side takes (deterministic_source* provenance:
    the takeover portfolio, wholesale/fast-path takes, the
    stage family — found on duckdb-0032: the midband takeover
    fired its gates, the S30-42 both-rewrite adjudication
    ENDORSED the take, and the floor then vetoed it at 0.7432
    because the loser side's CLEAN-MERGED edits are part of
    the floor's baseline by construction — any takeover on
    such a file scores below the bar, so the general bar structurally
    overrides the adjudication with a rule blind to it). The
    alien bar keeps the floor's founding class (gutted
    buffers, ~0.0 share) protected for these takes too.
    (3) The 0.90 bar stands unchanged for every other
    candidate — sqlite-0103's tree_absent class and all
    model candidates keep the full floor.
    """
    _all_drs = bool(accepted) and all(
        getattr(c, "model_name", "") in (
            "deletion_respect_swap", "deletion_respect_prune")
        for _u, c in accepted)
    # S30-175b: FULL EXEMPTION for the context-merge landing — a
    # model_context_merge candidate is a build-PASSED model merge whose
    # PURPOSE is adjusting auto-merged lines outside the markers (the
    # floor's baseline includes exactly those lines, so the floor
    # structurally cannot judge it; the build + both-sides prompts are
    # the authority). Journaled — an exemption must never be silent.
    # arity_repair is the same class by construction: its landing is a
    # whole_file unit carrying the whole buffer, and the one line it
    # changed is an auto-merged line the baseline includes — the floor
    # cannot judge it; the whole-file build (already passed) is the
    # authority. Journaled with its own provenance below.
    _context_merge = bool(accepted) and all(
        str(getattr(c, "provenance", "") or "")
        in ("model_context_merge", "model_arity_repair")
        for _u, c in accepted)
    _designed_take = bool(accepted) and all(
        str(getattr(c, "provenance", "") or "").startswith(
            "deterministic_source")
        for _u, c in accepted)
    # R28-F1: a deterministic candidate on a WHOLE-FILE unit
    # (the f1 takeover's) is a whole-side take whose drops are
    # the side's OWN edits (sqlite-0091 died at 0.6667 under the
    # 0.70 model bar); unit-level stamped takes keep 0.70.
    _whole_file_take = bool(accepted) and all(
        (getattr(u, "unit_kind", "") == "whole_file"
         or getattr(u, "marker_span", None) is None)
        and str(getattr(c, "model_name", "") or "") == "deterministic"
        for u, c in accepted)
    _floor_bar = (
        None if _all_drs or _context_merge
        else 0.20 if _designed_take or _whole_file_take else 0.70)
    return _floor_bar, bool(_context_merge)


#: The unit of account is the word: a run of word characters. Punctuation
#: and layout are not what a side adds to a merge.
_WORD_RE = re.compile(r"\w+")


def _added_words(base: str, text: str) -> "Counter[str]":
    """The words ``text`` holds beyond ``base``, each as often as it
    holds it beyond base."""
    return Counter(_WORD_RE.findall(text)) - Counter(_WORD_RE.findall(base))


def _unit_base_text(u) -> str | None:
    """The unit's own-scope base text for word-addition accounting.

    Marker-block units carry the whole stage-1 file in ``u.base.text``
    for context while parking the hunk's own base in ``marker_base_text``
    or ``structural_metadata['diff3_refined']['base']``. Subtracting the
    whole-file base from a hunk hides any added line whose words already
    appear elsewhere in the file. Prefer ``marker_base_text``, then
    ``diff3_refined['base']``; for a whole-file unit (``marker_span is
    None``) use ``u.base.text``; for a marker unit with neither hunk base,
    decline (``None``) when ``u.base`` carries a whole-file blob.
    """
    mb = getattr(u, "marker_base_text", "") or ""
    if mb:
        return mb
    meta = getattr(u, "structural_metadata", None) or {}
    refined = meta.get("diff3_refined")
    if isinstance(refined, dict) and refined.get("base") is not None:
        return str(refined["base"])
    base_side = getattr(u, "base", None)
    base_text = getattr(base_side, "text", None) or ""
    if getattr(u, "marker_span", None) is None:
        return base_text
    if getattr(base_side, "blob_oid", None):
        return None
    cur_text = str(getattr(getattr(u, "current", None), "text", None) or "")
    rep_text = str(getattr(getattr(u, "replayed", None), "text", None) or "")
    from capybase.obligations import _base_far_exceeds_sides
    if _base_far_exceeds_sides(base_text, cur_text, rep_text):
        return None
    return base_text


def region_base_texts(
    units: list,
    base_text: str = "",
    sides: dict | None = None,
) -> list[str | None]:
    """Hunk-scoped base text for each conflict unit in a region-merge prompt.

    Marker-block units carry the whole stage-1 file on ``u.base.text`` for
    context; reading it directly in ``_both_rewrite_model_merge`` stuffed the
    entire base file into every region's prompt and triggered
    ``prompt_over_window`` declines on large files even for tiny hunks
    (php-history-0025: 75K tokens for an 8-line hunk).

    Resolution order per unit:
    1. ``_unit_base_text(u)`` — prefers ``marker_base_text``, then
       ``structural_metadata['diff3_refined']['base']``, then ``u.base.text``
       when already hunk-scoped.
    2. Lazy ``merge_file_diff3(base_text, current, replayed)`` bound to ``u``
       by unique content match on ``(ours, theirs)`` when stage blobs are
       supplied and step 1 returned ``None``.
    3. ``None`` when no hunk-scoped base can be derived (caller omits the BASE
       section and skips base-echo matching rather than feeding a whole file).
    """
    resolved: list[str | None] = [_unit_base_text(u) for u in units]
    if all(b is not None for b in resolved):
        return resolved
    cur_stage = (sides or {}).get("current") or ""
    rep_stage = (sides or {}).get("replayed") or ""
    if not (base_text and cur_stage and rep_stage):
        return resolved
    try:
        from capybase.adapters.git_diff3 import merge_file_diff3
        d3_blocks = merge_file_diff3(base_text, cur_stage, rep_stage) or []
    except Exception:  # noqa: BLE001 — fail-open to None (omit BASE)
        return resolved
    if not d3_blocks:
        return resolved
    for i, u in enumerate(units):
        if resolved[i] is not None:
            continue
        cur_k = (getattr(getattr(u, "current", None), "text", None) or "").strip()
        rep_k = (getattr(getattr(u, "replayed", None), "text", None) or "").strip()
        matches = [
            blk.base for blk in d3_blocks
            if blk.ours.strip() == cur_k and blk.theirs.strip() == rep_k
        ]
        if len(matches) == 1:
            resolved[i] = matches[0]
    return resolved


def _side_keep_ratios(buffer: str, accepted) -> tuple[float, float] | None:
    """(current_keep, replayed_keep): of the words each side ADDED to
    its unit's base, the share the buffer carries. None when a side
    added nothing or a marker unit lacks a hunk-scoped base (nothing to
    judge).
    """
    buffer_words = Counter(_WORD_RE.findall(buffer))
    added: dict[str, "Counter[str]"] = {"current": Counter(), "replayed": Counter()}
    kept: dict[str, int] = {"current": 0, "replayed": 0}
    for u, c in accepted:
        base_text = _unit_base_text(u)
        if base_text is None:
            return None
        resolved = str(getattr(c, "resolved_text", "") or "")
        where = (Counter(_WORD_RE.findall(resolved))
                 if resolved and resolved in buffer else buffer_words)
        for side in ("current", "replayed"):
            words = _added_words(base_text, str(
                getattr(getattr(u, side, None), "text", None) or ""))
            added[side].update(words)
            kept[side] += sum((words & where).values())
    if not added["current"] or not added["replayed"]:
        return None
    return (kept["current"] / sum(added["current"].values()),   # type: ignore[return-value]
            kept["replayed"] / sum(added["replayed"].values()))


def _wholesale_side_buffer(accepted, side: str) -> str | None:
    """The era side's whole-file construction: the conflicted original
    with every accepted unit's marker block replaced by that side's
    text. A whole-file unit's side text IS the file. None when the
    units carry no original text to build from.

    RR37-57 (RF-758): the builder IS a splice — the parsers family's
    offset-correct, single-pass form (the transport chain's own law).
    The old hand-rolled splitlines()/join spliced on a DIFFERENT line
    axis than marker_span's ``split("\\n")`` coordinates: a form feed
    before the block shifted every index, DELETING a real line and
    shipping the block's own ``>>>>>>>`` marker as content, and a CRLF
    file came back wholesale LF-normalized even when nothing desynced.
    An out-of-range/overlapping span declines (None), never mis-splices."""
    whole = next((u for u, _c in accepted
                  if getattr(u, "marker_span", None) is None), None)
    if whole is not None:
        return getattr(getattr(whole, side, None), "text", None)
    from capybase.adapters.parsers import splice_all_resolutions
    original = accepted[0][0].original_worktree_text
    if original is None:
        return None
    spans = [
        (u.marker_span, getattr(getattr(u, side, None), "text", "") or "")
        for u, _c in accepted
        if getattr(u, "marker_span", None) is not None]
    if not spans:
        return None
    try:
        return splice_all_resolutions(original, spans)
    except ValueError:
        return None


def _model_made(candidate, model_id: str | None) -> bool:
    """RR40-09's shared exemption test: the configured model id (the
    RR30-30 model seat) OR an LLM provenance under the shared module
    law (provenance.LLM_PROVENANCES, base-decomposed —
    model_decomposed, micro_patch_repair and llm_whole_file_region
    carry mechanism model_names the id test cannot see).

    RR58-43: this is the MODULE-level law — intent_contradiction_due
    used the bare id test one seat over, and its consult could fire
    on (and take_rewrite replace) a model-produced merge."""
    from capybase.provenance import LLM_PROVENANCES, base_provenance

    if model_id and str(getattr(candidate, "model_name", "") or "") \
            == model_id:
        return True
    prov = str(getattr(candidate, "provenance", "") or "")
    return prov in LLM_PROVENANCES \
        or base_provenance(prov) in LLM_PROVENANCES


def composition_fallback(
    buffer: str, accepted, era_vote, *, model_id: str | None = None,
) -> tuple[str | None, str, dict] | None:
    """R30-F1: (replacement_buffer_or_None, event_name, event_payload)
    when the both-sides-lossy composition guard fires; None when it
    doesn't. ``era_vote`` is the step's file-era evidence dict for the
    path (``_step_file_era[path]``); without a usable vote there is no
    designed chooser for the wholesale side — the buffer stands and the
    no-era outcome is journaled for the census."""
    if not accepted:
        return None
    if not any(str(getattr(c, "model_name", "") or "") == "structural"
               for _u, c in accepted):
        return None  # model merges and pure takes are not this class
    # RR40-09: the structural leg asked only that SOME unit be
    # structural, so a MIXED file (model merges plus one trivial
    # structural resolution) fired and the wholesale side replaced
    # EVERY unit, wiping the model's merges. Any model-produced
    # candidate exempts the file (the module-level _model_made law).
    # Takes stay in the designed class (the R31 victim composes a
    # take with structural units).
    if any(_model_made(c, model_id) for _u, c in accepted):
        return None
    keeps = _side_keep_ratios(buffer, accepted)
    if keeps is None or keeps[0] >= _LOSSY_BAR or keeps[1] >= _LOSSY_BAR:
        return None
    vote = (era_vote or {}).get("vote")
    payload = {
        "check": "composition_guard",
        "current_keep": round(keeps[0], 4),
        "replayed_keep": round(keeps[1], 4),
        "bar": _LOSSY_BAR,
    }
    if vote not in ("current", "replayed"):
        return (None, "composition_lossy_no_era_vote", payload)
    wholesale = _wholesale_side_buffer(accepted, vote)
    if wholesale is None or wholesale == buffer:
        return (None, "composition_lossy_no_era_vote", payload)
    payload["era_vote"] = vote
    return (wholesale, "composition_lossy_wholesale_fallback", payload)


def intent_contradiction_due(accepted, buffer, era_evidence,
                             model_id) -> dict | None:
    """R32-F2: the intent-contradiction facts, or None when not due.

    The fire-surface census (R29/R30/R32, 75 union-observed files)
    found the discriminator: a buffer that dropped the union's
    majority (conflict_union_presence < 0.5 — the landing took the
    LOW-churn side) is RIGHT nine times of ten — UNLESS the file's era
    vote names the LOW-churn side while the HIGH side's churn is
    dominant (>= FULL_FILE_DOMINANCE_FRACTION x base lines). Old-era
    evidence cannot see a deliberate rewrite (the rewrite IS the era
    change), so that conjunction is the one in-session signature of a
    genuinely open intent question (duckdb-0143: era 12-0 replayed at
    churn 183 vs current's dominant 993/1575; the human kept the
    rewrite, 0.8855 in hand, and the deterministic stack took replayed
    verbatim, 0.5747). Every leg is required: a model candidate —
    the configured model id OR any LLM provenance under the shared
    _model_made law (RR58-43: the bare id test one seat over missed
    exactly the candidates RR40-09 named, and a confident
    take_rewrite could replace a model-produced merge) — means the
    model seat was already consulted; union >= 0.5 or an era vote
    naming the HIGH side is the census's nine-right-of-ten class and
    never fires."""
    if not accepted or era_evidence is None:
        return None
    if any(_model_made(c, model_id) for _u, c in accepted):
        return None
    vote = era_evidence.get("vote")
    if vote not in ("current", "replayed"):
        return None
    cur = float(era_evidence.get("cur_churn", 0) or 0)
    rep = float(era_evidence.get("rep_churn", 0) or 0)
    if cur == rep:
        return None
    high, low = ("current", "replayed") if cur > rep else (
        "replayed", "current")
    high_churn, low_churn = max(cur, rep), min(cur, rep)
    if vote != low:
        return None
    # RR37-57: the same PHYSICAL line axis the splice family speaks —
    # splitlines() counts a U+2028/\x0c-bearing line as two, skewing the
    # dominance denominator the consult fires on
    base_text = accepted[0][0].original_worktree_text or ""
    base_lines = len(base_text.split("\n")) - (
        1 if base_text.endswith("\n") else 0)
    if high_churn < _DOMINANCE_FRACTION * max(base_lines, 1):
        return None
    from capybase.merge_intent import conflict_union_presence
    share = conflict_union_presence(base_text, buffer)
    if share is None or share >= _LOSSY_BAR:
        return None
    return {
        "vote": vote, "high_side": high, "low_side": low,
        "high_churn": round(high_churn, 1),
        "low_churn": round(low_churn, 1),
        "base_lines": base_lines,
        "union_share": round(share, 4),
    }


def intent_consult_decided(choice) -> bool:
    """RR30-29: the endorsement predicate — True only for the ACTUAL
    option ids (keep_deterministic_answer /
    take_rewrite_<side>). On this wire an abstain is the choice STRING
    NONE_OF_THE_ABOVE (allow_none adds it to the option set and
    _parse_answer returns it ok=True), so a bare ``is not None``
    recorded an abstention as a DECIDED endorsement — the fork then
    declined a reachable rescue on a non-decision."""
    c = str(choice or "")
    return (c == "keep_deterministic_answer"
            or c.startswith("take_rewrite_"))


def intent_contradiction_consult(orch, path, accepted, buffer):
    """R32-F2: run the consult at the write seat. Returns
    (replacement_buffer_or_None, event_name, payload) or None when not
    due/declined before asking. One bounded DecisionQuestion (the
    empty-side fork's wire pattern); a confident take_rewrite replaces
    the buffer with the deterministic wholesale HIGH-side construction
    (no new merge machinery — the construction and the floor already
    exist); decline/NONE/not-ready keeps today's buffer. Latched once
    per path; journaled both ways; never raises into the write."""
    model_id = str(getattr(orch.config.model, "model", "") or "")
    facts = intent_contradiction_due(accepted, buffer,
                                     (getattr(orch, "_step_file_era",
                                              None) or {}).get(path),
                                     model_id)
    if facts is None:
        return None
    # RR31-35/RR32-28: the disjointness the chain claims, ENFORCED
    # — but keyed on the DECIDED latch, not TRIED: TRIED is written
    # BEFORE the ask, and an add/add ABSTAIN (NONE_OF_THE_ABOVE —
    # deliberately recorded nowhere) or a wire error permanently
    # blocked the still-due intent consult (the dominance gate
    # passes trivially on an empty-base file). Only a DECIDED take
    # (the endorsement latch, which abstains leave empty) blocks the
    # second wholesale-take authority.
    if path in (getattr(orch, "_intent_consult_decided", None)
                or set()):
        return (None, "intent_consult_declined",
                {"check": "intent_contradiction",
                 "reason": "consult_decided_for_path", "path": path})
    tried = getattr(orch, "_intent_consult_tried", None)
    if tried is None:
        from capybase.outcome_latch import OutcomeLatch
        tried = orch._intent_consult_tried = OutcomeLatch()
    if not tried.register(path):
        return None
    # RR34-16: an arm-on-outcome latch — the old add fired BEFORE the
    # ask, so the ask's WIRE-ERROR arm (an error is not an answer)
    # left the path latched with decided still empty: the next step's
    # DECIDED gate passed, `path in tried` blocked the still-due
    # consult with a bare None, journaled nowhere. The latch is
    # released on the wire-error return; only outcomes (decided takes
    # and answered consults) consume it. RF-702: register/release is
    # the OutcomeLatch's own consult idiom.
    rewrite = f"take_rewrite_{facts['high_side']}"
    keep = "keep_deterministic_answer"
    state = [
        "fork: a deterministic resolution landed the LOW-churn side of "
        "a conflict file whose other side is a dominant rewrite",
        f"file: {path}; base {facts['base_lines']} lines; the rewrite "
        f"side ({facts['high_side']}) churned {facts['high_churn']} "
        f"lines, the landed side ({facts['low_side']}) churned "
        f"{facts['low_churn']}",
        f"the file-era evidence (API-era hits) voted for the LANDED "
        f"LOW-churn side — but era hits measure the file's OLD era; a "
        f"deliberate rewrite IS the era change and cannot match them",
        f"the landed buffer preserves only {facts['union_share']} of "
        f"the two sides' conflict-region union",
    ]
    payload = {"check": "intent_contradiction", **facts}
    try:
        from capybase.decisions import (
            DecisionQuestion, ask_question, build_client)
        question = DecisionQuestion(
            text=(
                "A rebase conflict resolved deterministically to the "
                "barely-changed side, while the other side rewrote the "
                "file wholesale (a dominant churn). The era evidence "
                "favors the barely-changed side — but era hits measure "
                "the OLD API era and cannot see a deliberate rewrite. "
                "Judge from the state which intent should govern the "
                "file. If the right resolution requires weaving BOTH "
                "sides (a real merge), answer NONE_OF_THE_ABOVE — a "
                "merge is not expressible at this fork."),
            options=[rewrite, keep],
            criteria_descriptions={
                rewrite: (
                    f"Take the rewrite side ({facts['high_side']}) "
                    f"wholesale: the file becomes that side's text; the "
                    f"landed side's {facts['low_churn']}-churn edits "
                    f"are discarded. The take then walks the normal "
                    f"acceptance machinery (verification, the "
                    f"build/test ship gate)."),
                keep: (
                    "Keep today's deterministic answer exactly as it "
                    "stands (the low-churn side's landing)."),
            },
            context=state,
            allow_none=True,
            key="intent_contradiction_wholesale_rewrite",
        )
        client = getattr(orch, "_intent_consult_client", None)
        if client is None:
            client = orch._intent_consult_client = build_client(
                getattr(orch.config, "systemone", None))
        outcome = ask_question(client, question, unit_key=path)
        payload["asked"] = True
        if (outcome is not None and outcome.ok
                and outcome.answer is not None):
            payload["choice"] = outcome.answer.choice
            payload["probabilities"] = getattr(
                outcome.answer, "probabilities", None)
        else:
            payload["choice"] = None
    except Exception as exc:  # noqa: BLE001 — fail-open, never the write
        payload.update({"asked": False, "error": str(exc)[:200]})
        # RR34-16: the consult is still due — release the latch (an
        # error is not an answer; the next step may ask again).
        tried.release(path)
        return (None, "intent_contradiction_declined", payload)
    if payload.get("choice") == rewrite:
        # RR56-05: the confidence bar every destructive-take sibling
        # enforces (add_add_consult's own seat, one screen down) — the
        # wholesale rewrite is DESTRUCTIVE (the landed resolution and
        # its edits are wiped), so a near-tie choice (50.1%/49.9%), a
        # flat distribution, or a corrupt measurement (nan) must
        # decline to the deterministic landing instead of executing
        # the take. RR47-20's committed law: 0.60 OF THE DECISION MASS
        # (normalize-then-compare — the chosen share of the total
        # reported mass), finite_float-walled (nan/junk -> 0.0 -> the
        # coin-flip decline; the probabilities are the decision
        # model's record, not first-party).
        _probs = payload.get("probabilities") or None
        if _probs is not None:
            from capybase.numeric import finite_float
            _raw = finite_float(_probs.get(rewrite), default=0.0)
            _total = sum(
                finite_float(v, default=0.0)
                for v in _probs.values())
            _p = (_raw / _total) if _total > 0.0 else 0.0
            if _p < _ADD_ADD_TAKE_CONFIDENCE_BAR:
                payload["action"] = "kept_deterministic_low_confidence"
                payload["take_probability"] = round(_p, 4)
                return (None, "intent_contradiction_declined", payload)
        # R33-CERT (the 0143 live runs): the landed units may be a
        # take's constructed whole-file units carrying only the TAKEN
        # side — the unit construction reads None (kept live) or, worse,
        # splices an EMPTY side text into the span and builds a gutted
        # file. The AUTHORITATIVE whole-file source for a side is the
        # extraction-time stash (_step_file_sides — the era-vote site's
        # pristine _true_stage_sides), then the live stages, then the
        # unit construction. The kept payload carries each source's
        # length so a blind kept is diagnosable from the journal.
        _src = {}
        wholesale = None
        try:
            wholesale = ((getattr(orch, "_step_file_sides", None)
                          or {}).get(path, {})
                         .get(facts["high_side"])) or None
            _src["stash"] = len(wholesale or "")
        except Exception as exc:  # noqa: BLE001 — fail-open
            _src["stash"] = f"err:{str(exc)[:60]}"
        if not (wholesale or "").strip():
            wholesale = None
            try:
                sides, _base = orch._micro_stage_sides(path)
                wholesale = (sides or {}).get(
                    facts["high_side"]) or None
                _src["stages"] = len(wholesale or "")
            except Exception as exc:  # noqa: BLE001
                _src["stages"] = f"err:{str(exc)[:60]}"
        if not (wholesale or "").strip():
            wholesale = _wholesale_side_buffer(accepted,
                                               facts["high_side"])
            _src["units"] = len(wholesale or "")
        payload["sources"] = _src
        payload["buffer_len"] = len(buffer or "")
        if (wholesale or "").strip() and wholesale != buffer:
            payload["action"] = "wholesale_rewrite"
            return (wholesale,
                    "intent_contradiction_rewrite_taken", payload)
    payload["action"] = "kept_deterministic"
    return (None, "intent_contradiction_declined", payload)


def add_add_due(sides):
    """R35-F1's due-law: the file is an ADD/ADD conflict — the base
    side is EMPTY and BOTH sides grew real content (the census: 51
    corpus cases, ~3.2%; the oracle is ONE SIDE VERBATIM in 47/51 —
    add/add resolutions are takes, not unions — while every
    file-level instrument degenerates on the empty base: the
    asymmetry gate divides by max(base,1), the portfolio gate
    likewise, and NO add/add-dedicated chooser existed; the
    structural compose keeps whichever side's entities happen to
    fit — arbitrary against a 92% one-side-verbatim oracle).

    ``sides`` is the extraction-time stash entry (the dict from
    _true_stage_sides plus the base key). Returns the facts dict
    when due, None when the shape is not add/add or the sides are
    unavailable."""
    if not sides:
        return None
    cur = sides.get("current") or ""
    rep = sides.get("replayed") or ""
    base = sides.get("base") or ""
    if base.strip():
        return None          # a base exists — not an add/add file
    if not (cur.strip() and rep.strip()):
        return None          # one side empty — not both-new
    return {
        "cur_lines": len(cur.splitlines()),
        "rep_lines": len(rep.splitlines()),
        "base_lines": 0,
    }


def add_add_consult(orch, path, accepted, buffer):
    """R35-F1: THE ADD/ADD INTENT CONSULT — one bounded decision
    question on an empty-base file (both sides created it), the
    R32-F2 wire template. A confident take replaces the buffer with
    that side's wholesale construction (the extraction-time stash —
    the same authoritative source the intent-contradiction consult
    reads); an abstain (allow_none: a real weave is not expressible
    at this fork) or any wire failure leaves today's structural
    answer byte-identical. Fail-open everywhere: the decisions seat
    is evidence, never authority — the accept stack still gates
    whatever lands."""
    sides = (getattr(orch, "_step_file_sides", None) or {}).get(path)
    facts = add_add_due(sides)
    if facts is None:
        return None
    # RR30-30: the R32-F2 template's model-seat exclusion, cloned — a
    # model-produced candidate means the model seat was already
    # consulted, and the consult's evidence-poorer wholesale take must
    # not override the model's build-passed weave (confidence-is-
    # never-authority: the first, evidence-richer seat stands). The
    # module-level _model_made law is the test (the configured id OR
    # any LLM provenance, base-decomposed): this seat's first spelling
    # — the bare id test plus two hand-listed provenances — let every
    # other LLM mechanism through (a micro_patch_repair patch, an
    # llm_whole_file_region merge, a decorated stamp could all be
    # replaced by the take), exactly the class RR58-43 closed at the
    # two sibling seats.
    _model_id = str(getattr(orch.config.model, "model", "") or "")
    if any(_model_made(c, _model_id) for _u, c in (accepted or [])):
        return None
    tried = getattr(orch, "_add_add_consult_tried", None)
    if tried is None:
        from capybase.outcome_latch import OutcomeLatch
        tried = orch._add_add_consult_tried = OutcomeLatch()
    if not tried.register(path):
        return None
    take_cur = "take_current_file"
    take_rep = "take_replayed_file"
    payload = {"check": "add_add", **facts,
               "buffer_len": len(buffer or "")}
    try:
        from capybase.decisions import (
            DecisionQuestion, ask_question, build_client)
        from capybase.decision_seats import _digest
        question = DecisionQuestion(
            text=(
                "A rebase conflict where BOTH sides created the same "
                "new file (no common base). The two versions are "
                "different constructions of the file's purpose. Judge "
                "from the state which side's file should govern. If "
                "the right resolution requires weaving BOTH sides (a "
                "real merge of the two constructions), answer "
                "NONE_OF_THE_ABOVE — a merge is not expressible at "
                "this fork."),
            options=[take_cur, take_rep],
            criteria_descriptions={
                take_cur: (
                    f"Take the CURRENT side's file wholesale "
                    f"({facts['cur_lines']} lines; the upstream "
                    f"target's construction). The replayed side's "
                    f"construction is discarded."),
                take_rep: (
                    f"Take the REPLAYED side's file wholesale "
                    f"({facts['rep_lines']} lines; the commit being "
                    f"replayed's construction). The current side's "
                    f"construction is discarded."),
            },
            context=[
                "fork: both sides created this file; there is no base "
                "to preserve",
                f"file: {path}",
                f"the current construction: {facts['cur_lines']} lines; "
                f"the replayed construction: {facts['rep_lines']} lines",
                "the corpus census: add/add resolutions are one-side "
                "takes in ~92% of cases — a union is usually wrong",
                # RR30-31: the seat judges WHICH construction governs —
                # the packet carries bounded verbatim digests of each
                # side (the _digest retention law: never paraphrased,
                # only elided in the middle), not two bare line counts
                # for a whole-file decision.
                "the current construction (digest):\n"
                + _digest(sides.get("current") or "", 800),
                "the replayed construction (digest):\n"
                + _digest(sides.get("replayed") or "", 800),
            ],
            allow_none=True,
            key="add_add_wholesale_take",
        )
        client = getattr(orch, "_add_add_consult_client", None)
        if client is None:
            client = orch._add_add_consult_client = build_client(
                getattr(orch.config, "systemone", None))
        outcome = ask_question(client, question, unit_key=path)
        payload["asked"] = True
        if (outcome is not None and outcome.ok
                and outcome.answer is not None):
            payload["choice"] = outcome.answer.choice
            payload["probabilities"] = getattr(
                outcome.answer, "probabilities", None)
        else:
            payload["choice"] = None
    except Exception as exc:  # noqa: BLE001 — fail-open, never the write
        payload.update({"asked": False, "error": str(exc)[:200]})
        # FU-702: RR34-16's law at THIS consult — the wire-error arm
        # never released the door-armed latch, so a raising ask
        # blocked the still-due consult forever with a bare None
        # journaled nowhere (live-probed; the second call never
        # asked). An error is not an answer: the key is given back.
        tried.release(path)
        return (None, "add_add_consult_declined", payload)
    side = {"current": take_cur, "replayed": take_rep}
    for s, opt in side.items():
        if payload.get("choice") == opt:
            wholesale = (sides.get(s) or "").strip() and sides.get(s)
            if wholesale and wholesale != buffer:
                # R53-IC2 (TRIAL-R53's cython-0110): a wholesale take
                # is DESTRUCTIVE (the other construction is discarded)
                # — it needs a confident choice, not a coin flip. The
                # probed harm: the consult took take_current_file at
                # p=0.5086 on an add/add test file; the human merge
                # kept BOTH sides (loser-preservation 0.23, NEAR_MATCH
                # .853). The contrast evidence in the same trial:
                # prusaslier-0044's consult read a flat distribution,
                # the seat DECLINED (NONE_OF_THE_ABOVE), the default
                # path ran — PASS. Below the bar the take declines to
                # the default path exactly like an abstention.
                # probabilities=None keeps the choice-governs law (the
                # client sent no confidence signal to check).
                _probs = payload.get("probabilities") or None
                if _probs is not None:
                    # RF-723's law (the RR36 census caught this seat at
                    # the gate): _probs is the DECISION MODEL's record,
                    # not first-party — a "nan" probability would read
                    # NaN < bar as False and sail through as confident
                    # (the _safe_conf disease). finite_float walls it:
                    # nan/junk -> 0.0 -> the coin-flip decline.
                    # RR47-20: the committed law is "0.60 OF THE
                    # DECISION MASS" — the bar read the CHOSEN
                    # option's RAW value, and _parse_answer enforces
                    # per-entry range but not the SUM, so a server
                    # returning {cur: 0.62, rep: 0.62} (sum 1.2, a
                    # near-tie) passed as confident. Normalize-then-
                    # compare: the chosen share of the total reported
                    # mass rides the bar.
                    from capybase.numeric import finite_float
                    _raw = finite_float(_probs.get(opt), default=0.0)
                    _total = sum(
                        finite_float(v, default=0.0)
                        for v in _probs.values())
                    _p = (_raw / _total) if _total > 0.0 else 0.0
                    if _p < _ADD_ADD_TAKE_CONFIDENCE_BAR:
                        payload["action"] = "kept_structural_low_confidence"
                        payload["take_probability"] = round(_p, 4)
                        return (None, "add_add_consult_declined", payload)
                payload["action"] = f"wholesale_{s}"
                return (wholesale, "add_add_file_taken", payload)
            payload["action"] = f"already_{s}"
            return (None, "add_add_consult_declined", payload)
    payload["action"] = "kept_structural"
    return (None, "add_add_consult_declined", payload)
