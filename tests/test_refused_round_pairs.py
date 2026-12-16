"""A refused round leaves no pair behind in the accepted map.

The whole-file loop records a buffer a deterministic repair produced — the
import dedup, the coherence rung, the verifier's own repair — as one
whole-file pair, because the per-unit pairs describe the composition that
was repaired. The pair says "this text is the file's resolution". A text the
gate refused is no file's resolution: on a round that fails and escalates,
the map must still describe the composition the units resolved, or the
reconciliation supersedes the per-unit outcomes that passed, journals an
accept for the refused text, and the experience store keeps it as a
positive example.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from capybase.config import Config
from capybase.orchestrator import Orchestrator
from capybase.resolution_engine import ResolutionEngine
from capybase.verification import VerificationFailure, VerificationResult

_PATH = "f.c"
_INCLUDE = "#include <stdio.h>\n"
_ONE = "src/f.c:9:1: error: the one failure"


def _failing(messages: list[str]):
    return VerificationResult(
        candidate_id="f.c:file", unit_id="f.c:file", passed=False,
        hard_failures=[
            VerificationFailure(
                validator="build_test", severity="error", message=m,
                detail={"all_real_errors": [m]})
            for m in messages],
        features={"syntax_tool": "cc_build_command",
                  "build_error_count": len(messages)})


def _conflicted(tmp_path: Path) -> Path:
    """A C file whose every composition carries one include twice: once in
    the head the merge never touches and once in the tail, so the import
    dedup fires on whatever the unit resolves to."""
    repo = tmp_path / "r"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *args],
                       capture_output=True, text=True)

    tail = "int shared(int a) { return a; }\n" + _INCLUDE
    git("init", "-q", "-b", "main")
    (repo / _PATH).write_text(_INCLUDE + "int base(void) { return 0; }\n" + tail)
    git("add", "-A"); git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "current")
    (repo / _PATH).write_text(_INCLUDE + "int current(void) { return 1; }\n" + tail)
    git("add", "-A"); git("commit", "-q", "-m", "current")
    git("checkout", "-q", "main"); git("checkout", "-q", "-b", "replayed")
    (repo / _PATH).write_text(_INCLUDE + "int replayed(void) { return 2; }\n" + tail)
    git("add", "-A"); git("commit", "-q", "-m", "replayed")
    git("checkout", "-q", "replayed")
    git("merge", "--no-ff", "-m", "merge", "current")     # conflicts
    return repo


def _refused_round(tmp_path, monkeypatch):
    """The real step on a gate that refuses every whole text, with every
    repair door declining: the file escalates. Returns the orchestrator,
    the step's result and the journal's event names."""
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.policy.max_whole_file_repair_retries = 1
    orch = Orchestrator(
        cfg, repo=str(_conflicted(tmp_path)),
        resolution_engine=ResolutionEngine(cfg.model),
        out=lambda *_a, **_k: None)
    orch._step_seeded_files = set()

    def verify_file(*args, **kwargs):
        if kwargs.get("whole_is_pristine_side"):
            return _failing(["a pristine side that does not build"])
        return _failing([_ONE])

    monkeypatch.setattr(orch.verification, "verify_file", verify_file)
    monkeypatch.setattr(
        orch.verification, "verify",
        lambda unit, cand: VerificationResult(
            candidate_id=cand.candidate_id, unit_id=unit.unit_id, passed=True,
            hard_failures=[], features={}))
    monkeypatch.setattr(orch, "_guarded_whole_file_repair",
                        lambda *a, **k: None)
    for door in ("_try_true_side_portfolio", "_try_side_takeover_rescue",
                 "_try_zero_resolution_round",
                 "_try_context_fault_round", "_try_artifact_regeneration",
                 "_f1_tier2_adjudicate", "_try_context_merge"):
        monkeypatch.setattr(orch, door, lambda *a, **k: None)
    result = orch._resolve_step()
    kinds = [e.event_type for e in orch.journal.read_events()]
    return orch, result, kinds


def _provenances(pairs) -> list[str]:
    return [str(getattr(cand, "provenance", "")) for _unit, cand in pairs or []]


def test_a_deduped_buffer_the_gate_refused_is_no_file_resolution(
        tmp_path, monkeypatch):
    """The splice carries an include twice; the dedup removes one and the
    gate refuses the deduped text; every repair declines. The dedup's pair
    stood in the accepted map at the escalation exit: the reconciliation
    found an all-whole-file entry, superseded the unit outcomes that had
    passed, and journaled an accept for the refused text. The pair is
    promoted only where the round's verdict passes, as the coherence seat's
    is."""
    orch, result, kinds = _refused_round(tmp_path, monkeypatch)
    assert "file_linker_dedup" in kinds, kinds          # the dedup fired
    assert result.escalated
    refused = [o for o in result.outcomes
               if o.unit.unit_id == f"{_PATH}:repaired_buffer"]
    assert refused == [], [
        (o.accepted.provenance, o.superseded) for o in refused]
    assert "deterministic_import_dedup" not in _provenances(
        orch._step_accepted_by_path.get(_PATH))
    assert not [e.payload for e in orch.journal.read_events()
                if e.event_type == "candidate_accepted" and any(
                    "import_dedup" in str(v) for v in e.payload.values())]
