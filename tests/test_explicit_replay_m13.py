"""M13-14 (S30-65): EXPLICIT CAPYBASE REPLAY MODE — the
registration's laws pinned: THE FIXED SEQUENCE (construction with
any other stage set refuses; all four stages execute for EVERY
reconstructed commit); THE CLEAN FAST-PATH BYPASSED STRUCTURALLY
(git-clean material enters only as candidate material handed to
the stages — the driver has no skip branch, and adoption goes
through the pipeline, recorded); EVERY COMMIT INDEPENDENTLY
VALIDATED (an invalid realization dead-ends the segment — later
commits unreached); NO PROJECT LOGIC (stages and validator
injected); and THE COMPLETE-WHEN — git's clean realization leads
to the dead end while explicit replay produces a different
locally valid realization."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.explicit_replay import (
    STAGES,
    ExplicitReplayMode,
)
from capybase.series_plan import build_series_plan


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


def _series(tmp_path):
    repo = Path(tempfile.mkdtemp(prefix="m13-er-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    shas = {}
    for msg, files in (
            ("C1", {"a.py": "def foo():\n    return 1\n"}),
            ("C2", {"a.py": "def foo():\n    return 2\n"}),
            ("C3", {"a.py": "def foo():\n    return 3\n"})):
        for name, text in files.items():
            (repo / name).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
        shas[msg] = _git(repo, "rev-parse", "HEAD").stdout.strip()
    return build_series_plan(repo, base, "HEAD"), shas


def _stages(produce):
    """Four stage impls: the LAST contributing stage realizes
    `produce(ctx)` — an injected pipeline, no project logic."""
    def transport(ctx):
        ctx["transported"] = True

    def planner(ctx):
        ctx["planned"] = True

    def portfolio(ctx):
        if ctx.get("material") and ctx.get("adopt_material"):
            ctx["realization"] = ctx["material"]
            ctx["material_adopted"] = True

    def repair(ctx):
        if not ctx.get("realization"):
            ctx["realization"] = produce(ctx)

    return {"patch_map_transport": transport,
            "replay_planner": planner,
            "deterministic_portfolio": portfolio,
            "repair_or_model": repair}


def _validator(realization, commit):
    return realization.startswith("valid:")


def test_construction_refuses_other_stage_sets(tmp_path):
    _, shas = _series(tmp_path)
    one_missing = _stages(lambda ctx: "valid:x")
    del one_missing["repair_or_model"]
    try:
        ExplicitReplayMode(one_missing, _validator)
    except ValueError as e:
        assert "FIXED" in str(e)
    else:
        raise AssertionError("a missing stage was accepted")
    extra = _stages(lambda ctx: "valid:x")
    extra["git_fast_path"] = lambda ctx: None   # the forbidden shortcut
    try:
        ExplicitReplayMode(extra, _validator)
    except ValueError:
        pass
    else:
        raise AssertionError("an extra (shortcut) stage was accepted")
    # non-callable stages refuse at construction, not mid-replay
    broken = _stages(lambda ctx: "valid:x")
    broken["replay_planner"] = "not-a-function"
    try:
        ExplicitReplayMode(broken, _validator)
    except ValueError as e:
        assert "not callable" in str(e)
    else:
        raise AssertionError("a non-callable stage was accepted")


def test_a_validator_less_mode_is_unrepresentable(tmp_path):
    """THE VALIDATION LAW: a validator-less mode would make every
    non-empty realization read locally valid (no validation = all
    validation — the worst fake-zero shape). Construction refuses;
    the default parameter exists only to make the refusal loud."""
    plan, _ = _series(tmp_path)
    try:
        ExplicitReplayMode(_stages(lambda ctx: "garbage"))
    except ValueError as e:
        assert "validator is REQUIRED" in str(e)
    else:
        raise AssertionError("a validator-less mode was constructed")


def test_git_clean_never_shortcircuits(tmp_path):
    plan, shas = _series(tmp_path)
    material = {shas["C1"]: "git-realization-A"}
    mode = ExplicitReplayMode(
        _stages(lambda ctx: "valid:explicit-B"), _validator)
    outcomes = mode.replay_segment(
        plan, 0, 0, git_clean_material=material)
    assert len(outcomes) == 1
    o = outcomes[0]
    # the realization is the PIPELINE's product, not the material
    assert o.realization == "valid:explicit-B"
    assert o.material_adopted is False
    # all four stages executed for the commit — no skip branch
    assert o.stages_executed == STAGES
    assert o.locally_valid is True


def test_adoption_goes_through_the_pipeline(tmp_path):
    plan, shas = _series(tmp_path)
    material = {shas["C1"]: "git-realization-A"}
    stages = _stages(lambda ctx: "valid:explicit-B")
    # the portfolio stage chooses to ADOPT the material — going
    # THROUGH the sequence, recorded honestly
    def adopting_portfolio(ctx):
        if ctx.get("material"):
            ctx["realization"] = "valid:" + ctx["material"]
            ctx["material_adopted"] = True
    stages["deterministic_portfolio"] = adopting_portfolio
    mode = ExplicitReplayMode(stages, _validator)
    o = mode.replay_segment(plan, 0, 0,
                            git_clean_material=material)[0]
    assert o.realization == "valid:git-realization-A"
    assert o.material_adopted is True
    assert o.stages_executed == STAGES      # the sequence still ran


def test_an_invalid_realization_dead_ends_the_segment(tmp_path):
    plan, shas = _series(tmp_path)
    mode = ExplicitReplayMode(
        _stages(lambda ctx: "INVALID-realization"), _validator)
    outcomes = mode.replay_segment(plan, 0, 2)
    assert len(outcomes) == 1               # C2/C3 unreached
    assert outcomes[0].locally_valid is False
    assert "dead end" in outcomes[0].note
    # an unrealized commit (empty realization) dead-ends too
    mode2 = ExplicitReplayMode(_stages(lambda ctx: ""), _validator)
    outcomes2 = mode2.replay_segment(plan, 0, 2)
    assert len(outcomes2) == 1
    assert outcomes2[0].locally_valid is False


def test_the_complete_when(tmp_path):
    """THE REGISTRATION'S COMPLETE-WHEN: git's clean realization
    leads to the DEAD END while explicit replay produces a
    DIFFERENT locally valid realization. Modeled with injected
    stages: under the adopted-material path C2 realizes invalidly
    (the dead end); under the explicit path C1 realizes differently
    and the segment completes."""
    plan, shas = _series(tmp_path)
    material = {shas["C1"]: "git-A", shas["C2"]: "git-A2"}

    def explicit_produce(ctx):
        return "valid:explicit-realization"

    def c2_follows(ctx):
        # C2's realization depends on C1's: the git-A path
        # dead-ends here, the explicit path continues
        return ("INVALID-follows-git-A"
                if ctx["position"] == 1
                else "valid:explicit-realization")

    # run 1: the explicit path (material present but never adopted)
    explicit = ExplicitReplayMode(
        _stages(explicit_produce), _validator)
    got = explicit.replay_segment(plan, 0, 1,
                                  git_clean_material=material)
    assert [o.locally_valid for o in got] == [True, True]
    assert got[0].realization != "git-A"      # DIFFERENT
    assert got[0].material_adopted is False

    # run 2: the pipeline adopts git's clean material at C1 —
    # locally valid — but the path dead-ends at C2
    adopting = _stages(c2_follows)

    def adopt_c1(ctx):
        if ctx["position"] == 0 and ctx.get("material"):
            ctx["realization"] = "valid:" + ctx["material"]
            ctx["material_adopted"] = True
    adopting["deterministic_portfolio"] = adopt_c1
    dead = ExplicitReplayMode(adopting, _validator)
    got2 = dead.replay_segment(plan, 0, 1,
                               git_clean_material=material)
    assert [o.locally_valid for o in got2] == [True, False]
    assert got2[0].realization == "valid:git-A"
    assert "dead end" in got2[1].note


def test_segment_bounds_are_enforced(tmp_path):
    plan, _ = _series(tmp_path)
    mode = ExplicitReplayMode(
        _stages(lambda ctx: "valid:x"), _validator)
    for bad in ((-1, 1), (0, 3), (2, 1)):
        try:
            mode.replay_segment(plan, bad[0], bad[1])
        except ValueError:
            continue
        raise AssertionError(f"bounds {bad} accepted")


def test_rr16_36_generic_stems_carry_no_rename_mention(tmp_path):
    """RR16-36: the rename-mention heuristic searched later texts for
    the renamed file's BARE stem — but __init__/index/main/mod/... are
    ecosystem-ubiquitous words (every Python class has a __init__),
    so one __init__.py move synthesized a rename-mention DEPENDENT
    edge onto every later commit (probe pre-fix: an unrelated billing
    file whose only 'mention' was a constructor got
    'rename-mention:src/auth/__init__.py->src/core/auth/__init__.py'),
    densifying the dependency graph and sending backtracking down
    impossible origins. Generic stems are skipped; a DISTINCTIVE
    module rename keeps its genuine mention edge (the C5 law)."""
    repo = Path(tempfile.mkdtemp(prefix="m13-rr36-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()

    auth = repo / "src/auth"
    auth.mkdir(parents=True)
    (auth / "__init__.py").write_text("AUTH = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C1-move-init")
    (repo / "src/core/auth").mkdir(parents=True)
    _git(repo, "mv", "src/auth/__init__.py",
         "src/core/auth/__init__.py")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C2")
    bill = repo / "src/billing"
    bill.mkdir(parents=True)
    (bill / "payment.py").write_text(
        "class Pay:\n    def __init__(self):\n        pass\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C3")

    plan = build_series_plan(repo, base, "HEAD")
    for edge in plan.dependencies.values():
        # RR20-19 EVOLVED: the ban is on generic-stem MENTIONS (the
        # RR16-36 disease). A DIRECT rename-pre link (C2 renaming the
        # __init__.py that C1 created) is a true structural coupling
        # and now rides — only synthesized mentions stay banned.
        assert not any(e.startswith("rename-mention")
                       and "__init__" in e
                       for e in edge.evidence), edge.evidence
        assert not any("rename-mention" in e for e in edge.evidence)

    # the control: a DISTINCTIVE rename mention still makes the edge
    x = repo / "src/x"
    x.mkdir(parents=True)
    (x / "payment_gateway.py").write_text("GW = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C4")
    (repo / "src/y").mkdir()
    _git(repo, "mv", "src/x/payment_gateway.py",
         "src/y/payment_gateway.py")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C5")
    (bill / "payment.py").write_text(
        "from src.y.payment_gateway import GW\n"
        "class Pay:\n    def __init__(self):\n        pass\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C6")
    plan2 = build_series_plan(repo, base, "HEAD")
    mentions = [e for edge in plan2.dependencies.values()
                for e in edge.evidence if "rename-mention" in e]
    assert any("payment_gateway" in e for e in mentions), mentions


def test_rr18_60_start_zero_span_never_wraps():
    """RR18-60 (fails pre-fix): target_span.start == 0 made
    lo = start - 1 = -1, and the negative slice read from the
    file's END — the empty-preimage boundary insertion then PASSED
    the bogus precondition (both slices empty) and the forward
    walk's s0 = -1 duplicated the whole file: probe pre-fix
    Span(0,0) insertion of 'hdr' into l1/l2/l3 produced
    'l1\\nl2\\nhdr\\nl1\\nl2\\nl3\\n' — silent corruption, not even
    the clean rejection the report expected. The clamp makes start
    0 behave exactly like the canonical Span(1, 0) top insertion."""
    import hashlib

    from capybase.patch_map.eligibility import (
        Eligibility, EligibilityKind, EligibilityReason)
    from capybase.patch_map.transport import (
        FilePlan, PlannedChange, TransportPlan, TransportVerdict,
        materialize)
    from capybase.patch_map.types import Span

    h = (lambda lines:
         hashlib.sha256("\n".join(lines).encode()).hexdigest()[:16])

    def mk(span):
        return PlannedChange(
            change_id="c1", source_path="f.py", target_span=span,
            operation="INSERT",
            eligibility=Eligibility(
                EligibilityKind.APPLY,
                EligibilityReason.TARGET_MATCHES_PREIMAGE),
            preimage=(), postimage=("hdr",),
            preimage_hash=h([]), postimage_hash=h(["hdr"]))

    t = "l1\nl2\nl3\n"
    plan = TransportPlan(
        commit="c", target="t",
        files=(FilePlan(path="f.py", changes=(mk(Span(0, 0)),),
                        applies=1, satisfied=0),),
        verdict=TransportVerdict.TRANSPORTABLE)
    out = materialize(plan, {"f.py": t}, {"f.py": t.encode()})
    assert out == {"f.py": "hdr\nl1\nl2\nl3\n"}, out


def test_rr18_60_empty_target_insertion_keeps_posix_newline():
    """RR18-60 leg 2 / RF-193: an insertion into an EMPTY target
    (b'') produced 'hdr\\nl1' with no trailing newline — an empty
    file carries no convention to preserve, and POSIX/git
    convention terminates the last line (probe pre-fix)."""
    import hashlib

    from capybase.patch_map.eligibility import (
        Eligibility, EligibilityKind, EligibilityReason)
    from capybase.patch_map.transport import (
        FilePlan, PlannedChange, TransportPlan, TransportVerdict,
        materialize)
    from capybase.patch_map.types import Span

    h = (lambda l:
         hashlib.sha256("\n".join(l).encode()).hexdigest()[:16])
    ch = PlannedChange(
        change_id="c", source_path="f", target_span=Span(1, 0),
        operation="INSERT",
        eligibility=Eligibility(
            EligibilityKind.APPLY,
            EligibilityReason.TARGET_MATCHES_PREIMAGE),
        preimage=(), postimage=("hdr", "l1"),
        preimage_hash=h([]), postimage_hash=h(["hdr", "l1"]))
    plan = TransportPlan(
        commit="c", target="t",
        files=(FilePlan("f", (ch,), 1, 0),),
        verdict=TransportVerdict.TRANSPORTABLE)
    out = materialize(plan, {"f": ""}, {"f": b""})
    assert out == {"f": "hdr\nl1\n"}, out


def test_rr25_27_blank_realization_adoption_and_isolation():
    """RR25-27 (probes verbatim: a whitespace-only realization
    passed bool(realization) and certified locally_valid=True with
    material_adopted=True; a dead-end outcome carried the
    self-contradictory material_adopted=True; origin_position=
    False, through_position=True replayed indices 0..1). A
    realization must be a non-blank STRING, adoption implies
    validity, booleans refuse as positions, the stage table is
    COPIED at construction (caller mutation is inert), and a
    raising stage or validator is a NAMED dead end, never a
    crash."""
    from types import SimpleNamespace

    import pytest

    from capybase.explicit_replay import STAGES, ExplicitReplayMode

    plan = SimpleNamespace(commits=[SimpleNamespace(sha="aaa111"),
                                    SimpleNamespace(sha="bbb222")])
    noop = {s: (lambda ctx: None) for s in STAGES}

    stages = dict(noop)
    stages["repair_or_model"] = lambda ctx: ctx.update(
        {"realization": "   ", "material_adopted": True})
    out = ExplicitReplayMode(
        stages, validator=lambda r, sha: True).replay_segment(
        plan, 0, 1)
    assert len(out) == 1                     # the blank is a dead end
    assert out[0].locally_valid is False
    assert out[0].material_adopted is False

    with pytest.raises(ValueError, match="booleans"):
        ExplicitReplayMode(
            noop, validator=lambda r, sha: True).replay_segment(
            plan, False, True)

    stages_dead = dict(noop)
    stages_dead["patch_map_transport"] = lambda ctx: ctx.update(
        {"realization": "", "material_adopted": True})
    o = ExplicitReplayMode(
        stages_dead, validator=lambda r, sha: True
    ).replay_segment(plan, 0, 0)[0]
    assert o.locally_valid is False
    assert o.material_adopted is False        # no contradiction

    # the stage table is copied — caller mutation is inert
    stages2 = dict(noop)
    mode2 = ExplicitReplayMode(stages2,
                               validator=lambda r, sha: True)
    stages2["repair_or_model"] = None
    stages2.pop("replay_planner")
    assert mode2.replay_segment(plan, 0, 0)[0].commit == "aaa111"

    # a raising validator and a raising stage are dead ends
    mode3 = ExplicitReplayMode(
        {s: (lambda ctx: ctx.update({"realization": "x"}))
         for s in STAGES},
        validator=lambda r, sha: 1 / 0)
    o3 = mode3.replay_segment(plan, 0, 0)[0]
    assert o3.locally_valid is False and o3.material_adopted is False

    stages4 = dict(noop)
    stages4["replay_planner"] = lambda ctx: 1 / 0
    out4 = ExplicitReplayMode(
        stages4, validator=lambda r, sha: True).replay_segment(
        plan, 0, 1)
    assert len(out4) == 1
    assert "replay_planner" in out4[0].note
    assert "ZeroDivisionError" in out4[0].note

    # the honest path unchanged: a valid realization adopts
    stages5 = dict(noop)
    stages5["repair_or_model"] = lambda ctx: ctx.update(
        {"realization": "def f(): pass", "material_adopted": True})
    o5 = ExplicitReplayMode(
        stages5, validator=lambda r, sha: True).replay_segment(
        plan, 0, 1)
    assert len(o5) == 2
    assert all(o.locally_valid and o.material_adopted for o in o5)
