"""M12-1 step 1 (S30-12) — the terminal beam as the last-mile rescue.

The s29 funnel finding: the last-mile five ALL died at the terminal
escalation exit with the two-arm ladder declining, while the terminal
beam (S29-117 — deterministic, zero-model, gate-guarded) was never
armed. These pins hold the beam's rescue behavior at the unit level:
the mismatch-closer rung now reachable WITHOUT its pilot flag (the
beam's deterministic_only marker implies its own rungs — the pipeline
sites keep their flags), the flag defaults untouched, and the safe
decline.

The offline evidence these encode: driving _terminal_beam_rescue on the
five's real s29 failing buffers converted cython-0054 and sklearn-0028
(side-pick, gate-verified) and exposed sklearn-0005's paren mismatch
sitting behind an unrelated pilot flag.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

from capybase.config import Config
from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
from capybase.orchestrator import Orchestrator
from capybase.verification import VerificationFailure

from tests.conftest import git


def _orch(tmp_path: Path, name: str) -> Orchestrator:
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "keep.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    cfg = Config()  # DEFAULT config: no pilot flags, no beam flag needed
    cfg.model.model = "fake"
    return Orchestrator(cfg, repo=str(repo), resolution_engine=None)


def _substrate(path: str, language: str, original: str,
               broken: str, sides: tuple[str, str, str]):
    unit = ConflictUnit(
        session_id="s30", step_index=1, path=path, language=language,
        unit_id=f"{path}:1:0", unit_kind="whole_file", marker_span=None,
        base=ConflictSide(label="BASE", text=sides[0]),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=sides[1]),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=sides[2]),
        original_worktree_text=original)
    cand = CandidateResolution(
        candidate_id=f"{path}:1:0:test", unit_id=unit.unit_id,
        model_name="test", prompt_version="test",
        resolved_text=broken, provenance="plain_llm")
    return [(unit, cand)]


def test_beam_mismatch_closer_rescues_without_pilot_flags(tmp_path):
    """The sklearn-0005 shape: a paren-mismatch buffer at a known line.
    DEFAULT config — the rung was always reachable; the BEAM (armed
    here directly) is the route that reaches it from the terminal
    exit, per M12-1's "deterministic local repairs first"."""
    orch = _orch(tmp_path, "m12-mc")
    lines = ["def f(x):", "    y = [1, 2)", "    return y"]
    broken = "\n".join(lines) + "\n"
    original = broken  # marker-laden original is irrelevant for a whole-file unit
    sides = (original, "    y = [1, 2]\n", "    y = [1, 2]\n")
    substrate = _substrate("a.py", "python", original, broken, sides)
    failures = [VerificationFailure(
        validator="syntax", severity="error",
        message=("SyntaxError: closing parenthesis ')' does not match "
                 "opening parenthesis '[' (at line 2)"),
        detail={})]
    beam = orch._terminal_beam_rescue("a.py", substrate, failures)
    assert beam is not None, "the mismatch closer must rescue this buffer"
    repaired = beam[0][1].resolved_text
    assert "y = [1, 2]" in repaired, repaired
    evs = orch.journal.read_events()
    assert any(e.event_type == "mismatch_closer_applied"
               for e in evs)
    assert any(e.event_type == "terminal_beam_engaged" for e in evs)


def test_beam_side_pick_rescues_indent_error(tmp_path):
    """The cython-0054 shape: the merge text fails the parse
    identically across retries while a SIDE compiles — the side-pick
    rung hoists it, gate-verified (the offline replay's 2/5)."""
    orch = _orch(tmp_path, "m12-sp")
    broken = "def f(x):\nif x:\nreturn 1\n"      # unindented body
    good = "def f(x):\n    if x:\n        return 1\n"
    original = broken
    sides = (good, good, good)  # both sides carry the valid block
    substrate = _substrate("a.py", "python", original, broken, sides)
    failures = [VerificationFailure(
        validator="syntax", severity="error",
        message=("Sorry: IndentationError: expected an indented block "
                 "after function definition on line 1 (tmp.py, line 1)"),
        detail={})]
    beam = orch._terminal_beam_rescue("a.py", substrate, failures)
    assert beam is not None
    assert beam[0][1].resolved_text == good
    assert any(e.event_type == "side_pick_applied"
               for e in orch.journal.read_events())


def test_beam_declines_safely_when_no_rung_applies(tmp_path):
    """A failure no rung can address AND no compiling side to hoist
    (both sides identical to the broken merge): the rescue declines
    with the original candidate untouched. (When a side DOES compile,
    side-pick legitimately hoists it — pinned by the indent test
    above; the beam's contract is changed-AND-gate-passing.)"""
    orch = _orch(tmp_path, "m12-decline")
    broken = "def f(x):\n    return oops_undefined\n"   # parses clean
    substrate = _substrate("a.py", "python", broken, broken,
                           (broken, broken, broken))
    failures = [VerificationFailure(
        validator="syntax", severity="error",
        message="NameError: name 'oops_undefined' is not defined",
        detail={})]
    beam = orch._terminal_beam_rescue("a.py", substrate, failures)
    assert beam is None
    assert substrate[0][1].resolved_text == broken


def test_mismatch_closer_silent_decline_now_journaled(tmp_path):
    """S30-12 observability (superseded reason in S30-14): the fix
    declining was SILENT; the funnel needs the reason. This fixture's
    assembly carries NO family mismatch at all (the diagnostic came from
    a different buffer state) — the buffer scan's honest decline is
    no_mismatch_in_assembly; the named-line variant decline
    (no_mismatch_found_on_line) survives for assemblies where the scan
    hits but the line yields no variants."""
    orch = _orch(tmp_path, "m12-mc-silent")
    lines = ["def f(x):", "    y = [1, 2,", "    return z]"]
    broken = "\n".join(lines) + "\n"
    substrate = _substrate("a.py", "python", broken, broken,
                           (broken, broken, broken))
    failures = [VerificationFailure(
        validator="syntax", severity="error",
        message=("SyntaxError: closing parenthesis ')' does not match "
                 "opening parenthesis '[' (at line 2)"),
        detail={})]
    beam = orch._terminal_beam_rescue("a.py", substrate, failures)
    assert beam is None
    declines = [e.payload for e in orch.journal.read_events()
                if e.event_type == "mismatch_closer_declined"]
    assert declines and declines[0].get(
        "reason") == "no_mismatch_in_assembly"
    assert substrate[0][1].resolved_text == broken


def test_beam_flag_default_off_rungs_default_on():
    """The S30-12 finding, pinned: the beam ROUTE flag is default-off
    (armed by the harness since S30-12) while its deterministic rungs
    were ALWAYS reachable (default-on) — sklearn-0005's paren mismatch
    went unrepaired in s29 because the route was missing, not the
    rungs. If these defaults change, this pin is the tripwire that
    makes the posture change visible."""
    cfg = Config()
    assert cfg.future.enable_terminal_beam is False
    assert cfg.future.enable_tree_absent_deletion is True
    assert cfg.future.enable_hunk_substitution is True
