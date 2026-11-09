"""File-era evidence and era votes (RF-811): the era preference machinery — vote, election, churn near-ties, per-file era notes.

Moved VERBATIM from orchestrator.py (byte-identical
bodies; the 2,000,000-byte tracked-file cap forced the split).
Extraction only — no behavior, contract, or journaling change.
The names stay re-importable from capybase.orchestrator (the
compatibility surface for the test suite's imports and the
monkeypatch seams that resolve through orchestrator's globals).
"""

from __future__ import annotations

import re

def _era_vote(unit, candidate) -> str | None:
    """S28-312b/316 era-preference: which side's vocabulary does the
    accepted candidate match? Returns "current" | "replayed" | None.

    The fingerprint is the DISTINCTIVE token sets — the tokens unique to
    each side (the shared vocabulary carries no era signal; 0056's
    ngx_queue x29 vs QUEUE x28 class). A candidate that matches neither
    side distinctly votes nothing (None)."""

    def _toks(t: str) -> set:
        return set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", t or ""))

    cur = _toks(getattr(getattr(unit, "current", None), "text", ""))
    rep = _toks(getattr(getattr(unit, "replayed", None), "text", ""))
    cand = _toks(getattr(candidate, "resolved_text", "") or "")
    if not cur or not rep or not cand:
        return None
    cur_only, rep_only = cur - rep, rep - cur
    if not cur_only or not rep_only:
        return None
    hit_c, hit_r = len(cand & cur_only), len(cand & rep_only)
    if hit_c == hit_r:
        return None
    return "current" if hit_c > hit_r else "replayed"

def _is_pure_side_take(unit, candidate) -> bool:
    """S30-161b: True when the accepted text IS one of the unit's sides
    verbatim (modulo surrounding whitespace). Recombinant splices
    (token_disjoint weaves, closure-edited texts) carry both sides' tokens
    in accidental proportion — their _era_vote is token mass, not intent,
    and polluted the election (redis-0049: a 6-0 ratchet fed by weaves)."""
    text = (getattr(candidate, "resolved_text", "") or "").strip()
    if not text:
        return False
    for side in (getattr(unit, "current", None), getattr(unit, "replayed", None)):
        side_text = (getattr(side, "text", "") or "").strip()
        if side_text and text == side_text:
            return True
    return False

def _churn_near_tie(cur_churn: float, rep_churn: float) -> bool:
    """S30-161b: the shared near-tie test (the factor _whole_side_heuristic
    has always used for whole-side adjudication — 0.35 relative asymmetry).
    A wholesale near-tie is exactly where list order silently decided the
    side (redis-0049: 11115 vs 11109)."""
    mx = max(cur_churn, rep_churn)
    return mx == 0 or abs(cur_churn - rep_churn) / mx < 0.35

def _era_vote_conflicts(era_vote: dict | None, winning_side: str) -> bool:
    """S30-166 (the third consumer gap): a DECISIVE file-era vote against
    the whole-file promotion's winner. The vote is the auto-merged
    majority's API-era evidence (redis-0049's class); absent, tied, or
    agreeing evidence never conflicts — and a conflict is EVIDENCE the
    consumer reads (a double coverage margin still wins), never a veto.
    """
    if not era_vote or era_vote.get("vote") not in ("current", "replayed"):
        return False
    # RR39-67: the near-tie bypass was INVERTED — it returned False
    # (no conflict) exactly when _churn_near_tie fired, i.e. precisely
    # where the docstring says the vote must break the silent
    # list-order tie (redis-0049: 11115 vs 11109, a 0.05% churn
    # difference). The bypass removed, the vote is honored in
    # near-ties and decisive alike: conflict iff the decisive vote
    # names the other side.
    return era_vote["vote"] != winning_side

def _era_vote_decisive(era_vote: dict | None) -> bool:
    """TRIAL-R41 fix 2: the vote is LOPSIDED — at least 3 distinctive
    hits for the winning era and at most a quarter as many for the other
    (sqlite-0080's 55-0). Such a vote is the auto-merged file speaking
    with one voice; a coverage score must not outvote it in the mid-band
    (whole_file_sides._try_whole_file_portfolio)."""
    if not era_vote or era_vote.get("vote") not in ("current", "replayed"):
        return False
    hits = (era_vote.get("cur_hits"), era_vote.get("rep_hits"))
    if not all(isinstance(h, int) and not isinstance(h, bool) for h in hits):
        return False
    hi, lo = max(hits), min(hits)
    return hi >= 3 and lo * 4 <= hi

def _file_era_evidence(git_backend, path: str, units: list,
                       ) -> dict | None:
    """S30-161b: which side's API era the file's AUTO-MERGED majority
    carries, plus the file-level churn pair.

    The non-conflict regions of the worktree are git's own resolution —
    the file's decisive coherence evidence (redis-0049: 24 dbDelete calls
    and the renamed definition in the auto-merged majority while the
    near-tie side-picks took current's deleteKey). Distinctive-token
    matching is _era_vote's, pointed at the whole-file sides vs the
    auto-merged region. Returns {"vote", "cur_hits", "rep_hits",
    "cur_churn", "rep_churn"} or None (no stages, no signal, or a tie)."""
    try:
        from capybase.merge_intent import side_churn
        # RF-811 seam note (the split review's F1): pre-split this
        # call resolved through orchestrator's module globals, so a
        # patch on capybase.orchestrator._true_stage_sides intercepted
        # it — the test suite's established seam. The lazy route
        # through orchestrator preserves that interception exactly
        # (importing whole_file_sides directly would bypass it; the
        # jury_pipeline lazy-back-import idiom, cycle-safe).
        from capybase import orchestrator as _orch_mod
        sides, base_text = _orch_mod._true_stage_sides(git_backend, path)
    except Exception:  # noqa: BLE001 — the signal is advisory
        return None
    cur_w = sides.get("current") or ""
    rep_w = sides.get("replayed") or ""
    if not cur_w or not rep_w:
        return None

    def _toks(t: str) -> set:
        return set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", t or ""))

    cur_only, rep_only = _toks(cur_w) - _toks(rep_w), _toks(rep_w) - _toks(cur_w)
    if not cur_only or not rep_only:
        return None
    # the auto-merged region: the canonical worktree text minus unit spans
    original = units[0].original_worktree_text if units else ""
    if not original:
        return None
    span_idx: set[int] = set()
    for u in units:
        span = getattr(u, "marker_span", None)
        if span is not None:
            span_idx.update(range(span[0], span[1] + 1))
    auto = set()
    for i, ln in enumerate(original.split("\n")):
        if i not in span_idx:
            auto |= set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", ln))
    hit_c, hit_r = len(auto & cur_only), len(auto & rep_only)
    if hit_c == hit_r:
        return None
    return {
        "vote": "current" if hit_c > hit_r else "replayed",
        "cur_hits": hit_c, "rep_hits": hit_r,
        "cur_churn": side_churn(base_text, cur_w),
        "rep_churn": side_churn(base_text, rep_w),
    }

def _era_election(votes: list) -> str | None:
    """S28-316's critical resolution: elect by UNIT PLURALITY of the
    side-preference votes — never token mass (an election by mass picked
    OLD, the WRONG era, on 0056; unit plurality picked NEW, the oracle's).
    Fires on any strict plurality with at least two votes; a tie elects
    nothing."""
    votes = [v for v in (votes or []) if v]
    if len(votes) < 2:
        return None
    c, r = votes.count("current"), votes.count("replayed")
    if c == r:
        return None
    return "current" if c > r else "replayed"

def _era_consistency_note(votes: list, side: str) -> str:
    """The pre-draw era-consistency line the prompt renders (the note is
    stashed by the orchestrator only when the flag is on)."""
    c, r = votes.count("current"), votes.count("replayed")
    label = ("CURRENT_UPSTREAM_SIDE" if side == "current"
             else "REPLAYED_COMMIT_SIDE")
    return (
        f"ERA CONSISTENCY: {max(c, r)} of the {c + r} already-resolved "
        f"units in this file follow the {label}'s API era (vote "
        f"{c}-{r}). Resolve this unit in the SAME era — the rest of the "
        f"file already uses that side's API style — unless this unit's "
        f"own content clearly requires otherwise.\n\n"
    )

def _file_era_note(evd: dict) -> str:
    """S30-165a: the file-era line — the AUTO-MERGED majority's evidence.

    The election note needs >=2 unit votes; single-unit files (most
    files) got NOTHING, and duckdb-0127's model was asked to repair a
    wrong-era buffer blind while the correct file-era vote (replayed,
    3-0) sat journaled and unconsumed. This line renders in EVERY prompt
    for ANY file when the vote exists. Advisory by design — the counts
    ride along so the model can weigh them (the vote can be wrong:
    redis-0032's vocabulary bias)."""
    side = evd.get("vote")
    label = ("CURRENT_UPSTREAM_SIDE" if side == "current"
             else "REPLAYED_COMMIT_SIDE")
    c, r = int(evd.get("cur_hits", 0)), int(evd.get("rep_hits", 0))
    hits = (f"{c} vs {r} current-vs-replayed" if side == "current"
            else f"{r} vs {c} replayed-vs-current")
    return (
        f"FILE ERA: the regions git already auto-merged in this file use "
        f"the {label}'s API era ({hits} distinctive-token hits). "
        f"Resolve this unit in the SAME era — the rest of the "
        f"file already calls that side's API — unless this unit's own "
        f"content clearly requires otherwise.\n\n"
    )
