"""M13-16 (S30-67): SPECULATIVE FORWARD REPLAY WITH THE NOVELTY
GATE — the registration's laws pinned: the novelty gate BEFORE any
replay (the alternative reproducing the original tree, or two
plans converging on one visited tree, is NO_DISTINCT_ALTERNATIVE —
discard the origin, move on; candidate-tree novelty JOINS the
visited-state machinery); the acceptance floor composing; the
suffix in original order under an injected replay mode; an origin
alternative failing current validation is DEAD_END; a mid-branch
dead-ender is SPECULATIVE_ESCALATION — NO recursion, structurally;
SUCCESS = the original escalation commit passing its FULL normal
gate (an injected gate so SATISFIED/empty counts when policy
permits); and THE CANONICAL COMPLETE-WHEN — C1=B novel+valid,
identical C2/C3/C4, C4 passes."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.speculative import (
    BRANCH_PASSED,
    DEAD_END,
    ESCALATION_NOT_PASSED,
    FLOOR_REFUSED,
    NO_DISTINCT_ALTERNATIVE,
    SPECULATIVE_ESCALATION,
    SpeculativeForwardReplay,
)
from capybase.series_plan import build_series_plan


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


class _Step:
    """One reconstructed commit as the driver reads it: its sha, its
    realization and whether that realization passed validation."""

    def __init__(self, commit, realization):
        self.commit = commit
        self.realization = realization
        self.locally_valid = realization.startswith("valid:")


def _plan4(tmp_path):
    """C1..C4 — the canonical fixture's series."""
    repo = Path(tempfile.mkdtemp(prefix="m13-spec-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    for msg, files in (
            ("C1", {"a.py": "def foo():\n    return 1\n"}),
            ("C2", {"b.txt": "x\n"}),
            ("C3", {"c.txt": "y\n"}),
            ("C4", {"a.py": "def foo():\n    return 2\n"})):
        for name, text in files.items():
            (repo / name).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    return build_series_plan(repo, base, "HEAD")


class _Mode:
    """A replay mode whose realization at each position comes from
    the injected `realize(position)`, ending at the first invalid
    one."""

    def __init__(self, realize):
        self._realize = realize

    def replay_segment(self, plan, origin_position,
                       through_position):
        steps = []
        for pos in range(origin_position, through_position + 1):
            step = _Step(plan.commits[pos].sha, self._realize(pos))
            steps.append(step)
            if not step.locally_valid:
                break
        return steps


def _mode(realize):
    return _Mode(realize)


def test_the_canonical_complete_when(tmp_path):
    """C1=A valid, C4 escalates; C1=B NOVEL+valid; identical
    C2/C3/C4; C4 PASSES."""
    plan = _plan4(tmp_path)
    mode = _mode(lambda pos: "valid:same-realization")
    replay = SpeculativeForwardReplay(mode)
    visited = set()
    branch = replay.run(
        plan, 0, 3,
        alternative_tree="T_B", original_tree="T_A",
        visited_trees=visited)
    assert branch.outcome == BRANCH_PASSED
    assert len(branch.steps) == 4               # C1..C4 replayed
    assert all(o.locally_valid for o in branch.steps)
    assert branch.visited_tree == "T_B"
    assert "T_B" in visited                     # the machinery


def test_the_novelty_gate_refuses_non_distinct_alternatives(
        tmp_path):
    plan = _plan4(tmp_path)
    replay = SpeculativeForwardReplay(_mode(lambda p: "valid:x"))
    # the alternative reproduces the ORIGINAL tree
    same = replay.run(plan, 0, 3, alternative_tree="T_A",
                      original_tree="T_A")
    assert same.outcome == NO_DISTINCT_ALTERNATIVE
    assert same.steps == []                     # no replay ran
    # two plans converging on one VISITED tree
    converged = replay.run(plan, 0, 3, alternative_tree="T_B",
                           original_tree="T_A",
                           visited_trees={"T_B"})
    assert converged.outcome == NO_DISTINCT_ALTERNATIVE
    assert converged.steps == []


def test_the_acceptance_floor_composes(tmp_path):
    plan = _plan4(tmp_path)
    replay = SpeculativeForwardReplay(_mode(lambda p: "valid:x"))
    refused = replay.run(plan, 0, 3, alternative_tree="T_B",
                         original_tree="T_A",
                         alternative_floor=0.8,
                         acceptance_floor=0.9)
    assert refused.outcome == FLOOR_REFUSED
    assert refused.steps == []
    equal = replay.run(plan, 0, 3, alternative_tree="T_C",
                       original_tree="T_A",
                       alternative_floor=0.9,
                       acceptance_floor=0.9)
    assert equal.outcome == BRANCH_PASSED       # meet-or-exceed


def test_the_origin_alternative_dead_ends(tmp_path):
    plan = _plan4(tmp_path)
    mode = _mode(lambda pos: "valid:x" if pos else "INVALID-alt")
    replay = SpeculativeForwardReplay(mode)
    branch = replay.run(plan, 0, 3, alternative_tree="T_B",
                        original_tree="T_A")
    assert branch.outcome == DEAD_END
    assert len(branch.steps) == 1


def test_a_mid_branch_escalation_fails_without_recursion(tmp_path):
    """NO RECURSION, structurally: a commit dead-ending mid-branch
    fails the branch — the driver has no origin-selection
    vocabulary to nest with."""
    plan = _plan4(tmp_path)
    mode = _mode(lambda pos: "valid:x" if pos < 2 else "INVALID")
    replay = SpeculativeForwardReplay(mode)
    branch = replay.run(plan, 0, 3, alternative_tree="T_B",
                        original_tree="T_A")
    assert branch.outcome == SPECULATIVE_ESCALATION
    assert len(branch.steps) == 3               # C3 dead-ended
    assert "NO recursion" in branch.note
    # the driver's public surface has no nesting vocabulary
    public = [n for n in dir(replay) if not n.startswith("_")]
    assert not any(s in n.lower() for n in public
                   for s in ("select", "origin", "backtrack"))


def test_the_satisfied_nuance_and_the_stricter_gate(tmp_path):
    """SUCCESS = the original escalation commit passing its FULL
    normal gate: an injected gate may accept a SATISFIED/empty
    outcome (no new commit object required merely because the
    original conflicted); a stricter gate that rejects reads
    ESCALATION_NOT_PASSED."""
    plan = _plan4(tmp_path)
    # the escalation commit realizes EMPTY — invalid to the
    # validator, but the policy accepts SATISFIED
    mode = _mode(lambda pos: "" if pos == 3 else "valid:x")
    permissive = SpeculativeForwardReplay(
        mode, escalation_gate=lambda o: (
            o.realization.startswith("valid:")
            or o.realization == ""))       # SATISFIED permitted
    branch = permissive.run(plan, 0, 3, alternative_tree="T_B",
                            original_tree="T_A")
    assert branch.outcome == BRANCH_PASSED
    # the stricter full gate rejects what the validator accepted
    strict_mode = _mode(lambda pos: "valid:x")
    strict = SpeculativeForwardReplay(
        strict_mode, escalation_gate=lambda o: False)
    branch2 = strict.run(plan, 0, 3, alternative_tree="T_C",
                         original_tree="T_A")
    assert branch2.outcome == ESCALATION_NOT_PASSED


def test_empty_tree_ids_refuse_loudly(tmp_path):
    """Trees are REQUIRED FACTS: two empty ids would collide as
    'reproduces the original tree' and silently discard origins
    over MISSING DATA — refuse instead."""
    plan = _plan4(tmp_path)
    replay = SpeculativeForwardReplay(_mode(lambda p: "valid:x"))
    for alt, orig in (("", "T_A"), ("T_B", ""), ("", "")):
        try:
            replay.run(plan, 0, 3, alternative_tree=alt,
                       original_tree=orig)
        except ValueError as e:
            assert "required" in str(e)
        else:
            raise AssertionError(f"empty trees {alt!r}/{orig!r} "
                                 "accepted")


def test_a_misbehaving_mode_cannot_sail_an_invalid_middle_through(
        tmp_path):
    """The FIRST invalid outcome decides — robust against an
    injected mode that does not break at the first failure: an
    invalid middle commit with a valid last still reads
    SPECULATIVE_ESCALATION, never gate-bound sail-through."""
    class BadMode:
        def replay_segment(self, plan, o, t):
            return [
                _Step("c1", "valid:x"),
                _Step("c2", "BAD"),
                _Step("c4", "valid:x"),
            ]

    plan = _plan4(tmp_path)
    replay = SpeculativeForwardReplay(BadMode())
    branch = replay.run(plan, 0, 3, alternative_tree="T_B",
                        original_tree="T_A")
    assert branch.outcome == SPECULATIVE_ESCALATION
    assert "mid-flight" in branch.note


def test_rr17_59_a_refused_tree_does_not_poison_the_visited_set(
        tmp_path):
    """RR17-59 (fails pre-fix): the tree joined the visited set
    BEFORE the floor check — a floor-refused branch (which never
    replayed) left its tree visited, and a LATER alternative
    converging on the same tree with a SUFFICIENT floor was
    discarded as NO_DISTINCT_ALTERNATIVE ('already visited'): a
    rescuable escalation stayed escalated. The floor is a property
    of the alternative realization, not of the tree; novelty joins
    the visited state only once a branch actually replays."""
    plan = _plan4(tmp_path)
    replay = SpeculativeForwardReplay(_mode(lambda p: "valid:x"))
    visited = set()
    # alternative A: floor 0.4 < 0.8 — refused, never replayed
    refused = replay.run(plan, 0, 3, alternative_tree="T_B",
                         original_tree="T_A",
                         alternative_floor=0.4,
                         acceptance_floor=0.8,
                         visited_trees=visited)
    assert refused.outcome == FLOOR_REFUSED
    assert "T_B" not in visited       # pre-fix: poisoned here
    # alternative B: SAME tree, sufficient floor — must replay
    rescued = replay.run(plan, 0, 3, alternative_tree="T_B",
                         original_tree="T_A",
                         alternative_floor=0.9,
                         acceptance_floor=0.8,
                         visited_trees=visited)
    assert rescued.outcome == BRANCH_PASSED    # pre-fix: NO_DISTINCT
    assert "T_B" in visited                    # NOW it is visited
    # and a third arrival at T_B is still novelty-refused
    again = replay.run(plan, 0, 3, alternative_tree="T_B",
                       original_tree="T_A",
                       visited_trees=visited)
    assert again.outcome == NO_DISTINCT_ALTERNATIVE


def test_rr20_19_edit_then_rename_is_a_dependency(tmp_path):
    """RR20-19 (fails pre-fix: NO_KNOWN_DEPENDENCY): C1 modifies
    a.py; C2 renames a.py -> moved/a.py. The dependency walk checked
    only EARLIER renames — the later commit's rename of a path the
    earlier commit touched shared no file (new name != old name) and
    produced no evidence, so the edit that motivated the rename read
    as reorderable-independent."""
    import shutil
    from pathlib import Path
    import tempfile
    from capybase.series_plan import build_series_plan

    repo = Path(tempfile.mkdtemp(prefix="rr20-19-", dir=str(tmp_path)))
    try:
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "seed", "--allow-empty")
        base = _git(repo, "rev-parse", "HEAD").stdout.strip()
        (repo / "a.py").write_text("def foo():\n    return 1\n")
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "C1 edit a.py")
        c1 = _git(repo, "rev-parse", "HEAD").stdout.strip()
        (repo / "moved").mkdir()
        _git(repo, "mv", "a.py", "moved/a.py")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "C2 rename")
        c2 = _git(repo, "rev-parse", "HEAD").stdout.strip()
        plan = build_series_plan(repo, base, "HEAD")
        edge = plan.dependencies[(c2, c1)]
        # the honest assertion: evidence names the rename link
        assert "rename-pre:a.py->moved/a.py" in edge.evidence
    finally:
        shutil.rmtree(repo, ignore_errors=True)


def test_rr20_20_typechange_is_a_modification_not_unknown(tmp_path):
    """RR20-20 (fails pre-fix: the commit's extraction degrades to
    UNKNOWN and every edge touching it becomes kind=UNKNOWN): a
    symlink -> regular file flip emits status T; it IS a content
    modification of the path."""
    import os
    import shutil
    from pathlib import Path
    import tempfile
    from capybase.series_plan import build_series_plan

    repo = Path(tempfile.mkdtemp(prefix="rr20-20-", dir=str(tmp_path)))
    try:
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "seed", "--allow-empty")
        base = _git(repo, "rev-parse", "HEAD").stdout.strip()
        (repo / "target.txt").write_text("body\n")
        os.symlink("target.txt", repo / "a.py")
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "C1 symlink")
        c1 = _git(repo, "rev-parse", "HEAD").stdout.strip()
        os.remove(repo / "a.py")          # unlink the SYMLINK
        (repo / "a.py").write_text("def foo():\n    return 2\n")
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "C2 flip type")
        c2 = _git(repo, "rev-parse", "HEAD").stdout.strip()
        # confirm the fixture actually produced a T row
        ns = _git(repo, "diff", "--name-status", "-M", f"{c1}", c2)
        assert ns.stdout.startswith("T\t") or "\nT\t" in ns.stdout
        plan = build_series_plan(repo, base, "HEAD")
        edge = plan.dependencies[(c2, c1)]
        # pre-fix: kind == UNKNOWN for the degraded extraction
        assert "file:a.py" in getattr(edge, "evidence", ())
    finally:
        shutil.rmtree(repo, ignore_errors=True)


def test_rr22_43_refused_branch_carries_no_visited_tree(tmp_path):
    """RR22-43 (CALIBRATED: the report's poisoning CALLER does not
    exist — SpeculativeForwardReplay.run has no production reader of
    visited_tree, probed; the internal visited-set law of RR17-59
    already holds. Adopted as semantic hygiene): the field's own
    contract is 'the tree that JOINED the visited state' — a refused
    branch never joined, so carrying the OID published a false value
    any future coordinator trusting the contract would re-poison the
    novelty set with. The refused tree is named in the note."""
    replay = SpeculativeForwardReplay(_mode(lambda p: "valid:x"))
    refused = replay.run(
        _plan4(tmp_path), 0, 3, alternative_tree="T_B",
        original_tree="T_A", alternative_floor=0.8,
        acceptance_floor=0.9)
    assert refused.outcome == FLOOR_REFUSED
    assert refused.visited_tree == ""     # never joined
    assert "T_B" in refused.note          # still attributable
    # the RR17-59 law: the refused tree does NOT block a later
    # sufficient-floor alternative converging on it
    visited = set()
    replay.run(_plan4(tmp_path), 0, 3, alternative_tree="T_B",
               original_tree="T_A", visited_trees=visited,
               alternative_floor=0.95, acceptance_floor=0.9)
    later = replay.run(_plan4(tmp_path), 0, 3,
                       alternative_tree="T_B", original_tree="T_A",
                       visited_trees=visited,
                       alternative_floor=0.95, acceptance_floor=0.9)
    assert later.outcome == NO_DISTINCT_ALTERNATIVE  # joined ONCE
    # a PASSED branch still carries its tree (control)
    passed = replay.run(_plan4(tmp_path), 0, 3,
                        alternative_tree="T_C", original_tree="T_A",
                        alternative_floor=0.95,
                        acceptance_floor=0.9)
    assert passed.outcome == BRANCH_PASSED
    assert passed.visited_tree == "T_C"
