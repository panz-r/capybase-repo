"""Pipeline trigger architecture (sprint-24).

The core architectural directive: zero user configuration, typed
stages, mechanism-owned triggers, and a generic pipeline executor.

Design principles:
1. The pipeline OWNS registration and per-stage dispatch; the caller
   sequences the stages and builds each typed context
2. Mechanisms REGISTER for a stage and bring their own trigger
3. Mechanisms receive a typed stage context (never orchestrator internals)
4. The pipeline is GENERIC (stages + contexts + invocation + journaling)
5. Adding/removing a mechanism requires NO pipeline changes

Usage:
    pipeline = Pipeline(journal=orchestrator.journal)
    pipeline.register(F1Tier1Takeover())
    pipeline.register(F1CompileCleanTakeover())

    result = pipeline.execute(Stage.POST_REPAIR_EXHAUSTION, context)

Status (RR51-08): POST_REPAIR_EXHAUSTION is populated (the F1
mechanisms) and PRE_ESCALATE is EXECUTED by the orchestrator (the
no-progress rescue); the remaining stages are the migration path
(S28-85's recorded architecture debt).
"""
from __future__ import annotations

import math

import enum
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

# the routing phase's one spelling (routing_features declares it so an
# offline learner cannot mis-pair); this stage's value is that string,
# not a re-spelling of it
from capybase.routing_features import POST_CANDIDATE as _POST_CANDIDATE


# ---------------------------------------------------------------------------
# Stages: the points of the failure path a mechanism can register for.
# Nothing reads the enum's order; the caller sequences the stages.
# ---------------------------------------------------------------------------

class Stage(enum.Enum):
    """The pipeline stages. Mechanisms register for one or more; the
    enum carries no order (the caller sequences the stages, as the
    Pipeline class states)."""

    # Initial resolution: before any model call
    PRE_RESOLVE = "pre_resolve"

    # After the model produces candidates
    POST_CANDIDATE = _POST_CANDIDATE

    # After validation of a candidate (pass or fail)
    POST_VALIDATE = "post_validate"

    # Deterministic repair (brace, delimiter, symbol injection, etc.)
    REPAIR = "repair"

    # All deterministic repairs exhausted
    POST_REPAIR_EXHAUSTION = "post_repair_exhaustion"

    # Model returned empty/refused/failed
    POST_MODEL_FAILURE = "post_model_failure"

    # Before escalating to human review
    PRE_ESCALATE = "pre_escalate"


# ---------------------------------------------------------------------------
# Typed stage contexts: what the pipeline guarantees at each stage
# ---------------------------------------------------------------------------

@dataclass
class StageContext:
    """Base context — the minimum every mechanism receives."""

    path: str
    language: str | None
    step_index: int



@dataclass
class RepairExhaustedContext(StageContext):
    """All deterministic repairs exhausted — F1/pre-escalate territory."""

    spliced_buffer: str = ""
    failures: list[Any] = field(default_factory=list)
    sides: dict[str, str] = field(default_factory=dict)
    base_text: str = ""
    retry_count: int = 0
    retry_budget: int = 0
    phase2_model_used: bool = False
    # TRIAL-R83 (php-0244): the session's gate-pass cache holds
    # entries for this path — a buffer passed this session's gate
    # (the merge BUILT, however flakily). Tier-1 churn dominance's
    # premise ("no compiling merge exists; the dominant side IS the
    # merge") is refuted by this evidence and must yield.
    gate_pass_evidence: int = 0


@dataclass
class PreEscalateContext(StageContext):
    """Before escalating — last chance for a mechanism to rescue."""

    spliced_buffer: str = ""
    failures: list[Any] = field(default_factory=list)
    sides: dict[str, str] = field(default_factory=dict)
    base_text: str = ""
    escalation_reason: str = ""


# ---------------------------------------------------------------------------
# Mechanism protocol: what every mechanism implements
# ---------------------------------------------------------------------------

@runtime_checkable
class Mechanism(Protocol):
    """A self-contained resolution mechanism.

    Each mechanism declares which stage(s) it engages at and brings
    its own trigger conditions (evaluated against the stage context).
    The pipeline calls `engage(ctx)` at the right time; the mechanism
    decides whether to act.

    Contract:
    - `stage` is a Stage enum value (or list of values)
    - `name` is a unique identifier for journaling
    - `engage(ctx)` returns a MechanismResult or None (decline)
    - Mechanisms NEVER modify the context directly; they return results
    """

    @property
    def stage(self) -> Stage | list[Stage]:
        """Which stage(s) this mechanism engages at."""

    @property
    def name(self) -> str:
        """Unique identifier for journaling."""

    def engage(self, ctx: StageContext) -> "MechanismResult | None":
        """Evaluate trigger and act. Returns None to decline."""


@dataclass
class MechanismResult:
    """What a mechanism returns when it engages successfully."""

    mechanism: str
    action: str  # "accept" | "repair" | "takeover" | "escalate" | ...
    resolved_text: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Pipeline executor: the generic engine
# ---------------------------------------------------------------------------

#: RR25-34: the journal event's authoritative telemetry slots —
#: a mechanism's metadata never overwrites these; a colliding key
#: renders under mechanism_<key> instead.
_RESERVED_KEYS = frozenset(
    {"stage", "mechanism", "status", "action"})

class Pipeline:
    """Per-stage mechanism dispatcher.

    ``execute`` runs the mechanisms registered for the ONE stage handed
    to it and returns the first engagement; stage sequencing and typed
    context construction live with the caller (nothing reads the
    ``Stage`` enum's order). Journaling is built-in (every engagement
    and decline is recorded). Adding a mechanism requires NO pipeline
    changes.

    Phased execution protocol (the orchestrator's pattern at
    POST_REPAIR_EXHAUSTION): ``execute`` returns on the FIRST
    engagement, so when a caller needs mechanisms that require
    caller-provided state (compile verdicts) or must run in a specific
    order, it re-executes the stage in PHASES with later mechanisms
    latched off (``enabled = False``) until their phase. Two rules
    learned the hard way (sprint-24):

    1. A DETERMINISTIC mechanism re-engages on every re-execution —
       latch it off after its phase or it preempts the later
       mechanisms (the sea-orm preemption bug).
    2. Latches must be restored idempotently at each phase-A entry —
       an exception in a prior round must not poison the next.
    """

    def __init__(self, *, journal: Any = None):
        self._mechanisms: dict[Stage, list[Mechanism]] = {
            stage: [] for stage in Stage
        }
        self.journal = journal


    def register(self, mechanism: Mechanism) -> None:
        """Register a mechanism for its declared stage(s)."""
        stages = mechanism.stage
        if isinstance(stages, Stage):
            stages = [stages]
        for s in stages:
            # RR25-34: an accidental double registration ran the
            # mechanism TWICE per stage — the name is the identity
            if any(m.name == mechanism.name
                   for m in self._mechanisms[s]):
                raise ValueError(
                    f"mechanism {mechanism.name!r} is already "
                    f"registered for stage {s.value}")
            self._mechanisms[s].append(mechanism)

    def execute(
        self, stage: Stage, context: StageContext,
    ) -> MechanismResult | None:
        """Run all mechanisms registered for this stage.

        Returns the first engaging mechanism's result, or None if all
        declined. Mechanisms run in registration order."""
        for mech in self._mechanisms[stage]:
            result = self._try_engage(mech, stage, context)
            if result is not None:
                return result
        return None

    def _try_engage(
        self, mech: Mechanism, stage: Stage, context: StageContext,
    ) -> MechanismResult | None:
        """Call a mechanism's engage() with error handling and journaling."""
        try:
            result = mech.engage(context)
        except Exception as exc:  # noqa: BLE001 — mechanisms are best-effort
            self._journal(
                stage, mech.name, "error",
                {"error": str(exc)[:120]}, context=context)
            return None

        if result is not None:
            # RR25-34: the RESERVED telemetry keys are the
            # pipeline's own — a mechanism's metadata unpacked
            # AFTER them overwrote stage/mechanism/status/action
            # and an engaged takeover journaled as 'declined'; and
            # metadata=None crashed .items() outside the try (the
            # mechanism's error isolation broken by its RESULT)
            meta = result.metadata if isinstance(
                result.metadata, dict) else {}
            fields_out: dict[str, Any] = {}
            for k, v in meta.items():
                if not isinstance(v, (str, int, float, bool)):
                    continue
                if isinstance(v, float) and not math.isfinite(v):
                    continue
                # a colliding key renders under its own namespace,
                # never over the authoritative slot
                out_key = (f"mechanism_{k}"
                           if k in _RESERVED_KEYS else k)
                fields_out[out_key] = v
            payload = {"action": result.action, **fields_out}
            self._journal(
                stage, mech.name, "engaged", payload,
                context=context)
        else:
            self._journal(stage, mech.name, "declined", {},
                          context=context)

        return result

    def _journal(
        self, stage: Stage, name: str, status: str,
        payload: dict[str, Any], *,
        context: "StageContext | None" = None,
    ) -> None:
        """Emit a journal event if a journal is available.

        RR18-18: the execution CONTEXT rides the event's top-level
        slots (step_index, path) — the old payload-only emit left
        both None, so step- and path-filtered queries (the
        post-mortem paths) never found which mechanism fired."""
        if self.journal is None:
            return
        try:
            fields: dict[str, Any] = {}
            if context is not None:
                fields["step_index"] = context.step_index
                if context.path:
                    fields["path"] = context.path
            # RR25-34: the reserved keys win LAST — payload keys
            # colliding with the authoritative telemetry render
            # under their own namespace instead of overwriting
            body = {f"mechanism_{k}": v
                    for k, v in payload.items()
                    if k in _RESERVED_KEYS}
            body.update(payload)
            body.update({"stage": stage.value,
                         "mechanism": name, "status": status})
            self.journal.emit(
                "pipeline_mechanism", body, **fields,
            )
        except Exception:  # noqa: BLE001 — journaling is best-effort
            pass
