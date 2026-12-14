"""The empty-side rule and its regional-deletion decision fork.

Moved verbatim out of ``capybase.orchestrator`` (RF-811's sixth
extraction): a conflict block with one side empty, the rule that decides
between honoring the deletion and keeping the survivor, and the one-question
decision fork that arbitrates the ambiguous (file-level ``modified``)
shape. The members are ``self``-bound, so they live on a mixin the
orchestrator inherits — ``Orchestrator._try_empty_side_fragment`` and its
siblings still resolve, instance overrides still win, ``getsource`` still
reads the real method (the stage-5 mixin law).

The seam law holds: the one established patch seam the family crosses is
``capybase.orchestrator._true_stage_sides``; the stage read routes through
orchestrator's module globals so that patch still intercepts. This module
never imports orchestrator at module scope.
"""
from __future__ import annotations

from pathlib import Path

from capybase.conflict_model import CandidateResolution, ConflictUnit
from capybase.unit_outcomes import UnitOutcome
from capybase.verification import structural_gate_applies


class EmptySideMixin:
    """The empty-side rule's members; see the module docstring."""
    def _empty_side_stage_sides(self, path: str):
        """Memoized (per step) merge-index stage sides + diff3 regions.

        Returns ``(sides_dict, base_text, diff3_blocks)`` or None. The rule
        needs the FILE-level three texts (classify_side) and each conflict
        region's ANCESTOR text (the light-edit discriminator): ``git
        merge-file --diff3`` on the three stage texts re-derives base
        sections the worktree's default-style markers don't carry. Computed
        once per (step, path) — the rule runs per unit.
        """
        memo = getattr(self, "_stage_sides_memo", None)
        if memo is None:
            memo = self._stage_sides_memo = {}
        key = (self.step, path)
        # One step's entries. A reader looks up (this step, path) only, and
        # each entry holds three whole-file texts and the region blocks;
        # another step's entries were kept for the whole session.
        if memo and any(k[0] != self.step for k in memo):
            memo = self._stage_sides_memo = {}
        if key not in memo:
            memo[key] = None
            try:
                # RF-811 seam note: this read resolves through
                # orchestrator's module globals, so a patch on
                # capybase.orchestrator._true_stage_sides still
                # intercepts it (the era_votes idiom, cycle-safe).
                from capybase import orchestrator as _orch_mod
                staged = _orch_mod._true_stage_sides(self.git, path)
            except Exception:  # noqa: BLE001 - stages unreadable
                staged = None
            if staged is not None:
                sides, base_text = staged
                blocks = []
                try:
                    from capybase.adapters.git_diff3 import _run_merge_file
                    from capybase.adapters.parsers import parse_marker_blocks
                    _res = _run_merge_file(
                        base_text or "",
                        sides.get("current", "") or "",
                        sides.get("replayed", "") or "",
                        "myers",
                    )
                    if _res is not None and _res[0] > 0 and _res[1]:
                        blocks = parse_marker_blocks(_res[1])
                except Exception:  # noqa: BLE001 - regions are advisory
                    blocks = []
                memo[key] = (sides, base_text, blocks)
        return memo[key]

    def _try_empty_side_fragment(self, unit: ConflictUnit) -> UnitOutcome | None:
        """Deterministic resolution when exactly one marker-block side is EMPTY.

        EXTEND-96 (zenodo-0027): a mid-expression fragment conflict where one
        block side is empty (that side deleted the region) and the other is
        non-empty. The deterministic option space is exactly {"", other-side
        text}; the discriminator is the EMPTY side's FILE-level kind
        (:func:`merge_intent.classify_side` on the merge-index stages):

        - "deleted" (a pure-deletion side) → the deletion is the side's
          COHERENT intent → winner "" (0027's oracle keeps the deletion —
          the model reasoned identically but emitted whole-statement text
          whose shape broke the fragment splice).
        - "unchanged"/"added" → the empty block side is INCIDENTAL (that
          side never had this content — an insertion conflict) → winner =
          the other side's block text.
        - "modified" → ambiguous (the deletion may be incidental to a
          broader edit) → decline; the LLM decides, as before.

        The winner runs the full validation pipeline (empty resolved_text
        skips only the syntax check by design; both-sides-represented is
        warning-severity, so honoring a coherent deletion is not blocked
        for the dropped lines). Failure falls through to the next engine.
        """
        if unit.marker_span is None:
            return None
        cur_block = (unit.current.text or "").strip()
        rep_block = (unit.replayed.text or "").strip()
        if bool(cur_block) == bool(rep_block):
            return None  # both empty (nothing to resolve) or both non-empty
        deleting_is_current = not cur_block
        other_block = unit.replayed.text if deleting_is_current else unit.current.text
        staged = self._empty_side_stage_sides(unit.path)
        if staged is None:
            return None
        sides, base_text, diff3_blocks = staged
        if not (base_text or "").strip():
            return None

        def _toks(t: str) -> set:
            return set((t or "").split())

        # The light-edit discriminator: find this unit's conflict region in
        # the diff3 re-derivation (a split sub-unit's other-side text is a
        # subset of its parent diff3 block's side; match by token
        # containment) and measure whether the surviving side is a LIGHT
        # EDIT of the deleted ancestor content or a REWRITE. A light edit of
        # deliberately-deleted content is contingent (the deletion wins —
        # 0027: old_style->new_style, jaccard 0.78); a rewrite carries new
        # intent and belongs to the keep-block/prune machinery (0013's
        # 216-line JSON rewrite: 0.26 — emptying it regressed PASS->NEAR).
        _unit_other = _toks(other_block)
        best_j = None
        # S31-DESIGN: the fork's state needs the MATCHED region's base
        # and survivor texts (the counts ride the decision packet);
        # captured alongside the score the loop already computes.
        best_blk_base = best_blk_other = ""
        for blk in diff3_blocks:
            blk_other = blk.replayed_text if deleting_is_current else blk.current_text
            bt = _toks(blk_other)
            if not bt or not _unit_other:
                continue
            if not _unit_other <= bt:
                continue  # not this unit's region
            r = _toks(blk.base_text)
            j = (len(bt & r) / len(bt | r)) if (bt | r) else 1.0
            if best_j is None or j > best_j:
                best_j = j
                best_blk_base = blk.base_text or ""
                best_blk_other = blk_other or ""
        # Absorbed side (s27-59, duckdb-0013): the non-empty side already
        # verbatim OUTSIDE the block would DUPLICATE — the empty side wins.
        # Before the jaccard gate; s27-66: the RAW original (the blanked
        # baseline keeps comment ghosts); s27-71: sibling units' unresolved
        # blocks excluded too.
        _orig_lines = (unit.original_worktree_text or "").split("\n")
        # the unit's own span is always one of them: a unit without a
        # span returned at the top of this method
        _excl = {unit.marker_span}
        for _sib in (unit.structural_metadata.get("sibling_units")
                     or ()):  # noqa: SIM118
            _ss = _sib.get("marker_span")
            if (isinstance(_ss, (list, tuple)) and len(_ss) == 2
                    and all(isinstance(x, int) for x in _ss)):
                _excl.add((_ss[0], _ss[1]))
        _keep = [ln for i, ln in enumerate(_orig_lines)
                 if not any(a <= i <= b for a, b in _excl)]
        _outside = "\n".join(_keep)
        _other_stripped = (other_block or "").strip()
        # s27-67 (D4): a >=2-line block, whitespace-normalized; s27-71:
        # LINE-ANCHORED — a CONTIGUOUS run of the outside's lines (the
        # flattened substring let `return -1` + `}` match two unrelated
        # adjacent lines).
        def _norm_lines(text: str) -> list[str]:
            return [" ".join(l.split()) for l in text.split("\n") if l.strip()]

        _other_norm = _norm_lines(_other_stripped)
        _outside_norm = _norm_lines(_outside)

        def _contiguous_run(needle: list[str], hay: list[str]) -> bool:
            if not needle or len(needle) > len(hay):
                return False
            for i in range(len(hay) - len(needle) + 1):
                if hay[i:i + len(needle)] == needle:
                    return True
            return False

        if (_unit_other and _outside and len(_other_norm) >= 2
                and _contiguous_run(_other_norm, _outside_norm)):
            winner, why = "", (
                "absorbed side: the non-empty side's content already exists "
                "verbatim in the pristine region (duplicate suppression)")
            self.journal.emit(
                "empty_side_absorbed",
                {"unit_id": unit.unit_id},
                step_index=self.step, path=unit.path, unit_id=unit.unit_id,
            )
            return self._accept_empty_side_winner(
                unit, winner, why, deleting_is_current)
        if best_j is None or best_j < 0.6:
            self._record_decline(
                unit, mechanism="empty_side",
                reason="region not re-derivable" if best_j is None
                       else f"surviving side rewrote the region (jaccard {best_j:.2f})")
            return None
        deleting_file = (sides.get("current", "") if deleting_is_current
                         else sides.get("replayed", "") or "")
        from capybase.merge_intent import classify_side
        kind = classify_side(base_text, deleting_file)
        if kind == "deleted":
            winner, why = "", "coherent deletion honored (empty side)"
            _u = self._dr_union(unit, best_blk_base, other_block,
                                best_blk_other)
            if _u is False:
                # the union declined to the model: record the decline
                # like the arm's two sibling exits above (a bare return
                # read the unit as an empty_side never engaged)
                self._record_decline(
                    unit, mechanism="empty_side",
                    reason="deletion_respecting_union declined")
                return None
            if _u:
                winner, why = _u, "deletion honored; the keeper's additions kept"
        elif kind in ("unchanged", "added"):
            winner = other_block or ""
            why = "insertion conflict (empty side incidental); other side wins"
        else:
            # S31-DESIGN (+R): the regional-deletion decision fork — the
            # doctrine gap (a light edit of deleted content is
            # contingent, but the wiring can only apply that at file
            # level). The fork arbitrates HERE; flag-off or any
            # fail-open shape returns None and the arm's honest skip
            # fires exactly as before.
            _fork = self._empty_side_decision_fork(
                unit, other_block, deleting_is_current, best_j,
                best_blk_base, best_blk_other)
            if _fork is not None:
                return _fork
            _sub = unit.structural_metadata.pop(
                "_empty_side_fork_reason", None)
            self._record_decline(
                unit, mechanism="empty_side",
                reason=f"empty side's file-level kind={kind} (ambiguous"
                       + (f"; decision fork: {_sub}" if _sub else "") + ")")
            return None
        return self._accept_empty_side_winner(unit, winner, why, deleting_is_current)

    _FORK_HONOR = "honor_regional_deletion"
    _FORK_KEEP = "keep_surviving_side"

    @staticmethod
    def _subject_note(subject: str, path: str) -> str:
        """S31T4-IMPROVE α1: the applied commit's subject rides BOTH
        forks' state — annotated for relatedness when it names files
        none of which is the conflict file (libuv-0056's sighting:
        'fix ... in signal.c' over-weighted on a fsevents.c conflict).
        HONEST ENRICHMENT, never removal: the model sees the subject
        AND the fact of its unrelatedness. Empty when no filename-like
        token appears (nothing to relate) or one matches (related)."""
        import re as _sr
        if not subject:
            return ""
        files = _sr.findall(
            r"\b[\w-]+\.(?:c|h|cc|cpp|hpp|hh|py|rs|ts|js|go|java|rb)\b",
            subject)
        if not files:
            return ""
        stem = (path.rsplit("/", 1)[-1].rsplit(".", 1)[0]).lower()
        for f in files:
            if f.rsplit(".", 1)[0].lower() == stem:
                return ""
        return (f" (names other files: {files[0]} — not this file)")
    def _empty_side_decision_fork(self, unit, other_block,
                                  deleting_is_current, best_j,
                                  region_base, region_survivor):
        """S31-DESIGN (+R): the regional-deletion decision fork.

        The arm's doctrine holds that a light edit of deliberately-
        deleted content is contingent — but the wiring can apply that
        only at file level (kind=deleted); the regional shape (kind=
        modified) hard-skips with the light-edit score computed and
        unused. The census (S31-CENSUS): the class is 165 regions/
        139 cases and the oracle splits 40/30/30 delete/keep/partial —
        no single signal decides it, which is exactly the shape a
        decision model must earn.

        ONE choice question (honor / keep / NONE) through the
        budgeted, cached, breaker-guarded chokepoint. THE LAW: the
        decision chooses the ARM — ``_accept_empty_side_winner`` plus
        the verification/ship-gate stack stay the acceptance
        authority. Every fail-open shape (flag off, endpoint down,
        budget refusal, abstention, malformed echo, error) returns
        None and the arm's honest skip fires byte-identically; the
        skip's reason carries the fork's sub-reason via the
        ``_empty_side_fork_reason`` stash.
        """
        latch = getattr(self, "_empty_side_fork_used", None)
        if latch is None:
            latch = self._empty_side_fork_used = set()
        # S31-FORK-R (review): the latch is PER-STEP, not session-
        # persistent — a series rebase re-extracts the same unit_id in
        # later steps with CHANGED sides, and the once-per-state law
        # (M10-2) permits the re-ask there (identical wire bodies are
        # still deduped by the M15-8 replay cache). The per-step key
        # mirrors _stage_sides_memo / the obligations cache's reset
        # discipline.
        _latch_key = (self.step, unit.unit_id)
        if _latch_key in latch:
            return None
        latch.add(_latch_key)

        def _evidence() -> dict:
            lang = (unit.language or "").lower()
            base_lines = len((region_base or "").splitlines())
            survivor_lines = len((region_survivor or "").splitlines())
            import difflib as _dl
            _mm = _dl.SequenceMatcher(
                None, (region_base or "").splitlines(),
                (region_survivor or "").splitlines())
            changed = sum((i2 - i1) + (j2 - j1)
                          for tag, i1, i2, j1, j2 in _mm.get_opcodes()
                          if tag != "equal")
            try:
                from capybase.resolution_engine import (
                    _top_level_definition_names)
                def_names = {d["name"] for d in
                             _top_level_definition_names(
                                 region_survivor or "", lang)}
            except Exception:  # noqa: BLE001 — advisory count
                def_names = set()
            era = ((getattr(self, "_step_file_era", None) or {})
                   .get(unit.path))
            obls = None
            try:
                obls = self._future_obligations_for(unit)
            except Exception:  # noqa: BLE001 — advisory
                obls = None
            req = (obls.required_symbols if obls is not None else set())
            obliged = sorted(req & def_names)
            subject = ""
            try:
                _msg = Path(str(self.git.repo)) / ".git" / \
                    "rebase-merge" / "message"
                if _msg.is_file():
                    for _ln in _msg.read_text(
                            encoding="utf-8", errors="replace").splitlines():
                        if _ln.strip():
                            subject = _ln.strip()[:120]
                            break
            except Exception:  # noqa: BLE001 — advisory
                subject = ""
            return {
                "lang": lang, "base_lines": base_lines,
                "survivor_lines": survivor_lines, "changed": changed,
                "def_count": len(def_names), "siblings": len(
                    unit.structural_metadata.get("sibling_units") or []),
                "era": era, "obligated": obliged, "subject": subject,
            }

        ev = _evidence()
        # S31-FORK-LIVE (scikit-0017's sighting): a survivor that
        # changed MORE than the base's size REWROTE the region — the
        # doctrine's own boundary ("a rewrite carries new intent and
        # belongs to the keep-block/prune machinery"). Token jaccard
        # overstates lightness on small regions (all lines touched,
        # tokens mostly shared, j=0.71 with chg 14 over base 11), so
        # the gate alone admits rewrites there — decline the fork and
        # let the arm's honest skip route them on.
        if ev["changed"] > ev["base_lines"]:
            unit.structural_metadata["_empty_side_fork_reason"] = (
                "declined_rewrite")
            self.journal.emit(
                "empty_side_decision",
                {"outcome": "declined_rewrite",
                 "survivor_lines": ev["survivor_lines"],
                 "changed_lines": ev["changed"],
                 "base_lines": ev["base_lines"],
                 "best_j": round(best_j or 0.0, 3),
                 "deleting_side": ("current" if deleting_is_current
                                   else "replayed")},
                step_index=self.step, path=unit.path,
                unit_id=unit.unit_id)
            return None
        # S31T4 (libuv-0056's sighting): a survivor that GREW the
        # region >=20% is extending it, not lightly editing it — the
        # census's growth band (survivor >= 1.2x base, n=36) leans 83%
        # AWAY from deletion (10 kept / 20 partial / 6 deleted) vs 48%
        # deleted in the flat band. The 427-over-340, 60%-churn honor
        # shipped a 0.42 escalation; the shape is now declined.
        if ev["survivor_lines"] >= 1.2 * max(ev["base_lines"], 1):
            unit.structural_metadata["_empty_side_fork_reason"] = (
                "declined_growth")
            self.journal.emit(
                "empty_side_decision",
                {"outcome": "declined_growth",
                 "survivor_lines": ev["survivor_lines"],
                 "base_lines": ev["base_lines"],
                 "changed_lines": ev["changed"],
                 "best_j": round(best_j or 0.0, 3),
                 "deleting_side": ("current" if deleting_is_current
                                   else "replayed")},
                step_index=self.step, path=unit.path,
                unit_id=unit.unit_id)
            return None
        deleting_side = "current" if deleting_is_current else "replayed"
        survivor_side = "replayed" if deleting_is_current else "current"
        state = [
            "fork: one conflict-region side empty (a deletion), the "
            "other an edited keeper of the deleted content",
            f"file: {unit.path} ({ev['lang']}); the region's diff3 "
            f"base is {ev['base_lines']} lines; the region defines "
            f"{ev['def_count']} named definitions; this file has "
            f"{ev['siblings']} other unresolved conflict regions",
            "sides: the replayed side is the commit being applied "
            "(the work the rebase is replaying); the current side is "
            "the upstream target it is being applied onto",
        ]
        if deleting_is_current:
            state.append(
                "deleting side: current — the upstream target removed "
                "the entire region")
        else:
            state.append(
                "deleting side: replayed — the applied commit removed "
                "the entire region")
        state.append(
            f"surviving side: {survivor_side} — the surviving block "
            f"is {ev['survivor_lines']} lines, {ev['changed']} "
            f"differing from the region's base")
        state.append(
            f"edit score: survivor-vs-base token jaccard "
            f"{(best_j or 0.0):.2f} (1.0 = the survivor changed "
            f"nothing; lower = heavier edit)")
        if ev["era"]:
            _e = ev["era"]
            state.append(
                f"era vote (file-level): winner={_e.get('vote')}; "
                f"current-era hits {_e.get('cur_hits')}, "
                f"replayed-era hits {_e.get('rep_hits')}; current "
                f"churn {_e.get('cur_churn')} lines, replayed churn "
                f"{_e.get('rep_churn')} lines")
        else:
            state.append(
                "era vote (file-level): none (no decisive era signal)")
        if ev["obligated"]:
            state.append(
                "future obligations naming symbols defined in the "
                f"region: {len(ev['obligated'])} "
                f"({', '.join(ev['obligated'][:6])})")
        else:
            state.append(
                "future obligations naming symbols defined in the "
                "region: 0")
        if ev["subject"]:
            state.append(
                "applied commit subject: " + ev["subject"]
                + self._subject_note(ev["subject"], unit.path))

        honor = self._FORK_HONOR
        keep = self._FORK_KEEP
        question = None
        outcome = None
        chosen = None
        wire_error = None
        try:
            from capybase.decisions import DecisionQuestion
            question = DecisionQuestion(
                text=(
                    f"A rebase conflict: one side of a conflict region "
                    f"is empty (it deletes the region's "
                    f"{ev['base_lines']} lines), the other side kept "
                    f"the region with edits ({ev['changed']} lines "
                    f"differ from the region's base). The two intents "
                    f"are irreconcilable — choose which one governs "
                    f"the region. Judge from the state: which side "
                    f"deleted (the rebase's applied commit, or the "
                    f"side being rebased onto), the era evidence, how "
                    f"heavy the survivor's edits are, whether later "
                    f"work depends on the region's content, and the "
                    f"applied commit's stated intent. If the right "
                    f"resolution requires keeping PART of the region "
                    f"(a real merge), answer NONE_OF_THE_ABOVE — a "
                    f"merge is not expressible at this fork; the "
                    f"resolver's model leg or the human owns merges."),
                options=[honor, keep],
                criteria_descriptions={
                    honor: (
                        f"Resolve the region to EMPTY: the "
                        f"{ev['base_lines']}-line region is removed "
                        f"from the file, and the surviving side's "
                        f"{ev['changed']} changed lines are removed "
                        f"with it. The take then walks the resolver's "
                        f"normal acceptance machinery (verification, "
                        f"then the build/test ship gate); a gate "
                        f"refusal retries or escalates as usual."),
                    keep: (
                        f"Resolve the region to the surviving side's "
                        f"block: the {ev['base_lines']}-line region "
                        f"stays, carrying its {ev['changed']} changed "
                        f"lines; the deletion is discarded entirely. "
                        f"The same acceptance machinery judges it "
                        f"after the take."),
                },
                context=state,
                allow_none=True,
                key="empty_side_regional_deletion",
            )
            client = getattr(self, "_decision_client", None)
            # S31-FORK-R2 (review): ask_question — the asking path every
            # caller uses — with the PER-UNIT budget key the design
            # registered. (ask_packet hardcodes unit_key="session": a
            # fork-heavy session would starve late forks from the
            # shared bucket; one question needs no batching anyway.
            # ask_question also handles the None client — the
            # unconfigured-endpoint shape returns not_ready instead of
            # raising into the except.)
            from capybase.decisions import ask_question
            outcome = ask_question(
                client, question, unit_key=unit.unit_id)
            if (outcome is not None and outcome.ok
                    and outcome.answer is not None
                    and outcome.answer.choice
                    in question.allowed_answers()):
                chosen = outcome.answer.choice
                # RR56-09: both fork arms are DESTRUCTIVE (honor wipes
                # the survivor's block, keep discards the deletion), so
                # the seat runs the abstention guard like its sibling
                # cap_boundary_select — a near-tie (50.1%/49.9%) or a
                # corrupt (nan) distribution abstains to the normal
                # cascade instead of acting on a coin flip. Unmeasured
                # (no probabilities) keeps the choice-governs law,
                # boundary_margin_ok's own rule.
                from capybase.decision_seats import boundary_margin_ok
                _fk_probs = getattr(outcome.answer, "probabilities", None)
                if not boundary_margin_ok(_fk_probs, chosen_key=chosen):
                    chosen = None
                    wire_error = wire_error or "declined_margin"
            elif outcome is not None:
                wire_error = outcome.error or "malformed_answer"
        except Exception as _fk:  # noqa: BLE001 — never break the skip
            wire_error = f"{type(_fk).__name__}"

        if chosen == honor:
            _u = self._dr_union(unit, region_base, other_block,
                                region_survivor)
            if _u is False:
                # the union declined, but the ask was spent: every
                # sibling exit journals the fork's outcome, so record
                # the decline (never "honor") and stamp the stash the
                # arm's skip line reads
                unit.structural_metadata["_empty_side_fork_reason"] = (
                    "declined_union")
                self.journal.emit(
                    "empty_side_decision",
                    {"outcome": "declined_union",
                     "survivor_lines": ev["survivor_lines"],
                     "base_lines": ev["base_lines"],
                     "changed_lines": ev["changed"],
                     "best_j": round(best_j or 0.0, 3),
                     "deleting_side": deleting_side},
                    step_index=self.step, path=unit.path,
                    unit_id=unit.unit_id)
                return None
            # the union is the acceptance authority (the sibling
            # deleted-kind arm's order): journal the honor decision only
            # for a unit the union did not decline — an emit before it
            # recorded "honor" for a merge that never resolved
            self.journal.emit(
                "empty_side_decision",
                {"outcome": "honor", "chosen": chosen,
                 "best_j": round(best_j or 0.0, 3),
                 "deleting_side": deleting_side,
                 "base_lines": ev["base_lines"],
                 "survivor_lines": ev["survivor_lines"],
                 "changed_lines": ev["changed"],
                 "era_vote": (ev["era"] or {}).get("vote"),
                 "obligations": len(ev["obligated"]),
                 "commit_subject": ev["subject"]},
                step_index=self.step, path=unit.path, unit_id=unit.unit_id)
            return self._accept_empty_side_winner(
                unit, _u or "", "regional deletion honored (decision fork)",
                deleting_is_current)
        if chosen == keep:
            self.journal.emit(
                "empty_side_decision",
                {"outcome": "keep", "chosen": chosen,
                 "best_j": round(best_j or 0.0, 3),
                 "deleting_side": deleting_side,
                 "base_lines": ev["base_lines"],
                 "survivor_lines": ev["survivor_lines"],
                 "changed_lines": ev["changed"],
                 "era_vote": (ev["era"] or {}).get("vote"),
                 "obligations": len(ev["obligated"]),
                 "commit_subject": ev["subject"]},
                step_index=self.step, path=unit.path, unit_id=unit.unit_id)
            return self._accept_empty_side_winner(
                unit, other_block, "survivor kept (decision fork)",
                deleting_is_current)
        unit.structural_metadata["_empty_side_fork_reason"] = (
            "abstained" if chosen else
            (wire_error or "unavailable"))
        self.journal.emit(
            "empty_side_decision",
            {"outcome": ("abstained" if chosen else "unavailable"),
             "chosen": chosen, "wire_error": wire_error,
             "best_j": round(best_j or 0.0, 3),
             "deleting_side": deleting_side,
             "base_lines": ev["base_lines"],
             "survivor_lines": ev["survivor_lines"],
             "changed_lines": ev["changed"],
             "era_vote": (ev["era"] or {}).get("vote"),
             "obligations": len(ev["obligated"]),
             "commit_subject": ev["subject"]},
            step_index=self.step, path=unit.path, unit_id=unit.unit_id)
        return None

    def _dr_union(self, unit, region_base, other_block,
                  region_survivor=""):
        """TRIAL-R39: honoring an empty side's deletion never drops the
        keeper's ADDITIONS (_accept_deletion's law; merge_intent.
        deletion_respecting_union — None: plain deletion, str: the union,
        False: decline to the model).

        ``region_survivor`` is the conflict region's whole surviving side;
        when ``other_block`` is a split sub-unit's slice of it, the union
        sees the base lines aligned with that slice, not the whole
        region's base (php-history-0049: a 29-line fragment against 134
        base lines aligned nowhere, its insertion dissolved into replace
        opcodes, and the deletion dropped a function two files call)."""
        from capybase.merge_intent import deletion_respecting_union
        lang = unit.language if structural_gate_applies(unit.path) else None
        return deletion_respecting_union(region_base or "", other_block or "",
                                         lang, region_survivor)

    def _accept_empty_side_winner(
        self, unit: ConflictUnit, winner: str, why: str,
        deleting_is_current: bool,
    ) -> "UnitOutcome | None":
        """Build, validate, and accept the empty-side rule's winner (shared
        by the classify arms and the absorbed-side arm)."""
        cand = CandidateResolution(
            candidate_id=f"{unit.unit_id}:empty_side",
            unit_id=unit.unit_id,
            model_name="empty_side",
            prompt_version="empty_side.v1",
            resolved_text=winner,
            explanation=why,
            provenance="deterministic_empty_side",
        )
        validation = self.verification.verify(unit, cand)
        self.journal.emit(
            "empty_side_resolved",
            {"candidate_id": cand.candidate_id,
             "winner": "empty" if not winner.strip() else "other_side",
             "passed": validation.passed},
            step_index=self.step, path=unit.path, unit_id=unit.unit_id,
        )
        if not validation.passed:
            self._record_decline(
                unit, mechanism="empty_side", candidate=cand, validation=validation,
                reason="failed validation")
            return None
        if self._strictness_blocks_pre_llm(unit, cand, validation, "empty_side"):
            self._record_decline(
                unit, mechanism="empty_side", candidate=cand, validation=validation,
                reason="strictness declined")
            return None
        outcome = UnitOutcome(unit=unit, validation=validation, attempts=[cand])
        outcome.accepted = cand
        # RR56-02: the ACCEPT record rides the RETURNED outcome (the
        # throwaway appended the record to a garbage-collected object —
        # outcome.resolution_attempts stayed empty for every audit)
        self._record_resolution_attempt(
            outcome, mechanism="empty_side",
            candidate=cand, validation=validation,
            decision="accept", reason=why,
        )
        self.journal.emit(
            "candidate_accepted",
            {"candidate_id": cand.candidate_id, "via": "empty_side"},
            step_index=self.step, path=unit.path, unit_id=unit.unit_id,
        )
        return outcome
