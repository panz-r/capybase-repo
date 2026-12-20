"""Tests for the test-gated side picker.

When both pre-LLM resolvers (structural + SBCR) decline a same-line scalar
conflict where taking either side verbatim is plausible, the side picker tries
each side and lets the TEST GATE discriminate. The test gate is the
discriminator: it knows which value is correct (e.g. a test asserting
``port == 9090``), so it accepts the side that matches and rejects the other.
This resolves value conflicts the deterministic resolvers correctly decline
(there's no deterministic answer for 9090 vs 7070) WITHOUT an LLM call.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from capybase.config import Config
from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.orchestrator import Orchestrator

from tests.conftest import git


def _git(repo: Path, *args: str, **kw) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env.update(
        GIT_AUTHOR_NAME="t", GIT_COMMITTER_NAME="t",
        GIT_AUTHOR_EMAIL="t@e", GIT_COMMITTER_EMAIL="t@e",
        GIT_AUTHOR_DATE="2000-01-01", GIT_COMMITTER_DATE="2000-01-01",
    )
    return subprocess.run(
        ["git", "-C", str(repo), *args], env=env,
        capture_output=True, text=True, input=kw.get("input_text"),
    )


def _make_value_conflict(repo: Path) -> dict:
    """A repo stopped at a UU conflict over a config value, with a test asserting
    the upstream value. Both sides change the same line (base=8080, upstream=9090,
    replayed=7070); the test asserts ==9090."""
    base = "PORT = 8080\n"
    upstream = "PORT = 9090\n"  # current side
    replayed = "PORT = 7070\n"  # replayed side
    # A test that asserts PORT == 9090 (only the upstream value passes).
    test_file = (
        "from app import PORT\n"
        "def test_port():\n"
        "    assert PORT == 9090\n"
    )

    (repo / "app.py").write_text(base)
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "__init__.py").write_text("")
    (repo / "tests" / "test_app.py").write_text(test_file)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")

    git(repo, "branch", "feat")
    git(repo, "checkout", "-q", "feat")
    (repo / "app.py").write_text(replayed)
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "replayed: port 7070")

    git(repo, "checkout", "-q", "main")
    (repo / "app.py").write_text(upstream)
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "upstream: port 9090")

    git(repo, "checkout", "-q", "feat")
    r = git(repo, "rebase", "main", check=False)
    assert r.returncode != 0, "expected a rebase conflict"
    return {"repo": repo, "path": "app.py"}


def _config(repo: Path) -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.model.samples = 1
    cfg.model.enable_self_consistency = False
    cfg.tests.required = True
    # Scope pytest to the tmp repo ONLY: -c /dev/null prevents pytest from
    # walking up to find capybase's pyproject.toml (which would collect
    # capybase's 2000+ tests that pass regardless of the merged file).
    cfg.tests.pre_continue = f"{sys.executable} -m pytest -v -c /dev/null tests/"
    cfg.tests.final = cfg.tests.pre_continue
    return cfg


def test_test_gated_side_picks_upstream_value(repo):
    """The side picker tries the upstream side (PORT=9090) → test passes → accepted.
    The replayed side (PORT=7070) would fail the test. No LLM call needed."""
    fixture = _make_value_conflict(repo)
    cfg = _config(repo)
    orch = Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)
    result = orch.run()
    # The side picker resolved it: PORT=9090 (the value the test asserts).
    text = (repo / "app.py").read_text()
    assert "9090" in text, f"expected 9090, got: {text}"
    assert "7070" not in text
    assert "<<<<<<<" not in text


def test_r45_test_gated_side_works_with_final_only_config(repo):
    """r45 (HIGH): a config with only ``tests.final`` set (pre_continue empty)
    made the picker silently inert — the guard used ``pre_continue or final``
    (passing), but the probe hardcoded ``_run_tests("pre_continue", ...)`` which
    read ``config.tests.pre_continue`` → None → returned True vacuously → both
    sides "passed" → picker declined. Now resolves the label at the guard and
    threads it to the probe, so final-only configs work."""
    fixture = _make_value_conflict(repo)
    cfg = _config(repo)
    # Clear pre_continue — simulate a final-only config.
    cfg.tests.pre_continue = None
    cfg.tests.final = f"{sys.executable} -m pytest -v -c /dev/null tests/"
    orch = Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)
    result = orch.run()
    text = (repo / "app.py").read_text()
    assert "9090" in text, f"final-only config: picker didn't resolve; got: {text}"
    assert "7070" not in text


def test_test_gated_side_declines_when_no_test_configured(repo):
    """When no real test command is configured (the `true` no-op shim), the side
    picker declines — there's no way to discriminate → falls through to the LLM."""
    fixture = _make_value_conflict(repo)
    cfg = _config(repo)
    cfg.tests.pre_continue = "true"  # no-op; can't discriminate
    cfg.tests.final = "true"
    # Disable deterministic pre-LLM layers so the conflict reaches the LLM
    # path (where no client is configured → escalate). Without this, the
    # source portfolio resolves the conflict before the LLM is called.
    cfg.future.enable_source_portfolio = False
    # The empty fast-fail's deterministic side fallback would rescue the
    # escalation (no client → empty response → side picked). This test's
    # contract is the DECLINE → escalate chain, so the fallback must be off.
    orch = Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)
    # The side picker should NOT fire (no real test). The LLM (fake client, none
    # configured) will fail → escalate. The key assertion: no side was picked.
    result = orch.run()
    assert result.escalated  # fell through to LLM, which has no client → escalate


def test_test_gated_side_declines_when_both_sides_fail_tests(repo):
    """When NEITHER side passes the test gate, the picker declines (restores the
    worktree, falls through). A test asserting PORT==8080 (neither 9090 nor 7070)
    means both sides fail."""
    fixture = _make_value_conflict(repo)
    # Override the test to assert a value NEITHER side has (after the conflict
    # setup created the tests/ dir and the base test file).
    (repo / "tests" / "test_app.py").write_text(
        "from app import PORT\n"
        "def test_port():\n"
        "    assert PORT == 8080\n"  # neither 9090 nor 7070
    )
    cfg = _config(repo)
    orch = Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)
    result = orch.run()
    # Both sides fail the test → picker declined → LLM (no client) → escalate.
    assert result.escalated


def _probe_unit(repo: Path) -> ConflictUnit:
    """The conflicted app.py as one marker-block unit, the way the run
    extracts it: the block is the whole file."""
    conflicted = (repo / "app.py").read_text()
    lines = conflicted.split("\n")
    start = next(i for i, ln in enumerate(lines) if ln.startswith("<<<<<<<"))
    end = next(i for i, ln in enumerate(lines) if ln.startswith(">>>>>>>"))
    return ConflictUnit(
        session_id="probe", step_index=1, path="app.py", language="python",
        unit_id="app.py:1:0", unit_kind="text_marker_block", marker_span=(start, end),
        base=ConflictSide(label="BASE", text="PORT = 8080\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="PORT = 9090\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="PORT = 7070\n"),
        original_worktree_text=conflicted)


def test_the_worktree_holds_the_winner_once_the_probe_returns(repo):
    """The probe writes each side's splice into the worktree before the
    gate runs on it. The first side passes both; the second validates,
    is written, and fails the gate. The loop's last write was then the
    refused side's, and the accept path returned with that text in the
    worktree while the accepted candidate named the other — a stopped
    rebase whose file looked resolved with content the gate declined.
    The winner's splice goes back."""
    _make_value_conflict(repo)
    orch = Orchestrator(_config(repo), repo=str(repo), out=lambda *_a, **_k: None)
    outcome = orch._try_test_gated_side(_probe_unit(repo))
    assert outcome is not None and outcome.accepted is not None
    assert outcome.accepted.resolved_text == "PORT = 9090\n"
    assert (repo / "app.py").read_text() == "PORT = 9090\n"


def test_a_raise_inside_the_probe_window_restores_the_worktree(repo, monkeypatch):
    """A raise from the gate, the verification or a write unwound past
    every restore and left the probed side's splice in the worktree. The
    pre-probe belt puts the disk's text back on the way out."""
    _make_value_conflict(repo)
    orch = Orchestrator(_config(repo), repo=str(repo), out=lambda *_a, **_k: None)
    before = (repo / "app.py").read_bytes()

    def _boom(*_a, **_k):
        raise RuntimeError("the gate raised")

    monkeypatch.setattr(orch, "_run_tests", _boom)
    with pytest.raises(RuntimeError):
        orch._try_test_gated_side(_probe_unit(repo))
    assert (repo / "app.py").read_bytes() == before


def test_the_picker_declines_a_file_that_still_carries_other_blocks(
        repo, monkeypatch):
    """The picker's premise — write this unit's side and let the gate
    discriminate — holds for a single-unit file. The splice covers one
    span: with N units the probe file holds N-1 raw conflict blocks, and
    a compile or test gate fails for both sides alike — two real gate
    runs per unit that cannot discriminate, and diagnostics that blame
    this unit's sides for the siblings' markers. The picker declines at
    entry on such a file and says why."""
    two_blocks = (
        "<<<<<<< HEAD\n"
        "PORT = 9090\n"
        "=======\n"
        "PORT = 7070\n"
        ">>>>>>> feat\n"
        "HOST = 'local'\n"
        "<<<<<<< HEAD\n"
        "RETRIES = 3\n"
        "=======\n"
        "RETRIES = 5\n"
        ">>>>>>> feat\n")
    (repo / "app.py").write_text(two_blocks)
    orch = Orchestrator(_config(repo), repo=str(repo),
                        out=lambda *_a, **_k: None)
    lines = two_blocks.split("\n")
    start = next(i for i, ln in enumerate(lines) if ln.startswith("<<<<<<<"))
    end = next(i for i, ln in enumerate(lines) if ln.startswith(">>>>>>>"))
    unit = ConflictUnit(
        session_id="probe", step_index=1, path="app.py", language="python",
        unit_id="app.py:1:0", unit_kind="text_marker_block",
        marker_span=(start, end),
        base=ConflictSide(label="BASE", text="PORT = 8080\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="PORT = 9090\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="PORT = 7070\n"),
        original_worktree_text=two_blocks)
    gates = {"n": 0}

    def _counting_gate(*_a, **_k):
        gates["n"] += 1
        return True
    monkeypatch.setattr(orch, "_run_tests", _counting_gate)
    before = (repo / "app.py").read_bytes()

    assert orch._try_test_gated_side(unit) is None
    assert gates["n"] == 0                          # pre-fix: two runs
    assert (repo / "app.py").read_bytes() == before
    skipped = [e.payload for e in orch.journal.read_events()
               if e.event_type == "test_gated_side_skipped"]
    assert [p.get("reason") for p in skipped] == ["multi_unit_file"]

    # a single-block file is still the picker's to probe
    _make_value_conflict(repo)
    orch = Orchestrator(_config(repo), repo=str(repo),
                        out=lambda *_a, **_k: None)
    outcome = orch._try_test_gated_side(_probe_unit(repo))
    assert outcome is not None and outcome.accepted is not None
    assert outcome.accepted.resolved_text == "PORT = 9090\n"
    assert not [e for e in orch.journal.read_events()
                if e.event_type == "test_gated_side_skipped"]
