"""Pipeline mechanisms (sprint-24).

Each mechanism is self-contained: trigger conditions + repair action +
safety check. Mechanisms register for a pipeline stage and receive a
typed stage context. They never touch orchestrator internals.

The first mechanism (F1Tier1Takeover) is the proof of concept for
the pipeline architecture. Others migrate progressively.
"""
from __future__ import annotations

from capybase.pipeline import (
    MechanismResult,
    PreEscalateContext,
    RepairExhaustedContext,
    Stage,
    StageContext,
)


def _side_churn(base_text: str, side_text: str) -> int:
    """Changed-line count of a side vs base (both directions)."""
    from capybase.merge_intent import side_churn
    return side_churn(base_text, side_text)


#: The merge side names a compile-verdict dictionary may carry.
_SIDE_NAMES = ("current", "replayed")


def _compiling_named_sides(verdicts: dict[str, bool]) -> list[str]:
    """The verdict keys that are true AND name a merge side — ONE
    filter for both readers (F1CompileCleanTakeover,
    ChurnFallbackTakeover). A verdict dictionary may carry other true
    keys ('base': True beside the two — the shape the compile-clean
    twin's own test feeds it); a reader that counts every true key
    reads it as "not exactly both" and declines what both sides
    compiled for."""
    return [side for side, ok in verdicts.items()
            if ok and side in _SIDE_NAMES]


class F1Tier1Takeover:
    """F1 tier-1: deterministic near-one-sided takeover.

    Trigger: when one side's churn vs base is ≤ threshold (30
    double-counted = 15 changed lines), the other side IS the merge.
    Safety: the takeover side must pass the compile gate.

    Stage: POST_REPAIR_EXHAUSTION — after all deterministic repairs
    and the wholesale floor have declined.
    """

    def __init__(self, *, churn_threshold: int = 30):
        self.churn_threshold = churn_threshold
        # The orchestrator's phased execution re-runs the stage after
        # Phase A; tier-1 is deterministic and already had its shot (its
        # pick failing the compile gate means the LATER mechanisms must
        # run — but Pipeline.execute returns on first engagement, so a
        # re-engaging tier-1 would preempt compile-clean/the ballot/the
        # fallback from ever running). Disabled outside Phase A.
        self.enabled = True

    @property
    def stage(self) -> Stage:
        return Stage.POST_REPAIR_EXHAUSTION

    @property
    def name(self) -> str:
        return "f1_tier1_takeover"

    def engage(self, ctx: StageContext) -> MechanismResult | None:
        """Evaluate the near-one-sided trigger and return a takeover."""
        if not isinstance(ctx, RepairExhaustedContext):
            return None
        if not self.enabled:
            return None
        if not ctx.sides:
            return None

        current = ctx.sides.get("current", "")
        replayed = ctx.sides.get("replayed", "")
        if not current.strip() or not replayed.strip():
            return None

        # TRIAL-R83 (php-0244): THE BUILT-ONCE YIELD. The takeover's
        # doctrine is "one side barely changed, the other side IS the
        # merge" — premised on NO compiling merge existing. A session
        # gate-pass entry REFUTES the premise: a merge built this
        # session (php-0244's was rescued THREE times through the
        # same gate before a flaky sibling header and the rescue
        # repeat-cap starved it into this takeover's path). Yield —
        # the later stages (compile-clean with BOTH sides probed,
        # the tier-2 ballot) or the honest escalation own the case;
        # a side-copy never replaces a merge that has compiled. The
        # census line rides the orchestrator's context construction
        # (the mechanism protocol carries no journal of its own).
        if getattr(ctx, "gate_pass_evidence", 0) > 0:
            return None

        c_churn = _side_churn(ctx.base_text, current)
        r_churn = _side_churn(ctx.base_text, replayed)
        min_churn = min(c_churn, r_churn)
        max_churn = max(c_churn, r_churn)

        # Match the inline _near_one_sided_takeover semantics exactly: the
        # winner must have actually changed (max > 0) — both sides ≈ base
        # means no conflict content to take over.
        if min_churn > self.churn_threshold or max_churn == 0:
            return None  # Both sides changed significantly → tier-2
        # RR19-59: EQUAL churn with DIFFERING sides is two-sided — the
        # doctrine's premise ("that side barely changed") needs ASYMMETRY;
        # the old tie-break silently took replayed and erased current's
        # changes. Identical sides keep the takeover (either side is the
        # same text — nothing is erased).
        if c_churn == r_churn and current != replayed:
            return None  # symmetric conflict → tier-2 adjudication
        # RR25-35: NEAR-symmetric is symmetric — the doctrine's
        # premise ('that side barely changed') needs ASYMMETRY, and
        # 28-vs-30 churn (14 vs 15 changed lines) erased the
        # smaller side's whole rewrite without tier-2 ever seeing
        # it; the shared near-tie test is the law here too
        # (min_churn == 0 is the genuinely one-sided shape — a side
        # identical to base, which is no tie)
        from capybase.merge_intent import churn_near_tie
        if (min_churn > 0 and current != replayed
                and churn_near_tie(c_churn, r_churn)):
            return None  # near-symmetric conflict → tier-2

        # Take the high-churn side (the low-churn side ≈ base)
        side = "current" if c_churn > r_churn else "replayed"
        text = ctx.sides[side]

        if not text.strip():
            return None

        return MechanismResult(
            mechanism=self.name,
            action="takeover",
            resolved_text=text,
            metadata={
                "side": side,
                "churn_current": c_churn,
                "churn_replayed": r_churn,
                "threshold": self.churn_threshold,
            },
        )


class F1CompileCleanTakeover:
    """F1 compile-clean override: if exactly one pristine side compiles
    and the merge doesn't, take the compiling side regardless of churn.

    Trigger: one side compiles cleanly, the spliced buffer doesn't.
    Safety: the compiler validates the takeover directly.

    The compile check is done by the CALLER (the orchestrator/pipeline
    provides `compiling_sides: dict[str, bool]` in the metadata). This
    mechanism reads the verdicts and takes the compiling side.

    Stages: POST_REPAIR_EXHAUSTION (after tier-1's churn check, the
    whole-file repair path) and PRE_ESCALATE (the unit-level no-progress
    rescue — the same decision at the last chance before escalation).
    """

    def __init__(self, *, compiling_sides: dict[str, bool] | None = None):
        self._compiling_sides = compiling_sides or {}
        self._scope_path: "str | None" = None

    @property
    def stage(self) -> list[Stage]:
        return [Stage.POST_REPAIR_EXHAUSTION, Stage.PRE_ESCALATE]

    @property
    def name(self) -> str:
        return "f1_compile_clean_takeover"

    def set_compiling_sides(self, verdicts: dict[str, bool],
                            *, path: "str | None" = None) -> None:
        """Called by the orchestrator before pipeline execution.
        RR25-35: ``path`` scopes the verdicts — a verdict set for
        file A never authorizes a takeover of file B (the unscoped
        state leaked across POST_REPAIR_EXHAUSTION and
        PRE_ESCALATE); ``None`` leaves the legacy unscoped shape."""
        self._compiling_sides = verdicts
        self._scope_path = path

    def engage(self, ctx: StageContext) -> MechanismResult | None:
        """Evaluate the compile-clean trigger."""
        if not isinstance(ctx, (RepairExhaustedContext, PreEscalateContext)):
            return None
        if not ctx.sides or not self._compiling_sides:
            return None
        if (self._scope_path is not None
                and self._scope_path != ctx.path):
            return None  # another file's verdicts — not ours

        compiling = _compiling_named_sides(self._compiling_sides)
        if len(compiling) != 1:
            return None  # 0 or 2 compiling sides → no clear winner

        side = compiling[0]
        text = ctx.sides.get(side, "")
        if not text.strip():
            return None

        return MechanismResult(
            mechanism=self.name,
            action="takeover",
            resolved_text=text,
            metadata={
                "side": side,
                "reason": "compile_clean_override",
                "compiling_sides": dict(self._compiling_sides),
            },
        )


class F1Tier2Adjudication:
    """F1 tier-2: LLM subsumption adjudication for symmetric shapes.

    Trigger: tier-1's churn check declined (both sides changed
    significantly) — an LLM decides whether one side subsumes the
    other. The decision callable is INJECTED by the orchestrator
    (dependency injection: mechanisms never touch orchestrator
    internals); it takes ``(path, language, base_text, sides)`` and
    returns the chosen side name or None.

    Stage: POST_REPAIR_EXHAUSTION, after tier-1 and the compile-clean
    override. The orchestrator compile-gates and lands the result (the
    same contract as the other takeover mechanisms).
    """

    def __init__(self, decide):
        self._decide = decide
        # The orchestrator's two-phase execution re-runs the stage after
        # injecting compile verdicts; the LLM ballot must not fire twice
        # for the same exhaustion point. Disabled during Phase B.
        self.enabled = True

    @property
    def stage(self) -> Stage:
        return Stage.POST_REPAIR_EXHAUSTION

    @property
    def name(self) -> str:
        return "f1_tier2_adjudication"

    def engage(self, ctx: StageContext) -> MechanismResult | None:
        if not isinstance(ctx, RepairExhaustedContext):
            return None
        if not self.enabled:
            return None
        if not ctx.sides:
            return None
        try:
            side = self._decide(ctx.path, ctx.language, ctx.base_text, ctx.sides)
        except Exception:  # noqa: BLE001 — adjudication is best-effort
            return None
        if side not in ("current", "replayed"):
            return None
        text = ctx.sides.get(side, "")
        if not text.strip():
            return None
        return MechanismResult(
            mechanism=self.name,
            action="takeover",
            resolved_text=text,
            metadata={"side": side},
        )


class ChurnFallbackTakeover:
    """Deterministic churn fallback when adjudication is unavailable.

    Trigger: BOTH pristine sides passed the compile probes but the tier-2
    ballot declined/died (redis-0049: the LLM call hit the case wall
    deadline; redis-0013: same shape after the C1 injection fixed the
    compile). Either side compiles; the churn heuristic — the same one
    _adjudicate_whole_side trusts when the model is unparseable — picks
    without another LLM round-trip.

    The compile verdicts are caller-provided (the same injection pattern
    as F1CompileCleanTakeover); engages only when exactly both sides
    compile.

    Stage: POST_REPAIR_EXHAUSTION, after the tier-2 ballot.
    """

    def __init__(self, *, compiling_sides: dict[str, bool] | None = None):
        self._compiling_sides = compiling_sides or {}
        self._scope_path: "str | None" = None

    @property
    def stage(self) -> Stage:
        return Stage.POST_REPAIR_EXHAUSTION

    @property
    def name(self) -> str:
        return "churn_fallback_takeover"

    def set_compiling_sides(self, verdicts: dict[str, bool],
                            *, path: "str | None" = None) -> None:
        """RR25-35 (the review's completion): same scoping law as
        F1CompileCleanTakeover — a verdict set for file A never
        authorizes a takeover of file B."""
        self._compiling_sides = verdicts
        self._scope_path = path

    def engage(self, ctx: StageContext) -> MechanismResult | None:
        if not isinstance(ctx, RepairExhaustedContext):
            return None
        if not ctx.sides or not self._compiling_sides:
            return None
        if (self._scope_path is not None
                and self._scope_path != ctx.path):
            return None  # another file's verdicts — not ours
        compiling = _compiling_named_sides(self._compiling_sides)
        if sorted(compiling) != ["current", "replayed"]:
            return None  # not exactly both — compile-clean/tier-2 territory
        from capybase.merge_intent import churn_near_tie, side_churn

        c = side_churn(ctx.base_text, ctx.sides.get("current", ""))
        r = side_churn(ctx.base_text, ctx.sides.get("replayed", ""))
        # _whole_side_heuristic's exact policy (the shared near-tie
        # ratio, corpus-validated on the four whole-file cases): massive
        # asymmetry → the higher-churn side carries the merge intent;
        # near-symmetric (or both ≈ base) → replayed, the commit being
        # applied.
        if churn_near_tie(c, r):
            side = "replayed"
        else:
            side = "current" if c > r else "replayed"
        text = ctx.sides.get(side, "")
        if not text.strip():
            return None
        return MechanismResult(
            mechanism=self.name,
            action="takeover",
            resolved_text=text,
            metadata={"side": side, "churn_current": c, "churn_replayed": r},
        )
