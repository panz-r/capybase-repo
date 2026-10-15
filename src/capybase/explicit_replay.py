"""M13-14 (S30-65): EXPLICIT CAPYBASE REPLAY MODE — from the
selected origin through the original failing commit, the SAME
FIXED SEQUENCE replays every commit through capybase's machinery:
patch-map transport -> replay planner -> deterministic portfolio
-> repair/model. THE CLEAN FAST-PATH IS BYPASSED, STRUCTURALLY:
the driver contains no "git applied cleanly, skip the pipeline"
branch — the sequence tuple is executed for EVERY reconstructed
commit, and git's clean result enters only as CANDIDATE MATERIAL
handed to the stages (a stage may adopt it, going THROUGH the
pipeline; the outcome records the adoption — what is
unrepresentable is skipping).

Every reconstructed commit INDEPENDENTLY satisfies the SAME
current-commit correctness and validation rules (an injected
validator — the driver owns no policy); an invalid realization
DEAD-ENDS the segment right there: later commits are unreached,
and the outcome says so (the authoritative branch's failure
reproduces on this path — the original stays authoritative per
S30-7).

No project/case-specific logic: every stage and the validator are
INJECTED; the driver owns only the fixed sequence, the material
plumbing, and the dead-end rule.
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: THE FIXED SEQUENCE (closed — construction with any other stage
#: set refuses; the order is the pipeline's own)
STAGES = (
    "patch_map_transport",
    "replay_planner",
    "deterministic_portfolio",
    "repair_or_model",
)


@dataclass
class ReplayOutcome:
    """One reconstructed commit's outcome under the explicit
    mode."""

    commit: str
    realization: str = ""        # "" = no realization (dead end)
    locally_valid: bool = False
    stages_executed: tuple = ()  # the fixed sequence, always all
    material_adopted: bool = False   # a stage ADOPTED the git-clean
    #                                  # material (through the
    #                                  # pipeline — never a skip)
    note: str = ""


class ExplicitReplayMode:
    """Drives the fixed sequence over a series segment. Stages are
    callables stage(ctx) mutating a per-commit context dict
    ({'commit', 'material', 'realization', 'material_adopted',
    ...}); the validator is validator(realization, commit) -> bool
    applying the SAME current-commit rules."""

    def __init__(self, stages: dict, validator=None):
        if tuple(sorted(stages)) != tuple(sorted(STAGES)):
            raise ValueError(
                f"the replay sequence is FIXED: exactly {STAGES} "
                f"are required (got {sorted(stages)})")
        for name, impl in stages.items():
            if not callable(impl):
                raise ValueError(
                    f"stage {name!r} is not callable — refusing at "
                    "construction, not crashing mid-replay")
        if validator is None or not callable(validator):
            # THE VALIDATION LAW: every reconstructed commit
            # independently satisfies the SAME current-commit rules
            # — a validator-less mode would make every non-empty
            # realization read locally valid (no validation = all
            # validation). Unrepresentable.
            raise ValueError(
                "a validator is REQUIRED — the explicit mode never "
                "replays without the same current-commit rules")
        self._stages = stages
        self._validator = validator

    def replay_segment(self, plan, origin_position: int,
                       through_position: int,
                       git_clean_material=None
                       ) -> list:
        """Replay commits[origin..through] inclusive. Returns the
        per-commit outcomes; the list ENDS at the first dead end
        (an invalid or unrealized commit) — later commits are
        unreached by construction."""
        if not 0 <= origin_position < len(plan.commits):
            raise ValueError("origin outside the series")
        if not origin_position <= through_position < len(
                plan.commits):
            raise ValueError("through-position outside the segment")
        material = git_clean_material or {}
        outcomes = []
        for pos in range(origin_position, through_position + 1):
            sha = plan.commits[pos].sha
            ctx = {
                "commit": sha,
                "material": material.get(sha),
                "position": pos,
                "realization": "",
                "material_adopted": False,
            }
            for stage_name in STAGES:      # the fixed sequence —
                self._stages[stage_name](ctx)   # no skip branch
            realization = ctx.get("realization", "")
            valid = bool(realization) and bool(
                self._validator(realization, sha))
            outcome = ReplayOutcome(
                commit=sha,
                realization=realization,
                locally_valid=valid,
                stages_executed=STAGES,
                material_adopted=bool(ctx.get("material_adopted")))
            outcomes.append(outcome)
            if not valid:
                outcome.note = (
                    "dead end — the realization failed the same "
                    "current-commit rules; later commits unreached")
                break
        return outcomes
