"""M12-5b: THE SCAFFOLD FLOOR — the accepted buffer must preserve the
file's UNDISPUTED SCAFFOLD (the conflicted buffer's lines outside
every hunk: bytes no side disputed). The sqlite-0103/php-0148 class —
empty or alien buffers that "compiled" through per-file gates and
were ACCEPTED (s29), with the WORKING judge's deleted-line semantics
counting the emptiness as deletion-respect. A STRUCTURAL reason only:
the oracle is never consulted, no similarity threshold runs; the
floor trips at the acceptance write, journals
``semantic_assurance_floor``, restores the conflicted original, and
escalates. The judge is ONE implementation
(capybase.merge_intent.scaffold_presence) — the orchestrator floor
and the live eval's WORKING guard + row stamp all speak its numbers.
Whole-file conflicts have no scaffold to judge (None — vacuous, the
reflowing generated grammars never false-positive)."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from pathlib import Path

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.config import Config
from capybase.merge_intent import scaffold_presence
from capybase.orchestrator import Orchestrator, StepResult
from tests.conftest import git

_ROOT = Path(__file__).resolve().parent.parent
_TESTDATA = _ROOT / "extracted-testdata" / "realworld"


def _load_runner():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_scaffold",
        _ROOT / "scripts" / "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_scaffold"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    return mod


_R = _load_runner()


def _case(cid: str) -> dict:
    return json.loads((_TESTDATA / f"{cid}.json").read_text())


# -- the judge -----------------------------------------------------------


def test_the_judge_basics():
    d = _case("sqlite-history-0103")
    marker = d["marker_original"]
    # an empty/alien buffer shares nothing with the scaffold
    assert scaffold_presence(marker, "") == 0.0
    assert scaffold_presence(marker, "int main(void) { return 0; }\n") < 0.05
    # a side take carries the undisputed scaffold verbatim
    assert scaffold_presence(marker, d["current"]) > 0.95
    # the hunk-collage (the disputed lines only) is not the file
    hunks = "\n".join(
        ln for ln in marker.splitlines()
        if ln.startswith(("<<<<<<<", "=======", ">>>>>>>"))
        or False)
    assert scaffold_presence(marker, hunks) == 0.0
    # a whole-file conflict has no scaffold to judge — None, vacuous
    whole = "a\n<<<<<<<\nb\n=======\nc\n>>>>>>>\nd\n"
    assert scaffold_presence(whole, "anything") is None


def test_the_php_0148_closure():
    """The WORKING hole's structural counter-evidence: php-0148's
    s29 row scored winner-preservation 0.909 / loser 0.500 from an
    (reconstructed) empty buffer — emptiness reads as deletion-
    respect to the preservation judges. The scaffold share of the
    same emptiness is 0.0: not a resolution of the file."""
    d = _case("php-history-0148")
    assert scaffold_presence(d["marker_original"], "") == 0.0
    assert scaffold_presence(
        d["marker_original"], d["current"]) > 0.95


def test_the_duckdb_grammar_class_never_false_positives():
    """The reflowing generated grammars: the file is effectively one
    giant hunk (0097's true scaffold is 5 nonblank lines of 5079), so
    the floor is honestly VACUOUS — None, never a trip. The M12-5
    reflow law's production-side complement."""
    d = _case("duckdb-history-0097")
    assert scaffold_presence(
        d["marker_original"], d["expected_resolved"]) is None


def test_the_calibration_side_takes_pass():
    """THE FLOOR'S CALIBRATION WITNESS: the marker's clean regions
    carry CLEANLY-MERGED content, so a legitimate one-side take may
    drop the other side's clean edits — sqlite-0103's replayed take
    preserves 0.9458 of the scaffold (the lowest legitimate shape
    measured), its current take 0.979, the oracle 0.995. The floor
    sits at 0.90: every legitimate shape clears it, the alien class
    sits at ~0.0 (10x separation)."""
    d = _case("sqlite-history-0103")
    m = d["marker_original"]
    rp = scaffold_presence(m, d["replayed"])
    assert 0.90 <= rp < 0.95  # the witness: a legitimate take below 0.95
    assert scaffold_presence(m, d["current"]) > rp
    assert scaffold_presence(m, d["expected_resolved"]) > 0.95


# -- the orchestrator floor ---------------------------------------------


ORIGINAL = (
    "import os\n"
    "import sys\n"
    "\n"
    "CONST = 41\n"
    "\n"
    "\n"
    "def helper(x):\n"
    "    return x + CONST\n"
    "\n"
    "\n"
    "def main():\n"
    "    print(helper(1))\n"
    "\n"
    "\n"
    "if __name__ == '__main__':\n"
    "    main()\n")


def _orch(tmp_path, name, *, flag=True):
    repo = Path(tempfile.mkdtemp(prefix=f"{name}-")) / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "k.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-qm", "b")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.future.enable_scaffold_floor = flag
    cfg.journal.store_snapshots = False
    return Orchestrator(cfg, repo=str(repo), resolution_engine=None)


def _unit():
    original = ORIGINAL.replace(
        "    return x + CONST\n",
        "<<<<<<<\n    return x + CONST\n=======\n"
        "    return x + CONST + 1\n>>>>>>>\n")
    return ConflictUnit(
        session_id="s", step_index=1, path="m.py", language="python",
        unit_id="m.py:8-8", unit_kind="text_marker_block",
        marker_span=(8, 8),
        base=ConflictSide(label="BASE", text="    return x + CONST\n"),
        current=ConflictSide(
            label="CURRENT_UPSTREAM_SIDE", text="    return x + CONST\n"),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE",
            text="    return x + CONST + 1\n"),
        original_worktree_text=original)


def _accepted(text):
    return [(_unit(), CandidateResolution(
        candidate_id="c1", unit_id="m.py:8-8", model_name="m",
        prompt_version="v", resolved_text=text))]


def _events(orch, kind):
    return [e.payload for e in orch.journal.read_events()
            if e.event_type == kind]


def _legit_buffer(unit):
    return unit.original_worktree_text.replace(
        "<<<<<<<\n    return x + CONST\n=======\n"
        "    return x + CONST + 1\n>>>>>>>\n",
        "    return x + CONST + 1\n")


def test_the_floor_blocks_the_alien_write(tmp_path):
    orch = _orch(tmp_path, "sf-block")
    unit = _unit()
    result = StepResult(step_index=1)
    alien = "print('not the file')\n"
    orch._write_and_stage(
        "m.py", alien, result, accepted=_accepted(alien))
    assert result.escalated is True
    assert "scaffold floor" in result.reason
    ev = _events(orch, "semantic_assurance_floor")
    assert len(ev) == 1 and ev[0]["check"] == "scaffold_floor"
    assert ev[0]["share"] == 0.0
    # the write is BLOCKED: the conflicted original is restored (the
    # terminal state carries the markers, not a gutted file) and no
    # file_written was journaled
    assert _events(orch, "file_written") == []
    on_disk = (Path(orch.git.repo) / "m.py").read_text()
    assert on_disk == unit.original_worktree_text
    assert "<<<<<<<" in on_disk


def test_the_floor_passes_a_legitimate_resolution(tmp_path):
    orch = _orch(tmp_path, "sf-pass")
    unit = _unit()
    buffer = _legit_buffer(unit)
    result = StepResult(step_index=1)
    orch._write_and_stage(
        "m.py", buffer, result, accepted=_accepted(buffer))
    assert result.escalated is not True
    assert len(_events(orch, "semantic_assurance_floor")) == 0
    assert len(_events(orch, "file_written")) == 1
    assert (Path(orch.git.repo) / "m.py").read_text() == buffer


def test_the_flag_off_default_keeps_the_legacy_posture(tmp_path):
    orch = _orch(tmp_path, "sf-off", flag=False)
    unit = _unit()
    alien = "\n"
    result = StepResult(step_index=1)
    orch._write_and_stage(
        "m.py", alien, result, accepted=_accepted(alien))
    assert result.escalated is not True
    assert _events(orch, "semantic_assurance_floor") == []
    assert (Path(orch.git.repo) / "m.py").read_text() == alien


# -- the eval-side WORKING guard ----------------------------------------


def _row(**kw):
    r = _R.CaseResult(id="c1", language="c", dataset="d")
    r.escalated = False
    r.marker_free = True
    r.compiles = True
    r.matches_oracle = 0.5
    r.loser_preservation = 0.9
    r.winner_preservation = 0.9
    for k, v in kw.items():
        setattr(r, k, v)
    return r


def test_the_working_guard_requires_the_scaffold():
    """php-0148's s29 shape: preservation floors cleared by literal
    emptiness — the guard demands the structural counter-evidence."""
    assert _R._is_working(_row(scaffold_share=0.0)) is False
    # a whole-file conflict has none to judge — None passes
    assert _R._is_working(_row(scaffold_share=None)) is True
    # the calibration witness: a legitimate side take at 0.9458 passes
    assert _R._is_working(_row(scaffold_share=0.9458)) is True


def test_the_recovered_write_supersedes_the_trip(tmp_path):
    """S30-38b: a floor trip blocks ONE acceptance attempt, not the
    file's fate — the m12-5b trial fired candidate_accepted AFTER the
    floor event (the unit loop recovered). A subsequent successful
    write+stage of the tripped path clears the trip's OWN escalation
    (never another error's); a sibling path's success cannot."""
    orch = _orch(tmp_path, "sf-recover")
    unit = _unit()
    result = StepResult(step_index=1)
    # the alien attempt trips
    alien = "print('not the file')\n"
    orch._write_and_stage("m.py", alien, result, accepted=_accepted(alien))
    assert result.escalated is True
    assert len(_events(orch, "semantic_assurance_floor")) == 1
    # the loop recovers: a real buffer re-reaches the write
    good = _legit_buffer(unit)
    orch._write_and_stage("m.py", good, result, accepted=_accepted(good))
    assert result.escalated is False
    assert result.reason == ""
    assert (Path(orch.git.repo) / "m.py").read_text() == good
    assert len(_events(orch, "file_written")) == 1


def test_the_recovery_clear_never_touches_other_errors(tmp_path):
    """The clear is scoped to the floor's own reason: an escalated
    result from ANOTHER error keeps its flag through a sibling or
    later write."""
    orch = _orch(tmp_path, "sf-scope")
    unit = _unit()
    result = StepResult(step_index=1)
    alien = "x\n"
    orch._write_and_stage("m.py", alien, result, accepted=_accepted(alien))
    result.reason = "some unrelated terminal error"
    good = _legit_buffer(unit)
    orch._write_and_stage("m.py", good, result, accepted=_accepted(good))
    assert result.escalated is True  # the unrelated error stands
    assert result.reason == "some unrelated terminal error"
