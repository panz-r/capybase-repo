"""Reporting (RF-811): _ok/_warn, the accept report writer, _summarize, _render_unit — the class's reporting tail.

Moved VERBATIM from orchestrator.py (byte-identical
method bodies; the 2,000,000-byte tracked-file cap forced the
split). Extraction only — no behavior change. The methods stay
real methods on Orchestrator through inheritance, so instance
overrides and getsource(Orchestrator, name) keep working (the
jury_pipeline pattern, 25f3186e).
"""

from __future__ import annotations

import os

from capybase.conflict_model import (
    ConflictUnit, SIDE_LABEL_BASE, SIDE_LABEL_CURRENT_UPSTREAM, SIDE_LABEL_REPLAYED)
from capybase.journal import exc_text
from capybase.risk import CONFLICT_SEVERITY_WEIGHTS
from capybase.unit_outcomes import StepResult


def _atomic_write_text(path, text: str) -> None:
    """atomic_write_json's text twin — the artifact law: a pid-tagged
    tmp + os.replace with a finally-cleanup of the partial tmp. The
    accept report is appended one section per step; a bare in-place
    write torn by a crash or ENOSPC would destroy every EARLIER
    step's section along with the new one."""
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    try:
        # The module's own bytes writer (_wb, the debug bundles) and
        # the review bundle encode utf-8/surrogateescape: the body
        # embeds unit paths and side lines the front door decoded
        # surrogateescape, and a strict encode dropped the step's
        # whole section on the first lone surrogate.
        with open(tmp, "w", encoding="utf-8",
                  errors="surrogateescape") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass   # a rival's replace already took it; nothing ours


class ReportingMixin:
    def _ok(self, text: str) -> str:
        """A success line with its ``✓`` marker green when color is enabled.

        Only the marker is colored; the message stays plain for readability.
        Passthrough (no codes) when color is disabled.
        """
        from capybase.color import GREEN
        return self.style("✓", GREEN) + text.lstrip("✓").lstrip()

    def _warn(self, text: str) -> str:
        """A warning/error line with its ``!`` marker red when color is enabled.

        Only the marker is colored; the message stays plain for readability.
        Passthrough (no codes) when color is disabled.
        """
        from capybase.color import RED
        return self.style("!", RED) + text.lstrip("!").lstrip()

    def _write_accept_report(self, result: StepResult) -> None:
        """Append a semantic accept report for the step's accepted units (#4).

        Composes the per-unit obligations/validation/classification with the
        step-level test verdict into a human-readable "why we accepted" summary,
        appended to ``final/accept-report.md``. Run after the test gate, when
        both per-unit outcomes (``result.outcomes``) and the test verdict
        (``result.tests_passed``) exist. A no-op when no unit was accepted (an
        escalation step) or when report-writing is disabled. Advisory: a failure
        to write never breaks the rebase.
        """
        if not getattr(self.config.journal, "write_accept_reports", True):
            return
        # A no-op when no unit was accepted (an escalation step): the report
        # is a "why we accepted" summary; an escalated step has no accepted
        # units to report on. The escalation review bundle is a separate file.
        if result.escalated or not any(
            o.accepted is not None for o in result.outcomes
        ):
            return
        try:
            from capybase.accept_report import build_accept_report

            _timed_out = bool(getattr(result, "tests_timed_out", False))
            body = build_accept_report(
                result.outcomes,
                tests_passed=result.tests_passed,
                test_verdict=self._last_test_verdict,
                tests_timed_out=_timed_out,
            )
            if not body:
                return
            # Candidate-ref design P3 (s27): the acceptance policy is a
            # first-class module (acceptance.decide) — the sole decider.
            # Tier A = deterministic + complete oracles; any UNKNOWN oracle
            # degrades to B (PROPOSE_FOR_REVIEW); verifier disagreement on
            # an accepted unit is C (STOP-class review signal).
            from capybase.acceptance import decide as _policy_decide
            self._prior_language = next(
                (getattr(getattr(o, "unit", None), "language", None)
                 for o in result.outcomes
                 if getattr(o, "unit", None) is not None), None)
            _tp = self._class_prior()
            _policy = _policy_decide(
                result.outcomes, result.tests_passed,
                class_prior=_tp, tests_timed_out=_timed_out)
            self.journal.emit(
                "acceptance_trust",
                {
                    "step_index": result.step_index,
                    "tier": _policy.tier,
                    "decision": _policy.decision,
                    "reasons": _policy.reasons[:4],
                    "class_prior": _tp,
                },
                step_index=result.step_index,
            )
            # The full evidence envelope (s27-extend-42): per-oracle
            # outcome + scope + tool fingerprint + duration for each
            # accepted unit — attributable, reproducible acceptance.
            # s27-71 (fifth-pass A8): skip superseded outcomes — the
            # report and decide() do; double-rendering evidence for
            # discarded candidates pollutes the journal record.
            from capybase.acceptance import evidence_envelope
            for o in result.outcomes:
                if getattr(o, "accepted", None) is None:
                    continue
                if getattr(o, "superseded", False):
                    continue
                env = evidence_envelope(o)
                if env:
                    self.journal.emit(
                        "acceptance_evidence",
                        {
                            "step_index": result.step_index,
                            "unit_id": (
                                o.unit.unit_id if hasattr(o, "unit")
                                else str(getattr(o, "unit_id", "?"))),
                            "oracles": [e.as_dict() for e in env],
                        },
                        step_index=result.step_index,
                    )
            # EF-H (the fabric's acceptance adapter — the
            # registration's convergence): the oracle envelope as
            # fabric records, the per-unit ACCEPTABLE claims (an
            # oracle that could not run records NOTHING — unknown is
            # not pass, visible), the step policy as EF8's Decision
            # trace (emit_decision's first production use), and the
            # TIER RE-DERIVATION parity gate. Fail-open, never a
            # gate.
            try:
                from capybase.acceptance_fabric_adapter import (
                    adapt_acceptance,
                    shadow_parity as _accept_shadow_parity,
                )
                from capybase.evidence_fabric import (
                    EntityRef,
                    emit_decision,
                )
                from capybase.policies import AcceptancePolicy
                _cand_ref = EntityRef(
                    "candidate",
                    f"{self.session_id}:step{result.step_index}")
                _fab, _unit_ev = adapt_acceptance(
                    result.outcomes, step=result.step_index,
                    candidate_ref=_cand_ref,
                    tests_passed=result.tests_passed,   # RR33-03
                    tests_timed_out=_timed_out,
                    recorder=lambda et, payload: self.journal.emit(
                        et, payload, step_index=result.step_index))
                _unit_ids = [e.unit_id for e in _unit_ev]
                _accept_decision = AcceptancePolicy().decide(
                    _fab, _unit_ids, _cand_ref)
                emit_decision(
                    lambda et, payload: self.journal.emit(
                        et, payload, step_index=result.step_index),
                    _accept_decision)
                # RF-811 seam note (the split review's F2): this
                # call resolved through orchestrator's globals
                # pre-split (a patch on capybase.orchestrator.
                # _run_shadows intercepted all four sites); the move
                # to this mixin would have narrowed it to three. The
                # lazy route restores the fourth.
                from capybase import orchestrator as _orch_mod
                _orch_mod._run_shadows(self, _fab, _accept_decision)
                _agrees, _disc = _accept_shadow_parity(
                    _policy, _fab, _unit_ids, _cand_ref)
                self.journal.emit(
                    "acceptance_fabric_shadow",
                    {"step_index": result.step_index,
                     "tier": _policy.tier,
                     "decision": _policy.decision,
                     "agrees": _agrees,
                     "discrepancies": _disc[:4]},
                    step_index=result.step_index)
            except Exception as exc:  # noqa: BLE001 — fail-open, but
                self.journal.emit(    # OBSERVABLE
                    "acceptance_fabric_error",
                    {"stage": "fabric_adapter",
                     "error": exc_text(exc, 200)},
                    step_index=result.step_index)
            report = self.paths.final / "accept-report.md"
            header = f"## step {result.step_index}\n\n"
            # Append (one section per step); create on first write.
            # Atomic (tmp + replace): the report is the run's whole
            # acceptance audit — a torn in-place write would destroy
            # every earlier step's section, not just this one's.
            if report.exists():
                # the append read-back tolerates the bytes the
                # surrogateescape write laid down, or the next
                # section vanishes the same way
                existing = report.read_text(encoding="utf-8",
                                            errors="surrogateescape")
                text = existing.rstrip("\n") + "\n\n" + header + body
            else:
                text = "# capybase accept report\n\n" + header + body
            _atomic_write_text(report, text)
            self.journal.emit(
                "accept_report_written",
                {"path": str(report.relative_to(self.paths.repo_root)),
                 # RR33-05: the same superseded filter the report
                 # body, the policy, and the fabric adapter apply —
                 # the tally and the staging read one source.
                 "units": sum(
                     1 for o in result.outcomes
                     if o.accepted is not None
                     and not getattr(o, "superseded", False))},
                step_index=result.step_index,
            )
        except Exception as exc:  # noqa: BLE001 - advisory report; never block the rebase
            # RR38-55: the swallow is OBSERVABLE — debug-log-only made
            # the step's entire acceptance audit record vanish with no
            # journal trace (the sibling fabric arm's own spelling).
            try:
                self.journal.emit(
                    "acceptance_report_degraded",
                    {"reason": f"{type(exc).__name__}: "
                               f"{exc_text(exc, 160)}"},
                    step_index=self.step)
            except Exception:  # noqa: BLE001 — never block the rebase
                pass
            self.log.debug("accept report not written: %s", exc)

    def _summarize(self, result: StepResult | None) -> None:
        if result is None:
            return
        self.out(f"[step {result.step_index}] summary")
        self.out(f"  units by path: {len(result.units_by_path)}")
        self.out(f"  skipped paths: {len(result.skipped)}")
        self.out(f"  outcomes: {len(result.outcomes)}")
        self.out(f"  escalated: {result.escalated}" + (f" ({result.reason})" if result.reason else ""))
        self.out(f"  continued: {result.continued}")
        self.out(f"  journal: {self.paths.journal}")

    def _render_unit(self, unit: ConflictUnit) -> str:
        """Manual-mode unit render. Headers colored like the interactive variant
        (BASE dim, CURRENT cyan, REPLAYED magenta, unit header bold); content
        stays plain. A passthrough when color is disabled."""
        from capybase.color import BOLD, CYAN, DIM, MAGENTA

        s = self.style
        return (
            f"{s(f'\\n=== {unit.unit_id} ({unit.path}, {unit.conflict_type}) ===', BOLD)}\n"
            f"{s('-- ' + SIDE_LABEL_BASE + ' --', DIM)}\n{unit.base.text}\n"
            f"{s('-- ' + SIDE_LABEL_CURRENT_UPSTREAM + ' --', CYAN)}\n{unit.current.text}\n"
            f"{s('-- ' + SIDE_LABEL_REPLAYED + ' --', MAGENTA)}\n{unit.replayed.text}\n"
        )

    def _merge_resolution_features(
        self,
        features: dict,
        outcome: "UnitOutcome",
        accepted: "CandidateResolution | None",
    ) -> dict:
        """Merge resolution-process signals into the feature dict for recording."""
        out = dict(features)
        rep = outcome.consensus
        out["consensus_entropy"] = float(getattr(rep, "entropy", 0.0) or 0.0)
        out["consensus_agreement"] = float(getattr(rep, "agreement_score", 0.0) or 0.0)
        out["consensus_cluster_count"] = float(getattr(rep, "cluster_count", 0) or 0)
        out["intent_agreement"] = float(getattr(rep, "intent_agreement", 1.0) or 1.0)
        out["low_consistency_fact_count"] = float(
            getattr(rep, "low_consistency_fact_count", 0) or 0
        )
        out["difficulty_complex"] = 1.0 if outcome.difficulty == "complex" else 0.0
        out["retry_count"] = float(outcome.retry_count)
        unit = outcome.unit
        out["conflict_side_chars"] = float(
            len(unit.base.text) + len(unit.current.text) + len(unit.replayed.text)
        )
        out["conflict_severity"] = CONFLICT_SEVERITY_WEIGHTS.get(
            unit.severity, 1.0
        )
        span = unit.structural_metadata.get("enclosing_node_span")
        node_lines = 0.0
        if isinstance(span, (list, tuple)) and len(span) == 2:
            try:
                node_lines = float(int(span[1]) - int(span[0]) + 1)
            except (TypeError, ValueError):
                node_lines = 0.0
        out["enclosing_node_lines"] = node_lines
        hist_feats = self._history_features_for(unit)
        out.update(hist_feats)
        cand = accepted if accepted is not None else (
            outcome.attempts[-1] if outcome.attempts else None
        )
        out["self_reported_confidence"] = float(
            getattr(cand, "self_reported_confidence", 0.0) or 0.0
        )
        out["mean_token_entropy"] = getattr(cand, "mean_token_entropy", None)
        _tp = getattr(outcome, "tests_passed", None)
        if _tp is not None:
            out["tests_passed"] = bool(_tp)
        _fp_probed = getattr(outcome, "future_apply_probe_probed", None)
        if _fp_probed is not None:
            out["future_apply_probe_probed"] = bool(_fp_probed)
        _fp_applies = getattr(outcome, "future_apply_probe_applies", None)
        if _fp_applies is not None:
            # the tri-state rides verbatim (applies None — the
            # inconclusive probe — stays absent, never a False verdict)
            out["future_apply_probe_applies"] = _fp_applies
        return out

    def _dump_conflict_bundles(self, result: StepResult) -> None:
        """Write runtime conflict inputs for non-PASS outcomes."""
        import json as _json_dbg
        debug_root = self.paths.final / "debug"

        def _wb(p, s: str) -> None:
            p.write_bytes(s.encode("utf-8", "surrogateescape"))

        for outcome in result.outcomes:
            try:
                unit = outcome.unit
                safe_id = unit.unit_id.replace("/", "_").replace(":", "_")
                d = debug_root / safe_id
                d.mkdir(parents=True, exist_ok=True)
                _wb(d / "base.txt", unit.base.text or "")
                _wb(d / "current.txt", unit.current.text or "")
                _wb(d / "replayed.txt", unit.replayed.text or "")
                refined = unit.refined_sides
                if refined:
                    _wb(d / "refined_current.txt", refined[0])
                    _wb(d / "refined_base.txt", refined[1])
                    _wb(d / "refined_replayed.txt", refined[2])
                meta = {
                    "unit_id": unit.unit_id,
                    "path": unit.path,
                    "language": unit.language,
                    "marker_span": list(unit.marker_span) if unit.marker_span else None,
                    "parent_unit_id": unit.structural_metadata.get("parent_unit_id"),
                    "parent_has_asymmetry": unit.structural_metadata.get("parent_has_asymmetry", False),
                    "has_refined_sides": refined is not None,
                    "escalated": outcome.accepted is None,
                    "reason": outcome.reason or "",
                }
                if outcome.accepted:
                    _wb(d / "candidate.txt", outcome.accepted.resolved_text or "")
                    meta["resolved_via"] = outcome.accepted.provenance or ""
                elif outcome.attempts:
                    _wb(d / "last_attempt.txt", outcome.attempts[-1].resolved_text or "")
                (d / "metadata.json").write_text(
                    _json_dbg.dumps(meta, indent=2), encoding="utf-8")
            except Exception:  # noqa: BLE001 — instrumentation only
                continue
