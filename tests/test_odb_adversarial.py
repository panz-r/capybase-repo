"""T19's adversarial suite for the always-on session-ODB isolation.

The plan's own test list, against the live machinery:
- #10 (the mid-run crash): SIGKILL a LIVE run mid-resolution — the crash
  leaves anchors + scratch + worktree — and `capybase clean` must sweep
  every trace with the main ODB byte-identical.
- #9 (borrow chains): a repo that ITSELF uses alternates (a --shared
  clone) — the scratch's alternates chain through it; the full cycle
  must work.
- #8 (hostile gc config): aggressive prune settings — the anchors and
  the scratch must keep the cycle correct.
- #5/#6 (concurrent writers), adapted to the no-gc world: an orphaned
  object with no ref at clean time must survive clean and be ref-attachable
  afterwards.
"""

from __future__ import annotations

import json
import multiprocessing
import subprocess
import time
from pathlib import Path

import pytest

from capybase.candidate_ref import (
    ANCHORS_NAMESPACE,
    promote_candidate,
    run_candidate_rebase,
)
from capybase.cleanup import clean_capybase_state
from capybase.config import Config
from capybase.adapters.llm_openai import LLMResponse
from capybase.resolution_engine import ResolutionEngine

from tests.conftest import git


def _payload(text: str) -> str:
    return json.dumps(
        {"resolved_text": text, "explanation": "merge",
         "self_reported_confidence": 0.8})


def _config() -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    cfg.features.structural_resolution = False
    return cfg


def _odb_objects(repo: Path) -> set[str]:
    r = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "--batch-all-objects",
         "--batch-check=%(objectname)"],
        capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return set(r.stdout.split())


def _conflict_repo(tmp_path: Path) -> tuple[Path, str]:
    """The standard fixture's conflict shape, built inline (the SIGKILL
    child cannot take pytest fixtures)."""
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    base = "def greet():\n    return 'hello'\n"
    (repo / "app.py").write_text(base)
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "app.py").write_text("def greet():\n    return 'howdy'\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "replayed change")
    git(repo, "checkout", "-q", "main")
    (repo / "app.py").write_text("def greet():\n    return 'hi'\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "upstream change")
    git(repo, "checkout", "-q", "feat")
    return repo, "    return 'hi' + 'howdy'"


class SleepingClient:
    """A model client that never answers — holds the run mid-resolution
    so the parent can SIGKILL it at a real mid-flight point."""

    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        time.sleep(120)
        return LLMResponse(text=_payload("unreachable"))


def _child_run(repo_str: str, merged_block: str) -> None:
    """The SIGKILL target: a full candidate run that stalls on the model."""
    repo = Path(repo_str)
    engine = ResolutionEngine(
        _config().model,
        client=SleepingClient())
    run_candidate_rebase(_config(), repo, "main",
                         resolution_engine=engine)


def test_sigkill_midrun_is_fully_sweepable(tmp_path):
    """THE #10 mid-rebase crash, for real: kill -9 a live run, then clean
    must remove every trace (anchors, scratch, worktree, state) with the
    main ODB byte-identical."""
    repo, merged = _conflict_repo(tmp_path)
    before = _odb_objects(repo)
    ctx = multiprocessing.get_context("fork")
    proc = ctx.Process(target=_child_run, args=(str(repo), merged))
    proc.start()
    # wait for the run to reach mid-flight: the anchors are the first
    # thing the isolated run creates
    deadline = time.time() + 60
    while time.time() < deadline:
        r = subprocess.run(
            ["git", "-C", str(repo), "for-each-ref", ANCHORS_NAMESPACE,
             "--format=%(refname)"],
            capture_output=True, text=True)
        if r.stdout.strip():
            break
        if not proc.is_alive():
            pytest.fail("child exited before reaching mid-flight")
        time.sleep(0.2)
    else:
        proc.kill()
        pytest.fail("the run never reached mid-flight")
    time.sleep(1.0)  # let the scratch + worktree materialize
    proc.kill()
    proc.join(timeout=10)
    # THE CRASH STATE: anchors + the session dir survive
    assert r.stdout.strip(), "anchors missing at crash time"
    sessions = repo / ".rebase-agent" / "sessions"
    assert sessions.is_dir() and any(sessions.iterdir())
    # clean sweeps everything
    report = clean_capybase_state(repo)
    assert not report.refused, report.refused
    assert not sessions.exists() or not any(sessions.iterdir())
    assert not subprocess.run(
        ["git", "-C", str(repo), "for-each-ref", ANCHORS_NAMESPACE,
         "--format=%(refname)"], capture_output=True).stdout.strip()
    assert not (repo / ".rebase-agent").exists()
    # and the main ODB never saw the run
    assert _odb_objects(repo) == before


def test_shared_clone_borrow_chain_full_cycle(tmp_path):
    """#9: a repo that ITSELF uses alternates (a --shared clone — git's
    own borrow-chain warning scenario). The scratch's alternates chain
    through it; the full cycle must work and promotion must import."""
    a = tmp_path / "origin"
    a.mkdir()
    git(a, "init", "-q", "-b", "main")
    (a / "app.py").write_text("def greet():\n    return 'hello'\n")
    git(a, "add", "app.py")
    git(a, "commit", "-q", "-m", "base")
    b = tmp_path / "b"
    git(tmp_path, "clone", "-q", "--shared", str(a), str(b))
    git(b, "checkout", "-q", "-b", "feat")
    (b / "app.py").write_text("def greet():\n    return 'howdy'\n")
    git(b, "add", "app.py")
    git(b, "commit", "-q", "-m", "replayed change")
    git(b, "checkout", "-q", "main")
    (b / "app.py").write_text("def greet():\n    return 'hi'\n")
    git(b, "add", "app.py")
    git(b, "commit", "-q", "-m", "upstream change")
    git(b, "checkout", "-q", "feat")
    # B's own ODB is (near-)empty — the base history lives in A
    alt = (b / ".git" / "objects" / "info" / "alternates")
    assert alt.exists(), "the shared clone must borrow via alternates"
    before = _odb_objects(b)
    engine = ResolutionEngine(
        _config().model,
        client=_MergedClient(_payload("    return 'hi' + 'howdy'")))
    report = run_candidate_rebase(_config(), b, "main",
                                  resolution_engine=engine)
    assert report.would_succeed, report.summary()
    # a retained run: B's ODB unchanged
    assert _odb_objects(b) == before
    result = promote_candidate(b, state_path=report.state_path,
                               approve=True)
    assert result.promoted, result.summary()
    # the promoted history resolves THROUGH the borrow chain
    assert git(b, "log", "--oneline", "feat").returncode == 0
    assert not Path(report.scratch_repo).exists()


class _MergedClient:
    def __init__(self, payload: str):
        self.payload = payload

    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        return LLMResponse(text=self.payload)


def test_hostile_gc_config_full_cycle(py_repo_before_rebase, tmp_path):
    """#8: aggressive prune settings must not break the cycle — the
    anchors + the scratch own the object lifecycle, not gc luck."""
    repo = py_repo_before_rebase["repo"]
    for key, val in (
        ("gc.pruneExpire", "now"),
        ("gc.auto", "1"),
        ("gc.autoDetach", "false"),
        ("fetch.pruneExpire", "now"),
    ):
        git(repo, "config", key, val)
    before = _odb_objects(repo)
    engine = ResolutionEngine(
        _config().model,
        client=_MergedClient(_payload(py_repo_before_rebase["merged_block"])))
    report = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    assert report.would_succeed, report.summary()
    assert _odb_objects(repo) == before
    result = promote_candidate(repo, state_path=report.state_path,
                               approve=True)
    assert result.promoted, result.summary()
    assert git(repo, "rev-parse", "feat").stdout.strip() \
        == report.candidate_oid


def test_orphan_object_survives_clean_and_reattaches(tmp_path):
    """#5/#6 adapted to the no-gc world: an object that exists with NO
    ref at clean time (a writer between object-write and update-ref) is
    untouched by clean and fully usable afterwards."""
    repo, _ = _conflict_repo(tmp_path)
    orphan = subprocess.run(
        ["git", "-C", str(repo), "commit-tree",
         "HEAD^{tree}", "-m", "a concurrent writer's commit"],
        capture_output=True, text=True, check=True).stdout.strip()
    report = clean_capybase_state(repo)
    assert not report.refused
    # the writer's update-ref lands AFTER clean — and works
    subprocess.run(["git", "-C", str(repo), "update-ref",
                    "refs/heads/writer", orphan], check=True)
    r = subprocess.run(["git", "-C", str(repo), "rev-parse", "writer"],
                       capture_output=True, text=True)
    assert r.stdout.strip() == orphan


def test_multicommit_replay_and_futureprobe_under_isolation(
        py_repo_before_rebase, tmp_path):
    """A multi-commit source branch under the isolated flow: commit 2 of
    feat touches the same region (a future-probe candidate — the throwaway
    probe worktree nests a worktree-of-the-scratch-worktree), and the
    second replay may conflict again. Whatever the outcome, the run must
    complete, leave the main ODB untouched (escalation) or promotable
    (success), and never touch tempdir."""
    import tempfile as tf
    repo = py_repo_before_rebase["repo"]
    # a SECOND feat commit touching the SAME region (the probe's future
    # shape — an empty commit would never be flagged as a future commit)
    (repo / "app.py").write_text(
        "def greet():\n    return 'howdy'\n# follow-up\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "feat follow-up")

    def capy_names():
        return {p.name for p in Path(tf.gettempdir()).iterdir()
                if p.name.startswith("capybase-")}

    before = capy_names()
    before_odb = _odb_objects(repo)
    engine = ResolutionEngine(
        _config().model,
        client=_MergedClient(_payload(py_repo_before_rebase["merged_block"])))
    report = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    assert report.escalated or report.would_succeed
    assert capy_names() == before  # the probe's worktree self-cleans
    # THE point of this test: the probe FIRED under the isolation — its
    # throwaway worktree nested a worktree-of-the-scratch-worktree (now
    # session-placed, S29-200b) and the machinery held. VERIFIED FIRING,
    # not merely non-crashing: parse the journal — the probe event must
    # exist with probed=true (a worktree-creation failure would read
    # probed=false and must NOT silently satisfy this pin).
    journal = Path(report.state_path).parent / "session" / "journal.jsonl"
    probe_events = [
        json.loads(ln)
        for ln in journal.read_text().splitlines()
        if ln.strip() and json.loads(ln).get("event_type") == "future_apply_probe"
    ]
    assert any(ev["payload"].get("probed") is True for ev in probe_events), (
        [ev["payload"] for ev in probe_events])
    if report.escalated:
        assert _odb_objects(repo) == before_odb
    else:
        result = promote_candidate(repo, state_path=report.state_path,
                                   approve=True)
        assert result.promoted, result.summary()
