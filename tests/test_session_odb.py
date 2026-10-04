"""The session-ODB isolation — the candidate mode's storage architecture
(the ODB-isolation arc; always on, the shared-ODB candidate mode removed).

The invariants:
1. A DISCARDED run leaves the main ODB's object set IDENTICAL (the #11
   regression invariant — discard = rm, never gc).
2. A RETAINED (successful) run keeps every speculative object in the
   scratch repo: the main ODB is still unchanged until PROMOTE.
3. Promotion is the only import path: the narrow fetch lands the closure
   on refs/capybase/import/<sid>, verified against the expected OID,
   then the CAS; import ref + anchors + scratch are cleaned after.
4. Publish pushes FROM THE SCRATCH (never imports).
5. Crash-leftover state (anchors, import refs, retained scratches) is
   ordinary clean inventory.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import (
    ANCHORS_NAMESPACE,
    IMPORT_NAMESPACE,
    promote_candidate,
    publish_candidate,
    run_candidate_rebase,
)
from capybase.cleanup import clean_capybase_state
from capybase.config import Config
from capybase.git_backend import GitBackend, GitError
from capybase.resolution_engine import ResolutionEngine

from tests.conftest import git


class CyclingClient:
    def __init__(self, responses: list[str]):
        self.responses = list(responses)

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        if len(self.responses) > 1:
            return LLMResponse(text=self.responses.pop(0))
        return LLMResponse(text=self.responses[0])


class FailingClient:
    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        return LLMResponse(text=json.dumps(
            {"resolved_text": "    x\n<<<<<<< still\n"}))


def _config(repo: Path) -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    cfg.features.structural_resolution = False
    return cfg


def _payload(text: str) -> str:
    return json.dumps(
        {"resolved_text": text, "explanation": "merge",
         "self_reported_confidence": 0.8})


def _odb_objects(repo: Path) -> set[str]:
    r = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "--batch-all-objects",
         "--batch-check=%(objectname)"],
        capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return set(r.stdout.split())


def _ref_exists(repo: Path, ref: str) -> bool:
    return git(repo, "rev-parse", "--verify", "--quiet", ref,
               check=False).returncode == 0


def _isolated_success(py_repo_before_rebase) -> object:
    """A successful flag-on candidate run over the standard fixture."""
    repo = py_repo_before_rebase["repo"]
    engine = ResolutionEngine(
        _config(repo).model,
        client=CyclingClient([_payload(py_repo_before_rebase["merged_block"])]))
    report = run_candidate_rebase(
        _config(repo), repo, "main", resolution_engine=engine)
    assert report.would_succeed, report.summary()
    return report


def test_rail_admits_odb_namespaces(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "c")
    oid = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "update-ref", f"{ANCHORS_NAMESPACE}/s1/source", oid)
    git(repo, "update-ref", f"{IMPORT_NAMESPACE}/s1", oid)
    g = GitBackend(repo)
    g.delete_ref(f"{ANCHORS_NAMESPACE}/s1/source")
    g.delete_ref(f"{IMPORT_NAMESPACE}/s1")
    assert not _ref_exists(repo, f"{ANCHORS_NAMESPACE}/s1/source")
    # the rail still guards the user's branches
    with pytest.raises(GitError):
        g.delete_ref("refs/heads/main")


def test_discarded_run_leaves_main_odb_unchanged(
        py_repo_before_rebase):
    """THE #11 invariant: a discarded (escalated) isolated run leaves the
    main ODB's object set byte-identical — discard = rm, never gc."""
    repo = py_repo_before_rebase["repo"]
    feat_before = git(repo, "rev-parse", "feat").stdout.strip()
    before = _odb_objects(repo)
    engine = ResolutionEngine(
        _config(repo).model, client=FailingClient())
    report = run_candidate_rebase(
        _config(repo), repo, "main", resolution_engine=engine)
    assert report.escalated, report.summary()
    assert _odb_objects(repo) == before
    assert git(repo, "rev-parse", "feat").stdout.strip() == feat_before
    # anchors + scratch discarded with the run
    sessions = repo / ".rebase-agent" / "sessions"
    assert not sessions.exists() or not any(sessions.iterdir())
    assert not _ref_exists(repo, ANCHORS_NAMESPACE)
    # no capybase branch ever existed in the main repo
    assert not git(repo, "branch", "--list",
                   "capybase/*", check=False).stdout.strip()


def test_successful_run_retains_scratch_and_main_odb_unchanged(
        py_repo_before_rebase):
    """Retention ≠ import: the successful candidate sits in the scratch;
    the main ODB receives NOTHING until promote."""
    repo = py_repo_before_rebase["repo"]
    before = _odb_objects(repo)
    report = _isolated_success(py_repo_before_rebase)
    assert report.scratch_repo
    scratch = Path(report.scratch_repo)
    assert scratch.is_dir()
    # the candidate branch is scratch-internal
    in_scratch = git(scratch, "branch", "--list",
                     "capybase/candidate/*").stdout
    assert in_scratch.strip()
    assert not git(repo, "branch", "--list", "capybase/*",
                   check=False).stdout.strip()
    # anchors exist in the main repo, pointing at the run's OIDs
    sid = report.session_id
    assert _ref_exists(repo, f"{ANCHORS_NAMESPACE}/{sid}/source")
    assert _ref_exists(repo, f"{ANCHORS_NAMESPACE}/{sid}/target")
    # THE invariant: the main ODB is unchanged by a retained run
    assert _odb_objects(repo) == before
    # the state root is excluded from the USER's git status (the
    # orchestrator's append lands in the scratch's exclude now — the
    # session setup must cover the main repo's own)
    assert ".rebase-agent/" in (
        repo / ".git" / "info" / "exclude").read_text()
    # the state file carries the isolation shape
    state = json.loads(Path(report.state_path).read_text())
    assert state["scratch_repo"] == str(scratch)
    assert state["session_id"] == sid
    assert state["candidate_oid"] == report.candidate_oid


def test_promote_imports_closure_and_cleans(
        py_repo_before_rebase):
    repo = py_repo_before_rebase["repo"]
    report = _isolated_success(py_repo_before_rebase)
    feat_before = git(repo, "rev-parse", "feat").stdout.strip()

    def _reachable(r):
        out = subprocess.run(
            ["git", "-C", str(r), "rev-list", "--objects", "--all"],
            capture_output=True, text=True)
        return set(out.stdout.split())
    _reachable_set_before = _reachable(repo)
    result = promote_candidate(repo, state_path=report.state_path,
                               approve=True)
    assert result.promoted, result.summary()
    assert git(repo, "rev-parse", "feat").stdout.strip() \
        == report.candidate_oid
    assert feat_before == result.source_oid_before
    # cleanup: import ref, anchors, scratch all gone
    assert not _ref_exists(repo, IMPORT_NAMESPACE)
    assert not _ref_exists(repo, f"{ANCHORS_NAMESPACE}/{report.session_id}")
    assert not Path(report.scratch_repo).exists()
    # the promoted closure is reachable from the source branch
    assert report.candidate_oid in _odb_objects(repo)
    # plan test #12, strict form: the ONLY newly-reachable objects are
    # the promoted history's own — nothing foreign entered the reachable
    # set (the import ref is gone; the CAS moved exactly one ref)
    def _reachable(r):
        out = subprocess.run(
            ["git", "-C", str(r), "rev-list", "--objects", "--all"],
            capture_output=True, text=True)
        return set(out.stdout.split())
    delta = _reachable(repo) - _reachable_set_before
    closure = set(subprocess.run(
        ["git", "-C", str(repo), "rev-list", "--objects",
         report.candidate_oid],
        capture_output=True, text=True).stdout.split())
    assert delta, "the promotion must add the candidate's history"
    assert delta <= closure
    assert report.candidate_oid in delta


def test_publish_pushes_from_scratch_without_importing(
        py_repo_before_rebase):
    repo = py_repo_before_rebase["repo"]
    report = _isolated_success(py_repo_before_rebase)
    before = _odb_objects(repo)
    # a remote with feat at its current oid (the lease's expectation)
    bare = repo.parent / "remote.git"
    git(repo.parent, "init", "-q", "--bare", "remote.git")
    git(repo, "remote", "add", "origin", str(bare))
    git(repo, "push", "-q", "origin", "feat")
    expected = git(bare, "rev-parse", "feat").stdout.strip()
    state_path = Path(report.state_path)
    state = json.loads(state_path.read_text())
    state["remote"] = "origin"
    state["expected_remote_oid"] = expected
    state_path.write_text(json.dumps(state, indent=2))
    result = publish_candidate(repo, state_path=str(state_path),
                               approve=True)
    assert result.published, result.summary()
    # the remote carries the candidate AND its full closure (the base
    # objects transferred through the scratch's alternates)
    assert git(bare, "rev-parse", "feat").stdout.strip() \
        == report.candidate_oid
    assert git(bare, "cat-file", "-e",
               f"{report.source_oid}^{{commit}}").returncode == 0
    # publish NEVER imports: the main ODB is untouched
    assert _odb_objects(repo) == before
    assert Path(report.scratch_repo).exists()  # retained until promote


def test_refused_promotion_imports_nothing(
        py_repo_before_rebase):
    """Every refusal gate runs BEFORE the import: a tier-B promotion
    without --approve must not leave the closure in the main ODB."""
    repo = py_repo_before_rebase["repo"]
    report = _isolated_success(py_repo_before_rebase)
    before = _odb_objects(repo)
    state_path = Path(report.state_path)
    state = json.loads(state_path.read_text())
    state["policy"] = {"decision": "PROPOSE_FOR_REVIEW", "tier": "B",
                       "reasons": ["review required"]}
    state_path.write_text(json.dumps(state, indent=2))
    result = promote_candidate(repo, state_path=str(state_path))
    assert not result.promoted
    assert "acceptance policy" in result.refused_reason
    # the invariant held: nothing was imported
    assert _odb_objects(repo) == before
    assert not _ref_exists(repo, IMPORT_NAMESPACE)


def test_run_never_touches_tempdir(
        py_repo_before_rebase):
    """The run's worktree lives in the session dir, not tempdir:
    its worktree admin entries are invisible to clean's main-repo
    ownership signals, so a tempdir tree would orphan after a crash's
    state-dir sweep. Nothing capybase-named may appear in tempdir."""
    import tempfile as tf
    repo = py_repo_before_rebase["repo"]

    def capy_names():
        return {p.name for p in Path(tf.gettempdir()).iterdir()
                if p.name.startswith("capybase-")}

    before = capy_names()
    engine = ResolutionEngine(
        _config(repo).model, client=FailingClient())
    run_candidate_rebase(
        _config(repo), repo, "main", resolution_engine=engine)
    assert capy_names() == before


def test_scratch_init_failure_cleans_anchors(
        py_repo_before_rebase, monkeypatch):
    """A scratch that never comes up must not leak the protective
    anchor refs."""
    repo = py_repo_before_rebase["repo"]
    real_run = subprocess.run

    def selective(args, *a, **k):
        if isinstance(args, list) and "init" in args and "main" in args:
            raise RuntimeError("simulated init failure")
        return real_run(args, *a, **k)

    monkeypatch.setattr(subprocess, "run", selective)
    engine = ResolutionEngine(
        _config(repo).model, client=CyclingClient([_payload("x")]))
    with pytest.raises(RuntimeError):
        run_candidate_rebase(
            _config(repo), repo, "main", resolution_engine=engine)
    assert not _ref_exists(repo, ANCHORS_NAMESPACE)


def test_cas_race_rolls_back_import(
        py_repo_before_rebase, monkeypatch):
    """The drift race between the check and the CAS: the transient import
    ref rolls back (the scratch + anchors survive — the candidate stays
    retainable; the imported objects age out unreferenced)."""
    from capybase.git_backend import GitResult
    repo = py_repo_before_rebase["repo"]
    report = _isolated_success(py_repo_before_rebase)
    real_run = GitBackend._run

    def failing(self, args, **k):
        if args[:2] == ["update-ref", "refs/heads/feat"]:
            return GitResult(ok=False, returncode=1, stdout="",
                             stderr="reference updated unexpectedly")
        return real_run(self, args, **k)

    monkeypatch.setattr(GitBackend, "_run", failing)
    result = promote_candidate(repo, state_path=report.state_path,
                               approve=True)
    assert not result.promoted
    assert "update-ref refused" in result.refused_reason
    assert not _ref_exists(repo, IMPORT_NAMESPACE)
    # the retained artifact survives the refusal
    assert Path(report.scratch_repo).exists()
    assert _ref_exists(
        repo, f"{ANCHORS_NAMESPACE}/{report.session_id}/source")


class TestCrashLeftoversAreCleanInventory:
    """Crash boundaries leave ordinary clean inventory (plan test #10)."""

    def test_clean_removes_anchors_import_refs_and_reflogs(self, tmp_path):
        repo = tmp_path / "r"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "core.logAllRefUpdates", "always")
        git(repo, "commit", "-q", "--allow-empty", "-m", "c")
        oid = git(repo, "rev-parse", "HEAD").stdout.strip()
        git(repo, "update-ref", f"{ANCHORS_NAMESPACE}/s9/source", oid)
        git(repo, "update-ref", f"{ANCHORS_NAMESPACE}/s9/target", oid)
        git(repo, "update-ref", f"{IMPORT_NAMESPACE}/s9", oid)
        assert (repo / ".git" / "logs" / "refs" / "capybase").exists()
        report = clean_capybase_state(repo)
        assert not report.refused
        assert not _ref_exists(repo, ANCHORS_NAMESPACE)
        assert not _ref_exists(repo, IMPORT_NAMESPACE)
        assert not (repo / ".git" / "logs" / "refs" / "capybase").exists()
        # the user's own objects/branches untouched
        assert _ref_exists(repo, "main")

    def test_clean_removes_retained_scratch(self, tmp_path):
        repo = tmp_path / "r"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        scratch = repo / ".rebase-agent" / "sessions" / "sid1" / "repo"
        scratch.mkdir(parents=True)
        git(scratch, "init", "-q", "-b", "main")
        report = clean_capybase_state(repo)
        assert not report.refused
        assert not scratch.exists()


def test_same_second_reruns_get_distinct_state_dirs(
        py_repo_before_rebase, monkeypatch):
    """The retained state dir carries the branch-name uniquifier: two
    --fresh reruns in the SAME SECOND must not overwrite each other's
    audit bundle."""
    import capybase.candidate_ref as cref_mod
    repo = py_repo_before_rebase["repo"]
    real_strftime = cref_mod.time.strftime

    def frozen(fmt, *a, **k):
        # a constant timestamp for BOTH runs
        return "20260101-000000" if "%Y" in fmt else real_strftime(fmt, *a, **k)

    monkeypatch.setattr(cref_mod.time, "strftime", frozen)
    first = _isolated_success(py_repo_before_rebase)
    engine2 = ResolutionEngine(
        _config(repo).model,
        client=CyclingClient([_payload(py_repo_before_rebase["merged_block"])]))
    second = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=engine2, reuse=False)
    assert first.would_succeed and second.would_succeed
    assert Path(first.state_path) != Path(second.state_path)
    assert Path(first.state_path).is_file()
    assert Path(second.state_path).is_file()


def test_report_output_has_no_backup_branch_hint(
        py_repo_before_rebase, capsys):
    """The in-run backup-branch hint is IN-PLACE MODE ONLY: under the
    isolation the backup branches are scratch-internal and swept by the
    teardown — the hint would hand the user a `git branch -D` that
    fails against the main repo."""
    repo = py_repo_before_rebase["repo"]
    _isolated_success(py_repo_before_rebase)
    out = capsys.readouterr().out
    assert "git branch -D" not in out
    assert "backup branch" not in out


def test_two_retained_candidates_sequential_promote(
        py_repo_before_rebase):
    """Two retained candidates, newest promoted first: the CAS moves feat
    to the newest, the OLDER candidate's promotion then correctly refuses
    on drift (its scratch + anchors stay retained), and clean sweeps
    everything."""
    repo = py_repo_before_rebase["repo"]
    engine = ResolutionEngine(
        _config(repo).model,
        client=CyclingClient([_payload(py_repo_before_rebase["merged_block"])]))
    first = run_candidate_rebase(
        _config(repo), repo, "main", resolution_engine=engine)
    assert first.would_succeed
    # a second, newer candidate (--fresh bypasses the fingerprint reuse)
    engine2 = ResolutionEngine(
        _config(repo).model,
        client=CyclingClient([_payload(py_repo_before_rebase["merged_block"])]))
    second = run_candidate_rebase(
        _config(repo), repo, "main", resolution_engine=engine2, reuse=False)
    assert second.would_succeed
    assert first.candidate_ref != second.candidate_ref
    # promote WITHOUT a state: the newest (mtime-ordered) wins
    result = promote_candidate(repo, approve=True)
    assert result.promoted, result.summary()
    assert result.candidate_oid == second.candidate_oid
    # the older candidate's promotion now refuses on drift — honestly —
    # and its retained artifact survives
    older = promote_candidate(repo, state_path=first.state_path,
                              approve=True)
    assert not older.promoted
    assert "DRIFT" in older.summary()
    assert Path(first.scratch_repo).is_dir()
    # clean sweeps both retained sessions
    report = clean_capybase_state(repo)
    assert not report.refused
    assert not Path(first.scratch_repo).exists()
    assert not Path(second.scratch_repo).exists()
