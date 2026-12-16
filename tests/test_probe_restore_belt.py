"""A probe that writes before it verifies puts the pre-probe bytes back.

A whole-file probe in the unit loop's repair ladder overwrites the
worktree file with a candidate, verifies it, and on a decline goes on with
the ladder. The file on disk must then be what the ladder's state says it
is: the composition the loop is repairing. Three seats shared that contract
and carried a belt for it — capture before the write, restore on a decline,
on a raise and before a verdict is journaled.

The whole-file portfolio candidates stood in the same loop without one.
When the splice fails on a cross-unit pattern the loop tries the file as
each side whole: it writes the side over the worktree file and verifies
it. A side the gate refused stayed on disk through the decline's journal
entry and on into the repair ladder — which then judged a file holding
another text than the composition in its hands; a raise in the verify
unwound out of the step with the refused side on disk; and a side the
targeted build refused was left there the same way.
"""
from __future__ import annotations

import inspect
import json
import re
import subprocess
from pathlib import Path

import pytest

from capybase.adapters.llm_openai import LLMResponse
from capybase.config import Config
from capybase.orchestrator import Orchestrator
from capybase.resolution_engine import ResolutionEngine
from capybase.verification import VerificationFailure, VerificationResult

_PATH = "f.c"
_DECL = "int cache;\n"
#: the current side: a function that uses an identifier it does not declare
_CURRENT = "int f(void) { return cache; }\n"
#: the replayed side: the identifier's declaration, and a function of its own
_REPLAYED = _DECL + "int f(void) { return 1; }\nint b;\n"
#: the conflict asks get the current side's region; nothing stands outside
#: the conflict, so the composition is that side's text
_COMPOSITION = _CURRENT
_GAP = "f.c:1:20: error: 'cache' was not declared in this scope"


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
    """The whole file is one conflict: the current side (HEAD) uses an
    identifier it does not declare; the replayed side declares it."""
    repo = tmp_path / "r"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *args],
                       capture_output=True, text=True)

    git("init", "-q", "-b", "main")
    (repo / _PATH).write_text("int a;\nint b;\n")
    git("add", "-A"); git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "current")
    (repo / _PATH).write_text(_CURRENT)
    git("add", "-A"); git("commit", "-q", "-m", "current")
    git("checkout", "-q", "main"); git("checkout", "-q", "-b", "replayed")
    (repo / _PATH).write_text(_REPLAYED)
    git("add", "-A"); git("commit", "-q", "-m", "replayed")
    git("checkout", "-q", "current")
    git("merge", "--no-ff", "-m", "merge", "replayed")     # conflicts
    return repo


class _TakesCurrent:
    """The conflict asks get the current side's region: the function that
    uses the identifier, without the declaration the other side carries."""

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        return LLMResponse(text=json.dumps({
            "resolved_text": _CURRENT, "explanation": "take current",
            "self_reported_confidence": 0.9}))


def _refused_round(tmp_path, monkeypatch, repo: Path, *,
                   raising=None, on_journal=None):
    """The real step on a gate that refuses every whole text, with the
    repair doors declining. Returns the orchestrator and the gate's record
    of ``(whole text, disk text)`` pairs. ``raising(whole, event names so
    far)`` says where the gate raises instead of answering. Every journal
    entry goes through ``on_journal(event, payload)`` first."""
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.policy.max_whole_file_repair_retries = 2
    orch = Orchestrator(
        cfg, repo=str(repo),
        resolution_engine=ResolutionEngine(cfg.model, client=_TakesCurrent()),
        out=lambda *_a, **_k: None)
    orch._step_seeded_files = set()
    seen: list[tuple[str, str]] = []

    def verify_file(*args, **kwargs):
        if kwargs.get("whole_is_pristine_side"):
            return _failing(["a pristine side that does not build"])
        whole = kwargs.get("whole_text")
        if whole is not None:
            seen.append((whole, (repo / _PATH).read_text()))
            if raising is not None and raising(
                    whole, [e.event_type for e in orch.journal.read_events()]):
                raise RuntimeError("the gate raised inside the probe window")
        return _failing([_GAP])

    monkeypatch.setattr(orch.verification, "verify_file", verify_file)
    monkeypatch.setattr(
        orch.verification, "verify",
        lambda unit, cand, **kw: VerificationResult(
            candidate_id=cand.candidate_id, unit_id=unit.unit_id, passed=True,
            hard_failures=[], features={}))
    if on_journal is not None:
        emit = orch.journal.emit

        def journal(event, payload=None, **fields):
            on_journal(event, payload)
            return emit(event, payload, **fields)

        monkeypatch.setattr(orch.journal, "emit", journal)
    monkeypatch.setattr(orch, "_guarded_whole_file_repair",
                        lambda *a, **k: None)
    for door in ("_try_true_side_portfolio", "_try_side_takeover_rescue",
                 "_try_zero_resolution_round",
                 "_try_context_fault_round", "_try_artifact_regeneration",
                 "_f1_tier2_adjudicate", "_try_context_merge"):
        monkeypatch.setattr(orch, door, lambda *a, **k: None)
    if raising is None:
        orch._resolve_step()
    else:
        with pytest.raises(RuntimeError, match="inside the probe window"):
            orch._resolve_step()
    return orch, seen


def _kinds(orch) -> list[str]:
    return [e.event_type for e in orch.journal.read_events()]


def _declines(repo: Path):
    """A journal spy collecting ``(side, disk text)`` at each whole-file
    portfolio candidate the gate refused. Returns the spy and its list."""
    at_decline: list[tuple[str, str]] = []

    def on_journal(event, payload):
        if (event == "whole_file_portfolio_candidate"
                and (payload or {}).get("declined") == "verify"):
            at_decline.append(
                ((payload or {}).get("side"), (repo / _PATH).read_text()))
    return on_journal, at_decline


def test_a_refused_portfolio_candidate_leaves_the_composition_on_disk(
        tmp_path, monkeypatch):
    """The composition uses an identifier only the other side declares, so
    the loop tries the file as each side whole. Both fail the gate. Each
    decline is journaled with the composition back on disk — the text the
    ladder goes on with."""
    repo = _conflicted(tmp_path)
    on_journal, at_decline = _declines(repo)
    orch, seen = _refused_round(
        tmp_path, monkeypatch, repo, on_journal=on_journal)
    assert [side for side, _disk in at_decline] == ["current", "replayed"]
    # the second candidate was written over the worktree file to be judged
    judged = [disk for whole, disk in seen if whole == _REPLAYED]
    assert _REPLAYED in judged
    assert {disk for _side, disk in at_decline} == {_COMPOSITION}


def test_a_raise_in_a_portfolio_candidate_s_probe_leaves_the_composition_on_disk(
        tmp_path, monkeypatch):
    """The gate raises while it judges the second side whole — after the
    first candidate's decline named the window. The raise leaves the step
    with the composition on disk, not the side no verdict judged."""
    repo = _conflicted(tmp_path)
    orch, seen = _refused_round(
        tmp_path, monkeypatch, repo,
        raising=lambda whole, kinds: (
            whole == _REPLAYED
            and "whole_file_portfolio_candidate" in kinds))
    assert seen[-1] == (_REPLAYED, _REPLAYED)      # the probe wrote its side
    assert "whole_file_portfolio_candidate" in _kinds(orch)
    assert (repo / _PATH).read_text() == _COMPOSITION


def test_every_exit_that_keeps_no_portfolio_candidate_carries_the_restore():
    """The targeted build refuses a candidate the gate passed on the same
    seat as the gate's refusal, and no stand-in drives it here. The window
    is read as source: the capture stands before the write, and the
    restore on each exit that keeps the candidate's text off the ladder."""
    src = Path(inspect.getsourcefile(Orchestrator)).read_text()
    assert re.search(
        r"_restore_wf_probe = self\._pre_probe_capture\(\s*path, buffer\)\s*"
        r"try:\s*"
        r"self\._write_worktree_only\(\s*path, _wf_buf, accepted=_cand_list\)",
        src), "the candidate captures no pre-probe bytes before its write"
    assert re.search(
        r"whole_text=_wf_buf,\s*\)\s*except Exception:\s*"
        r"_restore_wf_probe\(\)\s*raise", src), "the raise restores nothing"
    assert re.search(
        r"if _weaved is None:\s*(?:#[^\n]*\n\s*)*"
        r"_restore_wf_probe\(\)\s*"
        r'self\.journal\.emit\(\s*"whole_file_portfolio_candidate"',
        src), "the gate's refusal is journaled over the refused side"
    assert re.search(
        r"continue\s*# union-poor: try the other side\n"
        r"(?:\s*#[^\n]*\n)*"
        r"\s*_restore_wf_probe\(\)\n"
        r"\s*if _portfolio_passers:",
        src), "a candidate the build refused stays on disk"
