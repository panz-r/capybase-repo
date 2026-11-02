"""Tests for the full isolated dry-run rehearsal.

The dry-run runs the ENTIRE rebase pipeline in a session-ODB scratch (the
candidate mode's isolation) and reports whether it would succeed — without
ever touching the real repo. These tests assert the invariants that make a
dry-run trustworthy:

1. The user's real branch pointers (HEAD, the branch, main) are UNCHANGED after
   the rehearsal, regardless of outcome.
2. The real ODB is byte-identical (every speculative object lands in the
   scratch), and nothing capybase-named appears in tempdir or the branch list.

They also cover both outcomes (would-succeed, would-escalate) using a fake LLM,
mirroring test_rebase_command.py's CyclingClient/FailingClient pattern.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from capybase.adapters.llm_openai import LLMResponse
from capybase.config import Config
from capybase.dryrun import rehearse_rebase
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
        return LLMResponse(text=json.dumps({"resolved_text": "    x\n<<<<<<< still\n"}))


def _config(repo: Path) -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    # The shared fixture's conflict is a same-target value conflict the source
    # portfolio resolves deterministically (zero LLM calls). These tests
    # exercise the ESCALATION reporting path, so disable the deterministic
    # layers to let the FailingClient decide.
    cfg.future.enable_source_portfolio = False
    cfg.features.structural_resolution = False
    return cfg


def _payload(text: str) -> str:
    return json.dumps(
        {"resolved_text": text, "explanation": "merge", "self_reported_confidence": 0.8}
    )


def _branch_oid(repo: Path, ref: str) -> str:
    return git(repo, "rev-parse", ref).stdout.strip()


def _worktree_count(repo: Path) -> int:
    return len(git(repo, "worktree", "list").stdout.strip().splitlines())


# ---------------------------------------------------------------------------
# Invariant: the real branch pointer is never moved.
# ---------------------------------------------------------------------------


def test_dryrun_clean_rebase_succeeds_and_leaves_pointers_unchanged(py_repo_clean_rebase):
    repo = py_repo_clean_rebase
    feat_before = _branch_oid(repo, "feat")
    main_before = _branch_oid(repo, "main")
    assert _worktree_count(repo) == 1

    engine = ResolutionEngine(_config(repo).model, client=FailingClient())
    report = rehearse_rebase(_config(repo), repo, "main", resolution_engine=engine)

    assert report.would_succeed, report.summary()
    # CRITICAL: real branch pointers unchanged.
    assert _branch_oid(repo, "feat") == feat_before
    assert _branch_oid(repo, "main") == main_before
    # Worktree cleaned up.
    assert _worktree_count(repo) == 1


def test_dryrun_resolvable_conflict_succeeds_and_leaves_pointers_unchanged(
    py_repo_before_rebase,
):
    repo = py_repo_before_rebase["repo"]
    merged_block = py_repo_before_rebase["merged_block"]
    feat_before = _branch_oid(repo, "feat")
    main_before = _branch_oid(repo, "main")

    engine = ResolutionEngine(
        _config(repo).model, client=CyclingClient([_payload(merged_block)])
    )
    report = rehearse_rebase(_config(repo), repo, "main", resolution_engine=engine)

    assert report.would_succeed, report.summary()
    assert _branch_oid(repo, "feat") == feat_before
    assert _branch_oid(repo, "main") == main_before
    assert _worktree_count(repo) == 1


def test_dryrun_unresolvable_conflict_reports_escalation_and_leaves_pointers_unchanged(
    py_repo_before_rebase,
):
    repo = py_repo_before_rebase["repo"]
    feat_before = _branch_oid(repo, "feat")
    main_before = _branch_oid(repo, "main")

    engine = ResolutionEngine(_config(repo).model, client=FailingClient())
    report = rehearse_rebase(_config(repo), repo, "main", resolution_engine=engine)

    assert not report.would_succeed, report.summary()
    # The escalation is captured in the report, not raised.
    assert report.errors or any(s.escalated for s in report.steps)
    # Still: pointers unchanged, worktree gone.
    assert _branch_oid(repo, "feat") == feat_before
    assert _branch_oid(repo, "main") == main_before
    assert _worktree_count(repo) == 1


# ---------------------------------------------------------------------------
# Invariant: the session-ODB isolation — the real repo is byte-untouched.
# ---------------------------------------------------------------------------


def _all_objects(repo: Path) -> set[str]:
    import subprocess

    r = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "--batch-all-objects",
         "--batch-check=%(objectname)"],
        capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return set(r.stdout.split())


def test_dryrun_never_grows_the_main_odb(py_repo_clean_rebase):
    """THE isolation pin (S29-200): every speculative object of the
    rehearsal — the replayed series, resolutions, in-run backups — lands
    in the session-ODB scratch. The clean-rebase success writes the whole
    replayed series, and still the real ODB is byte-identical after."""
    repo = py_repo_clean_rebase
    before = _all_objects(repo)
    engine = ResolutionEngine(_config(repo).model, client=FailingClient())
    report = rehearse_rebase(_config(repo), repo, "main", resolution_engine=engine)

    assert report.would_succeed, report.summary()
    assert _all_objects(repo) == before


def test_dryrun_never_touches_tempdir(py_repo_clean_rebase):
    """The rehearsal's worktree is session-internal: nothing capybase-named
    appears in the shared tempdir (the pre-isolation tempdir placement is
    gone)."""
    import tempfile as tf

    repo = py_repo_clean_rebase
    before = {p.name for p in Path(tf.gettempdir()).iterdir()
              if p.name.startswith("capybase-")}
    engine = ResolutionEngine(_config(repo).model, client=FailingClient())
    report = rehearse_rebase(_config(repo), repo, "main", resolution_engine=engine)

    assert report.would_succeed, report.summary()
    after = {p.name for p in Path(tf.gettempdir()).iterdir()
             if p.name.startswith("capybase-")}
    assert after == before


def test_dryrun_leaves_no_refs_or_session_state(py_repo_before_rebase):
    """Discard is total on the escalation path too: no ``capybase/dryrun``
    branch, no anchor refs, no session dir — the scratch-internal branches
    die with the rm (the old best-effort main-repo branch deletion is
    gone)."""
    repo = py_repo_before_rebase["repo"]
    engine = ResolutionEngine(_config(repo).model, client=FailingClient())
    report = rehearse_rebase(_config(repo), repo, "main", resolution_engine=engine)

    assert not report.would_succeed, report.summary()
    assert git(repo, "branch", "--list", "capybase/dryrun/*").stdout.strip() == ""
    assert git(repo, "for-each-ref", "refs/capybase/anchors").stdout.strip() == ""
    sessions = repo / ".rebase-agent" / "sessions"
    assert not sessions.exists() or not any(sessions.iterdir())


# ---------------------------------------------------------------------------
# Preflight gating: a bad real-repo state aborts before any worktree is made.
# ---------------------------------------------------------------------------


def test_dryrun_blocks_on_detached_head(py_repo_before_rebase):
    repo = py_repo_before_rebase["repo"]
    feat_before = _branch_oid(repo, "feat")
    git(repo, "checkout", "-q", "--detach", "HEAD")

    from capybase.git_backend import GitError
    engine = ResolutionEngine(_config(repo).model, client=FailingClient())
    with pytest.raises(GitError, match="detached"):
        rehearse_rebase(_config(repo), repo, "main", resolution_engine=engine)

    # No worktree was created.
    assert _worktree_count(repo) == 1
    # Back on a branch for cleanup.
    git(repo, "checkout", "-q", "feat")
    assert _branch_oid(repo, "feat") == feat_before


def test_dryrun_report_has_summary():
    """The report's summary() is a readable multi-line string."""
    from capybase.dryrun import RehearsalReport, RehearsalStep

    r = RehearsalReport(would_succeed=True, target="main", head_before="abcdef1", head_after="1234567")
    r.steps.append(RehearsalStep(step=1, accepted=True, detail="app.py"))
    s = r.summary()
    assert "DRY RUN: would succeed" in s
    assert "step 1 [ACCEPT]" in s


def test_rr18_58_step_zero_is_a_real_step(tmp_path):
    """RR18-58 (fails pre-fix): `step_idx = ev.get('step_index') or 0`
    followed by `elif et == 'step_started' and step_idx:` — 0 is
    falsy, so the FIRST commit of every rebase (step_index=0) never
    got its RehearsalStep, and with an empty step stack every
    conflict_detected/candidate_accepted/exact_reuse event of
    step 0 was silently discarded (probe pre-fix: a 2-step journal
    summarized to just step 1 — step 0's conflict and acceptance
    gone, a single-commit dry-run reporting 0 commits replayed)."""
    import json

    from capybase.dryrun import RehearsalReport, _summarize_journal

    j = tmp_path / "journal.jsonl"
    events = [
        {"event_type": "step_started", "step_index": 0,
         "payload": {"step": 0}},
        {"event_type": "conflict_detected", "step_index": 0,
         "payload": {"paths": ["a.py"]}},
        {"event_type": "candidate_accepted", "step_index": 0,
         "payload": {"provenance": "llm"}},
        {"event_type": "step_started", "step_index": 1,
         "payload": {"step": 1}},
        {"event_type": "conflict_detected", "step_index": 1,
         "payload": {"paths": ["b.py"]}},
    ]
    j.write_text("\n".join(json.dumps(e) for e in events) + "\n")
    rep = RehearsalReport()
    _summarize_journal(j, rep)
    assert [(s.step, s.files, s.accepted) for s in rep.steps] == [
        (0, ["a.py"], True), (1, ["b.py"], False)]


def test_rr24_62_head_after_is_the_simulated_evolution(
        py_repo_clean_rebase):
    """RR24-62 (fails pre-fix): report.head_after was pinned to the
    REAL repo's HEAD (== head_before by the teardown's guarantee),
    so summary()'s evolution arrow rendered a tautology (a1 -> a1)
    and the no-change/would-advance verdict could NEVER say
    'would advance' — five replayed commits still read 'no
    change'. head_after is the WORKTREE's final HEAD; the real
    repo's immobility is the teardown's invariant (the pointers
    test above), not this field's job."""
    repo = py_repo_clean_rebase
    main_before = _branch_oid(repo, "main")
    head_before = _branch_oid(repo, "HEAD")
    engine = ResolutionEngine(_config(repo).model,
                              client=FailingClient())
    report = rehearse_rebase(_config(repo), repo, "main",
                             resolution_engine=engine)
    assert report.would_succeed, report.summary()
    assert report.head_before == head_before
    # a multi-step clean replay ADVANCES the simulated head
    assert report.head_after != report.head_before
    assert "would advance" in report.summary()
    # the real repo never moved (the invariant, unchanged)
    assert _branch_oid(repo, "main") == main_before
