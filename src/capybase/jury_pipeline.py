"""The Orchestrator's comment-jury pipeline, as a mixin.

RR28 round cap relief (the composition_guard precedent): the jury
subsystem — comment reconciliation, the comment pass, the shadow/
enforce jury runner, enforcement routing, the jury-driven CEGIS
re-loop, review-bundle writing, and comment-contract conflict
resolution — moved VERBATIM from orchestrator.py (byte-identical
method bodies; the orchestrator crossed the 2,000,000-byte
tracked-file cap the round's Phase-1 fail-close legs pushed it
over). Extraction only: no behavior, contract, or journaling change;
the methods stay real methods (monkeypatch seams intact), the class
composition is transparent to every caller.
"""
from __future__ import annotations

from capybase.escalation import write_review_bundle
from capybase.journal import exc_text
from capybase.langs import any_of as _lang_any_of
from capybase.shadow_jury import juror_verdict_to_dict
import re


class PromptOverWindow(RuntimeError):
    """The seat's prompt cannot stand beside its reply floor inside the
    window the config states. The pre-flight journaled the estimates
    (``<seat>_prompt_over_window``) and the seat makes no call: the
    seat's own belt reads this where it read the call that server would
    have refused."""


def _ledger_entity_texts(base_text, current_text, replayed_text,
                         resolved_text, lang):
    """The four entity lists ``build_comment_ledger`` anchors with.

    One table, both seats (RR38-78): the comment pass and the jury's
    ledger REBUILD build the SAME lists — the rebuild used to skip
    them, so every production evidence packet carried source-comment
    evidence only (no anchor → no signature, no code blocks; the
    code-reopen quorum structurally dead) while the benchmark graded
    entity-bearing packets production never built. Advisory by the
    module's own doctrine: any failure yields {}.
    """
    ents: "dict[str, list | None]" = {}
    try:
        from capybase.adapters import structural
        if not structural.is_available(lang):
            return ents
        for _n, _t in (("base", base_text), ("current", current_text),
                       ("replayed", replayed_text),
                       ("resolved", resolved_text)):
            _e = structural.enumerate_entities(_t, lang)
            if _n == "resolved" and _e is not None:
                # RR29-13: the resolved side feeds fast path 1's
                # DELETION evidence, and the non-recursive pass
                # skips container children (a mod/impl-wrapped
                # buffer enumerates [] or containers-only) — the
                # survivors read as deleted. Merge the recursive
                # pass so the children are SEEN (scopen-shifted
                # method anchors; the frontier's family compare
                # does the scope translation).
                _e = _merge_container_children(
                    _e, structural.enumerate_entities(
                        _t, lang, recursive=True))
            ents[_n] = _e
    except Exception:  # noqa: BLE001 — entities are advisory
        ents = {}
    return ents


def _marker_side_texts(orch, path, original, units) \
        -> "tuple[str, str, str]":
    """The whole-file (base, current, replayed) texts the comment
    ledger is built from — RR-F-27's law. ONE derivation at both seats
    (the comment pass and the RR38-96 re-jury): the stage-1 blob is the
    authoritative base (RR-N-14 — member-split units carry a hunk
    slice), the marker text carries the sides."""
    base_text = (getattr(getattr(units[0], "base", None), "text", None)
                 if units else "") or ""
    try:
        _base_blob = orch.git.read_stage_blob(path, 1)
        if _base_blob:
            base_text = _base_blob.decode("utf-8", errors="surrogateescape")  # RR39-36's law
    except Exception:  # noqa: BLE001 — advisory; the unit text stands
        pass
    from capybase.orchestrator import _marker_side_text
    current_text = _marker_side_text(original, "current") or ""
    replayed_text = _marker_side_text(original, "replayed") or ""
    return base_text, current_text, replayed_text


def _merge_container_children(flat, recursive):
    """RR29-13: merge a recursive enumeration into the flat one.

    The flat (non-recursive) pass sees only direct container children; a
    buffer whose top level is one mod/impl/class enumerates [] or
    containers-only, hiding the survivors from deletion evidence. The
    recursive pass sees the children (labeled by containment, e.g. every
    container-nested fn is a "method"). Identity per the Entity law is
    (kind, name); duplicates by that key are dropped, flat order first.
    """
    if not recursive:
        return list(flat or [])
    out = list(flat or [])
    seen = {(getattr(e, "kind", ""), getattr(e, "name", ""))
            for e in out}
    for child in recursive:
        key = (getattr(child, "kind", ""), getattr(child, "name", ""))
        if key not in seen:
            seen.add(key)
            out.append(child)
    return out


def _juror_verdict_to_dict(v) -> dict:
    """A JurorVerdict for the jury_shadow artifact: its explanation kept
    to 200 characters, and no verdict a record of its own."""
    return juror_verdict_to_dict(v, explanation_limit=200) or {"verdict": None}


def _jury_block(orch, path: str) -> None:
    """Latch ``path`` on ``orch`` out of the rest of this step's jury
    rounds: the stop signal the run loop reads before it stages.

    The latch is the step's — a blocked path is a fact about one step's
    jury verdict — and is cleared where every stash of one step is
    (``_reset_step_state``). Made on first use, as most stashes are: a
    pipeline that never latched carries no attribute at all."""
    if not hasattr(orch, "_jury_blocked_paths"):
        orch._jury_blocked_paths = set()
    orch._jury_blocked_paths.add(path)


class JuryPipelineMixin:

    def _reconcile_comments(
        self, path: str, buffer: str,
        accepted: list, original: str,
        units: list, language: str | None,
    ) -> str | None:
        """Phase 3: reconcile deferred (prose) comments after code passes validation.

        Runs the comment pass via :meth:`_run_comment_pass`. §10 code-reopening:
        when the pass detects a high-trust contract conflict (a deferred
        invariant comment the verifiers can't reconcile), re-enters
        :meth:`_resolve_unit` for the affected unit with the conflict as a
        seed_failure, then re-runs the comment pass on the new code. Bounded by
        ``PolicyConfig.max_comment_to_code_repair_retries`` (default 1). On
        exhaustion or when reopening is disabled, the frozen code is kept and a
        review bundle surfaces the unresolved comments.

        The comment pass can ONLY modify comments — the executable-token-equality
        invariant prevents any code corruption. §10 re-opens code via
        ``_resolve_unit`` (the ``_whole_file_repair`` precedent), NOT by relaxing
        the comment pass.

        Returns the reconciled buffer (or None if skipped/failed → keep original).
        """
        outcome = self._run_comment_pass(path, buffer, accepted, original, units, language)
        if outcome is None:
            return None  # skipped (no comments / unsupported language)
        # §10: the outer code↔comment loop. If the pass failed AND detected a
        # high-trust contract conflict, re-open the code CEGIS for the affected
        # unit, then re-run the comment pass on the new code.
        reopen_budget = getattr(self.config.policy, "max_comment_to_code_repair_retries", 1)
        current_buffer = outcome.buffer
        current_outcome = outcome
        reopen_attempts = 0
        while (not current_outcome.succeeded
               and current_outcome.code_reopen_request
               and reopen_attempts < reopen_budget):
            reopen_attempts += 1
            new_buffer = self._resolve_comment_contract_conflicts(
                path, current_buffer, accepted, units, language,
                current_outcome.code_reopen_request,
            )
            if new_buffer is None:
                break  # the re-resolve escalated → stop the outer loop
            # Re-run the comment pass on the re-resolved code.
            current_buffer = new_buffer
            next_outcome = self._run_comment_pass(
                path, current_buffer, accepted, original, units, language,
            )
            if next_outcome is None:
                break
            current_outcome = next_outcome
        # Finalize: journal the report + write review bundle on failure.
        self._finalize_comment_pass(path, current_outcome, units)
        # The comment jury (Phase 4): runs AFTER the comment pass settles and the
        # buffer is frozen. Three modes via config (effective_jury_mode):
        #   off    — never runs (default).
        #   shadow — records hypothetical routing decisions, NO merge effect.
        #            Also the one-action kill switch for enforce.
        #   enforce— acts on the four typed routes (accept / comment_counterexample
        #            / human_review / code_reopen). The jury may NEVER override a
        #            deterministic failure; every degraded state fails closed.
        # Runs only on success (the frozen code is what the jury inspects).
        from capybase.config import effective_jury_mode, jury_eligible
        jury_mode = effective_jury_mode(self.config.future)
        # Eligibility gate (the canary envelope): enforce mode is restricted to
        # the languages in jury_eligible_languages (default Python — the only
        # language with a validated shadow corpus). An ineligible language
        # downgrades to shadow (still observes, never acts) so the jury never
        # enforces outside the validated envelope even when jury_mode=enforce.
        if jury_mode == "enforce" and not jury_eligible(self.config.future, language):
            jury_mode = "shadow"
            self.journal.emit(
                "jury_enforce_ineligible_downgrade",
                {"language": language,
                 "reason": "language outside jury_eligible_languages; "
                           "downgraded enforce→shadow (observe only)"},
                step_index=self.step, path=path,
            )
        if jury_mode in ("shadow", "enforce") and current_outcome.succeeded:
            try:
                # RR-N-14: the jury RE-BUILDS the ledger with these texts —
                # feed it the SAME whole-file trio the comment pass used
                # (RR-F-27 fixed the pass's current/replayed, but this
                # sibling kept unit-side HUNK SLICES: on member-split
                # units the jury's provenance ran on a different, sliced
                # ledger than the pass audited). The trio is the helper's,
                # as the comment pass's is: one derivation at both seats.
                base_text, current_text, replayed_text = _marker_side_texts(
                    self, path, original, units)
                enforce_outcomes = self._run_jury(
                    path, current_outcome, units, language,
                    base_text, current_text, replayed_text, mode=jury_mode,
                )
            except Exception as exc:  # noqa: BLE001
                if jury_mode == "enforce":
                    # RR29-01: the RR28-02 fix moved only the ACTION out
                    # of this swallow — a raise escaping _run_jury itself
                    # (chair.route, the packet builders, journal.emit —
                    # seams unguarded after RR28-01) still staged the
                    # buffer mode-blind: acceptance by omission, the
                    # exact shape both fixes eliminated on their legs.
                    # Enforce fails closed through the same RR-F-39
                    # latch + journaled event as the action leg.
                    # RR30-40: the LATCH+CLEAR come FIRST — the handler's
                    # own comment names journal.emit as a field-observed
                    # raise seam, and when the original raise CAME from a
                    # broken sink (ENOSPC/EROFS) the unguarded emit here
                    # failed identically, skipping the latch, the
                    # pending-clear and the return — the step crashed (or
                    # an outer belt swallowed the chained raise) and the
                    # buffer proceeded with the stranded pending intact:
                    # the degradation path degraded nothing on its own
                    # trigger class.
                    _jury_block(self, path)
                    # RR29-01: any stranded degrade outcomes from THIS
                    # run are superseded by the path-level decline —
                    # clear them so the next run (enforce or shadow)
                    # never inherits another path's lineage.
                    self._pending_jury_degraded = []
                    try:
                        self.journal.emit(
                            "jury_enforce_degraded",
                            {"lineage_id": "",
                             "reason": f"jury run failed: "
                                       f"{type(exc).__name__}"},
                            step_index=self.step, path=path)
                    except Exception:  # noqa: BLE001 — the latch stands
                        pass           # regardless of the sink's health
                    return None
                # shadow: the advisory swallow stands (never block)
                enforce_outcomes = []
            # Enforce mode: act on the typed outcomes. Shadow returns [].
            # RR28-02: the enforcement ACTION is authority in this mode —
            # it runs OUTSIDE the advisory swallow; a raise inside it
            # fails closed through the RR-F-39 latch, never returns the
            # buffer (an unknown enforcement state is not acceptance).
            if jury_mode == "enforce" and enforce_outcomes:
                try:
                    return self._apply_jury_enforcement(
                        path, current_outcome.buffer, accepted, units,
                        language, original, enforce_outcomes,
                        # RR-N-13: the frozen pre-comment buffer — the
                        # re-loop restarts from it when no §10 code reopen
                        # happened (after a reopen, current_outcome.buffer
                        # carries newer code and is the honest base).
                        # RR57-70: an IN-ENFORCEMENT reopen counts — the
                        # caller's reopen_attempts counter only sees the
                        # §10 loops, so a leg-1 code reopen that landed
                        # (current_outcome.buffer moved past the frozen
                        # buffer) was invisible: leg 2 restarted from the
                        # PRE-comment frozen code and the quorum-condemned
                        # code shipped. A moved buffer means the reopen
                        # landed — the post-reopen base is the honest one.
                        pre_comment_buffer=(
                            buffer if (reopen_attempts == 0
                                       and current_outcome.buffer
                                       == buffer) else None),
                    )
                except Exception as exc:  # noqa: BLE001
                    # RR31-23: LATCH FIRST (the RR30-40 law, cloned one
                    # handler down) — this try sits OUTSIDE the caller-
                    # leg handler's scope, so an emit raise on a broken
                    # sink escaped un-belted: acceptance-by-omission on
                    # the fix's own trigger class. Latch, then the emit
                    # guarded, then return None.
                    _jury_block(self, path)
                    self._pending_jury_degraded = []
                    try:
                        self.journal.emit(
                            "jury_enforce_action_failed",
                            {"path": path,
                             "error": f"{type(exc).__name__}: "
                                      f"{exc_text(exc, 120)}"},
                            step_index=self.step, path=path)
                    except Exception:  # noqa: BLE001 — latch stands
                        pass
                    return None
        return current_outcome.buffer if current_outcome.succeeded else None

    def _run_comment_pass(
        self, path: str, buffer: str,
        accepted: list, original: str,
        units: list, language: str | None,
        seeds: list | None = None,
    ):
        """Run ONE comment-reconciliation pass. Returns the ReconcileOutcome
        (or None when skipped — no comments / unsupported language). Does NOT
        journal the final report or write a review bundle (the caller,
        :meth:`_reconcile_comments`, does that once after the §10 loop settles).

        RR-N-13: ``seeds`` pre-seeds the CEGIS feedback channel (the jury
        re-loop's counterexamples — previously dropped at this seam, so the
        re-loop's attempt 0 started feedback-blind)."""
        # S28-174: the transport-weather latch — once two consecutive
        # passes saw their model calls raise, every later phase in this
        # session skips (the endpoint was down; comments are decoration).
        if getattr(self, "_comment_phase_latched", False):
            self.journal.emit(
                "comment_phase_skipped",
                {"reason": "comment transport latch (consecutive model failures)"},
                step_index=self.step, path=path,
            )
            return None
        lang = (language or "").strip().lower()
        if lang not in _lang_any_of(
            "rust", "python", "javascript", "typescript",
        ):
            return None
        try:
            from capybase.adapters.string_lexer import enumerate_comment_spans
            from capybase.comment_reconciler import (
                build_comment_ledger, select_comment_frontier_with_fast_paths,
                CommentPlan, apply_comment_plan, run_comment_cegis,
            )
        except ImportError:
            return None

        spans = enumerate_comment_spans(buffer, lang)
        if not spans:
            return None
        if not units:
            return None
        # RR-F-27 (via _marker_side_texts): the ledger needs WHOLE-FILE
        # texts and entities — the old hunk-slice sides killed every
        # anchor and flooded the LLM frontier with untouched comments.
        base_text, current_text, replayed_text = _marker_side_texts(
            self, path, original, units)
        _ents = _ledger_entity_texts(
            base_text, current_text, replayed_text, buffer, lang)
        ledger = build_comment_ledger(
            base_text, current_text, replayed_text, buffer, lang,
            base_entities=_ents.get("base"),
            current_entities=_ents.get("current"),
            replayed_entities=_ents.get("replayed"),
            resolved_entities=_ents.get("resolved"),
        )
        conflict_byte_ranges = self._conflict_byte_ranges(units, buffer)
        frontier_result = select_comment_frontier_with_fast_paths(
            ledger, conflict_byte_ranges=conflict_byte_ranges,
            # RR18-22: the resolved CODE's entities — not the
            # comments that happened to survive the merge driver
            resolved_entities=_ents.get("resolved"),
        )
        frontier = frontier_result.entries
        if frontier_result.fast_path_actions:
            _pre_fast_len = len(buffer)
            try:
                # FU-S31F.4's THIRD apply site (missed when the return
                # grew the skipped list; dormant while Fast Path 1 was
                # dead for want of entity anchors — RR-F-27's ledger
                # wiring made it live and exposed the missed unpack).
                buffer, _fp_skipped = apply_comment_plan(
                    buffer, frontier_result.entries,
                    CommentPlan(actions=frontier_result.fast_path_actions), lang,
                )
                self.journal.emit(
                    "comment_fast_path_applied",
                    {"actions": len(frontier_result.fast_path_actions),
                     "operations": [a.operation for a in frontier_result.fast_path_actions],
                     "skipped": len(_fp_skipped)},
                    step_index=self.step, path=path,
                )
            except Exception as exc:  # noqa: BLE001 — fast-path failure is advisory
                # advisory, and said: the frontier's fast-path actions
                # stand unapplied, and the pass goes on from it
                self.journal.emit(
                    "comment_fast_path_failed",
                    {"error": f"{type(exc).__name__}: {exc_text(exc, 160)}"},
                    step_index=self.step, path=path,
                )
            else:
                # RR57-71, re-classified by RR58-25: probe-proven
                # UNREACHABLE at this seat (fast-path applies are
                # always no-ops here — the coordinator's live probe:
                # byte-identical buffer, skipped=[no_resolved_entry])
                # — kept as belt-and-braces ONLY. The original note:
                # a LENGTH-CHANGING fast-path apply (the Python
                # sole-statement pass-guard shortens the buffer) shifts
                # every later offset — the frontier's resolved-side byte
                # spans were computed against the PRE-apply buffer and
                # spliced unanchored (an ApplyError loop into code, or a
                # silent mis-anchored edit into a string literal the
                # executable-token invariant is blind to). REBUILD the
                # selection on the post-apply buffer (its own fast-path
                # actions are NOT applied — once only, no loop).
                if frontier_result.fast_path_actions and (
                        len(buffer) != _pre_fast_len):
                    conflict_byte_ranges = self._conflict_byte_ranges(
                        units, buffer)
                    frontier_result = select_comment_frontier_with_fast_paths(
                        ledger, conflict_byte_ranges=conflict_byte_ranges,
                        resolved_entities=_ents.get("resolved"))
                    frontier = frontier_result.entries

        budget = getattr(self.config.policy, "comment_reconciliation_retries", 1)
        conv_threshold = getattr(self.config.policy, "cegis_convergence_threshold", 2)
        from capybase.orchestrator import round_complete, window_ask

        def _propose(prompt: str) -> str:
            # S28-23 prong 3: big pre-fill starves an inherited output cap
            # (raw_complete's docstring: decision callers pass an explicit
            # floor or finish_reason=length truncates mid-plan). The plan
            # asks share one seat stem in the round store. The budget is
            # the 2048 floor or the configured maximum, whichever is
            # larger, capped by what the window leaves (``window_ask``),
            # which declines a prompt the window cannot hold first.
            _ask = window_ask(self, prompt, seat="comment_cegis", path=path)
            if _ask is None:
                raise PromptOverWindow(
                    "the comment reconcile prompt is over the window")
            resp = round_complete(
                self, prompt, key="comment_cegis", json_mode=True,
                max_tokens=_ask)
            # raw_complete returns an LLMResponse object; the comment pass
            # expects a str (the raw model output text).
            return resp.text if hasattr(resp, "text") else str(resp)

        outcome = run_comment_cegis(
            buffer=buffer, frontier=frontier,
            base=base_text, current=current_text, replayed=replayed_text, lang=lang,
            propose=_propose, budget=budget, convergence_threshold=conv_threshold,
            seed_failures=seeds,
        )
        # Replay the loop's events into the journal.
        for ev_name, ev_payload in outcome.events:
            self.journal.emit(ev_name, ev_payload, step_index=self.step, path=path)
        # S28-174: feed the transport-weather breaker — two consecutive
        # passes with raised model calls latch the phase off for the
        # session (model-REDUCING; comments are decoration).
        if self._note_comment_transport(outcome.events):
            self.journal.emit(
                "comment_phase_latched_off",
                {"consecutive_failures": self._comment_transport_failures},
                step_index=self.step, path=path,
            )
        # FR1b: persist the flight-recorder trace (content-addressed). Each
        # trace entry is {boundary, kind, content, ext?, key_override?}. This is
        # the data the shadow jury (Phase 4) and the final enforcement phase
        # (Phase 5) replay against — no rerunning the code-resolution stages.
        if getattr(outcome, "trace", None) and self.config.journal.enabled:
            for entry in outcome.trace:
                try:
                    key, _ = self.journal.store_comment_artifact(
                        entry["kind"], entry["content"],
                        ext=entry.get("ext", "txt"),
                        key=entry.get("key_override"),
                    )
                    self.journal.emit(
                        "comment_artifact",
                        {"boundary": entry["boundary"], "kind": entry["kind"],
                         "key": key, "path": str(path)},
                        step_index=self.step, path=path,
                    )
                except Exception:  # noqa: BLE001 — flight recorder is advisory
                    pass
        return outcome

    def _finalize_comment_pass(self, path: str, outcome, units: list) -> None:
        """Journal the §13 report + write a review bundle on failure."""
        unit = units[0] if units else None
        try:
            from capybase.comment_reconciler import render_reconciliation_report
            report = render_reconciliation_report(
                plan=outcome.final_plan, succeeded=outcome.succeeded,
                last_feedback=outcome.last_feedback or None,
                attempts=outcome.attempts_made,
                skipped_actions=getattr(
                    outcome, "skipped_actions", None) or None,
            )
            self.journal.emit(
                "comment_reconciliation_report",
                {"report": report, "succeeded": outcome.succeeded},
                step_index=self.step, path=path,
            )
        except Exception:  # noqa: BLE001 — report is advisory
            report = None
        if outcome.succeeded or outcome.skipped:
            return
        # Failure: surface a review bundle.
        if outcome.last_feedback:
            feedback_summary = "; ".join(
                f"[{f.kind}] {f.lineage_id}: {f.message[:120]}"
                for f in outcome.last_feedback
            )
            try:
                write_review_bundle(
                    self.paths,
                    reason=f"comment reconciliation failed ({outcome.attempts_made} "
                           f"attempt(s)): {feedback_summary}",
                    step_index=self.step,
                    unit=unit,
                    advisories=[
                        "The frozen, test-passing code is intact and staged. "
                        "Only the deferred-comment reconciliation could not "
                        "converge. Review the frontier comments manually."
                    ],
                    reconciliation_report=report,
                )
            except Exception:  # noqa: BLE001 — review bundle is advisory
                pass

    def _jury_enforce_degraded(self, path: str, lineage_id: str,
                               reason: str) -> None:
        """RR28-01: an enforce-mode degradation becomes a typed
        fail-closed HumanReviewOutcome appended to the running
        aggregation (any single human_review taints the case per
        _apply_jury_enforcement's law) — never a silent skip. Journaled
        under its own census name; the event that used to fire here
        (jury_shadow_skipped) named the wrong mode."""
        # RR30-16: the degraded outcome carries a minimal decision
        # record and persists through the SAME artifact channel as
        # the router path (the flight-recorder contract: every jury
        # decision reconstructable without re-running the model — a
        # degraded run is a decision).
        import json as _json_deg
        _record = {
            "route": "human_review",
            "claim_id": "",
            "lineage_id": lineage_id,
            "effective_verdict": "unknown",
            "reason": reason,
            "degraded": True,
            "session_id": self.journal.paths.session_id,
        }
        _deg_key = ""
        try:
            _deg_key, _ = self.journal.store_comment_artifact(
                "jury_enforce_decision",
                _json_deg.dumps(_record, indent=2), ext="json")
        except Exception:  # noqa: BLE001 — artifact is advisory
            pass
        self.journal.emit(
            "jury_enforce_degraded",
            {"lineage_id": lineage_id, "reason": reason,
             "artifact_key": _deg_key},
            step_index=self.step, path=path)
        try:
            from capybase.jury_enforce import (
                HumanReviewOutcome, ReviewBundleSpec)
            if not hasattr(self, "_pending_jury_degraded"):
                self._pending_jury_degraded = []
            self._pending_jury_degraded.append(HumanReviewOutcome(
                route="human_review", claim_id="", lineage_id=lineage_id,
                effective_verdict="unknown", reason=reason,
                decision_record=_record,
                review_bundle=ReviewBundleSpec(
                    session_id=self.journal.paths.session_id,
                    reason=f"[{lineage_id}] {reason}")))
        except Exception:  # noqa: BLE001 — the latch still fails closed
            _jury_block(self, path)

    def _run_jury(
        self, path: str, outcome, units: list, language: str | None,
        base_text: str, current_text: str, replayed_text: str,
        *, mode: str = "shadow", only_lineages: "set[str] | None" = None,
    ) -> list:
        # RR30-50: the drain's FINALLY — the comment below claimed it
        # and the code was straight-line tail: a BaseException
        # (KeyboardInterrupt/SystemExit) between an append and the tail
        # bypassed BOTH the tail and the caller's except-Exception
        # (which clears on the plain-Exception paths), stranding typed
        # outcomes on the instance — the next ENFORCE run extended
        # another path's lineage, the exact mis-application RR29-01's
        # comment called dead. The normal-exit drain stays in the
        # inner tail (it must deliver into the RETURNED list); the
        # finally clears what an in-flight exception would strand.
        try:
            return self._run_jury_inner(
                path, outcome, units, language, base_text,
                current_text, replayed_text, mode=mode,
                only_lineages=only_lineages)
        finally:
            self._pending_jury_degraded = []

    def _run_jury_inner(
        self, path: str, outcome, units: list, language: str | None,
        base_text: str, current_text: str, replayed_text: str,
        *, mode: str = "shadow", only_lineages: "set[str] | None" = None,
    ) -> list:
        """Run the comment jury in ``shadow`` or ``enforce`` mode.

        Generalizes SJ6 (the shadow jury) to the three operating modes. The
        jury evaluates the final plan's rewritten comments as untrusted semantic
        sensors: atomize claims, build evidence packets, run the contradiction +
        provenance jurors, and route.

        - ``shadow`` (the JURY_SHADOW setting): the chair runs in shadow mode so
          every route is ``shadow_record`` (NO merge effect). The data is
          journaled as ``jury_shadow_*`` events + stored as ``jury_verdict``
          artifacts. Returns an empty list (no typed outcomes to act on).
        - ``enforce``: the chair runs in non-shadow mode and the
          :class:`jury_enforce.EnforcementRouter` converts each decision into a
          first-class typed outcome (accept / comment_counterexample /
          human_review / code_reopen). The outcomes are returned so the caller
          (:meth:`_reconcile_comments`) can act on them — re-loop the comment
          CEGIS on a counterexample, write a review bundle on human_review, or
          re-open code (gated). The verdicts + decisions are STILL journaled +
          stored as artifacts (identical to shadow for replay continuity), AND
          an additional ``jury_enforce_decision`` event is emitted per outcome.

        ``off`` is handled by the caller (this method is not invoked).

        Failures are advisory in shadow; in enforce, a degraded state produces a
        fail-closed :class:`HumanReviewOutcome` (never accept). The frozen code
        is never touched by the jury itself — only the existing deterministic
        CEGIS machinery can produce a new candidate.
        """
        if not outcome.succeeded or not outcome.final_plan:
            return []  # only run on success with a plan
        lang = (language or "").strip().lower()
        frozen_code = outcome.buffer
        if not frozen_code:
            return []
        try:
            from capybase.comment_claims import (
                build_atomize_prompt,
                parse_atomized_claims_verbose,
            )
            from capybase.jury_evidence import build_evidence_packet
            from capybase.shadow_jury import (
                ContradictionJuror, ProvenanceJuror, DeterministicChair,
            )
        except ImportError:
            # RR28-01: a no-jury pass in enforce mode is acceptance by
            # absence — latch instead (the RR-F-39 escalation channel);
            # shadow keeps the honest empty return.
            if mode == "enforce":
                self.journal.emit(
                    "jury_enforce_degraded",
                    {"lineage_id": "",  # RR57-73: one shape
                     "reason": "shadow_jury unavailable"},
                    step_index=self.step, path=path)
                _jury_block(self, path)
            return []
        # The LLM complete callable (reuses the resolution engine).
        from capybase.orchestrator import round_complete, window_ask

        def _complete(prompt: str) -> str:
            # RR30-17: the S28-23 floor its _propose sibling carries
            # (prong 3: "decision callers pass an explicit floor or
            # finish_reason=length truncates mid-plan") — a low
            # calibrated cap truncated the atomize JSON mid-object,
            # which the lenient parser turned into [] (RR30-01's
            # silent-skip path). The jury's asks share one seat stem
            # in the round store. The budget is the floor or the
            # configured maximum, whichever is larger, capped by what
            # the window leaves (``window_ask``), which declines a
            # prompt the window cannot hold first.
            _ask = window_ask(self, prompt, seat="jury", path=path)
            if _ask is None:
                raise PromptOverWindow("the jury prompt is over the window")
            resp = round_complete(
                self, prompt, key="jury", max_tokens=_ask)
            return resp.text if hasattr(resp, "text") else str(resp)
        # Re-build the ledger to get the source variants for provenance.
        # RR38-78: WITH the entity lists — the comment pass's own call
        # (the RR-F-27/RR29-13 laws) is the reference; the entity-less
        # rebuild minted anchorless entries, so every production packet
        # carried source-comment evidence only and the code-reopen
        # quorum was structurally dead.
        from capybase.comment_reconciler import build_comment_ledger
        _ents = _ledger_entity_texts(
            base_text, current_text, replayed_text, frozen_code, lang)
        ledger = build_comment_ledger(
            base_text, current_text, replayed_text, frozen_code, lang,
            base_entities=_ents.get("base"),
            current_entities=_ents.get("current"),
            replayed_entities=_ents.get("replayed"),
            resolved_entities=_ents.get("resolved"),
        )
        # The chair runs in shadow mode for shadow, non-shadow for enforce.
        # (The EnforcementRouter constructs its OWN non-shadow chair internally;
        # we keep this one for the recorded verdict artifact so the replay
        # harness — which decodes the [SHADOW] reason — stays consistent.)
        shadow_mode = (mode == "shadow")
        chair = DeterministicChair(shadow_mode=shadow_mode)
        # the frozen executable tokens' fingerprint — on every evidence
        # packet, and the enforce context's two fingerprints below
        from capybase.comment_reconciler import frozen_fingerprint
        frozen_fp = frozen_fingerprint(frozen_code, lang)
        # Enforce-mode router + context (lazily built only when enforcing).
        enforce_router = None
        enforce_ctx = None
        if mode == "enforce":
            try:
                from capybase.jury_enforce import EnforcementRouter, EnforcementContext
                enable_reopen = getattr(
                    self.config.future, "enable_jury_code_reopen", False)
                enforce_router = EnforcementRouter(enable_code_reopen=enable_reopen)
                enforce_ctx = EnforcementContext(
                    session_id=self.journal.paths.session_id,
                    frozen_fingerprint=frozen_fp,
                    candidate_fingerprint=frozen_fp,  # accepted → matches frozen
                    ledger_lineage_ids={e.lineage_id for e in ledger},
                    frozen_code=frozen_code, ledger_entries=ledger,
                    prompt_version=getattr(
                        self.config.future, "jury_prompt_version", "jury-prompt-v1"),
                    config_version=getattr(
                        self.config.future, "jury_config_version", "jury-cfg-v1"),
                    enable_code_reopen=enable_reopen,
                )
            except ImportError:
                # RR28-01: enforce without its router would silently
                # convert the mode into a no-jury pass at the guard
                # below — latch (fail closed through the escalation
                # channel); the shadow recording still continues.
                enforce_router = None
                self.journal.emit(
                    "jury_enforce_degraded",
                    {"lineage_id": "",  # RR57-73: one shape
                     "reason": "jury_enforce unavailable"},
                    step_index=self.step, path=path)
                _jury_block(self, path)
        claims_evaluated = 0
        enforce_outcomes: list = []
        for action in outcome.final_plan.actions:
            if action.operation not in ("rewrite", "move", "merge"):
                continue  # only evaluate rewritten comments
            if only_lineages is not None and \
                    action.lineage_id not in only_lineages:
                # RR38-96's re-jury: ONE bounded re-adjudication of the
                # disputed lineages over the repaired buffer — the other
                # actions were already adjudicated and acting on their
                # outcomes again would recurse the enforcement loop
                continue
            if not action.text.strip():
                continue
            # SJ1: atomize the rewritten comment into claims.
            try:
                atom_prompt = build_atomize_prompt(
                    action.text, action.lineage_id,
                    [e.text for e in ledger if e.lineage_id == action.lineage_id], lang,
                )
                atom_raw = _complete(atom_prompt)
                # RR30-01: the VERBOSE parse — a lenient [] (garbage,
                # truncation, text-less entries) is a DEGRADATION,
                # not "the model said zero claims"; only a clean
                # zero-claim answer may skip.
                claims, _atom_warns = parse_atomized_claims_verbose(
                    atom_raw, action.lineage_id,
                    [e.text for e in ledger
                     if e.lineage_id == action.lineage_id])
            except Exception as exc:  # noqa: BLE001
                # RR28-01: shadow keeps the advisory skip; enforce FAILS
                # CLOSED — the claim cannot be evaluated, so the mode's
                # own contract (a degraded state is a HumanReviewOutcome,
                # never acceptance-by-omission) constructs one and the
                # aggregation below routes it to a review bundle.
                if mode == "enforce":
                    self._jury_enforce_degraded(
                        path, action.lineage_id,
                        f"atomize failed: {type(exc).__name__}")
                else:
                    self.journal.emit(
                        "jury_shadow_skipped",
                        {"lineage_id": action.lineage_id,
                         "reason": f"atomize failed: {type(exc).__name__}"},
                        step_index=self.step, path=path,
                    )
                continue
            # RR38-52: the warns gate routes FIRST — a PARTIAL
            # salvage enforced its truncated claim set as the full
            # proposition set with zero telemetry (the truncated
            # entries — possibly exactly the invariants — got no
            # jurors and no outcome): the exact threat RR35-05 landed
            # the warning to expose, reopened by the consumer reading
            # _atom_warns only inside the empty-claims gate.
            if _atom_warns:
                # RR30-01: warned output fails closed exactly like
                # the raise leg (enforce degrades; shadow records
                # the typed skip) — never acceptance-by-omission.
                _why = ("atomize unparseable: " if not claims
                        else "atomize partial-salvage: ") \
                       + "; ".join(_atom_warns)[:160]
                if mode == "enforce":
                    self._jury_enforce_degraded(
                        path, action.lineage_id, _why)
                else:
                    self.journal.emit(
                        "jury_shadow_skipped",
                        {"lineage_id": action.lineage_id,
                         "reason": _why},
                        step_index=self.step, path=path,
                    )
                continue
            if not claims:
                # the clean zero-claim answer is the one skip no fault
                # explains: recorded by name, in either mode, so a
                # comment that went unjuried leaves a trace
                self.journal.emit(
                    "jury_shadow_skipped",
                    {"lineage_id": action.lineage_id,
                     "reason": "atomize: clean zero-claim answer"},
                    step_index=self.step, path=path,
                )
                continue
            for claim in claims:
                claims_evaluated += 1
                # SJ2: build the evidence packet.
                packet = build_evidence_packet(
                    claim, frozen_code, ledger, lang=lang,
                    code_fingerprint=frozen_fp,
                    unit_id=units[0].unit_id if units else "",
                )
                # RR30-05: the truncation handshake — the packet STATES
                # the window cut, so the enforcement context records it
                # as accounted (jurors adjudicated a partial view they
                # were told about); the denylist's unaccounted leg
                # stays armed for cuts nothing states.
                if (packet.context_truncated
                        and enforce_ctx is not None):
                    enforce_ctx.context_truncated = True
                    enforce_ctx.truncation_accounted = True
                # SJ3+SJ4: run the jurors (independent calls).
                try:
                    c_verdict = ContradictionJuror(_complete).judge(packet)
                    p_verdict = ProvenanceJuror(_complete).judge(packet)
                except Exception as exc:  # noqa: BLE001
                    # RR28-01 (defensive mirror): the jurors self-guard
                    # their LLM faults (RR17-61) so this leg is residue —
                    # but if any leg ever reaches it in enforce mode the
                    # skip must not become acceptance-by-omission.
                    if mode == "enforce":
                        self._jury_enforce_degraded(
                            path, claim.lineage_id,
                            f"juror failed: {type(exc).__name__}")
                    else:
                        self.journal.emit(
                            "jury_shadow_skipped",
                            {"claim_id": claim.claim_id,
                             "reason":
                                 f"juror failed: {type(exc).__name__}"},
                            step_index=self.step, path=path,
                        )
                    continue
                # SJ5: the deterministic chair routes (shadow or real).
                decision = chair.route(claim, c_verdict, p_verdict, packet)
                # Store the verdicts + decision as artifacts (content-addressed).
                # In BOTH modes the artifact records the chair decision; for
                # shadow the route is shadow_record (the replay decodes the real
                # route from the [SHADOW] reason). For enforce the artifact
                # records the real chair route so the replay is continuous.
                import json as _json
                verdict_payload = {
                    "claim_id": claim.claim_id,
                    "claim_text": claim.text,
                    "claim_origin": claim.origin,
                    "claim_kind": claim.kind,
                    "claim_modality": claim.modality,
                    "contradiction_verdict": _juror_verdict_to_dict(c_verdict),
                    "provenance_verdict": _juror_verdict_to_dict(p_verdict),
                    "chair_decision": {
                        "route": decision.route, "reason": decision.reason,
                        "evidence_quorum_met": decision.evidence_quorum_met,
                    },
                }
                try:
                    key, _ = self.journal.store_comment_artifact(
                        "jury_verdict", _json.dumps(verdict_payload, indent=2),
                        ext="json",
                    )
                except Exception:  # noqa: BLE001 — advisory
                    key = ""
                self.journal.emit(
                    "jury_shadow_decision",
                    {"claim_id": claim.claim_id,
                     "lineage_id": claim.lineage_id,
                     "route": decision.route,
                     "contradiction_verdict": (c_verdict.verdict if c_verdict else None),
                     "provenance_verdict": (p_verdict.verdict if p_verdict else None),
                     "artifact_key": key},
                    step_index=self.step, path=path,
                )
                # Enforce mode: route to a typed outcome + journal it + persist
                # the full decision record (reconstructable without re-running
                # the model). The record carries mode, session/fingerprint/hash
                # bindings, prompt/config versions, juror outputs, parsed
                # verdicts, the aggregate finding, the final route, and the
                # feature-gate state (the brief's flight-recorder fields).
                if mode == "enforce" and enforce_router is not None:
                    eo = enforce_router.route(
                        claim, c_verdict, p_verdict, packet, enforce_ctx,
                    )
                    enforce_outcomes.append(eo)
                    enforce_key = ""
                    try:
                        import json as _ej
                        enforce_key, _ = self.journal.store_comment_artifact(
                            "jury_enforce_decision",
                            _ej.dumps(eo.decision_record, indent=2),
                            ext="json",
                        )
                    except Exception:  # noqa: BLE001 — artifact is advisory
                        pass
                    self.journal.emit(
                        "jury_enforce_decision",
                        {"claim_id": eo.claim_id, "lineage_id": eo.lineage_id,
                         "route": eo.route, "effective_verdict": eo.effective_verdict,
                         "reason": eo.reason[:300],
                         "evidence_quorum_met": eo.evidence_quorum_met,
                         "fingerprint_match": eo.decision_record.get(
                             "fingerprint_match", True),
                         "artifact_key": enforce_key},
                        step_index=self.step, path=path,
                    )
        self.journal.emit(
            "jury_shadow_completed",
            {"claims_evaluated": claims_evaluated, "mode": mode},
            step_index=self.step, path=path,
        )
        # RR28-01: degrade outcomes ride the same channel as the
        # router's — any appended HumanReviewOutcome reaches the
        # caller's _apply_jury_enforcement (never acceptance).
        # RR29-01: the drain is a FINALLY, gated on enforce — the old
        # last-statement drain ran only on normal exit and
        # unconditionally: a raise after an append stranded typed
        # outcomes on the instance (the next ENFORCE run mis-applied
        # another path's lineage; an intervening SHADOW run silently
        # consumed them — the degradation lost its case-level stop),
        # and a shadow run drained state it had no right to touch.
        if mode == "enforce" and getattr(self,
                                         "_pending_jury_degraded", None):
            enforce_outcomes.extend(self._pending_jury_degraded)
        self._pending_jury_degraded = []
        return enforce_outcomes

    def _apply_jury_enforcement(
        self, path: str, buffer: str, accepted: list, units: list,
        language: str | None, original: str,
        outcomes: list,
        pre_comment_buffer: str | None = None,
    ) -> str | None:
        """Act on a list of :class:`EnforcementOutcome` (enforce mode).

        The four first-class routes become side effects:

        - ``accept``: no action (the reconciled candidate stands).
        - ``comment_counterexample``: feed the counterexample into a bounded
          jury-driven comment CEGIS re-loop, restarting from the SAME frozen
          code + authoritative ledger. Bounded by
          ``future.jury_comment_cegis_budget``; on exhaustion / repeated
          counterexample → human_review. The jury never edits source.
        - ``human_review``: stop autonomous completion + preserve a review
          bundle (frozen code, candidate comments, ledger, verifier results,
          juror verdicts). The terminal safe route. RR-F-39: the stop is
          signalled by LATCHING ``self._jury_blocked_paths`` (the returned
          None is coalesced by the caller's ``or buffer`` — the latch is the
          channel the caller honors, escalating the step before staging).
        - ``code_reopen``: re-enter the code CEGIS for the affected unit (the
          existing ``_resolve_comment_contract_conflicts`` path), seeded with
          the contract the jury's witness established. Only reached when
          ``enable_jury_code_reopen`` is True (else the router already converted
          it to human_review).

        Returns the (possibly re-reconciled) buffer. The frozen executable code
        is never corrupted — every path goes through deterministic validation.
        """
        from capybase.jury_enforce import (
            CommentCounterexampleOutcome, HumanReviewOutcome, CodeReopenOutcome,
            counterexample_to_failure,
        )
        lang = (language or "").strip().lower()
        # Aggregate: a single human_review or code_reopen taints the whole case.
        has_human_review = any(isinstance(o, HumanReviewOutcome) for o in outcomes)
        reopen_outcomes = [o for o in outcomes
                           if isinstance(o, CodeReopenOutcome)]
        counterexamples = [o for o in outcomes
                           if isinstance(o, CommentCounterexampleOutcome)]
        # 1. code_reopen: re-enter the code CEGIS (gated; only present when the
        #    feature is on + quorum met). RR31-33: the sibling leg's taint
        #    guard, cloned — a human_review anywhere in the case is
        #    terminal (the latch below), and a full CEGIS re-entry must
        #    not run first on a case the latch already condemns.
        reopen_landed = False
        if reopen_outcomes and not has_human_review:
            reopen_requests = [{
                "lineage_id": o.lineage_id,
                "trust": "high",
                "anchor_symbol": getattr(
                    o, "anchor_symbol", "") or "",
                "comment_text": o.contract_text,
                "version": "resolved",
            } for o in reopen_outcomes]
            new_buffer = self._resolve_comment_contract_conflicts(
                path, buffer, accepted, units, language, reopen_requests,
            )
            if new_buffer is not None:
                buffer = new_buffer
                reopen_landed = True
            elif getattr(self.config.future,
                         "jury_human_review_blocks", True):
                # RR38-79: the callee's None IS an escalation (its own
                # contract — the re-resolve failed, the outer loop
                # stops), never "keep the jury-condemned buffer": the
                # old fall-through staged exactly the code the quorum
                # condemned, with the journal showing the attempt then
                # silence. Leg 2's own latch form (RR-N-13 leg 3):
                # bundle + blocked event + latch + return None.
                _rr = ("code reopen re-resolve escalated; claims: "
                       + "; ".join(
                           f"{o.claim_id}: {o.reason[:120]}"
                           for o in reopen_outcomes))
                self._write_jury_review_bundle(
                    path, outcomes, reason_override=_rr)
                self.journal.emit(
                    "jury_enforce_blocked",
                    {"reason": "code reopen re-resolve escalated; merge "
                     "blocked per jury_human_review_blocks",
                     "outcomes": len(reopen_outcomes)},
                    step_index=self.step, path=path,
                )
                _jury_block(self, path)
                return None
            else:
                # Observe-and-flag deployment: the escalation is advisory.
                self.journal.emit(
                    "jury_code_reopen_escalated_advisory",
                    {"path": path, "outcomes": len(reopen_outcomes)},
                    step_index=self.step, path=path,
                )
        # 2. comment_counterexample: bounded jury-driven comment CEGIS re-loop.
        if counterexamples and not has_human_review:
            budget = getattr(self.config.future, "jury_comment_cegis_budget", 2)
            seeds = [counterexample_to_failure(o.counterexample)
                     for o in counterexamples]
            # RR-N-13 leg 2: restart from the FROZEN pre-comment buffer when
            # the caller has one — `buffer` here is the comment state the
            # jury just REJECTED, and re-reconciling on top of it inherits
            # its own damage. After a §10 code reopen the caller passes None
            # (the post-reopen buffer carries newer code; restarting from
            # the pre-comment one would revert the code repair). A code
            # reopen that landed INSIDE this enforcement is the same
            # case: its repair is in ``buffer`` now, and the base
            # computed before the enforcement ran still names the
            # pre-comment code — the re-loop's result overwrote the
            # landed repair, and the quorum-condemned code shipped.
            reloop, reloop_outcome = self._jury_driven_comment_reloop(
                path, buffer if reopen_landed
                else (pre_comment_buffer or buffer), accepted, units,
                language, original, seeds, budget,
            )
            if reloop is not None:
                buffer = reloop
                # RR38-96's re-jury (the user-approved leg): the comment
                # pass's structural verifiers passing is NOT the jury's
                # semantic objection being addressed. ONE bounded re-
                # adjudication of the disputed lineages over the
                # repaired buffer (the same production jury, filtered to
                # the seeds' lineages; a lineage the repair REMOVED from
                # the plan is addressed by absence). Still-contradicted
                # rides the exhaustion route below — never a silent
                # discharge.
                _seed_lins = {o.lineage_id for o in counterexamples}
                _blocking = getattr(self.config.future,
                                    "jury_human_review_blocks", True)
                try:
                    _base_t, _cur_t, _rep_t = _marker_side_texts(
                        self, path, original, units)
                    _rejury = self._run_jury(
                        path, reloop_outcome, units, language,
                        _base_t, _cur_t, _rep_t, mode="enforce",
                        only_lineages=_seed_lins)
                except Exception as exc:  # noqa: BLE001 — advisory
                    # a re-adjudication that could not RUN is NOT a
                    # verified discharge (the fail-closed doctrine);
                    # journal and route the block below
                    _rejury = None
                    _rejury_failed = f"re-adjudication raised " \
                                     f"{type(exc).__name__}"
                    self.journal.emit(
                        "jury_counterexample_discharged",
                        {"advisory": not _blocking, "verified": False,
                         "status": "rejury_failed",
                         "lineage_ids": sorted(_seed_lins),
                         "reason": _rejury_failed},
                        step_index=self.step, path=path)
                else:
                    _rejury_failed = ""
                from capybase.jury_enforce import (
                    CommentCounterexampleOutcome as _CCO,
                    CodeReopenOutcome as _CRO,
                    HumanReviewOutcome as _HRO)
                # still-contradicted, UNDECIDABLE (a degraded re-jury
                # outcome is a HumanReviewOutcome), or a reopen DEMAND
                # (CodeReopenOutcome — with enable_jury_code_reopen the
                # router emits CRO instead of HRO; counting it verified
                # discharged the objection exactly when the feature the
                # config enables is live; a reopen demand inside the
                # enforcement action escalates — never recursive CEGIS
                # inside _apply_jury_enforcement)
                _still = [o for o in (_rejury or [])
                          if isinstance(o, (_CCO, _CRO, _HRO))]
                _addressed_lins = sorted(
                    _seed_lins - {o.lineage_id for o in _still})
                if not _rejury_failed:
                    self.journal.emit(
                        "jury_counterexample_discharged",
                        # advisory: a still-contradicted discharge in an
                        # observe-and-flag deployment (it routes no
                        # block); a VERIFIED discharge is a clean bill,
                        # never a degradation
                        {"advisory": bool(_still) and not _blocking,
                         "verified": not _still,
                         "status": ("verified_by_rejury" if not _still
                                    else "rejury_still_contradicted"),
                         "lineage_ids": sorted(_seed_lins),
                         "lineages_addressed": _addressed_lins,
                         "lineages_still_contradicted": [
                             o.lineage_id for o in _still],
                         "reason": ("the re-jury found the disputed "
                                    "lineage(s) no longer contradicted"
                                    if not _still else
                                    "the repaired buffer still "
                                    "contradicts the disputed "
                                    "claim(s)")},
                        step_index=self.step, path=path)
                if (_still or _rejury_failed) and _blocking:
                    if _rejury_failed:
                        # a re-adjudication that could not run leaves no
                        # outcome to list — the failure IS the reason
                        # (the old "; claims: " tail joined over the
                        # empty still-contradicted list and sent the
                        # reviewer to a blocking bundle with no claim
                        # and no reason beyond the exception's name)
                        _reason = (
                            "jury objection survived the comment repair "
                            f"({_rejury_failed})")
                    else:
                        _reason = (
                            "jury objection survived the comment repair "
                            "(re-adjudicated still-contradicted); claims: "
                            + "; ".join(f"{o.claim_id}: {o.reason[:120]}"
                                        for o in _still))
                    self._write_jury_review_bundle(
                        path, outcomes, reason_override=_reason)
                    self.journal.emit(
                        "jury_enforce_blocked",
                        {"reason": "jury objection survived the comment "
                         "repair ("
                         + (_rejury_failed or
                            "re-adjudicated still-contradicted")
                         + "); merge blocked per jury_human_review_blocks",
                         "outcomes": len(_still)},
                        step_index=self.step, path=path)
                    _jury_block(self, path)
                    return None
            elif getattr(self.config.future, "jury_human_review_blocks", True):
                # RR-N-13 leg 3: exhaustion / repeated counterexample routes
                # to human_review (this route's own contract) — mirror
                # RR-F-39: the None alone was coalesced by the old
                # `or buffer` and the file staged anyway. LATCH the block
                # on the channel the caller honors (escalates before
                # staging), write the bundle, return None.
                _exh_reason = (
                    "comment CEGIS exhausted (budget or repeated "
                    "counterexample); claims: "
                    + "; ".join(
                        f"{o.claim_id}: {o.reason[:120]}"
                        for o in counterexamples))
                self._write_jury_review_bundle(
                    path, outcomes, reason_override=_exh_reason)
                self.journal.emit(
                    "jury_enforce_blocked",
                    {"reason": "comment CEGIS exhausted (budget or repeated "
                     "counterexample); merge blocked per "
                     "jury_human_review_blocks",
                     "outcomes": len(counterexamples)},
                    step_index=self.step, path=path,
                )
                _jury_block(self, path)
                return None
            else:
                # Observe-and-flag deployment: the block is advisory.
                self.journal.emit(
                    "jury_comment_cegis_exhausted_advisory",
                    {"path": path, "outcomes": len(counterexamples)},
                    step_index=self.step, path=path,
                )
        # 3. human_review: write a review bundle + stop autonomous completion.
        #    When jury_human_review_blocks (the default + the brief's contract),
        #    return None AND LATCH the path (RR-F-39: the None alone was
        #    coalesced by the caller's `or buffer` — one return channel carried
        #    both "pass skipped/failed, keep going" and "stop for human
        #    review", so the block never actually stopped anything; the merge
        #    staged and committed). The latch is the stop signal on a channel
        #    the buffer cannot coalesce; the caller escalates the step before
        #    any staging. When False (an observe-and-flag deployment), no
        #    latch — the merge proceeds and the bundle is advisory.
        if has_human_review:
            self._write_jury_review_bundle(path, outcomes)
            if getattr(self.config.future, "jury_human_review_blocks", True):
                self.journal.emit(
                    "jury_enforce_blocked",
                    {"reason": "human_review outcome; merge blocked per "
                     "jury_human_review_blocks",
                     "outcomes": len([o for o in outcomes
                                      if isinstance(o, HumanReviewOutcome)])},
                    step_index=self.step, path=path,
                )
                _jury_block(self, path)
                return None  # block: keep frozen code, stop for human review
        return buffer

    def _jury_driven_comment_reloop(
        self, path: str, buffer: str, accepted: list, units: list,
        language: str | None, original: str,
        seeds: list, budget: int,
    ) -> "tuple[str | None, object | None]":
        """The jury-driven comment CEGIS re-loop (enforce mode).

        After the jury emits comment counterexamples, re-run the comment pass
        with the counterexamples as seed failures (threaded into the §8 prompt's
        ``### prior-attempt feedback`` block). Bounded by ``budget``; restarts
        from the same frozen code + authoritative ledger each iteration. On
        exhaustion or a repeated counterexample, routes to human_review (the
        caller writes the bundle). Returns the re-reconciled buffer or None when
        the re-loop escalates.
        """
        if budget <= 0 or not seeds:
            return None, None
        for attempt in range(budget):
            outcome = self._run_comment_pass(
                path, buffer, accepted, original, units, language,
                seeds=seeds,
            )
            if outcome is None:
                return None, None
            if outcome.succeeded:
                # RR38-96: "succeeded" means the deterministic comment
                # verifiers passed — the jury's semantic objection rode
                # the prompt only. The buffer AND the final outcome ride
                # back to the caller, which RE-ADJUDICATES the disputed
                # lineages over this buffer (the user-approved leg: the
                # re-jury is part of the working enforcement mechanism)
                # and journals the discharge with its verdict.
                return outcome.buffer, outcome
            # Did the seeds get addressed? If the new failures differ from the
            # seeds, progress was made; loop again. If they're identical, stop
            # (repeated counterexample → human_review). The comparison is on
            # the lineage_id sets both sides carry: the seeds are minted as
            # JURY_<category> while the loop's feedback kinds are the
            # verifiers' vocabulary, so a kind comparison could never hold
            # and every exhausted objection re-ran the full budget.
            new_fb = outcome.last_feedback
            new_ids = {getattr(nf, "lineage_id", "") for nf in new_fb}
            seed_ids = {getattr(s, "lineage_id", "") for s in seeds}
            if new_fb and seeds and new_ids == seed_ids:
                # Repeated counterexample — no progress.
                self.journal.emit(
                    "jury_comment_cegis_exhausted",
                    {"reason": "repeated identical counterexample", "budget": budget},
                    step_index=self.step, path=path,
                )
                return None, None
            buffer = outcome.buffer
        self.journal.emit(
            "jury_comment_cegis_exhausted",
            {"reason": "budget exhausted", "budget": budget},
            step_index=self.step, path=path,
        )
        return None, None

    def _write_jury_review_bundle(
        self, path: str, outcomes: list,
        reason_override: str | None = None,
    ) -> None:
        """Write a human-review bundle for a jury-enforced human_review.

        Preserves: frozen executable code, candidate comments, source variants,
        ledger records, verifier results, juror verdicts + evidence references,
        and the reason automatic resolution was unsafe. Uses the existing
        :func:`escalation.write_review_bundle` so the artifact shape matches the
        code-resolution review bundles.

        RR-N-13 review: ``reason_override`` serves the exhaustion route —
        its outcomes are COUNTEREXAMPLE-route, and the default payload
        below filters for human_review routes (the exhaustion bundle used
        to read "0 claim(s)" with empty reasons — a misleading artifact).
        """
        if reason_override:
            try:
                write_review_bundle(
                    self.paths,
                    reason=reason_override,
                    step_index=self.step,
                    advisories=[reason_override],
                )
            except Exception:  # noqa: BLE001 — review bundle is advisory
                pass
            return
        human = [o for o in outcomes if o.route == "human_review"]
        reasons = "; ".join(f"{o.claim_id}: {o.reason[:120]}" for o in human)
        advisories = [
            f"jury enforcement routed {len(human)} claim(s) to human review",
            f"reasons: {reasons}",
        ]
        try:
            write_review_bundle(
                self.paths,
                reason=(f"jury enforcement: {len(human)} claim(s) require human "
                        f"review. {reasons}"),
                step_index=self.step,
                advisories=advisories,
            )
        except Exception:  # noqa: BLE001 — review bundle is advisory
            pass

    def _resolve_comment_contract_conflicts(
        self, path: str, buffer: str, accepted: list, units: list,
        language: str | None, code_reopen_request: list,
    ) -> str | None:
        """§10: re-resolve the unit(s) whose code conflicts with a high-trust
        comment-derived contract. Mirrors :meth:`_whole_file_repair`'s structure.

        For each reopen request, synthesize a :class:`VerificationFailure`
        carrying the contract text, attribute it to the unit whose accepted
        candidate is at fault (via the request's ``anchor_symbol`` → enclosing
        unit), and re-enter :meth:`_resolve_unit` with it as a seed_failure +
        the previously-accepted candidate as seed_candidate (so the re-resolve
        routes to ``build_repair_prompt``).

        Returns the re-spliced buffer on success, or None when the re-resolve
        escalated (the outer loop stops). Never corrupts code — the re-resolve
        goes through the normal validation pipeline.
        """
        if not code_reopen_request or not accepted:
            return None
        try:
            from capybase.conflict_model import VerificationFailure
        except ImportError:
            return None
        # Attribute each reopen request to a unit. RR38-80: DEFINITION
        # outranks MENTION, across every unit — the old first
        # bare-substring routed the seed failure to whichever unit
        # MENTIONED the name first (a caller's `validate(v)` before the
        # definer) and matched inside other identifiers
        # (`revalidate_all`), re-resolving an innocent unit while the
        # violating one staged. Three tiers, each searched over ALL
        # units before the next: (1) the structural parser's entities,
        # RECURSIVE (a method inside a whole class or impl block);
        # (2) a keyword-led definition line on the masked text (the
        # member-split slice the parser cannot read, a language with
        # no parser); (3) a whole-word mention (the definer sits in no
        # unit — the contract's use site is the best evidence left).
        # No evidence keeps the disclosed unit-0 fallback (the common
        # single-conflict case). Attribution is advisory: any fault
        # falls through to the next tier.
        def _unit_for_request(req: dict) -> int:
            anchor = req.get("anchor_symbol", "")
            if ":" not in anchor:
                return 0
            name = re.split(r"::|\.", anchor.split(":", 1)[1])[-1]
            if not name:
                return 0
            texts = [getattr(cand, "resolved_text", "") or ""
                     for _u, cand in accepted]
            try:
                from capybase.adapters import structural
                if structural.is_available(language):
                    for idx, t in enumerate(texts):
                        ents = structural.enumerate_entities(
                            t, language, recursive=True) or []
                        if any(getattr(e, "name", "") == name
                               for e in ents):
                            return idx
            except Exception:  # noqa: BLE001 — the textual tiers stand
                pass

            def _masked(t: str) -> str:
                try:
                    from capybase.adapters.string_lexer import \
                        blank_strings_and_comments
                    return blank_strings_and_comments(t, language)
                except Exception:  # noqa: BLE001 — raw text stands
                    return t

            masked = [_masked(t) for t in texts]
            _defn = re.compile(
                r"(?<!\w)(?:def|fn|func|function|fun|sub|proc)\s+"
                + re.escape(name) + r"(?!\w)")
            for idx, t in enumerate(masked):
                if _defn.search(t):
                    return idx
            _word = re.compile(
                r"(?<!\w)" + re.escape(name) + r"(?!\w)")
            for idx, t in enumerate(masked):
                if _word.search(t):
                    return idx
            return 0

        any_re_resolved = False
        for req in code_reopen_request:
            if not isinstance(req, dict):
                continue
            fault_idx = _unit_for_request(req)
            if fault_idx >= len(accepted):
                continue
            unit, old_cand = accepted[fault_idx]
            # Synthesize the contract failure. severity="warning" mirrors
            # _whole_file_repair's splice_coherence failure — it's advisory
            # feedback, not a hard syntax error.
            contract_text = req.get("comment_text", "")
            message = (
                f"A high-trust comment-derived contract appears violated by the "
                f"merged code. Comment (lineage {req.get('lineage_id', '?')}, "
                f"trust={req.get('trust', 'high')}): {contract_text!r}. "
                f"Reconcile the code to satisfy this invariant, or mark the "
                f"comment for human review if the code is correct."
            )
            seed_failure = VerificationFailure(
                validator="comment_contract",
                severity="warning",
                message=message,
                detail={
                    "lineage_id": req.get("lineage_id", ""),
                    "trust": req.get("trust", "high"),
                    "anchor_symbol": req.get("anchor_symbol", ""),
                    "comment_text": contract_text,
                },
            )
            seed_cand = old_cand if (
                old_cand is not None and getattr(old_cand, "resolved_text", "")
            ) else None
            self.journal.emit(
                "comment_code_reopen",
                {"unit_id": unit.unit_id, "lineage_id": req.get("lineage_id", ""),
                 "trust": req.get("trust", "high")},
                step_index=self.step, path=path, unit_id=unit.unit_id,
            )
            outcome = self._resolve_unit(
                unit, seed_failures=[seed_failure], seed_candidate=seed_cand,
                max_retries=getattr(self, "_file_max_retries", None),
            )
            from capybase.orchestrator import _persist_unit_hashes
            _persist_unit_hashes(self, outcome)  # D1: per-step convergence
            if outcome.accepted is None:
                # The re-resolve escalated → stop; the outer loop will finalize.
                return None
            accepted[fault_idx] = (unit, outcome.accepted)
            any_re_resolved = True
        if not any_re_resolved:
            return None
        # Re-splice the accepted candidates into the buffer for the next
        # comment pass. _resolved_buffer reconstructs the full file.
        try:
            from capybase.orchestrator import _resolved_buffer
            original = self._originals_for(path)
            if original is not None:
                return _resolved_buffer(original, accepted)
        except Exception:  # noqa: BLE001
            pass
        return None
