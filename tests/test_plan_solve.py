"""M8 / RP4 (S29-313b, M8-D): the whole-commit constraint solver —
the AMBIGUITY-DISAPPEARS-JOINTLY property (the registration's own
example), each of the seven hard constraints biting, and the
unique/defer/infeasible verdicts.
"""

from __future__ import annotations

from capybase.plan_solve import (
    PlanCandidate,
    solve_commit,
)
from capybase.replay_plan import (
    ReplayObligationState,
    ReplayOperation,
)

UNIVERSE = ("compute", "compute_fast", "compute_v2", "send",
            "send_fast")


def _op(oid, content, via="direct", span=(3, 3), file="f.py"):
    return ReplayOperation(
        obligation_id=oid, file=file, span=span,
        content=tuple(content), via=via)


def _transformed(oid, content, old, new, span=(3, 3)):
    op = _op(oid, content, via=f"transform:{old}->{new}",
             span=span)
    return PlanCandidate.from_operation(op, UNIVERSE)


def _direct(oid, content, span=(3, 3), file="f.py"):
    op = _op(oid, content, span=span, file=file)
    return PlanCandidate.from_operation(op, UNIVERSE)


def _residual(oid):
    return PlanCandidate(state=ReplayObligationState.RESIDUAL)


def test_ambiguity_disappears_jointly():
    """THE registration's example, faithfully: O1:A/B + O2:C/D +
    O3:E/F — LOCALLY every unit is ambiguous, and only one global
    combination survives. O1 and O3 each waver between
    compute->fast and compute->v2; O2 wavers between transporting
    the stale call and transforming it; the jointly-decided
    evolution (constraint 4 prunes O2-direct while any other unit
    transforms compute) and symbol consistency (constraint 3
    forces O1 and O3 to agree with each other) leave exactly one
    plan — the UNIQUE deterministic answer despite local
    ambiguity."""
    o1_fast = _transformed("O1", ["x = compute_fast(a)"],
                           "compute", "compute_fast")
    o1_v2 = _transformed("O1", ["x = compute_v2(a)"],
                         "compute", "compute_v2")
    o2_direct = _direct("O2", ["y = compute(b)"], span=(8, 8))
    o2_fast = _transformed("O2", ["y = compute_fast(b)"],
                           "compute", "compute_fast", span=(8, 8))
    o3_fast = _transformed("O3", ["z = compute_fast(c)"],
                           "compute", "compute_fast", span=(9, 9))
    o3_v2 = _transformed("O3", ["z = compute_v2(c)"],
                         "compute", "compute_v2", span=(9, 9))
    report = solve_commit([
        ("O1", [o1_fast, o1_v2]),
        ("O2", [o2_direct, o2_fast]),
        ("O3", [o3_fast, o3_v2]),
    ])
    assert report.verdict == "unique"
    sol = report.solutions[0]
    assert sol["O1"] is o1_fast
    assert sol["O2"] is o2_fast   # the stale-call transport pruned
    assert sol["O3"] is o3_fast   # by the jointly-decided evolution
    assert any("transformation_compatibility" in r
               for r in report.pruned.get("O2", []))


def test_symbol_evolution_consistency_bites():
    """O1 transforms compute->compute_fast while O2 transforms
    compute->compute_v2: inconsistent — no solution pairs them, and
    the cross combination defers."""
    a = _transformed("O1", ["x = compute_fast(a)"],
                     "compute", "compute_fast")
    b = _transformed("O1", ["x = compute_v2(a)"],
                     "compute", "compute_v2")
    c = _transformed("O2", ["y = compute_fast(b)"],
                     "compute", "compute_fast", span=(8, 8))
    d = _transformed("O2", ["y = compute_v2(b)"],
                     "compute", "compute_v2", span=(8, 8))
    report = solve_commit([("O1", [a, b]), ("O2", [c, d])])
    assert report.verdict == "defer"     # two global solutions
    assert len(report.solutions) == 2    # fast+fast and v2+v2 only
    pairs = {tuple(sorted(
        f"{old}->{new}" for old, new in sol["O1"].transforms))
        for sol in report.solutions}
    assert pairs == {("compute->compute_fast",),
                     ("compute->compute_v2",)}


def test_non_overlap_and_target_preservation_bite():
    overlapping_a = _direct("O1", ["a"], span=(3, 5))
    overlapping_b = _direct("O2", ["b"], span=(4, 6))
    report = solve_commit([
        ("O1", [overlapping_a]),
        ("O2", [overlapping_b, _residual("O2")])])
    assert report.verdict == "unique"
    assert report.solutions[0]["O2"].state == \
        ReplayObligationState.RESIDUAL
    assert any("operation_non_overlap" in r
               for r in report.pruned.get("O2", []))
    # target preservation: the op writes outside the declared region
    runaway = _direct("O1", ["x"], span=(10, 12))
    report2 = solve_commit([("O1", [runaway, _residual("O1")])],
                           target_spans={"O1": (3, 5)})
    assert report2.solutions[0]["O1"].state == \
        ReplayObligationState.RESIDUAL
    assert any("target_preservation" in r
               for r in report2.pruned.get("O1", []))


def test_decl_def_and_mapping_consistency_bite():
    """Two ops defining the same symbol differently conflict; twins
    sharing a source span disagreeing on producing an edit
    conflict."""
    a = PlanCandidate.from_operation(
        _op("O1", ["def compute_fast(a):", "    return a"]),
        UNIVERSE)
    b = PlanCandidate.from_operation(
        _op("O2", ["def compute_fast(a):", "    return b"],
             span=(8, 9)), UNIVERSE)
    report = solve_commit([
        ("O1", [a, _residual("O1")]),
        ("O2", [b, _residual("O2")])])
    sol = report.solutions[0]
    assert not (sol["O1"].operation and sol["O2"].operation)
    assert any("decl_def_compatibility" in r
               for rs in report.pruned.values() for r in rs)
    # twins sharing a source span: one transported, one satisfied
    twin_edit = _direct("O3", ["x"], span=(3, 3))
    twin_noedit = PlanCandidate(
        state=ReplayObligationState.ALREADY_SATISFIED)
    report2 = solve_commit([
        ("O3", [twin_edit]),
        ("O4", [twin_noedit])],
        source_spans={"O3": (10, 12), "O4": (10, 12)})
    assert report2.verdict == "infeasible"
    assert any("mapping_consistency" in r
               for rs in report2.pruned.values() for r in rs)


def test_infeasible_and_defer_verdicts():
    assert solve_commit([]).verdict == "unique"   # vacuous
    both = _direct("O1", ["x"], span=(3, 3))
    report = solve_commit([("O1", [both])])
    assert report.verdict == "unique"
    two = _direct("O1", ["x"], span=(3, 3))
    two_b = _direct("O1", ["y"], span=(3, 3))
    report2 = solve_commit([("O1", [two, two_b])])
    assert report2.verdict == "defer"
    assert len(report2.solutions) == 2


def test_constraint_four_is_universe_independent():
    """The review's catch: the jointly-decided evolution scans the
    operation CONTENT (the ground truth), never the precomputed
    uses — an empty caller universe must not silently switch it
    off (the probe: a stale call coexisted 'uniquely' with its own
    evolution)."""
    from capybase.replay_plan import ReplayOperation

    def op(oid, content, via):
        return ReplayOperation(
            obligation_id=oid, file="f.py",
            span=(3, 3) if oid == "O1" else (8, 8),
            content=tuple(content), via=via)

    a = PlanCandidate.from_operation(
        op("O1", ["x = compute_fast(a)"],
           "transform:compute->compute_fast"), [])   # NO universe
    b = PlanCandidate.from_operation(
        op("O2", ["y = compute(b)"], "direct"), [])
    assert b.uses == ()            # the precompute is empty...
    report = solve_commit([("O1", [a]), ("O2", [b, _residual("O2")])])
    # ...but the constraint still bites: the stale-call transport
    # pruned, O2 falls to residual, the plan is unique WITHOUT the
    # stale call
    assert report.verdict == "unique"
    assert report.solutions[0]["O2"].operation is None
    assert any("transformation_compatibility" in r
               for r in report.pruned.get("O2", []))


def test_rr_n21_duplicate_insertions_collide():
    """RR-N-21: two insertions at the same line ((k,k-1) empty
    spans) collide in the solver — the naive overlap test evaluated
    k-1 < k and let the duplicates coexist in a 'unique' plan."""
    a = _direct("O1", ["x = 1"], span=(4, 3))
    b = _direct("O2", ["y = 2"], span=(4, 3))
    report = solve_commit([("O1", [a]), ("O2", [b])])
    assert report.verdict == "infeasible"
    assert any("operation_non_overlap" in r
               for rs in report.pruned.values() for r in rs)
    # distinct insertion boundaries stay free — the collision is
    # the SAME-LINE duplicate, not insertions per se
    c = _direct("O3", ["z = 3"], span=(4, 3))
    d = _direct("O4", ["w = 4"], span=(6, 5))
    assert solve_commit(
        [("O3", [c]), ("O4", [d])]).verdict == "unique"


def test_rr16_41_duplicate_definitions_scope_to_one_file():
    """RR16-41: defines carries BARE symbol names, and the duplicate
    definition constraint intersected them globally — 'def
    validate():' in src/foo/config.py and the same name in
    src/bar/config.py read as ONE duplicate definition, pruning
    every assignment and infeasible-ing clean multi-file commits
    (probe pre-fix: verdict 'infeasible', pruned 'decl_def_
    compatibility: O2 and O1 both define validate'). The constraint
    scopes by file now, like its sibling operation_non_overlap."""
    a = _direct("O1", ["def validate(x):", "    return x"],
                file="src/foo/config.py")
    b = _direct("O2", ["def validate(y):", "    return y"],
                file="src/bar/config.py")
    report = solve_commit([("O1", [a]), ("O2", [b])])
    assert report.verdict == "unique"
    assert not report.pruned
    # same file, same name: still the hard conflict
    c = _direct("O3", ["def validate(x):", "    return x"],
                file="same.py")
    d = _direct("O4", ["def validate(y):", "    return y"],
                file="same.py", span=(9, 9))
    r2 = solve_commit([("O3", [c]), ("O4", [d])])
    assert r2.verdict == "infeasible"
    assert any("decl_def_compatibility" in r
               for rs in r2.pruned.values() for r in rs)


def test_rr18_27_modifiers_and_go_keywords_define():
    """RR18-27 (fails pre-fix): _DEFINE_RE required the bare keyword
    at line start, so async def / pub fn / pub(crate) fn / export
    function / export class / Go func / enum / trait declarations
    all produced defines=() — and constraint 5 (no duplicate
    definitions) was silently bypassed for exactly the modern
    declaration shapes."""
    from capybase.plan_solve import _DEFINE_RE
    assert _DEFINE_RE.match("async def handle_event(e):").group(1) \
        == "handle_event"
    assert _DEFINE_RE.match("pub async fn handle_event() {").group(1) \
        == "handle_event"
    assert _DEFINE_RE.match("pub(crate) fn helper()").group(1) \
        == "helper"
    assert _DEFINE_RE.match(
        "export default function fetchUser() {").group(1) \
        == "fetchUser"
    assert _DEFINE_RE.match("export class User {").group(1) == "User"
    assert _DEFINE_RE.match("func fetchUser() {").group(1) \
        == "fetchUser"
    assert _DEFINE_RE.match("enum Color {").group(1) == "Color"
    assert _DEFINE_RE.match("trait Sink {").group(1) == "Sink"
    # prefix-lookalike identifiers must NOT define
    for neg in ("deferred = 1", "funcy = 1", "exports data",
                "default = 0"):
        assert not _DEFINE_RE.match(neg), neg


def test_rr18_27_duplicate_async_defs_now_conflict():
    """The solver-level victim: pre-fix, two ops both defining
    `async def handle_event` in the same file were jointly chosen
    (defines empty on both sides, constraint 5 a no-op). Post-fix
    the pair prunes and NO solution carries both operations."""
    a = PlanCandidate.from_operation(
        _op("O1", ["async def handle_event(e):", "    return 1"]),
        UNIVERSE)
    b = PlanCandidate.from_operation(
        _op("O2", ["async def handle_event(e):", "    return 2"],
            span=(9, 9)), UNIVERSE)
    report = solve_commit([
        ("O1", [a, _residual("O1")]),
        ("O2", [b, _residual("O2")])])
    assert any("decl_def_compatibility" in r
               for rs in report.pruned.values() for r in rs)
    for sol in report.solutions:
        chosen = [sol[o].operation for o in ("O1", "O2")]
        assert sum(c is not None for c in chosen) <= 1, \
            "duplicate-definition pair jointly chosen"


def test_rr18_27_review_pub_space_crate_form():
    """REVIEW CATCH on RR18-27: the modifier grammar required `pub`
    immediately followed by the visibility paren — Rust also accepts
    `pub (crate)` with a space (hand-written code), which fell
    through to defines=() and re-opened the duplicate-definition
    bypass for exactly that spelling."""
    from capybase.plan_solve import _DEFINE_RE
    assert _DEFINE_RE.match("pub (crate) fn helper():").group(1) \
        == "helper"
    assert _DEFINE_RE.match("pub (crate) struct S {").group(1) == "S"
    assert _DEFINE_RE.match("pub(crate) fn helper():").group(1) \
        == "helper"   # canonical form unchanged
