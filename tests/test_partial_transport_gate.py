"""The partial transport lands under the same gate its two
whole-commit siblings answer to.

The partial transport reconstructs the commit's files from the pristine
target and installs them restore-first/write/stage. Its siblings
snapshot before restore-first and judge the landed tree through
``_transport_landing_gate`` BEFORE the ``git add`` commits it (a
judged introduced regression reverts the landing to the snapshot and
defers to the resolver). The partial transport did neither: nothing
text-level judged pristine target + postimages + placed resolutions
until the pre-continue gate, which is advisory when tests are not
required — an incoherent construction the accounting verifier cannot
see went straight into the index.

Driven on a synthetic repository stopped on a rebase conflict; only
the transport planning is benched, the gate runs REAL.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace as NS

import capybase.patch_map.compose as compose_mod
import capybase.patch_map.partial as partial_mod
import capybase.patch_map.transport as transport_mod
from capybase.git_backend import GitBackend
from capybase.orchestrator import Orchestrator
from capybase.patch_map.partial import ObligationState

_ID = ("-c", "user.name=test", "-c", "user.email=test@example.invalid",
       "-c", "commit.gpgsign=false")
_ENV = {"GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
        "GIT_EDITOR": ":true", "EDITOR": ":true"}


def _git(repo: Path, *args: str, check: bool = True):
    p = subprocess.run(["git", "-C", str(repo), *_ID, *args],
                       capture_output=True, text=True, input="",
                       env={**os.environ, **_ENV})
    if check:
        assert p.returncode == 0, f"git {' '.join(args)}: {p.stderr}"
    return p


def _stopped_repo(tmp_path: Path) -> Path:
    """A repository stopped on a rebase conflict: main and topic both
    changed the same line of src/gen.c."""
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    (repo / "src/gen.c").write_text("int base;\n")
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


def _bench_partial(monkeypatch, constructed):
    monkeypatch.setattr(transport_mod, "plan_transport", lambda *a, **k: NS())
    monkeypatch.setattr(partial_mod, "account",
                        lambda plan: NS(eligible=True))
    monkeypatch.setattr(compose_mod, "mapped_evidence", lambda *a, **k: [])
    monkeypatch.setattr(partial_mod, "match_residual_units",
                        lambda evidence, step_units: {})
    monkeypatch.setattr(
        partial_mod, "construct_partial",
        lambda plan, target_texts, residual_lines: {
            "src/gen.c": constructed})
    monkeypatch.setattr(
        partial_mod, "obligations_from_plan",
        lambda plan, residual_lines, mapped: [
            NS(path="src/gen.c", state=ObligationState.SATISFIED,
               obligation_id="1")])
    monkeypatch.setattr(partial_mod, "verify_accounting",
                        lambda *a, **k: True)


def test_partial_transport_gates_its_landing_before_staging(
        tmp_path, monkeypatch):
    repo = _stopped_repo(tmp_path)
    orch = Orchestrator.__new__(Orchestrator)
    orch.git = GitBackend(repo)
    orch.journal = NS(emit=lambda name, payload=None, **kw: None)
    orch.step = 1
    orch.config = NS(tests=NS(pre_continue="true"))
    events: list = []
    monkeypatch.setattr(Orchestrator, "_patch_map_transport_enabled",
                        lambda self: True)
    monkeypatch.setattr(
        Orchestrator, "_shadow_emit",
        lambda self, name, payload, step: events.append((name, payload)))
    # the gate's judgment: a judged introduced regression — the same
    # shape the whole-commit landings revert on
    monkeypatch.setattr(Orchestrator, "_run_tests",
                        lambda self, phase, result: False)
    orch._last_causal_delta = ["regression"]
    orch._last_tests_compiler_indictment = True
    stopped = orch.git.rebase_stopped_sha()
    orch._patch_map_bridge_cache = {
        "stopped": stopped, "groups": [], "mapped_by_path": {},
        "target_texts": {"src/gen.c": "int main_side;\n"}}
    orch._step_accepted_by_path = {}
    _bench_partial(monkeypatch, "int topic;\n")
    # the resolver's file as it stands before the transport: the
    # conflicted marker text git materialized
    before = (repo / "src/gen.c").read_bytes()
    orch._try_partial_transport(None)
    reverted = [p for n, p in events
                if n == "patch_map_partial_reverted"]
    assert len(reverted) == 1
    assert reverted[0]["gate"] == "introduced_regressions"
    # the snapshot replay put the conflicted state back: the resolver's
    # own file stands, the stages are unmerged again, nothing staged
    assert (repo / "src/gen.c").read_bytes() == before
    assert [u.path for u in orch.git.list_unmerged_paths()] == ["src/gen.c"]
