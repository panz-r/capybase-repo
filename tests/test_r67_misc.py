"""Pins for seats worked in this batch: each red on the tree before its
fix, green after it. Synthetic code only."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from capybase.config import Config, SystemOneConfig
from capybase.decisions import (
    NONE_OF_THE_ABOVE,
    VERDICT_INSUFFICIENT_EVIDENCE,
    SystemOneClient,
)
from capybase.investigation import Correspondence, InvestigationLoop
from capybase.orchestrator import Orchestrator, StepResult
from capybase.test_execution import SUITE_FAILED

from tests.conftest import git


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("one\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    return repo


def _orch(repo: Path, *, suite: str) -> Orchestrator:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.journal.store_snapshots = False
    cfg.tests.required = False            # the permissive posture
    cfg.tests.pre_continue = ""           # no build command configured
    cfg.tests.final = "true"
    cfg.tests.suite = suite
    cfg.tests.suite_timeout_seconds = 60
    return Orchestrator(cfg, repo=str(repo), resolution_engine=None)


def test_a_regate_with_no_build_command_keeps_the_suite_s_reason(tmp_path):
    """The build stage of a re-gate runs no command and writes no verdict;
    the gate's read must not take the previous gate's suite False for the
    build's. The second gate of the same bytes through the same StepResult
    answers with the suite's reason, so the reopen rungs that enter on it
    still fire."""
    repo = _repo(tmp_path)
    orch = _orch(repo, suite="printf 'not ok 1 - a_test\\n'; exit 1")
    result = StepResult(step_index=1)
    assert orch._run_tests("pre_continue", result) is False
    assert orch._last_gate_reason.startswith(SUITE_FAILED)
    assert orch._run_tests("pre_continue", result) is False
    assert orch._last_gate_reason.startswith(SUITE_FAILED), (
        orch._last_gate_reason)


def test_a_rejection_retires_the_carried_candidates():
    """Round 1 cannot decide (the carry is taken); round 2 answers NONE
    over everything shown. The question defines NONE as a grounded
    rejection — the candidate never returns — so the third screen must
    not offer the round-2 refused sites again."""
    initial = [
        Correspondence(symbol="Transform",
                       repo_path="src/old/factory.cpp", line=2,
                       line_text="void F::Transform(Token &t) {",
                       chosen_by="deterministic"),
        Correspondence(symbol="Transform",
                       repo_path="src/old/other.cpp", line=5,
                       line_text="void G::Transform(Token &t) {",
                       chosen_by="deterministic"),
    ]

    class StubExpander:
        """One new site per expansion, in call order."""

        def __init__(self):
            self.calls = 0

        def expand(self, strategy, symbol):
            self.calls += 1
            n = self.calls
            return SimpleNamespace(hits=[SimpleNamespace(
                anchor=SimpleNamespace(
                    repo_path=f"src/new/site{n}.cpp", line=n * 10,
                    symbol="Transform"),
                line_text=f"void H{n}::Transform(Token &t) {{")])

    screens: list[list[str]] = []

    def transport(url, body, headers, timeout):
        import json
        q = json.loads(body.decode("utf-8"))["questions"]["q"]
        if q.get("instructions", "").startswith(
                "Which candidate is the evolved form"):
            keys = [k for k in q.get("criteria", {})
                    if k not in (VERDICT_INSUFFICIENT_EVIDENCE,
                                 NONE_OF_THE_ABOVE)]
            screens.append(keys)
            if len(screens) == 1:
                return {"choice": VERDICT_INSUFFICIENT_EVIDENCE}
            return {"choice": NONE_OF_THE_ABOVE}
        # the strategy chooser cannot decide; the deterministic order
        # continues
        return {"choice": VERDICT_INSUFFICIENT_EVIDENCE}

    client = SystemOneClient(
        SystemOneConfig(base_url="http://d:1/v1", model="decision",
                        retry_attempts=1),
        transport=transport)
    loop = InvestigationLoop(client, StubExpander())
    loop.investigate("Transform", initial,
                     subject_path="src/old/factory.cpp")
    assert len(screens) >= 3, screens
    refused = set(screens[1])
    assert refused, screens[1]
    assert not (set(screens[2]) & refused), screens[2]


def test_canary_names_a_pair_unreadable_on_both_sides(tmp_path):
    """A session whose before and after directories each hold one
    identical pair and one buffer unreadable on both sides: the dropped
    pair was never compared, so the canary must answer False — a check
    that could not run is not recorded as a pass — and the two names
    must reach the report."""
    import os

    from capybase.jury_replay import replay_corpus

    ca = tmp_path / "flights" / "c1" / "s1" / "comment_artifacts"
    before, after = ca / "candidate_before", ca / "candidate_after"
    before.mkdir(parents=True)
    after.mkdir()
    (before / "b_ok.txt").write_text("def f():\n    return 1\n",
                                     encoding="utf-8")
    (after / "a_ok.txt").write_text("def f():\n    return 1\n",
                                    encoding="utf-8")
    os.symlink(tmp_path / "missing.bin", before / "b_gone.txt")
    os.symlink(tmp_path / "missing.bin", after / "a_gone.txt")
    report = replay_corpus(tmp_path)
    assert report.verbatim_byte_identical is False
    assert report.all_invariants_hold is False
    names = sorted(report.corrupt_artifacts)
    assert "candidate_before:b_gone.txt" in names, names
    assert "candidate_after:a_gone.txt" in names, names


def test_the_replay_script_names_the_unreadable_in_its_json(tmp_path):
    """The command's JSON report is what a canary parses. The markdown
    report named the buffers the canary could not examine; the JSON
    carried the boolean alone, so the reason for a failed canary did not
    reach whatever read the output."""
    import json
    import os
    import subprocess
    import sys

    ca = tmp_path / "flights" / "c1" / "s1" / "comment_artifacts"
    before, after = ca / "candidate_before", ca / "candidate_after"
    before.mkdir(parents=True)
    after.mkdir()
    (before / "b_ok.txt").write_text("def f():\n    return 1\n",
                                     encoding="utf-8")
    (after / "a_ok.txt").write_text("def f():\n    return 1\n",
                                    encoding="utf-8")
    os.symlink(tmp_path / "missing.bin", before / "b_gone.txt")
    os.symlink(tmp_path / "missing.bin", after / "a_gone.txt")
    script = Path(__file__).resolve().parents[1] / "scripts" / "replay_jury.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--flights", str(tmp_path), "--json"],
        capture_output=True, text=True, timeout=300)
    out = json.loads(proc.stdout)
    assert out["verbatim_byte_identical"] is False
    names = sorted(out["corrupt_artifacts"])
    assert "candidate_before:b_gone.txt" in names, names
    assert "candidate_after:a_gone.txt" in names, names


def test_run_level_resolved_event_has_its_own_name(py_repo_before_rebase):
    """The whole fallback's completion emit carries its own event name.
    The per-unit and per-file emitters share ``interactive_resolved``
    with their own payload shapes; the run-level shape (paths + step)
    rode the same name, and the first census reading the event tripped
    on the second shape it met."""
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine
    from tests.test_interactive_fallback import (
        FailingClient, ScriptedReader, _config, _force_interactive)

    repo = py_repo_before_rebase["repo"]
    merged = py_repo_before_rebase["merged"]
    engine = ResolutionEngine(_config(repo).model, client=FailingClient())
    reader = ScriptedReader(["1", merged])
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        stdin_reader=reader, out=lambda *_a, **_k: None,
    )
    _force_interactive(orch)
    result = orch.rebase("main")
    assert not result.escalated, result.reason
    events = orch.journal.read_events()
    run_level = [e for e in events
                 if e.event_type == "interactive_fallback_resolved"]
    assert run_level, "no run-level resolved event under its own name"
    assert run_level[-1].payload["paths"] == ["app.py"]
    shared = [e for e in events
              if e.event_type == "interactive_resolved"]
    assert shared, "the per-unit/per-file emits keep the shared name"
    assert all("paths" not in e.payload for e in shared)


def test_config_snapshot_carries_every_section():
    """The session's config snapshot is the run's record for a person
    and a harvest. The hand-written section list emitted seven of the
    configuration's fourteen sections and dropped the mechanism-bearing
    ones (structural, memory, systemone, calibration, routing, budget,
    counterfactual); the dump loops over the dictionary-valued fields,
    so it cannot age against the schema."""
    from capybase.config import Config
    from capybase.interactive import _toml_dump_config

    cfg = Config()
    text = _toml_dump_config(cfg)
    sections = {k for k, v in cfg.model_dump().items()
                if isinstance(v, dict)}
    missing = [s for s in sorted(sections) if f"[{s}]" not in text]
    assert not missing, missing


def test_a_skip_in_the_reoffer_loop_is_journaled(py_repo_before_rebase):
    """A unit left unmerged through the paste-rejected re-offer loop is
    a skip like any other. The first menu's skip prints a line and
    journals interactive_unit_skipped; the re-offer arm's bare break
    left exactly those sessions under-counted by the census."""
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine
    from tests.test_interactive_fallback import (
        FailingClient, ScriptedReader, _config, _force_interactive)

    repo = py_repo_before_rebase["repo"]
    leaked = ("def greet():\n<<<<<<< current\n    return 'hi'\n"
              "=======\n    return 'howdy'\n>>>>>>> replayed\n")
    reader = ScriptedReader(["1", leaked, "3"])
    orch = Orchestrator(
        _config(repo), repo=str(repo),
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=FailingClient()),
        stdin_reader=reader, out=lambda *_a, **_k: None,
    )
    _force_interactive(orch)
    result = orch.rebase("main")
    assert result.escalated, result.reason
    skips = [e for e in orch.journal.read_events()
             if e.event_type == "interactive_unit_skipped"]
    assert skips, "no skip event for the re-offer skip"
    assert skips[-1].payload["path"] == "app.py"
    assert skips[-1].payload["unit"]


def test_the_direct_edit_give_up_is_journaled_as_a_skip(py_repo_before_rebase):
    """The direct edit gives up after its re-prompt cap with the markers
    still in the file and returns False; the caller then moves to the
    next unit, a skip in effect, and journaled nothing for it. It is in
    the census like the menu's own skip now."""
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine
    from tests.test_interactive_fallback import (
        FailingClient, ScriptedReader, _config, _force_interactive)

    repo = py_repo_before_rebase["repo"]
    # the menu's "2" (edit), then Enter on every re-prompt with the
    # markers never cleared
    reader = ScriptedReader(["2"] + [""] * 60)
    orch = Orchestrator(
        _config(repo), repo=str(repo),
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=FailingClient()),
        stdin_reader=reader, out=lambda *_a, **_k: None,
    )
    _force_interactive(orch)
    result = orch.rebase("main")
    assert result.escalated, result.reason
    skips = [e for e in orch.journal.read_events()
             if e.event_type == "interactive_unit_skipped"]
    assert skips, "no skip event for the direct edit's give-up"
    assert skips[-1].payload["path"] == "app.py"
    assert skips[-1].payload["unit"]
