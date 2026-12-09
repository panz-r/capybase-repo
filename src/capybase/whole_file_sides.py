"""Whole-file side reconstruction (RF-811): side candidates, marker marshalling, the whole-file portfolio and series choice point — joins marker_sides as the side concern.

Moved VERBATIM from orchestrator.py (byte-identical
bodies; the 2,000,000-byte tracked-file cap forced the split).
Extraction only — no behavior, contract, or journaling change.
The names stay re-importable from capybase.orchestrator (the
compatibility surface for the test suite's imports and the
monkeypatch seams that resolve through orchestrator's globals).
"""

from __future__ import annotations

from capybase.era_votes import _era_vote_conflicts
from capybase.marker_sides import _resolved_buffer
from capybase.verification import _braces_balanced

#: The fragment guard's floor: the share of the file's undisputed
#: scaffold a whole-file-shaped side text must carry. ONE constant for
#: every admission seat that compares a scaffold share against the bar
#: (the seats move together — S30-244b lowered all of them at once).
#: NOT composition_guard's scaffold_floor_bars, which is a different
#: floor (the scaffold-presence acceptance rung).
FRAGMENT_GUARD_FLOOR = 0.70


def _fragment_share(original_text, side_text):
    """M12-5c: the span-None fragment check — the share of the file's
    undisputed scaffold a whole-file-shaped side text must carry
    (>= FRAGMENT_GUARD_FLOOR to seat — S30-244b lowered it at every
    seat; None = unjudgeable, allowed). One implementation behind
    every admission seat."""
    try:
        from capybase.merge_intent import scaffold_presence
        return scaffold_presence(original_text or "", side_text or "")
    except Exception:  # noqa: BLE001 — never block on infra
        return None

def _emit_wf_side_decline(journal, step, path, side, unit, share):
    """M12-5c: the fragment guard's observable decline — a span-None
    side candidate refused its seat as THE FILE (a fragment side text
    that would have collapsed the buffer). Rides the journal, never
    silence (the observable-decline law)."""
    try:
        journal.emit(
            "whole_file_side_declined",
            {"check": "fragment_side_text", "side": side,
             "unit_id": getattr(unit, "unit_id", "?"),
             "share": round(share, 4), "path": path},
            step_index=step, path=path,
            unit_id=getattr(unit, "unit_id", None))
    except Exception:  # noqa: BLE001 — telemetry must not break the flow
        pass

def _whole_file_side_candidates(
    units: list,
    *,
    on_decline=None,
    allow_empty_span: bool = False,
) -> list[tuple[str, list[tuple["ConflictUnit", "CandidateResolution"]]]]:
    """Generate whole-file all-current and all-replayed accepted lists.

    Returns ``[("current", [(unit, cand), ...]), ("replayed", [...])]``
    where each candidate takes that side's text verbatim. Pure text
    substitution — no compilation, no side effects.

    M12-5c THE FRAGMENT GUARD: a span-None candidate IS the file
    verbatim (``_resolved_buffer``'s whole-file path) — a fragment
    side text must never enter that seat. The live m12-5b trial's two
    gutters (php-0148: current_only_wf, 2 lines of 1060;
    sqlite-0103: replayed_only_wf, 2 of 4319 — validated, then
    collapsed the buffer) both consumed rebuilt/synthetic whole-file
    units whose side texts were fragments. A non-empty span-None side
    that fails the scaffold check (< 0.70 of the relevant
    region's undisputed
    scaffold; None below the judge's floor = honestly unjudgeable =
    allowed) is DECLINED — the ladder continues without the pair, and
    the decline rides the caller's journal via ``on_decline`` (the
    observable-decline law), never silence. Empty side texts pass
    (the whole-file delete path); span units pass untouched (their
    fragments are by-design — the consumers splice them).
    """
    from capybase.conflict_model import CandidateResolution
    out: list[tuple[str, list]] = []
    for side in ("current", "replayed"):
        texts = [
            (getattr(getattr(u, side, None), "text", "") or "")
            for u in units
        ]
        if all(not t.strip() for t in texts) and not (
                allow_empty_span and units
                and all(u.marker_span is not None for u in units)):
            # s27-72 (sixth pass), narrowed s27-73 (seventh): only a side
            # whose EVERY unit text is empty resolves the whole file empty —
            # that splice passes verify_file VACUOUSLY (no markers, parses
            # clean) and _is_whole_file_delete would git-rm it, converting
            # an adjudicated KEEP into a confident delete; the deleting
            # decision belongs to block-capture / the empty-side rule /
            # deletion-respect. A single empty side within a multi-unit
            # file is a WITHIN-FILE block deletion: the splice still
            # compiles, verification is real, and dropping the side would
            # remove a legitimate rescue candidate. When a scoped caller
            # passes a single marker-span owner unit (allow_empty_span=True),
            # its empty side is likewise a within-file block deletion; the
            # caller guards against an empty resulting full buffer.
            continue
        cands: list[tuple] = []
        for unit, text in zip(units, texts):
            if unit.marker_span is None and text.strip():
                _share = _fragment_share(
                    unit.original_worktree_text, text)
                if _share is not None and _share < FRAGMENT_GUARD_FLOOR:
                    if on_decline is not None:
                        try:
                            on_decline(side, unit, _share)
                        except Exception:  # noqa: BLE001
                            pass
                    continue
            cands.append((unit, CandidateResolution(
                candidate_id=f"{unit.unit_id}:{side}_only_wf",
                unit_id=unit.unit_id,
                model_name="whole_file_portfolio",
                resolved_text=text,
                provenance=f"deterministic_source_{side}_only",
                prompt_version=f"wf_portfolio.{side}",
            )))
        if cands:  # never an empty list — consumers index [0]
            out.append((side, cands))
    return out

def _reconstruct_sides_from_markers(marker_text: str) -> tuple[str, str]:
    """Full-file ``(current, replayed)`` sides from a conflicted file.

    Each conflict block contributes its CURRENT or REPLAYED body; shared
    context outside markers appears in both. diff3 ``|||||||`` base sections
    belong to NEITHER side — skipping them needs an explicit base state, else
    the base body pollutes the reconstructed current side (the EXTEND-90 leak
    family; parsers' docstring records the same corruption for block parsing).
    """
    from capybase.adapters.parsers import is_marker_line as _is_mk
    _cur_lines: list[str] = []
    _rep_lines: list[str] = []
    _in_cur = _in_rep = _in_base = False
    for _ml in marker_text.split("\n"):
        _mk = _is_mk(_ml)
        if _mk == "<<<<<<<":
            _in_cur, _in_rep, _in_base = True, False, False
        elif _mk == "|||||||" and _in_cur:
            # RR57-28: a diff3 base section begins only INSIDE a
            # conflict block (the second scanner's own law —
            # _marker_section_states requires state == "current";
            # s27-85 documented this exact class for =======). A
            # stray column-0 |||||||| outside a block is CONTENT —
            # the old unguarded flip silently dropped everything
            # after it from the reconstruction.
            _in_cur, _in_rep, _in_base = False, False, True
        elif _mk == "=======" and (_in_cur or _in_base):
            # s27-85: the divider is only a divider INSIDE a conflict block
            # (after the current side, or ending a diff3 base section) — a
            # shared-context exact-7-underline (RST/Markdown heading) has
            # both state flags False and stays CONTENT; the old unguarded
            # form flipped the state machine to "replayed" for the rest of
            # the file, corrupting both reconstructed sides (the same class
            # parsers' scanner guards).
            _in_cur, _in_rep, _in_base = False, True, False
        elif _mk == ">>>>>>>":
            _in_cur = _in_rep = _in_base = False
        elif _in_base:
            continue
        elif _in_cur:
            _cur_lines.append(_ml)
        elif _in_rep:
            _rep_lines.append(_ml)
        else:
            _cur_lines.append(_ml)
            _rep_lines.append(_ml)
    return "\n".join(_cur_lines), "\n".join(_rep_lines)

def _retain_series_choice_point(
        journal, step_index: int, path: str,
        sides_bufs: list, picked_label: str,
        parent_fingerprint: str, evidence: dict = None,
        replay_item: str = "",
) -> None:
    """M13-9's retention law at its orchestrator seats (S30-72:
    the whole-file side-take portfolio; S30-73: the both-rewrite
    adjudication flip): when a seat holds >= 2 candidates at the
    same acceptance level, the unused valid alternative is
    retained as a SeriesChoicePoint on the journal's
    session-lifetime store. `sides_bufs` is [(label, buffer)];
    `picked_label` names the accepted realization; `evidence`
    carries the seat's own pick evidence into the journal.
    `replay_item` is the pick's SERIES identity (REBASE_HEAD —
    S30-82's upgrade: the plan and the attribution are
    COMMIT-keyed, so the points must be too); '' falls back to the
    path identity (the pre-upgrade shape, fail-closed). The path
    identity rides plan_fingerprint either way. Deterministic
    data only: content fingerprints as the adoption-time CAS
    stand-in for tree OIDs (the replay-scratch tree wiring arrives
    with the full series integration). The retention journals —
    never silent."""
    if len(sides_bufs) < 2:
        return
    import hashlib
    from capybase.choice_points import ChoicePointStore
    from capybase.comparator import (
        ResolutionCandidate,
        rank_candidates,
    )
    store = getattr(journal, "series_choice_points", None)
    if store is None:
        store = ChoicePointStore()
        try:
            journal.series_choice_points = store
        except Exception:
            # the journal refuses attributes — the decline is
            # OBSERVABLE (best-effort emit), never silent
            try:
                journal.emit(
                    "series_choice_point_declined",
                    {"path": path, "reason": "journal_refuses_attrs"},
                    step_index=step_index, path=path)
            except Exception:
                pass
            return
    ordered = [picked_label] + [
        lbl for lbl, _buf in sides_bufs if lbl != picked_label]
    rcs = [ResolutionCandidate(
        identity=lbl, current_verdict="VALID")
        for lbl in ordered]
    ranking = rank_candidates(rcs)
    from capybase.carrier import carrier_key
    tree_oids = {
        lbl: hashlib.sha256(carrier_key(buf)).hexdigest()[:16]
        for lbl, buf in sides_bufs}
    parent_oid = f"pre_pick:{parent_fingerprint[:16]}"
    try:
        point = store.retain_from_ranking(
            replay_item or path, parent_oid, ranking, tree_oids,
            acceptance_floor=None, validation_fingerprint=parent_oid,
            plan_fingerprint=f"wf-portfolio@{path}",
            # S30-86: the alternatives' MATERIAL rides the store —
            # the buffers are already in hand here, and the
            # counterfactual probe realizes them verbatim (the
            # journal payload stays counts/labels only — the text
            # never rides an event)
            materials={lbl: buf for lbl, buf in sides_bufs})
    except ValueError as exc:
        if "already recorded" in str(exc):
            return              # the same pick re-derived — already
            #                   # retained (the identity law)
        raise                   # a REAL error (e.g. a missing tree
        #                       # OID) must not read as "already
        #                       # retained" — never swallow it
    if point is None:
        return
    journal.emit(
        "series_choice_point_retained",
        {"path": path,
         "replay_item": point.replay_item,
         "identity": "series_sha" if replay_item else "path_fallback",
         "picked_side": picked_label,
         "alternatives": len(point.alternatives),
         "alternative_sides": [a.candidate_identity
                               for a in point.alternatives],
         "parent": parent_oid,
         "evidence": dict(evidence or {})},
        step_index=step_index, path=path,
    )

def _try_whole_file_portfolio(
    units: list,
    accepted: list,
    original: str,
    *,
    journal=None,
    step_index: int = 0,
    path: str = "",
    true_sides: tuple[dict[str, str], str] | None = None,
    retain_choice_points: bool = False,
    replay_item: str = "",
    era_vote: dict | None = None,
) -> tuple[list, dict] | None:
    """Generate whole-file side candidates and pick the best by coverage.

    Per-unit compilation is advisory for cross-unit dependencies — a unit's
    ``current_only`` candidate can fail standalone (symbol declared in a
    different unit) causing the per-unit portfolio to pick the wrong side.
    The whole-file build sees all declarations and is the authoritative
    check. This generates all-current and all-replayed candidates and picks
    whichever has the highest file-level intent coverage (brace-balanced).

    Only fires when the per-unit result has LOW file-level intent coverage
    (< 0.8) — when the per-unit merge already preserves both sides' intent,
    the portfolio is skipped.

    ``true_sides`` — ``(sides_dict, base_text)`` from the merge index stages
    (see :func:`_true_stage_sides`) — overrides the full-file side texts.
    Without it, the sides are reconstructed by marker-splicing, and the base
    falls back to ``units[0].base.text`` — which is a FRAGMENT (or empty)
    when the unit is an entity/statement sub-unit, silently no-opping the
    portfolio exactly where it's needed. The stage texts are authoritative.

    Returns ``(new_accepted_list, journal_payload)`` or ``None`` to keep.
    """
    if len(accepted) < 2:
        return None  # single unit — per-unit portfolio already handles it
    try:
        from capybase.structural_resolver import intent_coverage_score
    except Exception:
        return None
    _sides_source = "marker_splice"
    if true_sides is not None:
        _ts_sides, _base_full = true_sides
        _cur_full = _ts_sides.get("current", "")
        _rep_full = _ts_sides.get("replayed", "")
        _sides_source = "stages"
    else:
        _base_full = (units[0].base.text or "") if units else ""
        if not _base_full.strip():
            return None

        # Full-file current/replayed: reconstruct from the marker text by
        # replacing each side's marker content with that side (shared context
        # outside markers appears in both).
        _cur_full, _rep_full = _reconstruct_sides_from_markers(original)

    _per_unit_buf = _resolved_buffer(original, accepted)
    # Asymmetric files (one side rewrote wholesale, churn_ratio >= 0.90)
    # are the asymmetry-takeover's territory, not this portfolio's: the
    # min()-coverage metric mis-scores them badly — a merge that correctly
    # drops the inert side's few added lines scores 0.0, and the "fix" (take
    # a whole side) picks the stale side as often as the right one
    # (protobuf-0043: correct merge 0.0 → all-replayed 1.0 → wrong swap →
    # endless repair; 0067/0070: wrong-way swaps). Skip and let the churn/
    # stale gates decide.
    from capybase.merge_intent import (
        FULL_FILE_ASYMMETRY_RATIO,
        full_file_context as _ffc,
    )

    _ffc_ctx = _ffc(_base_full, _cur_full, _rep_full)
    if _ffc_ctx["churn_ratio"] >= FULL_FILE_ASYMMETRY_RATIO:
        if journal:
            journal.emit(
                "whole_file_portfolio_gate",
                {"ic_per_unit": None,
                 "base_lines": _ffc_ctx["base_lines"],
                 "cur_lines": _ffc_ctx["current_lines"],
                 "rep_lines": _ffc_ctx["replayed_lines"],
                 "n_accepted": len(accepted),
                 "sides_source": _sides_source,
                 "skipped": "asymmetric_file",
                 "churn_ratio": _ffc_ctx["churn_ratio"]},
                step_index=step_index, path=path,
            )
        return None
    _ic_per = intent_coverage_score(
        _per_unit_buf, _base_full, _cur_full, _rep_full)
    if journal:
        journal.emit(
            "whole_file_portfolio_gate",
            {"ic_per_unit": round(_ic_per, 4),
             "base_lines": len(_base_full.splitlines()),
             "cur_lines": len(_cur_full.splitlines()),
             "rep_lines": len(_rep_full.splitlines()),
             "n_accepted": len(accepted),
             "sides_source": _sides_source},
            step_index=step_index, path=path,
        )
    if _ic_per >= 0.80:
        return None  # per-unit result already good — skip

    _lang = getattr(units[0], "language", None) if units else None
    _best: tuple[float, str, list] | None = None
    _qualifying: list[tuple[str, str, float]] = []
    for _side, _cand_list in _whole_file_side_candidates(
            units,
            on_decline=lambda s, u, sh, _j=journal, _st=step_index,
                       _pa=path: _emit_wf_side_decline(
                           _j, _st, _pa, s, u, sh)):
        _buf = _resolved_buffer(original, _cand_list)
        _ic = intent_coverage_score(
            _buf, _base_full, _cur_full, _rep_full)
        if _ic <= _ic_per + 0.02:
            continue  # doesn't beat per-unit by margin
        try:
            if _lang and not _braces_balanced(_buf, _lang):
                continue  # syntax broken — skip
        except Exception:
            pass
        # a QUALIFYING candidate: margin + braces passed — the same
        # acceptance level as every other qualifier (filtered-out
        # sides are rejected, never retained)
        _qualifying.append((_side, _buf, _ic))
        if _best is None or _ic > _best[0]:
            _best = (_ic, _side, _cand_list)

    if _best is None:
        return None
    _ic, _side, _cand_list = _best
    # S30-166 (the third consumer gap, closed): the promotion is no
    # longer ERA-BLIND. The file-era vote (the auto-merged majority's
    # API era — redis-0049's class of evidence) is now read HERE too:
    # the per-unit portfolio orders by it and the prompts carry it, but
    # this whole-file takeover used to promote a side on intent
    # coverage ALONE — scoring the model's opposite-era weave above the
    # era-coherent side-take. A DECISIVE vote against the winner now
    # demands double the coverage margin; the vote is evidence the
    # consumer reads, never a veto (a decisive margin still wins).
    # TRIAL-R41 fix 2: EXCEPT in the mid-band, where a LOPSIDED vote is
    # a veto. sqlite-0080: one side's rewrite (churn 3.25x) restructured
    # the file, the auto-merged regions voted 55-0 for it, and the
    # per-unit merge followed that era — then this seat swapped every
    # unit to the stale side on coverage 0.973 vs 0.444 (the metric
    # mis-scores rewrites, the asymmetric band's own caveat above),
    # leaving the rewrite's out-of-region uses of its new struct
    # undeclared. Coverage cannot see that; the era vote did.
    if _era_vote_conflicts(era_vote, _side):
        from capybase.era_votes import _era_vote_decisive
        from capybase.merge_intent import midband_subsumption_gates

        _veto = (_era_vote_decisive(era_vote) and midband_subsumption_gates(
            _base_full, _cur_full, _rep_full)["in_band"])
        if _veto or _ic < _ic_per + 0.10:
            if journal:
                journal.emit(
                    "whole_file_portfolio_era_decline",
                    {"path": path,
                     "winning_side": _side,
                     "era_vote": era_vote.get("vote"),
                     "ic_whole_file": round(_ic, 4),
                     "ic_per_unit": round(_ic_per, 4),
                     "required_margin": 0.10,
                     "veto": "decisive_midband" if _veto else ""},
                    step_index=step_index, path=path,
                )
            return None
    if retain_choice_points and journal is not None:
        # the retention NEVER blocks the merge (the
        # telemetry-never-blocks law)
        try:
            import hashlib as _hl
            from capybase.carrier import carrier_key
            _retain_series_choice_point(
                journal, step_index, path,
                [(f"wf_side:{s}", buf)
                 for s, buf, _ic in _qualifying],
                f"wf_side:{_side}",
                _hl.sha256(
                    carrier_key(_per_unit_buf or "")).hexdigest(),
                replay_item=replay_item,
                evidence={"seat": "whole_file_portfolio",
                          "intent_coverage": {
                              s: round(ic, 4)
                              for s, _b, ic in _qualifying}})
        except Exception:  # noqa: BLE001
            pass
    return _cand_list, {
        "side": _side,
        "ic_per_unit": round(_ic_per, 4),
        "ic_whole_file": round(_ic, 4),
        "n_units": len(_cand_list),
    }

def _true_stage_sides(git_backend, path: str):
    """Pristine whole-file side texts from the merge index.

    Returns ``(sides, base_text)`` — sides maps ``current`` (stage 2) and
    ``replayed`` (stage 3) to their full file texts, base_text is stage 1
    (empty when absent) — or ``None`` when the stages can't be read.

    The worktree's conflict file is git's line-aligned merge of the two
    sides. When both sides carry the same lines in a DIFFERENT order (e.g.
    two versions of the same added block), git interleaves them into the
    SHARED context between markers — content no per-region resolution can
    remove, because it isn't inside any marker span. The stage blobs hold
    the pristine side files, the only compilable whole-file candidates in
    that situation.
    """

    out: dict[str, str] = {}
    base_text = ""
    try:
        for side, stage in (("current", 2), ("replayed", 3)):
            # RR57-29: NO normalize — the F1 churn-fallback takeover
            # ships this text WHOLE-FILE: the old replace-decode +
            # CRLF->LF rewrote every terminator on CRLF repos and
            # wrote U+FFFD mojibake on non-UTF8 files. surrogateescape
            # round-trips byte-faithfully; consumers compare stripped.
            text = git_backend.read_stage_blob(path, stage).decode(
                "utf-8", errors="surrogateescape")
            if text.strip():
                out[side] = text
        try:
            base_text = git_backend.read_stage_blob(path, 1).decode(
                "utf-8", errors="surrogateescape")
        except Exception:
            base_text = ""
    except Exception:
        return None
    if not out:
        return None
    return out, base_text

def _side_preservation(base_text: str, side_text: str, output_text: str) -> float | None:
    """Delegate to the canonical merge_intent.side_preservation.

    The wholesale-winner floor's numbers MUST match the live eval's WORKING
    judge — one implementation (see the consistency contract there). This
    wrapper keeps the orchestrator's call sites unchanged.
    """
    from capybase.merge_intent import side_preservation
    return side_preservation(base_text, side_text, output_text)

def _marker_section_states(marker_text: str):
    """Yield ``(line, state)`` for every line of a conflicted file.

    ``state`` is ``shared`` | ``current`` | ``base`` | ``replayed``. Handles
    BOTH marker styles: default (``<<<<<<<``/``=======``/``>>>>>>>``) and
    diff3/zdiff3 (with a ``|||||||`` base section) — ``=======`` transitions
    to the replayed section from either ``current`` (default style) or
    ``base`` (diff3). Marker classification is the canonical
    :func:`capybase.adapters.parsers.is_marker_line` — the single source of
    marker awareness (the EXTEND-90/93 family existed because scanners
    hand-rolled it).

    A ``=======``/``|||||||`` line OUTSIDE any block (e.g. a Markdown setext
    heading underline in shared context) does NOT switch sections — it stays
    content.
    """
    from capybase.adapters.parsers import is_marker_line
    state = "shared"  # shared | current | base | replayed
    for ln in marker_text.split("\n"):
        # RR40-32: column-0 anchored (is_marker_line strips the
        # trailing \r itself) — the .strip() let an INDented `    =======
        # ` (a setext underline, test-fixture data, a docstring
        # banner) flip the state mid-side and truncate one side into
        # the other.
        marker = is_marker_line(ln)
        if marker == "<<<<<<<":
            state = "current"
        elif marker == ">>>>>>>":
            state = "shared"
        elif marker == "|||||||" and state == "current":
            state = "base"
        elif marker == "=======" and state in ("current", "base"):
            state = "replayed"
        else:
            yield ln, state

def _marker_side_text(marker_text: str, side: str) -> str | None:
    """Extract one whole side from a conflicted file: each conflict block
    contributes its CURRENT or REPLAYED body; shared context passes
    through. Malformed markers degrade to the shared-context reading
    (never None — RR57-31's doc-truth fix: the promised None contract
    was dead; consumers check falsy "" and the honest shape is the
    best-effort text)."""
    return "\n".join(
        ln for ln, state in _marker_section_states(marker_text)
        if state == "shared" or state == side
    )

def _marker_base_text(marker_text: str) -> str:
    """Extract the BASE side from a conflicted file (diff3 markers);
    shared context passes through (best-effort approximation)."""
    return "\n".join(
        ln for ln, state in _marker_section_states(marker_text)
        if state == "shared" or state == "base"
    )

def _whole_side_churn(base_text: str, side_text: str) -> int:
    """Absolute changed-line count of a side vs the base (both directions)."""
    from capybase.merge_intent import side_churn

    return side_churn(base_text, side_text)

def _whole_side_heuristic(base_text: str, sides: dict[str, str]) -> str:
    """Deterministic pick between two compiling true whole-file sides.

    Massive churn asymmetry means the higher-churn side carries the merge
    intent — the other side is pre-change content git failed to align
    (deletions/rewrites: keep the side that actually changed). Near-
    symmetric churn means both sides did the same-sized work on the same
    block — a refinement pair (rename/style pass); prefer replayed, the
    commit being applied, i.e. the newer pass. The near-tie ratio
    (``CHURN_NEAR_TIE``) was validated on the corpus's four known
    whole-file cases (0063 0.28→replayed, 0067 0.99→current, 0073
    0.99→current, clickhouse-0041 0.03→replayed).
    """
    from capybase.merge_intent import churn_near_tie
    c = _whole_side_churn(base_text, sides.get("current", ""))
    r = _whole_side_churn(base_text, sides.get("replayed", ""))
    if churn_near_tie(c, r):
        return "replayed"
    return "current" if c > r else "replayed"

def _lost_both_sides_lines(cur: bytes, rep: bytes,
                           buf: bytes) -> "list[tuple[str, int, int]]":
    """FU-PH15-1a: both-sides lines the buffer lost (multiset-min).

    A line VALUE present in both parents — at least min(cur, rep)
    occurrences, whitespace-normalized, blanks ignored — must appear at
    least that many times in the resolved buffer: neither side deleted
    it, so the resolution dropping it is a transport defect, not a
    choice (sqlite-0117's transport dropped `int iMeta; int iGen;`, two
    `res = 0;`, and a `}` this way). Value-plus-multiplicity, not set
    membership: the dropped `}` was one of hundreds, and a set check
    would never see it. Returns (line, expected, actual) triples for
    the values that fell short.
    """
    from collections import Counter

    def _counts(b: bytes) -> "Counter":
        c: Counter = Counter()
        if len(b) > 50 * 1024 * 1024:
            return c  # pathological-input guard: skip, report nothing
        # RR58-24: the repair pass speaks surrogateescape CELLS — a
        # replace-decode here minted U+FFFD into the counted line, so
        # a non-UTF-8 both-sides line was detected lost but could
        # never match the repair's cell and stayed lost silently.
        for raw in b.decode("utf-8", "surrogateescape").splitlines():
            s = raw.strip()
            if s:
                c[s] += 1
        return c

    cur_c, rep_c, buf_c = _counts(cur), _counts(rep), _counts(buf)
    lost = []
    for line, n in cur_c.items():
        want = min(n, rep_c.get(line, 0))
        have = buf_c.get(line, 0)
        if want and have < want:
            lost.append((line, want, have))
    return lost


def _repair_lost_both_sides_lines(cur: bytes, rep: bytes,
                                  buf: bytes,
                                  max_lines: int = 8,
                                  ) -> "tuple[bytes, list[dict]]":
    """TRIAL-R55 IC-LINE-LOSS-GATE: reinsert both-sides lines the
    shipping buffer lost, at their unique adjacent-context site.

    The loss instrument (FU-PH15-1a) only sized the class;
    zenodo-hdiff-0090 made it ours — git's conflict rendering aligned
    the kwarg block so ``username="defaultuser",`` landed only in
    current's ARM although base AND replayed's real files carry it,
    and the wholesale take of the replayed arm dropped it from the
    composed call. The stage-2/3 blobs ARE the real side texts, so the
    recovery is deterministic: for a lost line, take its nearest
    non-blank neighbors in a side's text; when that (prev, next) pair
    stands adjacent in the buffer exactly ONCE (a blank between them
    allowed), insert the side's raw line immediately before ``next``
    — replayed's context re-creates base's order, current's the
    human's; either is the line back where both parents kept it.
    Fail-open per line: ambiguous or context-less losses stay lost and
    ride the residual loss event. Returns (buffer, records) with one
    record per insert ({"line", "prev", "next", "via"}).

    ``max_lines`` is the budget both repair passes share (the per-line
    pass and the consecutive-run pass below count records against the
    same cap); it is the law of this repair, not a caller control — no
    call site passes it.
    """
    if len(buf) > 50 * 1024 * 1024 or len(cur) > 50 * 1024 * 1024 \
            or len(rep) > 50 * 1024 * 1024:
        return buf, []

    def _raw(b: bytes) -> "list[str]":
        # RR57-03: the CELLS law — surrogateescape (round-trippable:
        # latin-1 bytes come back as surrogates, NOT U+FFFD written to
        # the worktree) + split("\n") cells (each cell keeps its own
        # \r; \x0c/\x85/\u2028/\u2029 stay INSIDE their lines —
        # splitlines() tore a side at U+2028/\x0c and the "\n" rejoin
        # flipped the WHOLE buffer's terminators: CRLF→LF from a
        # one-line repair).
        return b.decode("utf-8", "surrogateescape").split("\n")

    cur_l, rep_l, buf_l = _raw(cur), _raw(rep), _raw(buf)
    records: list[dict] = []
    # Which cells are the buffer's own. A site is a pair of the buffer's
    # adjacent lines, and a line this repair inserted is not one: the
    # inserted line used to stand as the context that justified the next
    # — with prev equal to the line's own text (a closing brace beside a
    # closing brace) one site took every missing copy (sqlite-history-0025:
    # four braces in a row).
    own = [True] * len(buf_l)

    def _neighbors(side_l: "list[str]", i: int):
        prev_n = next_n = None
        for j in range(i - 1, -1, -1):
            if side_l[j].strip():
                prev_n = side_l[j].strip()
                break
        for j in range(i + 1, len(side_l)):
            if side_l[j].strip():
                next_n = side_l[j].strip()
                break
        return prev_n, next_n

    def _other_side_deleted_at(side_l: "list[str]", prev_n: str,
                               next_n: str, cand_lines: "set[str]") -> bool:
        """True when ``prev_n`` and ``next_n`` stand immediately adjacent
        (ignoring blank lines) in ``side_l`` and none of ``cand_lines``
        appears locally within the same block — i.e., that parent explicitly
        deleted the line(s) at that site rather than reordering them nearby."""
        def _is_boundary(s: str) -> bool:
            return s in ("{", "}") or s.endswith("{") or s.startswith("}")

        for idx, raw in enumerate(side_l):
            if raw.strip() != prev_n:
                continue
            nxt = idx + 1
            while nxt < len(side_l) and not side_l[nxt].strip():
                nxt += 1
            if nxt >= len(side_l) or side_l[nxt].strip() != next_n:
                continue
            # Check a small same-block neighborhood for a local reorder
            # (e.g. a kwarg moved a couple of lines within the same call).
            reordered = False
            seen = 0
            if not _is_boundary(prev_n):
                for b in range(idx - 1, -1, -1):
                    s = side_l[b].strip()
                    if not s:
                        continue
                    if _is_boundary(s):
                        break
                    if s in cand_lines:
                        reordered = True
                        break
                    seen += 1
                    if seen >= 4:
                        break
            if not reordered and not _is_boundary(next_n):
                seen = 0
                for f in range(nxt + 1, len(side_l)):
                    s = side_l[f].strip()
                    if not s:
                        continue
                    if _is_boundary(s):
                        break
                    if s in cand_lines:
                        reordered = True
                        break
                    seen += 1
                    if seen >= 4:
                        break
            if not reordered:
                return True
        return False

    def _lost_on(b: bytes):
        return _lost_both_sides_lines(cur, rep, b)

    for line, want, have in _lost_on(buf):
        while have < want and len(records) < max_lines:
            inserted = False
            for via, side_l, other_l in (
                ("replayed", rep_l, cur_l),
                ("current", cur_l, rep_l),
            ):
                sites: dict[tuple[int, int], tuple[str, str, str, int]] = {}
                for i, raw in enumerate(side_l):
                    if raw.strip() != line:
                        continue
                    prev_n, next_n = _neighbors(side_l, i)
                    if not prev_n or not next_n:
                        continue
                    # Never reinsert a line at a site where the other parent
                    # holds (prev_n, next_n) adjacent without it — that parent
                    # explicitly deleted the line there (e.g. refactoring a
                    # function to void while another occurrence of the same
                    # line text changed elsewhere in the file).
                    if _other_side_deleted_at(other_l, prev_n, next_n, {line}):
                        continue
                    for j in range(len(buf_l)):
                        if not own[j] or buf_l[j].strip() != prev_n:
                            continue
                        # next standing anywhere past a blank run
                        k = j + 1
                        while k < len(buf_l) and not buf_l[k].strip():
                            k += 1
                        if (k < len(buf_l) and own[k]
                                and buf_l[k].strip() == next_n):
                            sites.setdefault(
                                (j, k),
                                (prev_n, next_n, raw, k))
                if len(sites) == 1:
                    prev_n, next_n, raw, at = next(iter(sites.values()))
                    buf_l.insert(at, raw)
                    own.insert(at, False)
                    records.append({"line": raw[:160], "prev": prev_n,
                                    "next": next_n, "via": via})
                    have += 1
                    inserted = True
                    break
            if not inserted:
                break  # no unique site in either side: stays lost

    # IC-RUN-REPAIR (TRIAL-R59's registration, zenodo-0070): CONSECUTIVE
    # lost lines — the per-line matcher cannot fire by construction
    # (each lost line's nearest neighbors are themselves lost, so its
    # (prev, next) pair never stands in the buffer; 0070's 3-line
    # docstring run — the ''' closer, the opener, the body — shipped
    # lost). Maximal-run anchoring: the run's OUTER neighbors
    # (prev-of-first, next-of-last) DO stand; when that pair is
    # adjacent exactly once (v1's blank-tolerant rule), the whole side
    # run goes back verbatim at that site. Missingness is COUNT-based
    # (v1's semantics — a member present elsewhere but under `want`
    # still belongs to the run); fail-open per run; the same max_lines
    # budget; `missing` recomputed after every insert so a satisfied
    # line can never ride twice.
    while len(records) < max_lines:
        buf_now = "\n".join(buf_l).encode("utf-8", "surrogateescape")
        missing = {ln for ln, w, h in _lost_on(buf_now) if h < w}
        if not missing:
            break
        placed = False
        for via, side_l, other_l in (
            ("replayed", rep_l, cur_l),
            ("current", cur_l, rep_l),
        ):
            best = None  # (at, run_lines, prev_n, next_n)
            i = 0
            while i < len(side_l):
                if (not side_l[i].strip()
                        or side_l[i].strip() not in missing):
                    i += 1
                    continue
                j = i
                while (j + 1 < len(side_l) and side_l[j + 1].strip()
                        and side_l[j + 1].strip() in missing):
                    j += 1
                # Genuine consecutive run (>= 2 lines) only: a 1-line loss
                # already had its chance in the per-line pass above and must
                # not bypass its ambiguity/uniqueness check here.
                if j == i:
                    i = j + 1
                    continue
                prev_n = next_n = None
                for k in range(i - 1, -1, -1):
                    if side_l[k].strip():
                        prev_n = side_l[k].strip()
                        break
                for k in range(j + 1, len(side_l)):
                    if side_l[k].strip():
                        next_n = side_l[k].strip()
                        break
                run_set = {ln.strip() for ln in side_l[i:j + 1] if ln.strip()}
                if prev_n and next_n and not _other_side_deleted_at(
                        other_l, prev_n, next_n, run_set):
                    hits = 0
                    site = None
                    for b in range(len(buf_l)):
                        if not own[b] or buf_l[b].strip() != prev_n:
                            continue
                        k2 = b + 1
                        while k2 < len(buf_l) and not buf_l[k2].strip():
                            k2 += 1
                        if (k2 < len(buf_l) and own[k2]
                                and buf_l[k2].strip() == next_n):
                            hits += 1
                            site = k2
                    if hits == 1:
                        best = (site, side_l[i:j + 1], prev_n, next_n)
                        break
                i = j + 1
            if best is not None:
                at, run_lines, prev_n, next_n = best
                for raw in run_lines:
                    buf_l.insert(at, raw)
                    own.insert(at, False)
                    at += 1
                for raw in run_lines:
                    if len(records) >= max_lines:
                        break
                    records.append({"line": raw[:160], "prev": prev_n,
                                    "next": next_n, "via": via,
                                    "run": len(run_lines)})
                placed = True
                break
        if not placed:
            break  # no uniquely-anchored run in either side: stays lost

    if not records:
        return buf, []
    # the phantom trailing cell ("") already carries the terminator —
    # no suffix (the old trailing-add DOUBLED it under the cells law)
    return "\n".join(buf_l).encode("utf-8", "surrogateescape"), records


# ---------------------------------------------------------------------------
# The two line seats, moved verbatim from orchestrator.py (its byte
# tripwire). The orchestrator keeps a delegating method under each name.
# ---------------------------------------------------------------------------


def line_repair_gate(orch, path: str, buffer: bytes) -> "bool | None":
    """The unit loop's whole-file gate on a finished buffer: True or
    False for its verdict, None when it cannot be run (no verifier, a
    failed call). Unknown is never a refusal. The gate puts the
    worktree file back after its build, so the tree is as it was."""
    verify = getattr(getattr(orch, "verification", None),
                     "verify_file", None)
    if not callable(verify):
        return None
    try:
        from capybase.conflict_extractor import detect_language
        text = buffer.decode("utf-8", "surrogateescape")
        result = verify(
            path, detect_language(path), text, [],
            repo_root=str(getattr(orch.git, "repo", "") or "."),
            whole_text=text)
        return bool(getattr(result, "passed", False))
    except Exception:  # noqa: BLE001 — an unrunnable gate is no verdict
        return None


def both_sides_line_check(orch, capture) -> None:
    """FU-PH15-1a + TRIAL-R55 IC-LINE-LOSS-GATE: both-sides lines
    the shipping buffer lost are REPAIRED at their unique
    adjacent-context site before the pre-continue gate (which then
    judges the product); unrepairable losses still ride the
    ``both_sides_line_loss`` event the census sizes, and every
    insert rides ``both_sides_line_repair``. The stage-2/3 blobs
    are the REAL side texts — the recovery never invents content,
    it puts a line both parents kept back where they kept it.
    """
    if not capture:
        return
    for path, (cur_b, rep_b) in capture.items():
        try:
            buf = orch.git.read_worktree_file(path)
        except Exception:  # noqa: BLE001 — advisory check
            continue
        lost = _lost_both_sides_lines(cur_b, rep_b, buf)
        if not lost:
            continue
        try:
            fixed, records = _repair_lost_both_sides_lines(
                cur_b, rep_b, buf)
        except Exception:  # noqa: BLE001 — fail-open: stays lost
            fixed, records = buf, []
        # The repair is a candidate, and the file gate judges it before
        # it is written. The buffer has just passed that gate in the
        # unit loop, and the count test cannot tell a line the transport
        # dropped from one a resolution legitimately holds fewer of:
        # sqlite-history-0025's resolution was the human's to the byte,
        # and four closing braces put back beside a neighbouring pair
        # left the tree not building. A repaired buffer that fails
        # where the buffer passed is not written — the lines stay lost
        # and the loss event says so. Any other verdict writes as before.
        _refused = False
        if records:
            _gate = orch._line_repair_gate(path, fixed)
            _refused = (_gate is False
                        and orch._line_repair_gate(path, buf) is True)
            if _refused:
                orch.journal.emit(
                    "both_sides_line_repair_refused",
                    {"path": path, "repaired_count": len(records),
                     "reason": "the repaired buffer fails the file gate "
                               "the buffer passed"},
                    step_index=orch.step, path=path)
        if records and not _refused:
            try:
                orch.git.write_worktree_file(path, fixed)
            except Exception:  # noqa: BLE001 — the ship stands
                pass
            else:
                # TRIAL-R61 IC-REPAIR-STAGE (the repro-confirmed
                # wedge): the repair runs AFTER the resolution's
                # staging — an unstaged write leaves the case file
                # DIRTY beyond the staged resolution, the pre-
                # continue stash deliberately excludes the
                # result's own files, and `git rebase --continue`
                # then refuses on every iteration ("You must edit
                # all merge conflicts...") until the s27-51
                # watchdog bounds it — prusaslier-0070/0148 lost
                # 0.99-sim content to exactly this. The repair IS
                # part of the resolution: stage it.
                try:
                    orch.git.stage_paths([path])
                    _staged_repair = True
                except Exception:  # noqa: BLE001 — best-effort
                    _staged_repair = False
                orch.journal.emit(
                    "both_sides_line_repair",
                    {
                        "path": path,
                        "repaired_count": len(records),
                        "inserts": records,
                        "staged": _staged_repair,
                        "gate": {True: "pass", False: "fail"}.get(
                            _gate, "unknown"),
                    },
                    step_index=orch.step,
                    path=path,
                )
                lost = _lost_both_sides_lines(cur_b, rep_b, fixed)
                if not lost:
                    continue
        orch.journal.emit(
            "both_sides_line_loss",
            {
                "path": path,
                "lost_count": len(lost),
                "lost_lines": [
                    {"line": ln[:160], "expected": want,
                     "actual": have}
                    for ln, want, have in lost[:8]
                ],
            },
            step_index=orch.step,
            path=path,
        )
