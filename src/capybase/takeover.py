"""Lockfile/one-sided takeover and hatch-share terms (RF-811): takeover landing, resurrection blocks, share exclusivity, splice fault attribution, whole-file delete detection.

Moved VERBATIM from orchestrator.py (byte-identical
bodies; the 2,000,000-byte tracked-file cap forced the split).
Extraction only — no behavior, contract, or journaling change.
The names stay re-importable from capybase.orchestrator (the
compatibility surface for the test suite's imports and the
monkeypatch seams that resolve through orchestrator's globals).
"""

from __future__ import annotations

from capybase.conflict_model import CandidateResolution, ConflictUnit

def _normalized_line_share(cand: str, side: str) -> float:
    """F2's share: the fraction of the candidate's normalized non-blank
    lines that appear in the side's text (the established line-share
    measure; 1.0 = the candidate is entirely side content)."""
    _c = {" ".join(x.split()) for x in (cand or "").splitlines()
          if x.strip()}
    _s = {" ".join(x.split()) for x in (side or "").splitlines()
          if x.strip()}
    if not _c or not _s:
        return 0.0
    return len(_c & _s) / len(_c)

_BUNDLE_UNSET = object()  # RR32-07: no capture vs a captured None

def _takeover_land(orch, path, side, take_text, sides, base_text,
                   site) -> bool:
    """RR32-09: the resurrection law at EVERY takeover landing —
    the check the two rung seats pre-commit (R38-F1), cloned to the
    F1 ballot, its tier-2 fallbacks, and the churn fallback: a take
    that resurrects current-deleted content declines under the
    shared journal name and never records; a clean take records the
    path for the end-of-rebase scan. ours is current's stage text —
    the same calibration the rung seats carry."""
    if _takeover_resurrection_blocks(
            orch, base_text or "", (sides or {}).get("current", ""),
            take_text or ""):
        orch.journal.emit(
            "take_resurrects_deleted_content",
            {"path": path, "side": side, "site": site},
            step_index=orch.step, path=path)
        return False
    if not hasattr(orch, "_takeover_landed_paths"):
        orch._takeover_landed_paths = {}
    orch._takeover_landed_paths[path] = side
    return True

def _decline_restored(restore, journal, event, payload, step, path) -> None:
    """RR32-12: safe-state FIRST, the emit guarded (RR30-40's law) —
    the whole-side-repair/rescue decline arms emitted BEFORE the
    restore: a journal sink raising mid-emit stranded the last
    PROBED side on the disk the stopped rebase then presented as
    landed (the RR29-08/RR30-42/RR31-24 class, on the new guards)."""
    restore()
    try:
        journal.emit(event, payload, step_index=step, path=path)
    except Exception:  # noqa: BLE001 — the state stands
        pass

def _takeover_resurrection_blocks(orch, base, ours, take):
    """R38-F1: the path-local resurrection pre-commit for wholesale
    side takes — base blocks the CURRENT side deleted that the take
    brings back (pure detect_resurrection over texts in hand; ours is
    current's FINAL text, so transient delete/re-add cycles are
    invisible by construction; the end-of-rebase scan stays the
    authority)."""
    _rv = getattr(orch.config, "validation", None)
    try:
        from capybase.merge_intent import detect_resurrection
        return detect_resurrection(
            base, ours, take,
            min_block_lines=getattr(_rv, "resurrection_min_block_lines", 3),
            min_coverage=getattr(_rv, "resurrection_min_similarity", 0.85))
    except Exception:  # noqa: BLE001 — the veto never breaks the rung
        return []

def _hatch_blocks_unsafe_exclusive(blocking) -> bool:
    """RR30-09: True when a blocking advisory warning carries an
    unsafe exclusive proof class (DELETE_MODIFY/STRUCTURAL_CODE) — the
    hatch declines these (Phase-5 escalation survives it; compile-clean
    is not proof here). The class reads from DETAIL."""
    return any((getattr(w, "detail", None) or {}).get(
        "exclusive_proof_class", "") in ("DELETE_MODIFY", "STRUCTURAL_CODE")
        for w in blocking)

def _hatch_share_terms(cand: str, cur: str, rep: str, whole_file: bool):
    """S31F-3: the hatch second bar's two terms against the sides' union.

    Novelty (always): |cand ∩ union| / |cand| — the F2b union share; a
    resolution must be BUILT FROM the sides' content, not hallucinated.

    Coverage (whole-file units only): |cand ∩ union| / |union| — the
    recall direction. The novelty term SATURATES for marker_span=None
    units (polars-0014: the union IS the shared file body, so any
    snippet of unchanged content scored 0.93 while dropping the
    conflict's entire content) — coverage is the term that declines a
    fragment. Marker-span units never compute it: their novel-but-
    correct rewrite class is the F2b false-positive fixture, and a
    legitimate rewrite need not carry every side line.

    Returns (novelty, coverage | None). An empty CANDIDATE is a
    safe-pass (1.0, None) — the bar declines, it never invents
    evidence. An empty UNION against a non-empty candidate is 0%
    side-sourced (RR40-38) — never a pass.
    """
    _hc = {" ".join(x.split()) for x in (cand or "").splitlines()
           if x.strip()}
    _hu = ({" ".join(x.split()) for x in (cur or "").splitlines()
            if x.strip()}
           | {" ".join(x.split()) for x in (rep or "").splitlines()
              if x.strip()})
    if not _hc:
        return 1.0, None  # an empty candidate: the bar declines
    if not _hu:
        # RR40-38: both sides empty (a both-deleted block) with a
        # NON-empty candidate — 100% of the candidate's lines come
        # from nowhere; the old (1.0, None) safe-pass scored it fully
        # side-sourced. Unit-law hardening: the hatch's one consumer
        # computes the terms only when BOTH sides carry content (the
        # RR32-17 unknown-is-not-pass gate declines first).
        return 0.0, (0.0 if whole_file else None)
    _inter = len(_hc & _hu)
    return _inter / len(_hc), (
        _inter / len(_hu) if whole_file else None)

def _brace_delta(text: str, language: str | None = None) -> int:
    """F3's net brace delta over MASKED text (RR-F-11: comments and
    string literals blanked first — a brace inside either made the raw
    count misattribute). Heuristic router input; the router errs toward
    EDGE, which routes to the round, the safe side."""
    if not text:
        return 0
    try:
        from capybase.adapters.structural import (
            _blank_comments, _blank_text_strings)
        masked = _blank_text_strings(text)
        masked = _blank_comments(masked, language)
    except Exception:  # noqa: BLE001 — masking is best-effort
        masked = text
    return masked.count("{") - masked.count("}")

def _splice_fault_attribution(original, accepted):
    """S31T7-F3: attribute a splice-coherence brace failure.

    Coordinate-free: compare each region's resolution net brace delta
    against its BASE's delta. A deviating region is region-attributed
    (its candidate broke the balance); regions all innocent means the
    imbalance lives at the splice EDGES / auto-merged context —
    α2b's context-owned class (the round's prompt already says
    'repair the surrounding context'). Returns ("edge", None) or
    ("region", unit).

    RR-F-11: the delta runs on MASKED text (a brace in a comment or
    string literal in the resolution made every masked-innocent region
    read deviant), and the comparison base is the DIFF3-REFINED BASE
    HUNK when available — ``u.base.text`` is the whole stage-1 base
    FILE (or "" on split sub-units): a whole-file base's imbalance
    OUTSIDE the hunk, or an empty base against a hunk that legitimately
    opens a scope, misattributed ("region", ...) and BLOCKED the
    context-owned ("edge") routing. Units with no hunk-level base text
    at all are SKIPPED — unjudgeable, not guilty.

    RR-N-10: two precision fixes to that law. (1) The candidate rides
    RE-EMBEDDED in the refined_placement frame (S30-161a — a refined
    resolution must fill the full marker_span), so the refined base is
    framed with the SAME prefix/suffix or any brace in the stripped
    common flanks reads as the candidate's doing (a false "region"
    blocking the context-owned "edge"). Framed only when a placement
    was recorded — refinement WITHOUT placement stripped nothing, and
    the unframed comparison is already correct. (2) An UNREFINED
    marker unit has no hunk-level base at all (u.base.text is the
    whole file): a hunk-sized candidate vs a whole-file base compares
    deltas that mostly describe lines outside the hunk — SKIPPED like
    the empty-base case. marker_span=None (whole-file) units compare
    file-vs-file and stay judged.
    """
    for u, c in (accepted or []):
        resolved = getattr(c, "resolved_text", "") or ""
        base = getattr(getattr(u, "base", None), "text", "") or ""
        _meta = getattr(u, "structural_metadata", None) or {}
        refined = _meta.get("diff3_refined")
        if isinstance(refined, dict) and refined.get("base") is not None:
            base = refined["base"]
            placement = _meta.get("refined_placement")
            if isinstance(placement, dict):
                base = "\n".join(
                    list(placement.get("prefix") or [])
                    + base.split("\n")
                    + list(placement.get("suffix") or []))
        elif getattr(u, "marker_span", None) is not None:
            # unrefined marker unit — the base is the whole stage-1
            # file; a hunk-vs-whole-file delta is unjudgeable, not guilty
            continue
        if not base.strip():
            continue          # no hunk-level base — unjudgeable
        lang = getattr(u, "language", None)
        if _brace_delta(resolved, lang) != _brace_delta(base, lang):
            return ("region", u)
    return ("edge", None)

def _is_whole_file_delete(
    accepted: list[tuple[ConflictUnit, CandidateResolution]]
) -> bool:
    """True iff a path's single accepted resolution means ``delete the file``.

    A whole-file modify/delete accepted via block-capture's ``accept_deletion``
    yields empty resolved text — the file should be ``git rm``'d, not written.
    Any non-whole-file unit, or a non-empty whole-file resolution (keep_block),
    returns False so the normal write+add path runs.
    """
    if len(accepted) != 1:
        return False
    unit, cand = accepted[0]
    return unit.marker_span is None and not cand.resolved_text.strip()

#: Whole-file lockfile takeover names (sprint-20 S20.5). Deliberately
#: name-scoped, NOT suffix-scoped (".lock" would over-match): the oracle
#: measurement backing the rule is Cargo.lock-specific. Extend only with
#: per-format evidence.
_LOCKFILE_TAKEOVER_NAMES = frozenset({"cargo.lock"})

def _is_lockfile_path(path: str) -> bool:
    return (path or "").rsplit("/", 1)[-1].lower() in _LOCKFILE_TAKEOVER_NAMES


def _tree_failure_blames_file(build_output: str, path: str) -> bool:
    """TRIAL-R102-b: did a REAL tree build's failure positively name
    ``path``?

    A whole-tree build fails on the whole tree. This reads every
    located error line in the RAW output and asks whether any error's
    file IS the merged file — directory-aware and BASENAME-aware
    (``_blame_path_matches``): a sibling ``.cpp`` that shares the
    merged header's stem is NOT the merged file. True only on positive
    blame. No located error at all, or errors confined to siblings,
    reads False: the failure is evidence about the TREE.

    Advisory by construction — the caller wraps it; a parse that
    cannot run must not break the Phase-2 flow."""
    from capybase.verification import _blame_path_matches, _parse_cc_error_path
    hit = False
    for ln in (build_output or "").splitlines():
        low = ln.lower()
        if "error" not in low and "fatal" not in low:
            continue
        if low.strip().startswith(("make[", "make:", "ninja:", "cmake:",
                                   "*** ", "gmake")):
            continue  # driver summaries locate nothing
        fp, _ = _parse_cc_error_path(ln)
        if fp and _blame_path_matches(fp, path):
            hit = True
            break
    return hit


def _churn_evidence_flip(orch, path, side, text, sides, compiling):
    """R75-IC1 (CAPYBASE_CHURN_EVIDENCE_FLIP, default ON since the
    zero-flags graduation — env =0 is the kill switch; the
    duckdb-0020 catch): the churn fallback's selection is evidence-
    blind. In the live case it re-shipped the EXACT replayed bytes
    that had already failed the session's Phase-2 tree build (the
    tree's current-era .cpp companion could not compile against the
    replayed-era signatures) while CURRENT was the only probe-clean
    side and the tier-2 adjudicator had said "neither" at confidence
    1.0. Under the flag, when the fallback's chosen bytes are byte-
    identical to a buffer that already failed a tree build this
    session (``orch._failed_tree_buffers``) AND the other side
    passed the compile probe, the OTHER side is taken instead
    (journal: churn_fallback_evidence_flip — the write stands either
    way; the flip only changes WHICH probe-clean side ships).
    Default ON since the graduation (env =0 the kill switch); the
    standing churn law applies when the flip's evidence gates decline."""
    failed = getattr(orch, "_failed_tree_buffers", None) or {}
    recorded = failed.get(path)
    if recorded is None or text is None or text != recorded:
        return None
    # TRIAL-R102-b (php-0224): the record says these BYTES were in the
    # tree when a build failed — not that these bytes CAUSED it. The
    # flip may convict a side only when the failure positively named
    # the merged file. A tree failure that names only siblings (or
    # nothing locatable) is evidence about the TREE: on 0224 the build
    # died in zend_vm_opcodes.h while the resolver held the right
    # side, and this flip replaced it with the other one. A MISSING
    # blame record keeps today's behavior exactly (hand-set records,
    # the f1 landing, sessions predating the record).
    blame = getattr(orch, "_failed_tree_blame", None)
    if blame is not None and path in blame and not blame[path]:
        try:
            orch.journal.emit(
                "churn_fallback_evidence_flip_declined",
                {"path": path, "side": side,
                 "reason": "tree_failure_does_not_name_merged_file"},
                step_index=getattr(orch, "step", 0), path=path)
        except Exception:  # noqa: BLE001 — never break the landing
            pass
        return None
    other = "replayed" if side == "current" else "current"
    other_text = sides.get(other, "") or ""
    if not other_text.strip() or not compiling.get(other):
        return None
    if other_text == text:
        return None  # byte-identical sides — a flip is a no-op
    try:
        orch.journal.emit(
            "churn_fallback_evidence_flip",
            {"path": path, "from_side": side, "to_side": other,
             "evidence": "chosen bytes failed a session tree build"},
            step_index=getattr(orch, "step", 0), path=path)
    except Exception:  # noqa: BLE001 — never break the landing
        pass
    return other
