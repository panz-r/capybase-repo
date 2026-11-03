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
   buffer that keeps under half of BOTH sides' pooled hunk lines is a
   fragmentary splice, not a resolution — entity_disjoint's outputs on
   C declaration soup recombine side fragments (duplicated ``int err;``,
   mid-block cuts) while dropping most of both sides, and the assembled
   file scored BELOW both the do-nothing marker file (0.8202) and the
   in-hand current-alone wholesale take (0.8309) at 0.7849 — every gate
   green (union presence 0.5051 over its 0.5 bar; legal-C compile; the
   scaffold floor never approached — it judges ALIEN buffers, not lossy
   compositions). The guard replaces such a buffer with the era vote's
   wholesale side construction before the floor judges it. MODEL merges
   are exempt by construction: a synthesis that drops both sides' exact
   lines is the model's judgment call (the false-positive class); takes
   are exempt by shape — a one-side take keeps its own side whole, so
   pooled keeps never sit under the bar on both sides at once.
"""

from __future__ import annotations

_LOSSY_BAR = 0.5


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
    _context_merge = bool(accepted) and all(
        str(getattr(c, "provenance", "") or "") == "model_context_merge"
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


def _side_keep_ratios(buffer: str, accepted) -> tuple[float, float] | None:
    """(current_keep, replayed_keep) — pooled nonblank hunk-line
    membership of the buffer, over every accepted unit's side texts
    (a whole-file unit's side text IS the file). None when either side
    pools empty (nothing to judge)."""
    buf_lines = set(buffer.splitlines())
    pooled: dict[str, set[str]] = {"current": set(), "replayed": set()}
    for u, _c in accepted:
        for side in ("current", "replayed"):
            text = getattr(getattr(u, side, None), "text", None) or ""
            pooled[side].update(
                l for l in text.splitlines() if l.strip())
    if not pooled["current"] or not pooled["replayed"]:
        return None
    keeps = tuple(
        sum(1 for l in pooled[s] if l in buf_lines) / len(pooled[s])
        for s in ("current", "replayed"))
    return keeps[0], keeps[1]  # type: ignore[return-value]


def _wholesale_side_buffer(accepted, side: str) -> str | None:
    """The era side's whole-file construction: the conflicted original
    with every accepted unit's marker block replaced by that side's
    text. A whole-file unit's side text IS the file. None when the
    units carry no original text to build from."""
    whole = next((u for u, _c in accepted
                  if getattr(u, "marker_span", None) is None), None)
    if whole is not None:
        return getattr(getattr(whole, side, None), "text", None)
    spans = sorted(
        (u.marker_span[0], u.marker_span[1],
         getattr(getattr(u, side, None), "text", "") or "")
        for u, _c in accepted
        if getattr(u, "marker_span", None) is not None)
    if not spans:
        return None
    original = accepted[0][0].original_worktree_text
    if original is None:
        return None
    out: list[str] = []
    lines = original.splitlines()
    prev = 0
    for lo, hi, text in spans:
        out.extend(lines[prev:max(prev, lo)])
        out.extend(text.splitlines())
        prev = max(prev, hi + 1)
    out.extend(lines[prev:])
    return "\n".join(out) + ("\n" if original.endswith("\n") else "")


def composition_fallback(
    buffer: str, accepted, era_vote,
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
