"""M13-7 (S30-58): THE DOWNSTREAM-CONTINUITY PREFERENCE — the
registration's law pinned in BOTH directions: replayability is the
evidence, names are not sacred. A rename whose dependent change
still replays cleanly loses NOTHING; a candidate keeping every
historical name gains NOTHING when the dependent change conflicts
under it (replayability outranks name survival). Survival evidence
without replay proof is the weak fallback; a rename with no mapping
evidence is UNKNOWN, never broken; and the whole thing composes
with the comparator — the preserving candidate ranks first."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.comparator import rank_candidates
from capybase.continuity import downstream_continuity
from capybase.lookahead import Budget, LookaheadEvidence
from capybase.series_plan import (
    build_downstream_map,
    build_series_plan,
    symbol_region,
)


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


def _ev(classification, commit=""):
    return LookaheadEvidence(classification=classification,
                             commit=commit)


def _stack(tmp_path):
    """seed -> A (a.py=1) -> B (a.py=2); D1 (a.py=100) branches from
    A — the continuity-destroying candidate."""
    repo = Path(tempfile.mkdtemp(prefix="m13-cont-", dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "a.py").write_text("def foo():\n    return 1\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "A introduce a.py")
    A = _git(repo, "rev-parse", "HEAD").stdout.strip()
    treeA = _git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    (repo / "a.py").write_text("def foo():\n    return 2\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "B edit a.py")
    B = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "checkout", "-q", A)
    (repo / "a.py").write_text("def foo():\n    return 100\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "D1 diverge a.py")
    treeD1 = _git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    _git(repo, "checkout", "-q", "main")
    plan = build_series_plan(repo, base, "HEAD")
    dmap = build_downstream_map(plan, 0)
    return repo, dmap, A, treeA, B, treeD1


def test_replayability_outranks_name_survival(tmp_path):
    """The name kept every historical name (survived=True) — but the
    dependent change CONFLICTS under it: BROKEN. Name survival gains
    nothing."""
    _, dmap, _, _, B, _ = _stack(tmp_path)
    a = downstream_continuity(
        dmap=dmap, lookahead=[_ev("CONFLICT", B)],
        survived={symbol_region("a.py", "foo"): True})
    r = symbol_region("a.py", "foo")
    assert r in a.broken and r not in a.preserved


def test_a_rename_that_replays_cleanly_loses_nothing(tmp_path):
    """The candidate renamed the entity away (survived=False) — but
    the dependent change replays CLEANLY under it: PRESERVED. Names
    are not the criterion."""
    _, dmap, _, _, B, _ = _stack(tmp_path)
    a = downstream_continuity(
        dmap=dmap, lookahead=[_ev("CLEAN", B)],
        survived={symbol_region("a.py", "foo"): False})
    r = symbol_region("a.py", "foo")
    assert r in a.preserved and r not in a.broken
    assert "names irrelevant" in a.notes[r]


def test_survival_is_the_weak_fallback(tmp_path):
    """No replay evidence at all: static survival preserves, with
    the weak note; and rung_value is None when NOTHING is
    decidable (the rung abstains — never fabricates a zero)."""
    _, dmap, _, _, _, _ = _stack(tmp_path)
    r = symbol_region("a.py", "foo")
    a = downstream_continuity(
        dmap=dmap, survived={r: True})
    assert r in a.preserved
    assert a.notes[r] == "static survival (weak fallback)"
    none_at_all = downstream_continuity(dmap=dmap)
    assert none_at_all.preserved == [] and none_at_all.broken == []
    assert none_at_all.rung_value() is None


def test_a_rename_without_mapping_evidence_is_unknown_not_broken(
        tmp_path):
    """Renamed away with no replay evidence: UNKNOWN — it might map
    fine; the preference must not punish the rename on names
    alone."""
    _, dmap, _, _, _, _ = _stack(tmp_path)
    r = symbol_region("a.py", "foo")
    a = downstream_continuity(dmap=dmap, survived={r: False})
    assert r in a.unknown and a.broken == []


def test_non_sensitive_regions_are_not_the_preference(tmp_path):
    _, dmap, _, _, _, _ = _stack(tmp_path)
    a = downstream_continuity(dmap=dmap)
    every = set(a.preserved) | set(a.broken) | set(a.unknown)
    assert every <= set(dmap.regions)  # only known regions assessed
    assert every  # the fixture's sensitive regions are covered


def test_sensitivity_unknown_regions_are_visible_never_silent(
        tmp_path):
    """A region whose SENSITIVITY is UNKNOWN (an extraction-UNKNOWN
    later commit could have touched it) lands in `unknown` with its
    reason — the assessment's unknown list never lies by omission."""
    import os
    repo = Path(tempfile.mkdtemp(prefix="m13-cont-unk-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "a.py").write_text("def foo():\n    return 1\n")
    (repo / "b.txt").write_text("hello\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C1 add")
    (repo / "a.py").write_text("def foo():\n    return 2\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C2 edit a.py")
    # C3: a typechange — extraction UNKNOWN, so b.txt's sensitivity
    # reads UNKNOWN (a hidden toucher may exist)
    (repo / "b.txt").unlink()
    os.symlink("hello", repo / "b.txt")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C3 typechange")
    plan = build_series_plan(repo, base, "HEAD")
    # RR20-20: the typechange parses as a modification now; the
    # UNKNOWN-extraction state is manufactured on the facts (the LAW
    # under test is unknown sensitivity, never silent).
    from capybase.series_plan import UNKNOWN as _U
    for c in plan.commits:
        if c.subject.endswith("typechange"):
            c.extraction = _U
    dmap = build_downstream_map(plan, 0)
    assert dmap.sensitivity("file:b.txt") == "UNKNOWN"
    a = downstream_continuity(dmap=dmap)
    assert "file:b.txt" in a.unknown
    assert "sensitivity UNKNOWN" in a.notes["file:b.txt"]
    # and the untouched-region gap never fabricates preservation
    assert "file:b.txt" not in a.preserved


def test_the_composition_orders_candidates(tmp_path):
    """THE INTEGRATION PIN (map + lookahead + comparator, the M13
    arc's first three-module composition): the candidate under which
    the dependent change replays cleanly outranks the candidate that
    breaks it — through the real provider, the real map, and the
    real ranking."""
    from capybase.lookahead import LookaheadProvider
    from capybase.comparator import ResolutionCandidate as RC
    repo, dmap, A, treeA, B, treeD1 = _stack(tmp_path)
    p = LookaheadProvider(repo)
    e_keep = p.simulate_next(treeA, B, Budget(64))
    e_break = p.simulate_next(treeD1, B, Budget(64))
    assert e_keep.classification == "CLEAN"
    assert e_break.classification == "CONFLICT"
    keep = downstream_continuity(dmap, [e_keep])
    break_ = downstream_continuity(dmap, [e_break])
    assert keep.rung_value() > break_.rung_value()
    r = rank_candidates([
        RC("destroyer", current_verdict="VALID",
           downstream_preserved=break_.rung_value()),
        RC("keeper", current_verdict="VALID",
           downstream_preserved=keep.rung_value()),
    ])
    assert [c.identity for c in r.tie_set] == ["keeper", "destroyer"]


def test_rr19_06_broken_downstream_penalizes_the_rung():
    """RR19-06 (fails pre-fix): rung_value returned the preserved
    count alone — a candidate preserving 2 regions while breaking
    5 scored IDENTICALLY to one preserving 2 and breaking 0 (probe
    pre-fix: 2 == 2), the comparator blind to downstream
    destruction. The feed is NET continuity now; the M13
    integration pin (keep > break) and the choice-point rung
    fixtures (1 preserved, 0 broken -> 1) are unchanged."""
    from capybase.continuity import ContinuityAssessment
    clean = ContinuityAssessment(preserved=["r1", "r2"], broken=[])
    destroyer = ContinuityAssessment(
        preserved=["r1", "r2"], broken=["r3", "r4", "r5", "r6",
                                         "r7"])
    assert clean.rung_value() > destroyer.rung_value()
    # a known-broken-only candidate is a NEGATIVE known, not zero
    only_broken = ContinuityAssessment(
        preserved=[], broken=["r1", "r2"])
    assert only_broken.rung_value() == -2
    # the abstain rule is unchanged
    assert ContinuityAssessment(
        preserved=[], broken=[], unknown=["r"]).rung_value() is None
