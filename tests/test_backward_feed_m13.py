"""M13-15 (S30-66): FEED COUNTEREXAMPLES BACKWARD — the
registration's laws pinned: THE ELIMINATION-NEVER-FLIPS LAW
(violating a series constraint eliminates from THIS speculative
search but never turns a locally valid candidate into a
current-invalid one; current validation outranks and the
locally-invalid decision stands regardless); the machine-checkable
series constraints (mappable-evolution per implicated entity, the
dependency path as justification; with a map, only demonstrably
SENSITIVE entities); the fail-closed absent-entity check; the
bounded model-task package with the FIXED ask (never
caller-composed, never weakening validation); and the
COMPLETE-WHEN — a reconsideration SEES the counterexample while a
future-pleasing but earlier-violating alternative is rejected
BEFORE series replay."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.attribution import backward_dependency_path
from capybase.backward_feed import (
    ADMITTED,
    ELIMINATED,
    LOCALLY_INVALID,
    MAPPABLE_EVOLUTION,
    _THE_ASK,
    admit_candidate,
    admission_over_trajectory,
    derive_constraints,
    model_task_package,
    violated_constraints,
)
from capybase.series_counterexample import (
    CounterexampleFabric,
    SeriesCounterexample,
)
from capybase.series_plan import (
    build_downstream_map,
    build_series_plan,
)


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


def _series(tmp_path):
    repo = Path(tempfile.mkdtemp(prefix="m13-bf-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    shas = {}
    for msg, files in (
            ("C1", {"a.py": "def foo():\n    return 1\n"}),
            ("C2", {"b.txt": "x\n"}),
            ("C3", {"a.py": "def foo():\n    return 2\n"})):
        for name, text in files.items():
            (repo / name).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
        shas[msg] = _git(repo, "rev-parse", "HEAD").stdout.strip()
    plan = build_series_plan(repo, base, "HEAD")
    dmap = build_downstream_map(plan, 0)
    path = backward_dependency_path(
        plan, shas["C3"], shas["C1"])
    assert path
    ce = SeriesCounterexample(
        originating_commit=shas["C3"],
        failure_family="residual",
        witness="SyntaxError: closing paren at a.py",
        dependency_path=[(l, e, list(ev)) for l, e, ev in path],
        implicated_regions=["file:a.py", "sym:a.py::foo"],
        implicated_symbols=["foo"],
        fingerprints={"origin_tree": "oid-c3"})
    fabric = CounterexampleFabric()
    fabric.record(ce)
    return plan, dmap, shas, ce, fabric


def test_the_elimination_never_flips_validity(tmp_path):
    """THE LAW: violations eliminate from the speculative search;
    they NEVER turn a locally valid candidate into a
    current-invalid one — and current validation OUTRANKS."""
    v = object()
    eliminated = admit_candidate(True, [v])
    assert eliminated.locally_valid is True      # UNTOUCHED
    assert eliminated.eliminated is True
    assert eliminated.decision == ELIMINATED
    invalid = admit_candidate(False, [v])
    assert invalid.locally_valid is False
    assert invalid.decision == LOCALLY_INVALID     # outranks the
    #                                           # violations
    assert invalid.violations == [v]             # recorded, not
    #                                            # rewritten
    assert "outranks" in invalid.note
    clean = admit_candidate(True, [])
    assert clean.decision == ADMITTED and not clean.eliminated


def test_constraints_derive_from_the_counterexample(tmp_path):
    plan, dmap, shas, ce, fabric = _series(tmp_path)
    without_map = derive_constraints(ce)
    kinds = {(c.kind, c.entity) for c in without_map}
    assert (MAPPABLE_EVOLUTION, "foo") in kinds
    assert (MAPPABLE_EVOLUTION, "file:a.py") in kinds
    assert all(c.source_counterexample == ce.counterexample_id
               for c in without_map)
    assert all("dependency path length" in c.justification
               for c in without_map)
    # with the map: only demonstrably SENSITIVE entities
    with_map = derive_constraints(ce, dmap=dmap)
    assert {c.entity for c in with_map} <= set(dmap.regions)
    assert all(dmap.sensitivity(c.entity) == "SENSITIVE"
               for c in with_map)


def test_the_machine_check_fails_closed(tmp_path):
    plan, dmap, shas, ce, fabric = _series(tmp_path)
    constraints = derive_constraints(ce)
    # an entity ABSENT from the maintains map is violated
    violated = violated_constraints(constraints, {})
    assert violated == constraints
    maintaining = violated_constraints(
        constraints, {c.entity: True for c in constraints})
    assert maintaining == []
    partial = violated_constraints(constraints, {"foo": True})
    assert {c.entity for c in partial} == {"file:a.py"}


def test_the_model_task_package_is_bounded_and_fixed(tmp_path):
    plan, dmap, shas, ce, fabric = _series(tmp_path)
    big = SeriesCounterexample(
        originating_commit=ce.originating_commit,
        failure_family="residual",
        witness="w" * 5000,
        dependency_path=list(ce.dependency_path),
        implicated_regions=list(ce.implicated_regions),
        implicated_symbols=list(ce.implicated_symbols),
        fingerprints=dict(ce.fingerprints))
    stored = fabric.record(big)
    package = model_task_package(stored, fabric)
    assert len(package["view"]["witness"]) == 400   # M13-11's bound
    assert package["view"]["truncated"] is True
    assert package["ask"] == _THE_ASK               # fixed text
    assert "CURRENT-VALID" in package["ask"]
    assert "outrank" in package["ask"]              # never weakens
    assert package["failing_edit"] == ce.originating_commit
    assert package["dependency_path"] == [
        (l, e) for l, e, _ in ce.dependency_path]


def test_the_complete_when(tmp_path):
    """THE REGISTRATION'S COMPLETE-WHEN: the reconsideration of C1
    SEES the counterexample (the fabric's availability law), and a
    FUTURE-PLEASING but earlier-violating alternative (locally
    valid, but it does not keep the implicated entity mappable) is
    rejected BEFORE series replay — the admission decision exists
    pre-replay and no replay is invoked for it."""
    plan, dmap, shas, ce, fabric = _series(tmp_path)
    seen = fabric.for_reconsideration(shas["C1"])
    assert len(seen) == 1 and seen[0].counterexample_id == \
        ce.counterexample_id
    constraints = derive_constraints(seen[0], dmap=dmap)
    assert constraints
    # the future-pleasing candidate: locally valid, but renames the
    # entity away — maintains says False for everything
    future_pleasing = {"foo": False, "file:a.py": False}
    violations = violated_constraints(constraints, future_pleasing)
    admission = admit_candidate(local_verdict=True,
                                violations=violations)
    assert admission.locally_valid is True
    assert admission.decision == ELIMINATED
    assert admission.eliminated is True     # rejected BEFORE the
    #                                      # replay — the caller
    #                                      # checks this first
    # the maintaining candidate proceeds
    ok = admit_candidate(
        True, violated_constraints(constraints, {
            "foo": True, "file:a.py": True,
            "sym:a.py::foo": True}))
    assert ok.decision == ADMITTED


def test_an_unstamped_counterexample_never_packages(tmp_path):
    """Only RECORDED counterexamples become model tasks — an
    unstamped one has no id, no provenance, and refuses."""
    plan, dmap, shas, ce, fabric = _series(tmp_path)
    from capybase.series_counterexample import SeriesCounterexample
    unstamped = SeriesCounterexample(
        originating_commit=shas["C3"], failure_family="residual",
        witness="w",
        dependency_path=list(ce.dependency_path))
    try:
        model_task_package(unstamped, fabric)
    except ValueError as e:
        assert "recorded" in str(e)
    else:
        raise AssertionError("an unstamped counterexample packaged")


def test_admission_gates_the_explicit_replay(tmp_path):
    """RR48-08 (RF-942): the old body was the test's own if-statement
    (it never called replay on the eliminated arm — RR46-69's named
    self-enacted tautology; ExplicitReplayMode has zero production
    constructors). Driven through the MODULE'S OWN composed entry
    point now (admission_over_trajectory — S30-112's registered
    composition), asserting the real law: a trajectory that MAINTAINS
    every constraint's entity admits; one that touches nothing
    eliminates — the maintains-map evidence class decides."""
    plan, dmap, shas, ce, fabric = _series(tmp_path)
    constraints = derive_constraints(ce, dmap=dmap)
    assert constraints, "the fixture minted no constraints"
    # the trajectory's evidence: touched_files hold BARE paths, texts
    # is keyed by bare path (RR-N-31's decomposition) — the fixture's
    # file a.py touched, with the symbol's name word-matched in its
    # text (both evidence classes supplied).
    admitted = admission_over_trajectory(
        ce, ["a.py"], texts={"a.py": "def foo(): return 1\n"},
        local_verdict=True)
    assert admitted.decision == ADMITTED, (
        f"the maintaining trajectory eliminated: {admitted}")
    assert admitted.locally_valid is True
    # the eliminated arm: the trajectory touched NOTHING (every
    # entity unmaintained — the path evidence absent)
    eliminated = admission_over_trajectory(
        ce, [], texts=None, local_verdict=True)
    assert eliminated.decision == ELIMINATED
    assert eliminated.locally_valid is True   # the gate never flips it


def test_admission_over_trajectory_the_composition():
    """S30-112: THE ADMISSION GATE COMPOSED — the counterexample's
    constraints over a trajectory's evidence: a PATH region
    maintained by the touched files; a SYMBOL failing CLOSED
    without text evidence; a symbol maintained with texts; the
    ELIMINATED verdict on a violation; the ADMITTED verdict
    clean; and the local verdict never flipped (the law)."""
    from capybase.backward_feed import (
        ADMITTED,
        ELIMINATED,
        admission_over_trajectory,
    )
    from capybase.series_counterexample import SeriesCounterexample

    def cx(regions, symbols):
        return SeriesCounterexample(
            originating_commit="abcd1234", failure_family="esc",
            witness="w", implicated_regions=regions,
            implicated_symbols=symbols).finalize()

    # the path region maintained by the touched files
    c1 = cx(["src/a.py"], [])
    a = admission_over_trajectory(c1, {"src/a.py", "other.rs"})
    assert a.decision == ADMITTED
    # the path region NOT touched -> eliminated
    b = admission_over_trajectory(c1, {"other.rs"})
    assert b.decision == ELIMINATED and b.locally_valid is True
    assert len(b.violations) == 1
    # a symbol fails CLOSED without texts
    c2 = cx([], ["mappable_sym"])
    d = admission_over_trajectory(c2, {"src/a.py"})
    assert d.decision == ELIMINATED
    # ...and is maintained with text evidence
    e = admission_over_trajectory(
        c2, {"src/a.py"}, texts={"src/a.py": "uses mappable_sym()"})
    assert e.decision == ADMITTED
    # ...word-boundary honesty (a substring is not a mention)
    f = admission_over_trajectory(
        c2, {"src/a.py"}, texts={"src/a.py": "mappable_symX"})
    assert f.decision == ELIMINATED
    # the local verdict outranks (the law's seat, unchanged)
    from capybase.backward_feed import admit_candidate
    assert admit_candidate(False, []).locally_valid is False


def test_admission_rename_aware_maintains():
    """S30-117: THE RENAME-AWARE MAINTAINS MAP — a path constraint
    is maintained through any of the entity's recorded rename
    identities: the direct link (old named, new touched), the
    TRANSITIVE chain (a->b->c), the BACKWARD direction (a new name
    constrained, an early trajectory step touching the pre-rename
    name), the cycle guard, and NO false rescue (a rename to an
    untouched name maintains nothing)."""
    from capybase.backward_feed import (
        ADMITTED,
        ELIMINATED,
        admission_over_trajectory,
    )
    from capybase.series_counterexample import SeriesCounterexample

    cx = SeriesCounterexample(
        originating_commit="abcd1234", failure_family="esc",
        witness="w", implicated_regions=["src/old.py"],
        implicated_symbols=[]).finalize()
    # the direct link: the trajectory touched only the NEW name
    a = admission_over_trajectory(
        cx, {"src/new.py"}, renames={"src/old.py": "src/new.py"})
    assert a.decision == ADMITTED
    # WITHOUT the links: the conservative elimination stands (the
    # pre-S30-117 behavior, the contrast pin)
    b = admission_over_trajectory(cx, {"src/new.py"})
    assert b.decision == ELIMINATED
    # the TRANSITIVE chain across commits (a->b, then b->c)
    c = admission_over_trajectory(
        cx, {"src/c.py"},
        renames={"src/a.py": "src/b.py", "src/b.py": "src/c.py"})
    assert c.decision == ELIMINATED       # old.py is not in this chain
    cx2 = SeriesCounterexample(
        originating_commit="abcd1234", failure_family="esc",
        witness="w", implicated_regions=["src/a.py"],
        implicated_symbols=[]).finalize()
    d = admission_over_trajectory(
        cx2, {"src/c.py"},
        renames={"src/a.py": "src/b.py", "src/b.py": "src/c.py"})
    assert d.decision == ADMITTED
    # the BACKWARD direction: the constraint names the CURRENT
    # name, an early trajectory step touched the pre-rename name
    # (S30-117b: the previous form of this pin constrained and
    # touched the SAME name — trivially maintained, the reverse
    # walk never exercised; this is the effective shape)
    cx_new = SeriesCounterexample(
        originating_commit="abcd1234", failure_family="esc",
        witness="w", implicated_regions=["src/new.py"],
        implicated_symbols=[]).finalize()
    e = admission_over_trajectory(
        cx_new, {"src/old.py"}, renames={"src/old.py": "src/new.py"})
    assert e.decision == ADMITTED
    e0 = admission_over_trajectory(cx_new, {"src/old.py"})
    assert e0.decision == ELIMINATED
    # NO false rescue: a rename to an untouched name maintains
    # nothing (the link is evidence, not a pass)
    f = admission_over_trajectory(
        cx, {"other.rs"}, renames={"src/old.py": "src/new.py"})
    assert f.decision == ELIMINATED
    # the cycle guard terminates (a pathological self-looping map)
    # RR49-07: the bounded witness, not the bare call — termination
    # plus the DECISION (a self-looping rename map maintains nothing:
    # every touched name resolves into the loop, no entity outside it
    # is maintained, so the guard's exit is the honest ELIMINATED)
    g = admission_over_trajectory(
        cx, {"x.py"}, renames={"x.py": "y.py", "y.py": "x.py"})
    assert g.decision == ELIMINATED, g.decision


def test_series_rename_links_the_composition():
    """S30-117b: THE GATE'S EVIDENCE COMPOSER — the plan's rename
    links composed over EVERY commit (the identity evolution is a
    series fact: a rename recorded in a commit OUTSIDE the
    trajectory still composes — the constraint's origin can
    predate the renaming step); later links win on a repeated old
    name (a pathological double-rename of one old path); an empty
    plan composes empty."""
    from types import SimpleNamespace as NS
    from capybase.backward_feed import series_rename_links
    plan = NS(commits=[
        NS(renames={"a.py": "b.py"}),
        NS(renames={}),                       # a rename-less commit
        NS(renames={"b.py": "c.py"}),         # NOT in any trajectory
    ])
    assert series_rename_links(plan) == {
        "a.py": "b.py", "b.py": "c.py"}
    # the repeated-old-name overwrite (last wins — pathological,
    # evidence-only; the walk can never invent a pass)
    plan2 = NS(commits=[
        NS(renames={"a.py": "b.py"}),
        NS(renames={"a.py": "z.py"}),
    ])
    assert series_rename_links(plan2) == {"a.py": "z.py"}
    assert series_rename_links(NS(commits=[])) == {}
    assert series_rename_links(NS()) == {}    # a plan without commits


def test_rr_n31_prefixed_region_keys_maintain():
    """RR-N-31: series_plan's region vocabulary (file:path,
    sym:path::name) blinded the trajectory lookup — touched_files
    holds BARE paths, a prefixed key's membership was ALWAYS False,
    and the constraint read violated (the fail-closed elimination of
    good candidates). The maintains lookup now decomposes the key:
    the path part feeds the membership branch (and the rename-chain
    walk), the symbol name feeds the texts branch."""
    from capybase.backward_feed import (
        ADMITTED, ELIMINATED, admission_over_trajectory)
    from capybase.series_counterexample import SeriesCounterexample

    def cx(regions):
        return SeriesCounterexample(
            originating_commit="abcd1234", failure_family="esc",
            witness="w", implicated_regions=list(regions)).finalize()

    # file: region maintained by the trajectory touching the BARE path
    a = admission_over_trajectory(cx(["file:src/a.py"]), {"src/a.py"})
    assert a.decision == ADMITTED
    # ...not touched -> eliminated (the fail-closed law intact)
    b = admission_over_trajectory(cx(["file:src/a.py"]), {"other.rs"})
    assert b.decision == ELIMINATED
    # sym: region via its FILE being touched (no texts — the path
    # fallback)
    c = admission_over_trajectory(
        cx(["sym:src/a.py::foo"]), {"src/a.py"})
    assert c.decision == ADMITTED
    # sym: region via the FINER texts evidence (the name word-matched
    # in a touched file — the file itself untouched)
    d = admission_over_trajectory(
        cx(["sym:src/a.py::foo"]), {"other.rs"},
        texts={"other.rs": "calls foo()"})
    assert d.decision == ADMITTED
    # the rename chain walks the BARE identity of a file: key
    e = admission_over_trajectory(
        cx(["file:src/old.py"]), {"src/new.py"},
        renames={"src/old.py": "src/new.py"})
    assert e.decision == ADMITTED


def test_rr16_06_root_level_non_tuple_files_are_paths():
    """RR16-06: looks_path hard-coded six extensions — a root-level
    main.go/Cargo.toml/Makefile (no '/', no whitelisted suffix) was
    misread as a bare SYMBOL and text-searched for its own name inside
    file CONTENT (probe pre-fix: main.go ELIMINATED on a trajectory
    whose touched_files literally contained main.go). touched_files
    membership and the dot heuristic carry the path signal now; bare
    identifiers keep the fail-closed text law."""
    from types import SimpleNamespace as NS
    from capybase.backward_feed import (
        ADMITTED, ELIMINATED, admission_over_trajectory, derive_constraints,
    )

    def cx(regions=(), symbols=()):
        return NS(counterexample_id="cx", failure_family="compile",
                  originating_commit="abcdef1234", dependency_path=[],
                  implicated_symbols=list(symbols),
                  implicated_regions=list(regions))

    texts = {"main.go": "package main\nfunc main() {}\n"}
    for entity, touched, txts in (
        ("main.go", {"main.go"}, texts),
        ("Cargo.toml", {"Cargo.toml"}, {}),
        ("Makefile", {"Makefile"}, {}),
        ("src/lib.rs", {"src/lib.rs"}, {"src/lib.rs": "x"}),
    ):
        adm = admission_over_trajectory(cx([entity]), touched, txts)
        assert adm.decision == ADMITTED, (entity, adm.decision)

    # controls: a bare SYMBOL still needs text evidence (fail-closed)
    adm2 = admission_over_trajectory(cx([], ["missing_sym"]),
                                     {"main.go"}, texts)
    assert adm2.decision == ELIMINATED
    adm3 = admission_over_trajectory(cx([], ["main"]), {"main.go"}, texts)
    assert adm3.decision == ADMITTED


def test_rr18_24_edge_evidence_joins_the_identity():
    """RR18-24 (fails pre-fix): finalize discarded the dependency
    edges' EVIDENCE (l, e, _) — two counterexamples sharing a
    commit transition but proving DIFFERENT causal failures (a
    signature mismatch vs a dropped timeout handler) hashed to one
    id, and the fabric's idempotent record silently dropped every
    one after the first: the planner's reconsideration context
    named only the first failure and the model kept re-failing the
    second. The evidence rides the preimage now (order-
    insensitively within an edge)."""
    from capybase.series_counterexample import SeriesCounterexample

    def mk(ev):
        return SeriesCounterexample(
            originating_commit="c_alpha", failure_family="SEM",
            witness="w",
            dependency_path=[("c_beta", "c_alpha", ev)])

    a = mk(["sig mismatch"]).finalize()
    b = mk(["timeout handler dropped"]).finalize()
    assert a.counterexample_id != b.counterexample_id   # pre: equal
    assert mk(["sig mismatch"]).finalize().counterexample_id == \
        a.counterexample_id                # stable identity
    assert mk(["a", "b"]).finalize().counterexample_id == \
        mk(["b", "a"]).finalize().counterexample_id


def test_rr19_47_a_clearing_stage_is_a_loud_dead_end_not_restored(tmp_path):
    """RR19-47 REJECTED (no producer + mask disease): the report's
    stage-4-clears-the-realization behavior exists in NO injected stage
    (ExplicitReplayMode has no production constructor — the only stage
    set is this suite's hand-built one, which sets on success; the
    driver 'owns no policy'). The blueprint's restore-guard would
    silently paper over a misbehaving injected stage (restoring the
    pre-clear realization), hiding the bug the dead end exists to name.
    This pin freezes the loud path: a stage that clears a valid
    realization yields a dead end with the note — the stage bug is
    OBSERVABLE at the exact commit it corrupts."""
    from capybase.explicit_replay import ExplicitReplayMode

    def stages():
        return {
            "patch_map_transport": lambda ctx: None,
            "replay_planner": lambda ctx: None,
            "deterministic_portfolio": lambda ctx: ctx.update(
                {"realization": "valid:from-portfolio"}),
            # the misbehaving stage: clobbers a valid realization
            "repair_or_model": lambda ctx: ctx.update(
                {"realization": ""}),
        }

    mode = ExplicitReplayMode(stages(), lambda r, c: r.startswith("valid:"))
    plan = type("P", (), {"commits": [type("C", (), {"sha": "s1"})]})()
    out = mode.replay_segment(plan, 0, 0)
    assert len(out) == 1
    assert not out[0].locally_valid
    assert out[0].realization == ""
    assert "dead end" in (out[0].note or "")


def test_rr22_39_symbol_text_evidence_is_scoped_to_its_own_file():
    """RR22-39 (fails pre-fix — admitted): the sym-region text search
    ran over EVERY touched file's content, so a comment in an
    unrelated touched file ('# calls verify_token') maintained a
    constraint whose symbol was deleted from its own source — the
    dead-end candidate admitted and the series looped. The name
    search is scoped to the entity's own file (through its rename
    identities); no text for the file fails closed."""
    from capybase.backward_feed import (
        ADMITTED,
        ELIMINATED,
        admission_over_trajectory,
    )
    from capybase.series_counterexample import SeriesCounterexample

    def cx(symbols):
        return SeriesCounterexample(
            originating_commit="abcd1234", failure_family="esc",
            witness="w", implicated_regions=["src/auth.py"],
            implicated_symbols=symbols).finalize()

    c = cx(["sym:src/auth.py::verify_token"])
    texts = {
        "src/auth.py": "def login():\n    pass\n",
        "tests/test_mock.py": "# calls init_session and verify_token\n",
    }
    a = admission_over_trajectory(c, set(texts), texts=texts)
    assert a.decision == ELIMINATED
    # control: the symbol present in its OWN file -> admitted
    texts2 = {"src/auth.py": "def verify_token():\n    pass\n",
              "tests/test_mock.py": "# nothing"}
    a2 = admission_over_trajectory(cx(
        ["sym:src/auth.py::verify_token"]), set(texts2), texts=texts2)
    assert a2.decision == ADMITTED
    # no text for the own file at all -> fail closed (eliminated)
    a3 = admission_over_trajectory(cx(
        ["sym:src/auth.py::verify_token"]),
        {"tests/x.py"}, texts={"tests/x.py": "verify_token usage\n"})
    assert a3.decision == ELIMINATED


def test_rr26_22_streamed_touch_lists_admit_and_none_commits_derive():
    """RR26-22 (fails pre-fix on both legs): (A) admission_over_trajectory
    read touched_files REPEATEDLY (the looks_path membership, the
    rename-chain `any`, once per constraint) — `in` on a generator
    CONSUMES it, so the first check exhausted the stream, every later
    read saw empty, maintains went False, and a trajectory that
    demonstrably touched every implicated path ELIMINATED the candidate
    (probe pre-fix: both entities violated). The list materializes to
    a set once at the door. (B) an uncommitted-worktree counterexample
    carries originating_commit None — the f-string formats it but the
    [:8] slice crashed the whole constraint pass; the None-safe tag
    renders '' and the constraints derive."""
    from types import SimpleNamespace
    from capybase.backward_feed import (
        admission_over_trajectory, derive_constraints,
    )

    cx = SimpleNamespace(
        counterexample_id="cx1", failure_family="err",
        originating_commit="12345678",
        dependency_path=[("c2", "c1", "ev")],
        implicated_symbols=[],
        implicated_regions=["file:binary_a", "file:binary_b"])

    # Leg A: the generator trajectory admits (pre-fix: eliminated with
    # both entities named violated); the list control is unchanged
    gen = (f for f in ["binary_a", "binary_b"])
    assert admission_over_trajectory(cx, gen).decision == "admitted"
    assert admission_over_trajectory(
        cx, ["binary_a", "binary_b"]).decision == "admitted"
    # a genuinely untouched path still eliminates (fail-closed control)
    miss = admission_over_trajectory(cx, ["other.rs"], texts=None)
    assert miss.decision == "eliminated_from_speculative_search"

    # Leg B: the None commit derives instead of crashing (pre-fix:
    # TypeError 'NoneType' object is not subscriptable)
    cx_none = SimpleNamespace(
        counterexample_id="cx2", failure_family="err",
        originating_commit=None, dependency_path=[],
        implicated_symbols=["sym_x"], implicated_regions=[])
    cs = derive_constraints(cx_none)
    assert len(cs) == 1
    assert cs[0].justification.startswith("counterexample cx2: err at  —")
