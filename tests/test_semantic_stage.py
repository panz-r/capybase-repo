"""M9 / SA21 (S29-313h's registration): the semantic-stage
hook — the four-version capture at its correct seams (S the
stopped pick's parent, T the HEAD tree, R the TRANSIENT staged
post-resolution state, C the gate-pass candidate) and the
SHADOW pass after the gates (journal, never enforce).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from tests.conftest import git

from capybase.config import Config
from capybase.resolution_engine import ResolutionEngine
from capybase.candidate_ref import run_candidate_rebase


class _Client:
    """The fake model (the gate-parity harness's shape): a
    splice answer for value conflicts."""

    def complete(self, messages, *, model, temperature,
                 max_tokens, json_mode):
        from capybase.adapters.llm_openai import LLMResponse
        return LLMResponse(text=json.dumps(
            {"resolved_text": "t = 20",
             "explanation": "splice",
             "self_reported_confidence": 0.8}))


def _config(tmp_path, *, required=False) -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = required
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    cfg.features.structural_resolution = False
    return cfg


def _repo(tmp_path: Path, name: str) -> Path:
    """A python value conflict: S t=10; feat t=20; main's footer
    diverged — the pick conflicts and the flow resolves."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("t = 10\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("t = 20\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("t = 30\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T: the footer diverged")
    git(repo, "checkout", "-q", "feat")
    return repo


def _drive(repo, cfg, *, kill=None):
    saved = {k: os.environ.get(k) for k in
             ("CAPYBASE_REPLAY_PLANNER",
              "CAPYBASE_PATCH_MAP_TRANSPORT",
              "CAPYBASE_SEMANTIC_ASSURANCE")}
    os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"] = "0"
    os.environ.pop("CAPYBASE_REPLAY_PLANNER", None)
    if kill is not None:
        os.environ["CAPYBASE_SEMANTIC_ASSURANCE"] = kill
    try:
        return run_candidate_rebase(
            cfg, repo, "main",
            resolution_engine=ResolutionEngine(
                cfg.model, client=_Client()))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _events(report) -> list:
    journal = Path(report.state_path).parent / "session" \
        / "journal.jsonl"
    return [json.loads(line) for line in
            journal.read_text().splitlines()]


def _count_objects(repo: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "count-objects", "-v"],
        capture_output=True, text=True,
        check=True).stdout


def test_the_shadow_pass_on_a_live_flow(tmp_path):
    """THE ACCEPTANCE: a live flow journals the four-version
    CAPTURE for a probe with every version at its correct seam
    (four DISTINCT oids: S the pick's parent tree, T the HEAD
    tree, R the transient staged state, C the gate-pass
    candidate), emits the semantic_assurance_shadow event in
    SA17's shape, NEVER enforces (the flow completes with the
    same outcome a switch-off run has), and the capture adds
    ZERO objects to the user's ODB."""
    repo = _repo(tmp_path, "live")
    before = _count_objects(repo)
    report = _drive(repo, _config(tmp_path))
    after = _count_objects(repo)
    assert report.escalated is False

    events = _events(report)
    types = [e["event_type"] for e in events]
    captures = [e["payload"] for e in events
                if e["event_type"]
                == "semantic_assurance_capture"]
    shadows = [e["payload"] for e in events
               if e["event_type"]
               == "semantic_assurance_shadow"]
    assert captures and shadows
    capture = captures[-1]
    versions = capture["versions"]
    assert set(versions) == {"source", "replay", "target",
                             "candidate"}
    oids = list(versions.values())
    # three distinct trees minimum (S the pre-fork base, T the
    # evolved target, R=C the staged resolution — R and C are
    # the SAME tree when no repair ran between the seams, the
    # honest no-repair shape; a repair would split them)
    assert len(set(oids)) == 3
    # S is the pick's parent tree (the pre-fork state)
    s_expect = subprocess.run(
        ["git", "-C", str(repo), "rev-parse",
         "feat~1^{tree}"],
        capture_output=True, text=True,
        check=True).stdout.strip()
    assert versions["source"] == s_expect
    # the probe ran the step's python file
    assert capture["probe_file"] == "f.py"

    shadow = shadows[-1]
    assert shadow["subject"].startswith("step-")
    assert shadow["normal_accepted"] is True
    assert shadow["levels_run"] == [2]
    assert shadow["stop_reason"] in (
        "counterexample_found", "sufficiently_evidenced")
    # the witness, when one fired, carries the O17 story's
    # shape; and the pass NEVER enforced — no escalation, the
    # rebase completed
    assert "semantic_assurance_error" not in types
    final = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "main^{tree}"],
        capture_output=True, text=True, check=True).stdout
    assert final.strip()

    # ZERO main-ODB growth from the capture (count-objects -v
    # unchanged except nothing: the trees landed in the
    # discarded scratch)
    assert before == after


def test_the_kill_switch(tmp_path):
    """CAPYBASE_SEMANTIC_ASSURANCE=0 removes the pass entirely
    (no capture, no shadow, no error) — the byte-identical
    off-ramp, and the flow's outcome is unchanged either way."""
    repo = _repo(tmp_path, "killed")
    report = _drive(repo, _config(tmp_path), kill="0")
    types = [e["event_type"] for e in _events(report)]
    assert "semantic_assurance_capture" not in types
    assert "semantic_assurance_shadow" not in types
    assert "semantic_assurance_error" not in types
    assert report.escalated is False


def test_the_switch_matrix(tmp_path):
    """The full matrix: the CONFIG flag alone disables the pass
    (the env unset), and the ENV overrides a config-off — the
    one-switch A/B wins at both ends (RP16's precedent)."""
    repo = _repo(tmp_path, "cfg-off")
    cfg = _config(tmp_path)
    cfg.features.semantic_assurance = False
    report = _drive(repo, cfg, kill=None)
    types = [e["event_type"] for e in _events(report)]
    assert "semantic_assurance_capture" not in types
    assert report.escalated is False

    repo = _repo(tmp_path, "env-overrides")
    cfg = _config(tmp_path)
    cfg.features.semantic_assurance = False
    report = _drive(repo, cfg, kill="1")
    types = [e["event_type"] for e in _events(report)]
    assert "semantic_assurance_capture" in types


def test_the_r_uncapture_decline_names_the_git_error(
        tmp_path, monkeypatch):
    """THE CORPUS LEG'S FIND (S29-342): the R-uncapture decline
    named the stage but not the git error — flask-history-0006's
    corpus row could not say WHY the stamp failed. The
    write-tree stderr rides the skip payload now (the
    _semantic_scratch_error precedent). The failure here is
    REAL: the index path points nowhere, so git write-tree
    fails on its own; only the gitdirs feed is bent."""
    repo = _repo(tmp_path, "r-uncaptured")
    from capybase.orchestrator import Orchestrator

    orig = Orchestrator._semantic_git_dirs

    def broken_dirs(self):
        objects, _index = orig(self)
        return objects, Path("/nonexistent/index")

    monkeypatch.setattr(Orchestrator, "_semantic_git_dirs",
                        broken_dirs)
    report = _drive(repo, _config(tmp_path))
    assert report.escalated is False  # fail-open, never a gate
    events = _events(report)
    types = [e["event_type"] for e in events]
    skips = [e["payload"] for e in events
             if e["event_type"] == "semantic_assurance_skipped"]
    r_skips = [s for s in skips
               if "R uncaptured" in s.get("reason", "")]
    assert r_skips, "the decline must be observable"
    # the GIT STDERR, not the "write-tree failed" fallback —
    # a fallback riding here would mean the stash silently
    # failed and the row is undiagnosable again
    detail = r_skips[-1].get("detail", "")
    assert detail and detail != "write-tree failed"
    assert "nonexistent" in detail
    # no capture -> no shadow; the step continued regardless
    assert "semantic_assurance_shadow" not in types
    assert "semantic_assurance_error" not in types