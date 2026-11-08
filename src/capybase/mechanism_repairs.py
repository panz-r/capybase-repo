"""Deterministic repair mechanisms for the typed registry (stage 2, item 9).

The pattern proof: one orchestrator-inline repair extracted behind the
mechanisms.py registry architecture. The orchestrator constructs the
typed context; the mechanism owns its trigger + edit + evidence — no
orchestrator internals touched.
"""

from __future__ import annotations

from capybase.pipeline import MechanismResult, RepairContext, Stage
from capybase.conflict_model import CandidateResolution


class StorageClassRelocationMechanism:
    """Relocate a misplaced function declaration to file scope (C/C++).

    Trigger: gcc's ``invalid storage class for function X`` — the model's
    merge declared X inside a function body. Remove the misplaced
    declaration and re-place it at file scope via
    ``inject_symbol_declaration``. The next round's C1 derived-prototype
    can also re-place it; this rung short-circuits the round trip
    (redis-0013's wf trace: two rounds burned reaching the state C1
    could fix).

    Whole-file-unit contract: returns a whole-file candidate; the
    compiler re-gates it.
    """

    def __init__(self, *, tried_sigs: set[str] | None = None):
        # RR26-03: COPIED — a caller's set is the caller's; the
        # mechanism's no-repeat guard must never mutate (or alias)
        # external state. RF-702: the guard is the OutcomeLatch —
        # consume only on OUTCOME (RR34-02's arm-on-outcome law as
        # the only expressible shape).
        from capybase.outcome_latch import OutcomeLatch
        self._tried = OutcomeLatch(tried_sigs)
        self.enabled = True

    @property
    def stage(self) -> Stage:
        return Stage.REPAIR

    @property
    def name(self) -> str:
        return "storage_class_relocation"

    def engage(self, ctx: RepairContext) -> MechanismResult | None:
        if not isinstance(ctx, RepairContext) or not self.enabled:
            return None
        failure_text = "\n".join(
            str(getattr(f, "message", "")) for f in (ctx.failures or []))
        if "invalid storage class for function" not in failure_text:
            return None  # not this mechanism's shape

        from capybase.verification import (
            find_misplaced_declaration,
            inject_symbol_declaration,
        )
        spliced = ctx.spliced_buffer
        if not spliced:
            return None
        mis = find_misplaced_declaration(spliced, failure_text)
        if mis is None:
            return None
        # RR19-68: the no-repeat guard the constructor's tried_sigs
        # parameter always implied — a relocation that did not clear
        # the diagnostic must not re-engage the SAME declaration
        # forever.
        decl_sig = mis[1].strip()
        # RR26-03: scoped by FILE — the same header declaration
        # misplaced in two files of one rebase series (the common
        # macro shape) left the second file unrepaired: file A's
        # signature aborted file B's attempt at the door
        tried_key = f"{ctx.path}:{decl_sig}"
        if not self._tried.due(tried_key):
            return None
        # RR34-01: ONE grid — the finder indexes split("\n") space;
        # popping on split(nl) SHIFTED the index on mixed-ending
        # buffers (any CRLF plus tool-spliced bare-\n lines —
        # live-probed: int w(void); popped for int q's index,
        # re-injected at file scope, and SHIPPED) while the bounds
        # check caught only the out-of-range subcase. Pop and rejoin
        # on the finder's own grid (RF-701: union_text.line_cells —
        # cells keep their own \r, the join is byte-exact for LF,
        # CRLF, and mixed; RR26-03's convention-survival intent,
        # now true end-to-end).
        from capybase.union_text import join_cells, line_cells
        lines = line_cells(spliced)
        if not 0 <= mis[0] < len(lines):
            return None
        lines.pop(mis[0])
        # RR40-11: inject the finder's declaration (through its ';') —
        # the raw popped cell carries any trailing comment, which the
        # injector's ';' test refuses
        decl = mis[1]
        relocated = inject_symbol_declaration(
            join_cells(lines), decl, ctx.language)
        if relocated is None:
            return None
        # RR34-02: arm on OUTCOME — the latch used to fire before the
        # bounds check and the fallible inject, so a non-attempt
        # (bounds decline, dedup/malformed None) permanently consumed
        # the one-shot mechanism; a later round with an evolved
        # buffer and a genuinely relocatable declaration declined at
        # the door forever. RF-702: consume() is the latch's own
        # outcome-arming shape.
        self._tried.consume(tried_key)
        # RR19-68: RepairContext carries path/language/step_index —
        # not a unit. The unit reference (for the whole-file metadata)
        # is OPTIONAL: a caller that stashes the unit on the context
        # gets the model_copy'd whole-file twin; without one the
        # candidate keys on the context's own path.
        unit = getattr(ctx, "unit", None)
        unit_id = getattr(unit, "unit_id", None) or f"{ctx.path}:wf"
        wf_unit = unit.model_copy(
            update={"marker_span": None, "unit_kind": "whole_file"}) \
            if hasattr(unit, "model_copy") else None
        candidate = CandidateResolution(
            candidate_id=f"{unit_id}:stcreloc",
            unit_id=unit_id,
            model_name="deterministic",
            resolved_text=relocated,
            prompt_version="deterministic_storage_class_relocation",
            # RR26-03: the mechanism's OWN tag — langs.py carries a
            # dedicated safety calibration for it; the hardcoded
            # symbol-injection stamp misattributed every relocation
            # to C1 prototype injection in telemetry and acceptance
            provenance="deterministic_storage_class_relocation",
            self_reported_confidence=0.0,
            explanation=(
                f"storage-class relocation: moved misplaced declaration "
                f"to file scope: {decl[:80]}"),
        )
        return MechanismResult(
            mechanism=self.name,
            action="repair",
            resolved_text=relocated,
            metadata={
                "kind": "storage_class_relocation",
                "line": mis[0] + 1,
                "declaration": decl[:120],
                "unit": wf_unit,
                "candidate": candidate,
            },
        )
