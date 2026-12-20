"""The deletion-respect family: the pre-stage swap and its mirror, the prune.

Moved verbatim out of ``capybase.orchestrator``: when a merged buffer
resurrects blocks the upstream side deleted, the swap arm installs the
verified upstream side, the prune arm cuts the blocks out of the replayed
side's rewrite, the build adjudication both arms pass, and the acceptance
entry they share. The members are ``self``-bound, so they live on a mixin
the orchestrator inherits — ``Orchestrator._try_deletion_respect_swap``
and its siblings still resolve, instance overrides still win,
``getsource`` still reads the real method (the stage-5 mixin law).

The seam law holds: the two established patch seams the family crosses
are ``capybase.orchestrator._true_stage_sides`` and
``capybase.orchestrator._braces_balanced``; both calls route through
orchestrator's module globals so those patches still intercept. This
module never imports orchestrator at module scope.
"""
from __future__ import annotations

from pathlib import Path

from capybase.conflict_model import (
    SIDE_LABEL_BASE,
    SIDE_LABEL_CURRENT_UPSTREAM,
    SIDE_LABEL_REPLAYED,
    ConflictUnit,
)
from capybase.carrier import carrier_bytes
from capybase.verification import structural_gate_applies


class DeletionRespectMixin:
    """The deletion-respect family's members; see the module docstring."""
    def _swap_build_verdict(self, path: str, text: str) -> bool | None:
        """S30-163a: the targeted per-file build's verdict on one text.

        The SAME authority the session's Phase-2 build check used
        (``cc_build_target_template`` via ``_resolve_per_file_build``),
        run against a candidate whole-file text: write worktree-only,
        build, restore the probe state. None when no targeted gate exists
        (no template, a header, non-C) or the probe errors — the caller
        then keeps its verify-only behavior.
        """
        try:
            cmd = self._resolve_per_file_build(path)
        except Exception:  # noqa: BLE001
            return None
        if not cmd:
            return None
        # read_worktree_file raises on BOTH an absent file and a failed
        # read — record existence before the probe so a file the probe
        # CREATED is unlinked instead of left behind (the sibling undo
        # pair in the model-merge window unlinks when the pre-bytes
        # were None). A file that existed but could not be read is
        # still left as before: nothing trustworthy to restore.
        _pre_path = Path(str(self.git.repo)) / path
        _pre_exists = _pre_path.exists() or _pre_path.is_symlink()
        saved = None
        if _pre_exists:
            try:
                saved = self.git.read_worktree_file(path)
            except Exception:  # noqa: BLE001
                saved = None
        try:
            self.git.write_worktree_file(path, carrier_bytes(text))
            ok, _out = self._run_raw_test(cmd)
            return bool(ok)
        except Exception:  # noqa: BLE001 — the adjudication is advisory
            return None
        finally:
            if saved is not None:
                try:
                    self.git.write_worktree_file(path, saved)
                except Exception:  # noqa: BLE001 — best-effort restore
                    pass
            elif not _pre_exists and _pre_path.exists():
                try:
                    _pre_path.unlink()
                except OSError:  # noqa: BLE001 — best-effort restore
                    pass

    def _deletion_respect_build_adjudication(
        self, path: str, pre_swap: str, swapped: str) -> bool:
        """S30-163a: may the floor's output stand?

        The swap's output must face the SAME targeted per-file build the
        session used — verify_file alone tolerates c-family semantic
        errors (redis-0032: the swap replaced the model's era-coherent
        merge with current's whole side carrying six unbuildable API
        refs, and only the pre-continue build caught it). A floor never
        breaks a passing buffer: swapped fails while the pre-swap buffer
        passes → REVERT (False, journaled); both fail → the floor's
        deletion-respect judgment stands (True, journaled — the verdict
        chain reads the content failure honestly); no gate or swapped
        passes → True, no journal.
        """
        swapped_ok = self._swap_build_verdict(path, swapped)
        if swapped_ok is not False:
            return True
        pre_ok = self._swap_build_verdict(path, pre_swap)
        if pre_ok is True:
            self.journal.emit(
                "deletion_respect_swap_reverted",
                {"path": path, "reason": "swap_broke_passing_build"},
                step_index=self.step, path=path)
            return False
        self.journal.emit(
            "deletion_respect_swap_both_fail",
            {"path": path, "pre_swap_builds": pre_ok},
            step_index=self.step, path=path)
        return True

    def _try_deletion_respect_swap(
        self,
        path: str,
        language: str | None,
        units: list,
        buffer: str,
    ) -> list[tuple[ConflictUnit, CandidateResolution]] | None:
        """Swap in the upstream side when the buffer resurrects its deletions.

        Complements the end-of-rebase resurrection scan: the scan is a SAFE_STOP
        with no repair possible (the rebase already continued); this runs
        PRE-STAGE, while the merge-index stages are still readable and the
        whole-file machinery can still act.

        Fires only when ALL hold:

        - the merge-index stages are readable and both sides non-degenerate;
        - ``detect_resurrection(base, upstream_stage, buffer)`` finds blocks
          (>= 3 non-blank lines at >= 0.85 coverage) — the buffer carries
          content the upstream parent deleted;
        - the buffer is OTHERWISE the upstream side: exactly upstream plus
          the detected blocks — every non-blank buffer line is upstream's
          or a detected block's, and no upstream line is missing
          (``beyond_upstream`` == ``(0, 0)``). A buffer carrying real
          replayed-side additions or deletions — however small against the
          file — fails this and is left alone (the end-of-rebase scan
          decides);
        - the upstream side verbatim verifies clean whole-file.
        Returns the whole-file acceptance list, or None (the scan remains the
        backstop — SAFE_STOP is still the honest outcome for anything this
        declines).
        """
        if not units or not buffer:
            return None
        if not self.config.validation.enable_resurrection_detection:
            return None  # user disabled resurrection detection: not our call
        # S28-164: detect_resurrection's histogram seam is super-linear and
        # OOMs on monster generated files (php-0089/0122: 123K-line stage
        # sides killed the orchestrator at the staging tail). Past the
        # shared full-file threshold the swap declines — the banner/
        # generated-file take is those files' designed resolution anyway.
        _big = max(
            len((units[0].original_worktree_text or "").splitlines()),
            len(buffer.splitlines()))
        if _big > 30_000:
            self.journal.emit(
                "deletion_respect_skipped",
                {"reason": "monster_file", "lines": _big},
                step_index=self.step, path=path)
            return None
        # The stage read and the brace check below resolve through
        # orchestrator's module globals, so a patch on
        # capybase.orchestrator._true_stage_sides or ._braces_balanced
        # still intercepts them (the era_votes idiom, cycle-safe).
        from capybase import orchestrator as _orch_mod
        try:
            _staged = _orch_mod._true_stage_sides(self.git, path)
        except Exception:  # noqa: BLE001 - stages already gone (rebase moved on)
            return None
        if _staged is None:
            return None
        sides, base_text = _staged
        cur = sides.get("current", "") or ""
        rep = sides.get("replayed", "") or ""
        if not cur.strip() or not rep.strip() or not base_text.strip():
            return None
        from capybase.merge_intent import beyond_upstream, detect_resurrection

        findings = detect_resurrection(base_text, cur, buffer)
        if not findings:
            return None

        def _line_set(text: str) -> set[str]:
            return {"".join(ln.split()) for ln in text.splitlines() if ln.strip()}

        buf_set, cur_set = _line_set(buffer), _line_set(cur)
        if not buf_set or not cur_set:
            return None
        containment = len(buf_set & cur_set) / len(buf_set)
        foreign, missing = beyond_upstream(buffer, cur, findings)
        self.journal.emit(
            "deletion_respect_swap_probe",
            {"blocks": [f.block_line_count for f in findings],
             "coverage": [f.coverage for f in findings],
             "buffer_in_current": round(containment, 4),
             "foreign_lines": foreign, "missing_lines": missing},
            step_index=self.step, path=path,
        )
        if containment < 0.90:
            # Not the swap's shape. The MIRROR shape (EXTEND-95): the buffer
            # is the REPLAYED rewrite that resurrected current's deletions —
            # prune instead of swap.
            return self._try_deletion_respect_prune(
                path, language, units, buffer, findings, sides, base_text)
        if foreign or missing:
            # The buffer is upstream PLUS something no finding explains:
            # lines the replayed side added or rewrote, or upstream lines
            # it deleted. Swapping would drop or undo that silently — the
            # php-history-0017 shape (a five-line replayed fix inside the
            # ratio's slack on a seven-thousand-line file). The buffer
            # carries real replayed-side content: not the swap's to touch.
            self.journal.emit(
                "deletion_respect_swap_declined",
                {"path": path, "reason": "buffer_beyond_upstream",
                 "foreign_lines": foreign, "missing_lines": missing},
                step_index=self.step, path=path)
            return None
        try:
            if (language and structural_gate_applies(path)
                    and not _orch_mod._braces_balanced(
                        cur, language)):
                return None
        except Exception:  # noqa: BLE001
            return None
        # The write→verify window must never LEAK the unverified
        # candidate (the restore contract the model-merge seat and the
        # true-side portfolio carry): on every post-write decline the
        # pre-probe disk text goes back. The staging tail rewrites the
        # file only when the arm SUCCEEDS, and the side-collapse
        # adjudication's escalation exit returns with no rewrite at
        # all — a declined candidate left on disk is what the stopped
        # rebase presents while the escalation reason describes the
        # spliced buffer. Capture is DISK-truth; the recorded worktree
        # text is the read's fallback.
        _restore_pre_probe = self._pre_probe_capture(
            path, units[0].original_worktree_text or base_text)
        try:
            self._write_worktree_only(path, cur, accepted=None)
            # The side rides as a pristine side: that arms the repair
            # exemption (a preprocessor-blind brace counter never
            # "repairs" a side whose braces sit in #if branches — the
            # build decides).
            val = self.verification.verify_file(
                path, language, units[0].original_worktree_text or base_text, [],
                repo_root=str(self.git.repo), whole_text=cur,
                whole_is_pristine_side=True, pristine_side_texts=[cur])
            if not val.passed:
                _restore_pre_probe()
                self.journal.emit(
                    "deletion_respect_swap_declined",
                    {"path": path, "reason": "verify_failed",
                     "hard_failures": [
                         str(f.message) for f in val.hard_failures][:3]},
                    step_index=self.step, path=path)
                return None
            # R1 (s22): a pristine side that needed a coherence repair to
            # pass is no longer the pristine side. Decline the swap, as the
            # true-side portfolio does, rather than ship a repaired side
            # as "the verified upstream side".
            if getattr(val, "resolved_text", None) is not None:
                _restore_pre_probe()
                self.journal.emit(
                    "deletion_respect_swap_declined",
                    {"path": path, "reason": "coherence_repair_needed"},
                    step_index=self.step, path=path)
                return None
            # S30-163a: THE BUILD ADJUDICATION — the swap's final text must
            # pass the session's targeted build, or at least not break a
            # buffer that passed it (the redis-0032 doctrine: a floor never
            # breaks a passing buffer).
            if not self._deletion_respect_build_adjudication(
                    path, buffer, cur):
                _restore_pre_probe()
                return None
        except Exception:
            _restore_pre_probe()
            raise
        from capybase.conflict_model import (
            CandidateResolution as _DRS_CR,
            ConflictSide as _DRS_CS,
        )
        unit = ConflictUnit(
            session_id=units[0].session_id,
            step_index=units[0].step_index,
            path=path,
            language=units[0].language,
            unit_id=f"{path}:deletion_respect_swap",
            unit_kind="whole_file",
            base=_DRS_CS(label=SIDE_LABEL_BASE, text=base_text),
            current=_DRS_CS(label=SIDE_LABEL_CURRENT_UPSTREAM, text=cur),
            replayed=_DRS_CS(label=SIDE_LABEL_REPLAYED, text=rep),
            original_worktree_text=units[0].original_worktree_text,
            marker_span=None,
        )
        cand = _DRS_CR(
            candidate_id=f"{unit.unit_id}:current",
            unit_id=unit.unit_id,
            model_name="deletion_respect_swap",
            resolved_text=cur,
            provenance="deterministic_source_current_only",
            prompt_version="deletion_respect_swap.v1",
            explanation=(f"buffer resurrected {len(findings)} upstream-deleted "
                         f"block(s) ({sum(f.block_line_count for f in findings)} "
                         f"lines) via git auto-merge context; swapped to the "
                         f"verified upstream side"),
        )
        self.journal.emit(
            "deletion_respect_swap",
            {"blocks": len(findings),
             "resurrected_lines": sum(f.block_line_count for f in findings),
             "buffer_in_current": round(containment, 4)},
            step_index=self.step, path=path,
        )
        return [(unit, cand)]

    def _deletion_respect_candidate(
        self, path: str, units: list, base_text: str, cur: str, rep: str,
        text: str, *, mechanism: str, provenance: str, explanation: str,
    ):
        """The whole-file acceptance entry shared by the deletion-respect
        arms (swap + prune) — same unit shape, same side texts, only the
        mechanism/provenance/explanation differ."""
        from capybase.conflict_model import (
            CandidateResolution as _DRS_CR,
            ConflictSide as _DRS_CS,
        )
        unit = ConflictUnit(
            session_id=units[0].session_id,
            step_index=units[0].step_index,
            path=path,
            language=units[0].language,
            unit_id=f"{path}:{mechanism}",
            unit_kind="whole_file",
            base=_DRS_CS(label=SIDE_LABEL_BASE, text=base_text),
            current=_DRS_CS(label=SIDE_LABEL_CURRENT_UPSTREAM, text=cur),
            replayed=_DRS_CS(label=SIDE_LABEL_REPLAYED, text=rep),
            original_worktree_text=units[0].original_worktree_text,
            marker_span=None,
        )
        cand = _DRS_CR(
            candidate_id=f"{unit.unit_id}:whole",
            unit_id=unit.unit_id,
            model_name=mechanism,
            resolved_text=text,
            provenance=provenance,
            prompt_version=f"{mechanism}.v1",
            explanation=explanation,
        )
        return unit, cand

    def _try_deletion_respect_prune(
        self,
        path: str,
        language: str | None,
        units: list,
        buffer: str,
        findings: list,
        sides: dict[str, str],
        base_text: str,
    ) -> list[tuple[ConflictUnit, CandidateResolution]] | None:
        """EXTEND-95 mirror arm: prune current's deletions from a replayed-
        side buffer that resurrected them.

        The swap arm handles buffer-toward-CURRENT resurrections (swap to the
        verified upstream side). This arm handles the mirror: the buffer is
        the REPLAYED side's rewrite (>= 0.90 of its lines contained in
        replayed) that brought back blocks CURRENT deleted. Swapping sides
        would install the pre-rewrite upstream file — wrong; the
        deletion-respecting action is to PRUNE the resurrected blocks:
        replayed's rewrite minus current's deletions. clickhouse-0013 (the
        delete-vs-rewrite shape): that formula reproduces the human oracle
        at 0.998 token-Jaccard where replayed verbatim scores 0.733 and the
        un-pruned buffer preserved only 37% of current's lines.

        STRICT by construction: every finding must locate as an exact
        contiguous run (:func:`merge_intent.find_block_run`) and the runs
        must not overlap; partial resurrections decline (None) and the
        side-collapse guard's adjudication remains the honest outcome. The
        pruned buffer must pass the same whole-file verification as the
        swap arm's side.
        """
        if not units or not buffer:
            return None
        rep = sides.get("replayed", "") or ""
        if not rep.strip():
            return None

        def _line_set(text: str) -> set[str]:
            return {"".join(ln.split()) for ln in text.splitlines() if ln.strip()}

        buf_set, rep_set = _line_set(buffer), _line_set(rep)
        if not buf_set or not rep_set:
            return None
        in_rep = len(buf_set & rep_set) / len(buf_set)

        def _decline(why: str, **extra) -> None:
            if why != "woven_merge":  # not its shape: the arm claims nothing
                self.__dict__.setdefault("_dr_declined", {})[path] = why
            self.journal.emit(
                "deletion_respect_prune",
                {"declined": why, "buffer_in_replayed": round(in_rep, 4), **extra},
                step_index=self.step, path=path,
            )

        if in_rep < 0.90:
            _decline("woven_merge")
            return None  # a woven merge, not the replayed side's shape
        from capybase.merge_intent import (
            find_block_run, place_block_lines, prunable_block)
        # TRIAL-R39 (clickhouse-0013, this arm's namesake): every cut is
        # POSITIONAL. prunable_block repairs the block's boundaries (the
        # diff slider; shared braces whose partner survives), then the
        # block goes as its contiguous run or line-by-line BESIDE its own
        # code (place_block_lines). The multiset form ("each line once,
        # wherever it occurs" — RR29-63's law against pop(0)'s unrelated
        # duplicate) deleted 25 braces at the file top and the brace gate
        # returned None SILENTLY; a reordered block still prunes (unique
        # lines anchor order-free). RR24-52: every index is an ORIGINAL-
        # buffer coordinate, collected before any removal.
        lines = buffer.splitlines()
        drop: set[int] = set()
        pruned_by_span = pruned_by_line = 0
        _bl = language if (language and structural_gate_applies(path)) else None
        for f in findings:
            block = prunable_block(base_text, f, _bl)
            if block is None:
                _decline("unsafe_block_boundary")
                return None
            span = find_block_run(buffer, block)
            if span is not None:
                idx = list(range(*span))
                pruned_by_span += 1
            else:
                idx = place_block_lines(lines, block)
                if idx is None:
                    _decline("ambiguous_block_placement")
                    return None
                pruned_by_line += sum(1 for i in idx if lines[i].strip())
            if drop.intersection(idx):
                _decline("overlapping_blocks")
                return None
            drop.update(idx)
        # RR57-30: the CELLS rebuild — split("\n") cells keep each line's
        # own \r and leave \x0c/\u2028 in-line; the pruned buffer ships
        # byte-identical outside the pruned runs (the old splitlines+
        # join flipped the WHOLE file's terminators CRLF->LF). The
        # cells/lines counts align whenever the terminators are \n/\r\n
        # (the corpus classes); exotic separators fall back honestly.
        _cells = buffer.split("\n")
        if len(_cells) - (1 if buffer.endswith("\n") else 0) == len(lines):
            pruned = "\n".join(
                c for i, c in enumerate(_cells) if i not in drop)
        else:
            pruned = "\n".join(
                l for i, l in enumerate(lines) if i not in drop)
        if not pruned.strip():
            return None
        self.journal.emit(
            "deletion_respect_prune",
            {"blocks": len(findings),
             "pruned_lines": sum(f.block_line_count for f in findings),
             "pruned_by_span": pruned_by_span,
             "pruned_by_line": pruned_by_line,
             "buffer_in_replayed": round(in_rep, 4)},
            step_index=self.step, path=path,
        )
        from capybase import orchestrator as _orch_mod  # the brace seam
        try:
            if (language and structural_gate_applies(path)
                    and not _orch_mod._braces_balanced(
                            pruned, language)):
                _decline("unbalanced")
                return None
        except Exception:  # noqa: BLE001
            return None
        # The same restore contract as the swap arm: the pruned
        # candidate is written before its whole-file verify, and every
        # post-write decline must leave the pre-probe disk text, not
        # the text the gate rejected.
        _restore_pre_probe = self._pre_probe_capture(
            path, units[0].original_worktree_text or base_text)
        # The step's sides are the baseline the whole-file gate holds the
        # pruned buffer to — a row of a name a side already carries is
        # not the prune's — and they arm the repair exemption: the buffer
        # was cut out of them.
        _sides = [t for t in (sides.get("current", ""), rep) if t.strip()]
        try:
            self._write_worktree_only(path, pruned, accepted=None)
            val = self.verification.verify_file(
                path, language, units[0].original_worktree_text or base_text, [],
                repo_root=str(self.git.repo), whole_text=pruned,
                pristine_side_texts=_sides or None)
            if not val.passed:
                # The bytes go back before the verdict is journaled: a sink
                # that raises mid-emit must not strand the probed side on
                # the disk the stopped rebase then presents as landed.
                _restore_pre_probe()
                _decline("verify_failed")
                return None
            _rt = getattr(val, "resolved_text", None)
            if _rt is not None:
                # The pruned buffer is a rescue product, not a pristine
                # side: a coherence repair it needed is kept — what was
                # validated ships — and named.
                pruned = _rt
                self._write_worktree_only(path, pruned, accepted=None)
                self.journal.emit(
                    "deletion_respect_prune",
                    {"repaired": "coherence_repair_adopted",
                     "buffer_in_replayed": round(in_rep, 4)},
                    step_index=self.step, path=path)
            # S30-163a: the same build adjudication as the swap arm — a floor
            # never breaks a buffer that passed the session's targeted build.
            if not self._deletion_respect_build_adjudication(
                    path, buffer, pruned):
                _restore_pre_probe()
                return None
        except Exception:
            _restore_pre_probe()
            raise
        unit, cand = self._deletion_respect_candidate(
            path, units, base_text, sides.get("current", "") or "", rep,
            pruned,
            mechanism="deletion_respect_prune",
            provenance="deterministic_deletion_respect_prune",
            explanation=(f"buffer carried the replayed rewrite but "
                         f"resurrected {len(findings)} upstream-deleted "
                         f"block(s) ({sum(f.block_line_count for f in findings)} "
                         f"lines); pruned them (replayed minus current's "
                         f"deletions) and verified whole-file"),
        )
        return [(unit, cand)]
