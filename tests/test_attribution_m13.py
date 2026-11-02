"""M13-10 (S30-61): ATTRIBUTE ESCALATIONS TO EARLIER REPLAY CHOICES
— the registration's laws pinned: THE ELIGIBILITY TABLE (BUDGET
never — a hard budget failure must not initiate a mechanism whose
purpose is to spend more budget; ENVIRONMENT/TOOLCHAIN never;
unsupported todo semantics are a barrier; the exhaustion classes
require INTERACTION EVIDENCE — the interaction gate); THE FOUR
LEVELS (PROVEN only by a materially-changed counterfactual, with
the path-scoped never-sole-causation language structural;
PLAUSIBLE from an evidence-backed dependency path — static
attribution yields PLAUSIBLE even on strong evidence, only a
changed failure upgrades; NO_KNOWN examined; UNKNOWN when a
connection exists only through an extraction-UNKNOWN edge —
undecidable, never silently NO_KNOWN); and the COMPLETE-WHEN
fixture: a strongly-related earlier choice selected while an
unrelated one is ignored."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from capybase.attribution import (
    BUDGET,
    CHANGED,
    ENVIRONMENT,
    NO_KNOWN,
    PLAUSIBLE_INTERACTION,
    PROVEN_INTERACTION,
    RESOLUTION_EXHAUSTED,
    SEMANTIC_FAILURE,
    TOOLCHAIN,
    UNKNOWN_LEVEL,
    UNCHANGED,
    UNSUPPORTED_CONTENT,
    UNSUPPORTED_TODO,
    VALIDATION_FAILURE,
    attribute_escalation,
    attribute_escalation_over_points,
    backtracking_eligible,
)
from capybase.choice_points import SeriesChoicePoint
from capybase.series_plan import UNKNOWN as EXTRACTION_UNKNOWN


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


def _pt(item):
    """A minimal choice point over the given replay item."""
    return SeriesChoicePoint(
        replay_item=item, parent_tree_oid=f"p-{item[:8]}",
        accepted_identity="acc", accepted_tree_oid=f"t-{item[:8]}",
        acceptance_tier="VALID")


def _series(tmp_path):
    """seed -> C1 (a.py: foo) -> C2 (b.txt, unrelated) -> C3 (edits
    a.py/foo: dependent on C1, no relation to C2)."""
    repo = Path(tempfile.mkdtemp(prefix="m13-attr-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    shas = {}

    def commit(msg, files):
        for name, text in files.items():
            (repo / name).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
        shas[msg] = _git(repo, "rev-parse", "HEAD").stdout.strip()

    commit("C1 add foo", {"a.py": "def foo():\n    return 1\n"})
    commit("C2 unrelated", {"b.txt": "hello\n"})
    commit("C3 edit foo", {"a.py": "def foo():\n    return 2\n"})
    from capybase.series_plan import build_series_plan
    plan = build_series_plan(repo, base, "HEAD")
    # RR20-20: a typechange now parses as a MODIFICATION; the
    # extraction-UNKNOWN state the pins exercise is manufactured
    # directly on the facts (the LAW is unknown propagation).
    from capybase.series_plan import UNKNOWN
    for c in plan.commits:
        if c.subject.endswith("typechange"):
            c.extraction = UNKNOWN
    return plan, shas


def test_the_eligibility_table():
    never = [BUDGET, ENVIRONMENT, TOOLCHAIN, UNSUPPORTED_TODO]
    for d in never:
        ok, reason = backtracking_eligible(d, interaction_evidence=True)
        assert ok is False, d
        assert reason.strip()
    # BUDGET's reason states the doctrine verbatim-ish
    _, r = backtracking_eligible(BUDGET, interaction_evidence=True)
    assert "never" in r and "budget" in r.lower()
    # the exhaustion classes REQUIRE interaction evidence (the gate)
    for d in (RESOLUTION_EXHAUSTED, VALIDATION_FAILURE,
              SEMANTIC_FAILURE, UNSUPPORTED_CONTENT):
        assert backtracking_eligible(d)[0] is False, d
        ok, _ = backtracking_eligible(d, interaction_evidence=True)
        assert ok is True, d
    # an unrecognized disposition fails closed
    assert backtracking_eligible("WEIRD", True)[0] is False


def test_the_four_levels_static(tmp_path):
    plan, shas = _series(tmp_path)
    esc = shas["C3 edit foo"]
    # the dependent choice: an evidence-backed path exists
    rec = attribute_escalation(_pt(shas["C1 add foo"]), plan, esc)
    assert rec.level == PLAUSIBLE_INTERACTION
    assert any("dependency path" in e for e in rec.evidence)
    assert rec.scope == "path_scoped"
    # the unrelated choice: examined, no path
    unrec = attribute_escalation(_pt(shas["C2 unrelated"]), plan, esc)
    assert unrec.level == NO_KNOWN
    # no plan to examine: insufficient evidence
    assert attribute_escalation(
        _pt(shas["C1 add foo"]), None, esc).level == UNKNOWN_LEVEL


def test_the_counterfactual_laws(tmp_path):
    plan, shas = _series(tmp_path)
    esc = shas["C3 edit foo"]
    item = shas["C1 add foo"]
    # CHANGED upgrades to PROVEN — with the never-sole-causation
    # language structural on the record
    rec = attribute_escalation(_pt(item), plan, esc,
                               counterfactual=CHANGED)
    assert rec.level == PROVEN_INTERACTION
    assert any("never sole causation" in e for e in rec.evidence)
    assert rec.counterfactual == CHANGED
    assert rec.relevant() is True
    # UNCHANGED is the strongest negative evidence: NO_KNOWN
    rec2 = attribute_escalation(_pt(item), plan, esc,
                                counterfactual=UNCHANGED)
    assert rec2.level == NO_KNOWN
    assert rec2.relevant() is False


def test_the_unknown_edge_connection_is_undecidable(tmp_path):
    """A connection that exists only THROUGH an extraction-UNKNOWN
    edge reads UNKNOWN — undecidable, never silently NO_KNOWN."""
    repo = Path(tempfile.mkdtemp(prefix="m13-attr-unk-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "a.py").write_text("def foo():\n    return 1\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C1 add foo")
    c1 = _git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "b.txt").write_text("x\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C2 touch b")
    c2 = _git(repo, "rev-parse", "HEAD").stdout.strip()
    # C3: the typechange on b.txt — extraction UNKNOWN, so its
    # edges (C3, C2) read UNKNOWN
    (repo / "b.txt").unlink()
    os.symlink("x", repo / "b.txt")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C3 typechange")
    c3 = _git(repo, "rev-parse", "HEAD").stdout.strip()
    # RR20-20: the typechange parses as a modification now, so the
    # extraction-UNKNOWN state this pin exercises (the LAW is the
    # undecidable-edge connection) rides a REAL extraction failure —
    # C3's name-status diff fails, exactly the `returncode != 0`
    # branch the plan's own conservative law defines.
    import subprocess as _sp
    import capybase.series_plan as _spmod
    _real_git = _spmod._git

    def _failing_diff(repo_, *args):
        if len(args) >= 2 and args[0] == "diff" and args[-1] == c3:
            return _sp.CompletedProcess(args, returncode=1, stdout="",
                                        stderr="forced extraction failure")
        return _real_git(repo_, *args)
    _spmod._git = _failing_diff
    try:
        plan = _spmod.build_series_plan(repo, base, "HEAD")
    finally:
        _spmod._git = _real_git
    assert plan.dependency(c3, c2).kind == EXTRACTION_UNKNOWN
    rec = attribute_escalation(_pt(c2), plan, c3)
    assert rec.level == UNKNOWN_LEVEL
    assert any("extraction-UNKNOWN" in e for e in rec.evidence)


def test_the_completion_fixture_selection(tmp_path):
    """THE REGISTRATION'S COMPLETE-WHEN: a strongly-related earlier
    choice is SELECTED while an unrelated one is IGNORED."""
    plan, shas = _series(tmp_path)
    esc = shas["C3 edit foo"]
    records = [
        attribute_escalation(_pt(shas["C1 add foo"]), plan, esc),
        attribute_escalation(_pt(shas["C2 unrelated"]), plan, esc),
    ]
    selected = [r for r in records if r.relevant()]
    assert len(selected) == 1
    assert selected[0].replay_item == shas["C1 add foo"]
    assert selected[0].level == PLAUSIBLE_INTERACTION


def test_a_garbage_counterfactual_token_refuses(tmp_path):
    """The closed counterfactual vocabulary is CHECKED, never
    fallen through: a typo'd or future outcome token must never
    silently read as not-run. RR26-27 evolution: the garbage example
    moved from 'Changed' to a GENUINE typo — casing now normalizes
    (casing is spelling, not a token error), so 'Changed' parses as
    'changed'; the closed-set refusal itself stands for real garbage."""
    plan, shas = _series(tmp_path)
    try:
        attribute_escalation(
            _pt(shas["C1 add foo"]), plan,
            shas["C3 edit foo"], counterfactual="chnged")
    except ValueError as e:
        assert "counterfactual" in str(e)
    else:
        raise AssertionError("garbage counterfactual accepted")
    # RR26-27: the cased spelling of a REAL token parses (the
    # normalized vocabulary); only a genuine typo refuses
    rec = attribute_escalation(
        _pt(shas["C1 add foo"]), plan,
        shas["C3 edit foo"], counterfactual="Changed")
    assert rec.counterfactual == "Changed"


def test_same_item_attribution_is_explicit(tmp_path):
    """The escalation AT the choice point's own item: PLAUSIBLE
    with explicit self-evidence — not an empty-path artifact with
    a blank dependency-path string."""
    plan, shas = _series(tmp_path)
    esc = shas["C3 edit foo"]
    point = _pt(esc)
    rec = attribute_escalation(point, plan, esc)
    assert rec.level == PLAUSIBLE_INTERACTION
    assert any("at this item" in e for e in rec.evidence)


def test_the_composition_gates_before_attributing(tmp_path):
    """THE TABLE x LEVELS multiplication, structural: an ineligible
    escalation (BUDGET) yields NO records WITH the gate's reason —
    never a silently-empty list; an eligible one with interaction
    evidence yields one record per point, with the per-point
    counterfactuals flowing through."""
    plan, shas = _series(tmp_path)
    esc = shas["C3 edit foo"]
    points = [_pt(shas["C1 add foo"]), _pt(shas["C2 unrelated"])]
    records, reason = attribute_escalation_over_points(
        BUDGET, True, points, plan=plan, escalation_item=esc)
    assert records == []
    assert "budget" in reason.lower()
    # the interaction gate composes too
    records2, reason2 = attribute_escalation_over_points(
        RESOLUTION_EXHAUSTED, False, points, plan=plan,
        escalation_item=esc)
    assert records2 == [] and "interaction gate" in reason2
    # eligible: records flow, counterfactuals keyed by point
    proven = {points[0].key(): CHANGED}
    records3, reason3 = attribute_escalation_over_points(
        RESOLUTION_EXHAUSTED, True, points, plan=plan,
        escalation_item=esc, counterfactuals=proven)
    assert reason3 == "eligible" and len(records3) == 2
    by_item = {r.replay_item: r for r in records3}
    assert by_item[shas["C1 add foo"]].level == PROVEN_INTERACTION
    assert by_item[shas["C2 unrelated"]].level == NO_KNOWN


def test_rr16_09_the_terminal_choice_point_is_printed(tmp_path):
    """RR16-09: the dependency-path evidence joined only each edge's
    FIRST element — the terminal EARLIER commit (the choice point being
    attributed) never appeared: a C2 -> C1 path printed 'dependency
    path C2'. The join now walks head-then-tails: the full chain."""
    plan, shas = _series(tmp_path)
    esc = shas["C3 edit foo"]
    rec = attribute_escalation(_pt(shas["C1 add foo"]), plan, esc)
    dep = next(e for e in rec.evidence if "dependency path" in e)
    # the full two-node chain: '-> ' separates BOTH endpoints
    import re
    m = re.match(r"dependency path ([0-9a-f]{8}) -> ([0-9a-f]{8})", dep)
    assert m is not None, dep
    assert m.group(1) != m.group(2)   # two DISTINCT nodes — terminal present
