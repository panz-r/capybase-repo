"""M13-15 (S30-66): FEED COUNTEREXAMPLES BACKWARD — the
SeriesCounterexample enters reconsideration as RANKING/REPAIR
evidence, under one law above all:

VIOLATING A SERIES CONSTRAINT CAN ELIMINATE A CANDIDATE FROM THIS
SPECULATIVE SEARCH, BUT NEVER TURN A LOCALLY VALID CANDIDATE INTO
A CURRENT-INVALID ONE. admit_candidate() takes the local verdict
as an INPUT and returns it UNTOUCHED: eliminations live in their
own field, the decision vocabulary keeps "locally_invalid" and
"eliminated_from_speculative_search" distinct, and current
obligations/validation/semantic checks remain mandatory and
OUTRANK (a locally-invalid candidate is decided so regardless of
constraint satisfaction — the violations are recorded, never
rewritten into the reason).

SERIES COMPATIBILITY CONSTRAINTS are deterministic and
machine-checkable: derive_constraints() walks a counterexample's
implicated symbols/regions and demands each maintain a MAPPABLE
EVOLUTION PATH (a later commit demonstrably edits the entity —
the dependency path is the justification). The checker asks the
CALLER's per-entity maintainability map (the constraint layer
never inspects candidate trees — that machinery arrives with
orchestrator adoption).

MODEL TASK PACKAGING: model_task_package() builds the ask from
the counterexample's bounded MODEL_CONTEXT view (M13-11) plus the
dependency path and the failing edit — "a minimal current-valid
alternative" — and the ask NEVER instructs weakening validation
(current checks outrank; the text says so).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from capybase.series_counterexample import MODEL_CONTEXT
from capybase.series_plan import SENSITIVE

#: the admission decisions (closed)
ADMITTED = "admitted"
ELIMINATED = "eliminated_from_speculative_search"
LOCALLY_INVALID = "locally_invalid"

#: the constraint kinds (closed)
MAPPABLE_EVOLUTION = "mappable_evolution"


@dataclass
class SeriesConstraint:
    """One machine-checkable series compatibility constraint."""

    kind: str                     # MAPPABLE_EVOLUTION (closed set)
    entity: str                   # what must stay mappable
    justification: str            # the witness family + path
    source_counterexample: str    # the id it derives from


def derive_constraints(counterexample,
                       dmap=None) -> list[SeriesConstraint]:
    """Derive series compatibility constraints from a
    SeriesCounterexample: every implicated symbol/region that a
    later commit demonstrably edits must maintain a mappable
    evolution path. When a DownstreamMap is supplied, only
    entities the map marks SENSITIVE get constraints (the
    demonstrable-edit evidence); without a map, the
    counterexample's own implicated lists are the evidence."""
    out: list[SeriesConstraint] = []
    justification = (
        f"counterexample {counterexample.counterexample_id}: "
        f"{counterexample.failure_family} at "
        f"{counterexample.originating_commit[:8]} — dependency "
        f"path length "
        f"{len(counterexample.dependency_path)}")
    if dmap is not None:
        entities = [r for r in dmap.regions
                    if dmap.sensitivity(r) == SENSITIVE]
    else:
        entities = list(counterexample.implicated_symbols) + [
            r for r in counterexample.implicated_regions
            if not r.startswith("sym:")]
    seen = set()
    for entity in entities:
        if entity in seen:
            continue
        seen.add(entity)
        out.append(SeriesConstraint(
            kind=MAPPABLE_EVOLUTION,
            entity=entity,
            justification=justification,
            source_counterexample=counterexample.counterexample_id))
    return out


def violated_constraints(constraints, maintains: dict) -> list:
    """The machine check: `maintains` maps entity -> bool (does
    this candidate keep a mappable evolution path for it?). An
    entity absent from the map is NOT maintained — fail closed."""
    return [c for c in constraints
            if maintains.get(c.entity) is not True]


@dataclass
class SpeculativeAdmission:
    """The admission verdict — the local verdict is carried
    UNTOUCHED; eliminations live in their own field."""

    locally_valid: bool       # the CURRENT verdict, never flipped
    eliminated: bool          # from THIS speculative search only
    decision: str             # ADMITTED | ELIMINATED | LOCAL_INVALID
    violations: list = field(default_factory=list)
    note: str = ""


def admit_candidate(local_verdict: bool,
                    violations: list) -> SpeculativeAdmission:
    """THE LAW'S SEAT: violations eliminate from the speculative
    search; they NEVER turn a locally valid candidate into a
    current-invalid one, and current validation OUTRANKS — a
    locally-invalid candidate is decided so regardless."""
    if not local_verdict:
        return SpeculativeAdmission(
            locally_valid=False, eliminated=False,
            decision=LOCALLY_INVALID, violations=list(violations),
            note=("current validation outranks — the local "
                  "invalidity stands; the series violations are "
                  "recorded, never rewritten into the reason"))
    if violations:
        return SpeculativeAdmission(
            locally_valid=True, eliminated=True,
            decision=ELIMINATED, violations=list(violations),
            note=("eliminated from THIS speculative search — the "
                  "local validity stands untouched"))
    return SpeculativeAdmission(
        locally_valid=True, eliminated=False, decision=ADMITTED)


#: the model-task ask — fixed text, never caller-composed, and it
#: never instructs weakening validation
_THE_ASK = (
    "produce a MINIMAL CURRENT-VALID alternative realization for "
    "the implicated earlier commit: it must satisfy the same "
    "current-commit correctness and validation rules in full "
    "(current checks outrank every series consideration) while "
    "keeping the implicated entities mappable for the later "
    "failing edit")


def model_task_package(counterexample, fabric) -> dict:
    """The model task's bounded material: the MODEL_CONTEXT view
    (witness truncated per M13-11's bound), the dependency path,
    the failing edit, and the fixed ask. Only RECORDED
    counterexamples package — an unstamped one has no id, no
    provenance, and no business becoming a model task."""
    if not counterexample.counterexample_id:
        raise ValueError(
            "only recorded counterexamples package — an unstamped "
            "one has no id and no provenance")
    view = fabric.view(counterexample, MODEL_CONTEXT)
    return {
        "view": view,
        "dependency_path": [
            (later, earlier) for later, earlier, _
            in counterexample.dependency_path],
        "failing_edit": counterexample.originating_commit,
        "ask": _THE_ASK,
        "counterexample_id": counterexample.counterexample_id,
        "statement": counterexample.statement,
    }
