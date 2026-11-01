"""M13-13 (S30-64): SELECT BACKTRACK ORIGINS — the registration's
laws pinned: the operational walk (five commit-bearing items or the
first barrier, whichever comes first); the ranking (interaction
evidence, then proximity, then expected replay cost, then the
stored-alternative preference, then stable input order); NO_KNOWN
skipped and UNKNOWN skipped (undecidable evidence opens no
effort); the probe disposition (PROVEN -> counterfactual_held;
PLAUSIBLE within the two-commit dry-replay horizon -> the cheap
probe; deeper -> ONE budgeted linear speculative replay — never an
invented five-commit probe); on-demand marking; and BOTH
COMPLETE-WHEN shapes: a strongly-implicated farther C1 chosen over
a nearer-but-weaker origin, and a depth-six interaction correctly
REFUSED."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.attribution import (
    CHANGED,
    NO_KNOWN,
    PLAUSIBLE_INTERACTION,
    PROVEN_INTERACTION,
    UNKNOWN_LEVEL,
    attribute_escalation,
)
from capybase.backtrack import (
    COUNTERFACTUAL_HELD,
    DIRECT_LINEAR_SPECULATION,
    MAX_DEPTH,
    WITHIN_HORIZON,
    eligible_suffix,
    select_origin,
)
from capybase.choice_points import ChoicePointStore
from capybase.comparator import ResolutionCandidate as RC, \
    rank_candidates
from capybase.series_plan import build_series_plan


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


def _series(tmp_path, prefix, commits):
    """commits: list of (msg, {file: text}); returns (plan, shas)."""
    repo = Path(tempfile.mkdtemp(prefix=prefix, dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    shas = {}
    for msg, files in commits:
        for name, text in files.items():
            (repo / name).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
        shas[msg] = _git(repo, "rev-parse", "HEAD").stdout.strip()
    return build_series_plan(repo, base, "HEAD"), shas


def _pt(item):
    from capybase.choice_points import SeriesChoicePoint
    return SeriesChoicePoint(
        replay_item=item, parent_tree_oid=f"p-{item[:6]}",
        accepted_identity="acc", accepted_tree_oid=f"t-{item[:6]}",
        acceptance_tier="VALID")


def _five(tmp_path):
    """C1 (a.py) .. C4 (a.py edit) .. C5 the escalation (a.py):
    C1 and C4 both DEPENDENT-related; C4 nearer."""
    return _series(tmp_path, "m13-bt5-", [
        ("C1", {"a.py": "def foo():\n    return 1\n"}),
        ("C2", {"b.txt": "x\n"}),
        ("C3", {"c.txt": "y\n"}),
        ("C4", {"a.py": "def foo():\n    return 2\n"}),
        ("C5", {"a.py": "def foo():\n    return 3\n"}),
    ])


def test_evidence_outranks_proximity(tmp_path):
    """COMPLETE-WHEN 1: the strongly-implicated C1 (PROVEN — its
    counterfactual held) is chosen over the nearer C4 (PLAUSIBLE):
    interaction evidence ranks before proximity."""
    plan, shas = _five(tmp_path)
    esc = 4   # C5's position
    rec_c1 = attribute_escalation(
        _pt(shas["C1"]), plan, shas["C5"], counterfactual=CHANGED)
    rec_c4 = attribute_escalation(_pt(shas["C4"]), plan, shas["C5"])
    assert rec_c1.level == PROVEN_INTERACTION
    assert rec_c4.level == PLAUSIBLE_INTERACTION
    sel = select_origin(plan, [rec_c4, rec_c1], esc)
    assert sel.selected is rec_c1
    assert sel.probe == COUNTERFACTUAL_HELD
    assert sel.distance == 4                  # the farther origin won
    assert sel.on_demand is True              # no stored alternative


def test_proximity_and_cost_order_the_rest(tmp_path):
    """Among equal-evidence origins: nearer wins; at equal
    distance, fewer intervening re-resolution seats wins; the
    stored-alternative preference is the last key."""
    plan, shas = _five(tmp_path)
    esc = 4
    rec_c4 = attribute_escalation(_pt(shas["C4"]), plan, shas["C5"])
    rec_c1 = attribute_escalation(_pt(shas["C1"]), plan, shas["C5"])
    # both PLAUSIBLE -> the nearer C4 wins
    sel = select_origin(plan, [rec_c1, rec_c4], esc)
    assert sel.selected is rec_c4
    assert sel.probe == WITHIN_HORIZON        # distance 1 <= 2
    # the deeper origin alone reads the direct-speculation mode
    sel_deep = select_origin(plan, [rec_c1], esc)
    assert sel_deep.probe == DIRECT_LINEAR_SPECULATION


def test_no_known_and_unknown_are_skipped(tmp_path):
    plan, shas = _five(tmp_path)
    esc = 4
    nk = attribute_escalation(_pt(shas["C2"]), plan, shas["C5"])
    assert nk.level == NO_KNOWN
    from capybase.attribution import AttributionRecord
    undecidable = AttributionRecord(
        choice_point_key=("k",), replay_item=shas["C3"],
        escalation_item=shas["C5"], level=UNKNOWN_LEVEL)
    pl = attribute_escalation(_pt(shas["C4"]), plan, shas["C5"])
    sel = select_origin(plan, [nk, undecidable, pl], esc)
    assert sel.selected is pl
    assert {r.replay_item for r, _ in sel.skipped} == {
        shas["C2"], shas["C3"]}
    reasons = " ".join(r for _, r in sel.skipped)
    assert "NO_KNOWN" in reasons and "undecidable" in reasons
    # nothing eligible -> nothing selected
    empty = select_origin(plan, [nk], esc)
    assert empty.selected is None


def test_the_depth_six_interaction_is_refused(tmp_path):
    """COMPLETE-WHEN 2: an origin six commit-bearing items back —
    however strongly implicated — is REFUSED by the operational
    walk; the eligible next-best is selected instead."""
    plan, shas = _series(tmp_path, "m13-bt7-", [
        ("C1", {"a.py": "def foo():\n    return 1\n"}),
        ("C2", {"z2.txt": "1\n"}),
        ("C3", {"z3.txt": "1\n"}),
        ("C4", {"z4.txt": "1\n"}),
        ("C5", {"z5.txt": "1\n"}),
        ("C6", {"z6.txt": "1\n"}),
        ("C7", {"a.py": "def foo():\n    return 2\n"}),
    ])
    esc = 6                                    # C7's position
    deep = attribute_escalation(
        _pt(shas["C1"]), plan, shas["C7"], counterfactual=CHANGED)
    assert deep.level == PROVEN_INTERACTION
    near = attribute_escalation(
        _pt(shas["C6"]), plan, shas["C7"], counterfactual=CHANGED)
    sel = select_origin(plan, [deep, near], esc)
    assert sel.selected is near                # the deep one refused
    refused_items = {r.replay_item for r, _ in sel.refused}
    assert shas["C1"] in refused_items
    assert any("depth cap" in reason for _, reason in sel.refused)
    suffix, stopped_by = eligible_suffix(plan, esc)
    assert len(suffix) == MAX_DEPTH and stopped_by == "depth_cap"


def test_the_barrier_stops_the_walk(tmp_path):
    """The first speculation barrier ends the walk however shallow:
    origins beyond it are refused WITH the barrier reason."""
    plan, shas = _series(tmp_path, "m13-bt-bar-", [
        ("C1", {"a.py": "def foo():\n    return 1\n"}),
        ("C2", {"b.txt": "x\n"}),
        ("C3", {"c.txt": "y\n"}),
        ("C4", {"d.txt": "z\n"}),
        ("C5", {"a.py": "def foo():\n    return 2\n"}),
    ])
    esc = 4
    beyond = attribute_escalation(
        _pt(shas["C1"]), plan, shas["C5"], counterfactual=CHANGED)
    near = attribute_escalation(
        _pt(shas["C4"]), plan, shas["C5"], counterfactual=CHANGED)
    sel = select_origin(plan, [beyond, near], esc,
                        barriers=[shas["C2"]])
    assert sel.selected is near
    assert sel.stopped_by == "barrier"
    assert any("barrier" in reason for _, reason in sel.refused)
    assert shas["C1"] in {r.replay_item for r, _ in sel.refused}


def test_a_garbage_level_never_ranks_as_plausible(tmp_path):
    """WHITELIST admission: a garbage or future attribution level
    must not silently fall through into the pool as
    PLAUSIBLE-equivalent — it is skipped with the closed-vocabulary
    reason."""
    from capybase.attribution import AttributionRecord
    plan, shas = _five(tmp_path)
    esc = 4
    garbage = AttributionRecord(
        choice_point_key=("k",), replay_item=shas["C4"],
        escalation_item=shas["C5"], level="SUPER_PLAUSIBLE")
    sel = select_origin(plan, [garbage], esc)
    assert sel.selected is None
    assert any("closed vocabulary" in reason
               for _, reason in sel.skipped)
    # a real PLAUSIBLE still selects alongside the garbage one
    real = attribute_escalation(_pt(shas["C4"]), plan, shas["C5"])
    sel2 = select_origin(plan, [garbage, real], esc)
    assert sel2.selected is real


def test_the_suffix_is_nearest_first(tmp_path):
    plan, shas = _five(tmp_path)
    suffix, stopped_by = eligible_suffix(plan, 4)
    assert suffix == (shas["C4"], shas["C3"], shas["C2"],
                      shas["C1"])
    assert stopped_by == "exhausted"


def test_the_stored_alternative_preference_and_cost(tmp_path):
    """The registration's key order holds end-to-end: proximity
    outranks the stored-alternative preference (the nearer C4 wins
    even though C1 holds a stored unused alternative), and the
    on_demand flag marks which origin needs generation."""
    plan, shas = _five(tmp_path)
    esc = 4
    store = ChoicePointStore()
    r = rank_candidates([
        RC("x", current_verdict="VALID", downstream_preserved=3),
        RC("y", current_verdict="VALID", downstream_preserved=1)])
    # a stored alternative at C1 (distance 4)
    store.retain_from_ranking(
        shas["C1"], "p1", r, tree_oids={"x": "tx", "y": "ty"})
    rec_c1 = attribute_escalation(_pt(shas["C1"]), plan, shas["C5"])
    rec_c4 = attribute_escalation(_pt(shas["C4"]), plan, shas["C5"])
    sel = select_origin(plan, [rec_c1, rec_c4], esc,
                        choice_points=store.points())
    assert sel.selected is rec_c4              # proximity first
    assert sel.on_demand is True               # C4 has no stored alt
    sel_far = select_origin(plan, [rec_c1], esc,
                            choice_points=store.points())
    assert sel_far.on_demand is False          # C1's stored alt


def test_rr17_52_the_barrier_commit_refusal_names_the_barrier():
    """RR17-52 (fails pre-fix): a record AT the barrier commit fell
    to the generic else — 'stopped by barrier (depth cap N)' — a
    reason that names the cap the walk never hit (the operator
    raises the cap, nothing changes); and the depth-cap
    parenthetical rendered for EVERY stop reason. A record at or
    beyond the barrier now names the barrier; the cap parenthetical
    renders only when the walk actually stopped by the cap."""
    from types import SimpleNamespace as NS
    from capybase.backtrack import select_origin
    commits = [NS(sha=f"c{i}") for i in range(8)]
    plan = NS(commits=commits)

    def rec(item):
        return NS(replay_item=item, level="PLAUSIBLE_INTERACTION",
                  rank_key=0)

    # at the barrier: the barrier reason, no depth-cap noise
    sel = select_origin(plan, [rec("c2")], 5, barriers=("c2",))
    assert sel.refused[0][1] == "beyond the first speculation barrier"

    # and the cap parenthetical still renders when the walk REALLY
    # stopped by the cap: escalation 7 walks c6..c2 (MAX_DEPTH 5),
    # c1 is outside the suffix
    sel2 = select_origin(plan, [rec("c1")], 7)
    assert "depth cap" in sel2.refused[0][1]
    assert "barrier" not in sel2.refused[0][1]


def test_rr21_29_proximity_is_total_the_later_legs_await_shapes():
    """RR21-29 DISPOSITIONED PINNED-DESIGN + DEAD-CODE OBSERVATION
    (no behavior change): over DISTINCT commits proximity is
    INJECTIVE (one plan position per commit), so the lexicographic
    key always resolves on evidence or proximity — the cost and
    stored-alternative legs are computed but can never decide.
    That is the PINNED law, not an accident: the stored-alternative
    pin's own docstring states 'proximity outranks the
    stored-alternative preference' verbatim, and the report's
    horizon-bucketing blueprint (tie all within-horizon candidates,
    let cost/alternatives decide) would REVERSE that letter — an
    owner decision, not a silent reorder. The module law now
    carries the observation. This witness freezes the live
    semantics so a future shape change is a DELIBERATE evolution."""
    plan, shas = _five(tmp_path := __import__("tempfile").mkdtemp())
    esc = 4
    # C4 (distance 1, no alt, 0 seats) vs C1 (distance 4, stored
    # alt, more seats): proximity decides — the pinned order
    store = ChoicePointStore()
    r = rank_candidates([
        RC("x", current_verdict="VALID", downstream_preserved=3)])
    store.retain_from_ranking(
        shas["C1"], "p1", r, tree_oids={"x": "tx"})
    rec_c1 = attribute_escalation(_pt(shas["C1"]), plan, shas["C5"])
    rec_c4 = attribute_escalation(_pt(shas["C4"]), plan, shas["C5"])
    sel = select_origin(plan, [rec_c1, rec_c4], esc,
                        choice_points=store.points())
    assert sel.selected is rec_c4          # proximity, law's letter
    # and evidence still outranks everything
    rec_c1p = attribute_escalation(_pt(shas["C1"]), plan, shas["C5"])
    rec_c1p.level = "PROVEN_INTERACTION"
    sel2 = select_origin(plan, [rec_c4, rec_c1p], esc,
                         choice_points=store.points())
    assert sel2.selected is rec_c1p
    import shutil; shutil.rmtree(tmp_path, ignore_errors=True)
