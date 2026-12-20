"""The three whole-commit landings put the conflict back when a raise
cuts their install short.

Each landing snapshots the unmerged paths, checks them out to HEAD, writes
its constructed texts, and judges the tree before it stages. Its judged
paths restore on their own verdicts. A raise inside the install — a
checkout that fails, a write that meets a full disk — did not: the tree
was left with every path before the failing one at HEAD and some texts
written, the raise landed in a net that journals, and the resolver's
gather then saw no conflict units for the paths and the pick's edits were
dropped. That is the leak each landing's continue-failed arm restores
against, reached through a raise instead.

Driven on a synthetic repository stopped on a rebase conflict; the
planning and construction are benched, the install, the snapshot and the
restore are real.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

import capybase.patch_map.compose as compose_mod
import capybase.patch_map.mapper as mapper_mod
import capybase.patch_map.partial as partial_mod
import capybase.patch_map.transport as transport_mod
import capybase.plan_simulate as plan_simulate
import capybase.replay_plan as replay_plan
from capybase.git_backend import GitBackend
from capybase.orchestrator import Orchestrator
from capybase.patch_map.partial import ObligationState
from capybase.patch_map.transport import TransportVerdict

_ID = ("-c", "user.name=test", "-c", "user.email=test@example.invalid",
       "-c", "commit.gpgsign=false")
_ENV = {"GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
        "GIT_EDITOR": ":true", "EDITOR": ":true"}


def _git(repo, *args: str, check: bool = True):
    p = subprocess.run(["git", "-C", str(repo), *_ID, *args],
                       capture_output=True, text=True, input="",
                       env={**os.environ, **_ENV})
    if check:
        assert p.returncode == 0, f"git {' '.join(args)}: {p.stderr}"
    return p


def _stopped_repo(tmp_path) -> Path:
    """A repository stopped on a rebase conflict: main and topic both
    changed the same line of src/gen.c; include/gen.h tracked and clean
    beside them."""
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "include").mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "src/gen.c").write_text("int base;\n")
    (repo / "include/gen.h").write_text("int a;\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "checkout", "-q", "-b", "topic")
    (repo / "src/gen.c").write_text("int topic;\n")
    _git(repo, "commit", "-q", "-am", "topic")
    _git(repo, "checkout", "-q", "main")
    (repo / "src/gen.c").write_text("int main_side;\n")
    _git(repo, "commit", "-q", "-am", "main")
    _git(repo, "checkout", "-q", "topic")
    stopped = _git(repo, "rebase", "main", check=False)
    assert stopped.returncode != 0, "the rebase should stop on the conflict"
    return repo


#: the landing's texts: the conflicted file first, the clean one second
_LANDED = {"src/gen.c": "int topic;\n", "include/gen.h": "int a;\n/* landed */\n"}


def _orch(monkeypatch, repo, tmp) -> Orchestrator:
    orch = Orchestrator.__new__(Orchestrator)
    orch.git = GitBackend(repo)
    orch.journal = NS(emit=lambda name, payload=None, **kw: None)
    orch.step = 1
    orch.paths = NS(root=tmp)
    orch.config = NS(tests=NS(pre_continue="true"), future=NS())
    orch.events = []
    monkeypatch.setattr(
        Orchestrator, "_shadow_emit",
        lambda self, name, payload, step: self.events.append((name, payload)))
    return orch


def _write_that_fails_on_the_second_path(monkeypatch, orch):
    """The install's writes; the second meets a full disk."""
    writes: list[str] = []
    real = orch.git.write_worktree_file

    def _write(path, data):
        writes.append(path)
        if len(writes) == 2:
            raise OSError(28, "No space left on device")
        real(path, data)

    monkeypatch.setattr(orch.git, "write_worktree_file", _write)
    return writes


def _assert_the_conflict_is_back(repo, orch, before: bytes, writes):
    # the landing's two writes, then the restore's own through the same
    # writer: the marker text back into the conflicted file
    assert writes[:2] == ["src/gen.c", "include/gen.h"]
    assert writes[2:] == ["src/gen.c"]
    # the conflicted file stands as git materialized it, markers and all,
    # and its stages are unmerged again
    assert (repo / "src" / "gen.c").read_bytes() == before
    assert [u.path for u in orch.git.list_unmerged_paths()] == ["src/gen.c"]
    # the clean file's write went back to HEAD
    assert (repo / "include" / "gen.h").read_text() == "int a;\n"


# ---------------------------------------------------------------------------
# the strict transport
# ---------------------------------------------------------------------------


class _Plan:
    verdict = TransportVerdict.TRANSPORTABLE
    reject_reason = None
    files: list = []

    def counts(self):
        return {}


def test_the_transport_rescue_puts_the_conflict_back_when_a_write_raises(
        tmp_path, monkeypatch):
    repo = _stopped_repo(tmp_path)
    orch = _orch(monkeypatch, repo, tmp_path)
    monkeypatch.setattr(
        Orchestrator, "_transport_landing_gate",
        lambda self, snap, paths: ("pass", "benched"))
    monkeypatch.setattr(
        mapper_mod, "rescue_bundle",
        lambda git, stopped, head: ([], {}, dict(_LANDED), {}))
    monkeypatch.setattr(
        transport_mod, "plan_transport", lambda *a, **k: _Plan())
    monkeypatch.setattr(
        transport_mod, "materialize",
        lambda plan, target_texts, target_bytes: dict(_LANDED))
    writes = _write_that_fails_on_the_second_path(monkeypatch, orch)
    before = (repo / "src" / "gen.c").read_bytes()
    with pytest.raises(OSError):
        orch._rescue_attempt()
    _assert_the_conflict_is_back(repo, orch, before, writes)


# ---------------------------------------------------------------------------
# the replay-plan landing
# ---------------------------------------------------------------------------


def test_the_plan_rescue_puts_the_conflict_back_when_a_write_raises(
        tmp_path, monkeypatch):
    repo = _stopped_repo(tmp_path)
    orch = _orch(monkeypatch, repo, tmp_path)
    plan = NS(
        plan_id="replay-test",
        operations=[NS(file="src/gen.c"), NS(file="include/gen.h")],
        obligation_states={
            "o1": replay_plan.ReplayObligationState.DIRECT_TRANSPORT},
    )
    monkeypatch.setattr(Orchestrator, "_build_plan_view", lambda self: {
        "stopped": orch.git.rebase_stopped_sha(), "plan": plan,
        "obligations": [], "report": None, "target_texts": {}})
    monkeypatch.setattr(replay_plan, "verify_replay_plan",
                        lambda plan, obligations: [])
    monkeypatch.setattr(Orchestrator, "_emit_plan_fabric",
                        lambda self, *a, **k: None)
    monkeypatch.setattr(plan_simulate, "texts_from_text",
                        lambda get, touched: ({}, {}))
    monkeypatch.setattr(plan_simulate, "_apply_operations", lambda texts, ops: (
        {p: t.split("\n")[:-1] for p, t in _LANDED.items()}, []))
    writes = _write_that_fails_on_the_second_path(monkeypatch, orch)
    before = (repo / "src" / "gen.c").read_bytes()
    with pytest.raises(OSError):
        orch._plan_rescue_attempt()
    _assert_the_conflict_is_back(repo, orch, before, writes)


# ---------------------------------------------------------------------------
# the partial transport
# ---------------------------------------------------------------------------


def test_the_partial_transport_puts_the_conflict_back_when_a_write_raises(
        tmp_path, monkeypatch):
    repo = _stopped_repo(tmp_path)
    orch = _orch(monkeypatch, repo, tmp_path)
    monkeypatch.setattr(Orchestrator, "_patch_map_transport_enabled",
                        lambda self: True)
    monkeypatch.setattr(transport_mod, "plan_transport", lambda *a, **k: NS())
    monkeypatch.setattr(partial_mod, "account", lambda plan: NS(eligible=True))
    monkeypatch.setattr(compose_mod, "mapped_evidence", lambda *a, **k: [])
    monkeypatch.setattr(partial_mod, "match_residual_units",
                        lambda evidence, step_units: {})
    monkeypatch.setattr(partial_mod, "construct_partial",
                        lambda plan, target_texts, residual_lines: dict(_LANDED))
    monkeypatch.setattr(partial_mod, "obligations_from_plan",
                        lambda plan, residual_lines, mapped: [
                            NS(path=p, state=ObligationState.SATISFIED,
                               obligation_id=str(i))
                            for i, p in enumerate(_LANDED)])
    monkeypatch.setattr(partial_mod, "verify_accounting", lambda *a, **k: True)
    monkeypatch.setattr(
        Orchestrator, "_transport_landing_gate",
        lambda self, snap, paths: ("pass", "benched"))
    orch._patch_map_bridge_cache = {
        "stopped": orch.git.rebase_stopped_sha(), "groups": [],
        "mapped_by_path": {}, "target_texts": dict(_LANDED)}
    orch._step_accepted_by_path = {}
    writes = _write_that_fails_on_the_second_path(monkeypatch, orch)
    before = (repo / "src" / "gen.c").read_bytes()
    orch._try_partial_transport(None)   # its net journals; nothing raises
    assert "patch_map_error" in [n for n, _p in orch.events]
    _assert_the_conflict_is_back(repo, orch, before, writes)
