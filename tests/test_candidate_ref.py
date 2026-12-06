"""Candidate-ref rebase mode (acceptance-gated).

The invariants that make the mode trustworthy:
1. The source branch OID is UNCHANGED after the run, in BOTH outcomes —
   the mutation-free contract, by construction.
2. On success: the candidate branch exists at the rebased OID, the audit
   bundle (journal + session_state.json) is retained in the real repo,
   and the state file records the exact OIDs + fingerprints P2's
   promotion will verify.
3. On escalation: the candidate branch is deleted, nothing is retained
   except the state file (outcome=escalated), and the source is
   untouched.
4. No orphaned worktrees.
"""

from __future__ import annotations

import json
from pathlib import Path

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import (
    CANDIDATES_DIR,
    run_candidate_rebase,
)
from capybase.config import Config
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


def _config() -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    # Let the (failing/fake) model decide — disable the deterministic
    # layers so both outcomes are reachable.
    cfg.future.enable_source_portfolio = False
    return cfg


def _payload(text: str) -> str:
    return json.dumps(
        {"resolved_text": text, "explanation": "merge",
         "self_reported_confidence": 0.8}
    )


def _branch_oid(repo: Path, ref: str) -> str:
    return git(repo, "rev-parse", ref).stdout.strip()


def _candidate_branches(repo: Path) -> list[str]:
    out = git(repo, "branch", "--list", "capybase/candidate/*").stdout
    return [l.strip().lstrip("* ").strip() for l in out.splitlines() if l.strip()]


def _worktree_count(repo: Path) -> int:
    return len(git(repo, "worktree", "list").stdout.strip().splitlines())


def test_candidate_success_retains_branch_and_never_touches_source(
    py_repo_before_rebase,
):
    repo = py_repo_before_rebase["repo"]
    merged_block = py_repo_before_rebase["merged_block"]
    feat_before = _branch_oid(repo, "feat")
    main_before = _branch_oid(repo, "main")

    engine = ResolutionEngine(
        _config().model, client=CyclingClient([_payload(merged_block)])
    )
    report = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)

    assert report.would_succeed, report.summary()
    # THE contract: source untouched.
    assert _branch_oid(repo, "feat") == feat_before
    assert _branch_oid(repo, "main") == main_before
    # The candidate branch is retained at the rebased OID.
    cands = _candidate_branches(repo)
    assert cands == [], cands  # no capybase branch in the MAIN repo —
    # the candidate branch is scratch-internal (the isolation shape)
    scratch = Path(report.scratch_repo)
    assert scratch.is_dir()
    in_scratch = git(scratch, "branch", "--list", "capybase/candidate/*").stdout
    assert in_scratch.strip()
    assert git(scratch, "rev-parse",
               f"refs/heads/{report.candidate_ref}").stdout.strip() \
        == report.candidate_oid
    assert report.candidate_oid != feat_before  # the series actually replayed
    # The state file: OIDs + fingerprints for P2's promotion.
    state = json.loads(Path(report.state_path).read_text())
    assert state["source_oid"] == feat_before
    assert state["target_oid"] == main_before
    assert state["candidate_oid"] == report.candidate_oid
    assert state["scratch_repo"] == str(scratch)
    assert state["outcome"] == "success"
    assert state["fingerprints"]["config"]
    assert "toolchain" in state["fingerprints"]
    # The audit bundle retained the session journal.
    session_dir = Path(report.state_path).parent / "session"
    assert (session_dir / "journal.jsonl").exists()
    # No orphaned worktree.
    assert _worktree_count(repo) == 1
    # The in-run legacy backup branches land in the SCRATCH and are
    # pruned from it (the source never moved — they're pointless).
    # RR46-34: the REAL law — production names backups
    # capybase/backup/main@<ts>; the old `"candidate" in b` filter was
    # always empty (production never puts "candidate" in a backup
    # name), so the claimed pruning was untestable by this assert
    leftovers = [b.strip() for b in git(
        scratch, "branch", "--list", "capybase/backup/*").stdout.splitlines()
        if b.strip()]
    assert leftovers == [], leftovers


def test_candidate_escalation_deletes_candidate_and_never_touches_source(
    py_repo_before_rebase,
):
    repo = py_repo_before_rebase["repo"]
    feat_before = _branch_oid(repo, "feat")

    engine = ResolutionEngine(_config().model, client=FailingClient())
    report = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)

    assert report.escalated
    assert _branch_oid(repo, "feat") == feat_before
    # Nothing to promote: the candidate branch is gone.
    assert _candidate_branches(repo) == []
    # The state file records the honest outcome.
    state = json.loads(Path(report.state_path).read_text())
    assert state["outcome"] == "escalated"
    assert state["candidate_oid"] is None
    # No orphaned worktree.
    assert _worktree_count(repo) == 1


def test_candidate_summary_prints_expected_oid_cas(py_repo_before_rebase):
    """The report's promotion line is the EXPLICIT expected-OID form —
    the design's core rule (update-ref <new> <expected-old>)."""
    repo = py_repo_before_rebase["repo"]
    merged_block = py_repo_before_rebase["merged_block"]
    engine = ResolutionEngine(
        _config().model, client=CyclingClient([_payload(merged_block)])
    )
    report = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    assert report.would_succeed
    line = next(
        ln for ln in report.summary().splitlines() if "update-ref" in ln)
    assert report.source_oid in line and report.candidate_oid in line
    assert "refs/heads/feat" in line


def test_candidates_dir_layout(py_repo_before_rebase):
    """Retained bundles live under .rebase-agent/candidates/ in the REAL
    repo (the worktree is removed; the artifact outlives it)."""
    repo = py_repo_before_rebase["repo"]
    merged_block = py_repo_before_rebase["merged_block"]
    engine = ResolutionEngine(
        _config().model, client=CyclingClient([_payload(merged_block)])
    )
    report = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    state_path = Path(report.state_path)
    assert CANDIDATES_DIR in str(state_path)
    assert state_path.is_relative_to(repo if isinstance(repo, Path) else Path(repo))


# ---------------------------------------------------------------------------
# P2: compare-and-swap promotion
# ---------------------------------------------------------------------------

from capybase.candidate_ref import promote_candidate  # noqa: E402


def _successful_candidate(repo, merged_block):
    """Run a candidate to success; return (report, feat_before)."""
    feat_before = _branch_oid(repo, "feat")
    engine = ResolutionEngine(
        _config().model, client=CyclingClient([_payload(merged_block)])
    )
    report = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    assert report.would_succeed, report.summary()
    return report, feat_before


def test_promote_cas_moves_source_exactly(py_repo_before_rebase):
    repo = py_repo_before_rebase["repo"]
    report, feat_before = _successful_candidate(
        repo, py_repo_before_rebase["merged_block"])

    result = promote_candidate(repo, approve=True)
    assert result.promoted, result.summary()
    # The source moved to EXACTLY the candidate OID.
    assert _branch_oid(repo, "feat") == report.candidate_oid
    assert _branch_oid(repo, "feat") != feat_before
    # The state file records the promotion.
    state = json.loads(Path(result.state_path).read_text())
    assert state["promoted"]["to"] == report.candidate_oid
    # The consumed candidate branch is deleted by default.
    assert _candidate_branches(repo) == []


def test_promote_refuses_on_drift(py_repo_before_rebase):
    """THE rule: any drift refuses, never forces — both OIDs named."""
    repo = py_repo_before_rebase["repo"]
    report, feat_before = _successful_candidate(
        repo, py_repo_before_rebase["merged_block"])
    # Simulate drift: the source branch moved after the candidate ran.
    git(repo, "commit", "--allow-empty", "-q", "-m", "drift")
    drifted = _branch_oid(repo, "feat")

    result = promote_candidate(repo)
    assert not result.promoted
    assert "DRIFT" in result.summary()
    assert drifted[:8] in result.summary()
    assert feat_before[:8] in result.summary()
    # The source was NOT moved to the candidate.
    assert _branch_oid(repo, "feat") == drifted
    # The retained candidate survives for inspection (scratch-internal),
    # and the refusal imported nothing (the drift check precedes it).
    state = json.loads(Path(report.state_path).read_text())
    assert Path(state["scratch_repo"]).is_dir()
    assert git(repo, "rev-parse", "--verify", "--quiet",
               "refs/capybase/import/" + state["session_id"],
               check=False).returncode != 0


def test_promote_checkout_updates_clean_tree_refuses_dirty(
    py_repo_before_rebase,
):
    repo = py_repo_before_rebase["repo"]
    report, feat_before = _successful_candidate(
        repo, py_repo_before_rebase["merged_block"])
    # feat is NOT checked out here (HEAD is on it in these fixtures?
    # drive both branches of the checkout dance explicitly).
    git(repo, "checkout", "-q", "feat")

    # Clean tree + --checkout → the worktree follows the ref.
    result = promote_candidate(repo, checkout=True, approve=True)
    assert result.promoted, result.summary()
    assert result.checked_out_updated
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == report.candidate_oid

    # Dirty tree + --checkout → refused BEFORE any ref move.
    report2, feat2 = _successful_candidate(
        repo, py_repo_before_rebase["merged_block"])
    (repo / "uncommitted.txt").write_text("dirty\n")
    result2 = promote_candidate(repo, checkout=True, approve=True)
    assert not result2.promoted
    assert "uncommitted" in result2.summary().lower()
    assert _branch_oid(repo, "feat") == report.candidate_oid  # unmoved


def test_promote_no_candidate_refuses_cleanly(py_repo_before_rebase):
    repo = py_repo_before_rebase["repo"]
    result = promote_candidate(repo)
    assert not result.promoted
    assert "no retained successful candidate" in result.summary()


def test_cli_rebase_defaults_to_candidate_mode(
    py_repo_before_rebase, monkeypatch, tmp_path,
):
    """P2 default flip: plain `capybase rebase <tgt>` routes to the
    candidate mode; --in-place opts back into the legacy path."""
    import capybase.candidate_ref as cref
    from capybase import cli

    repo = py_repo_before_rebase["repo"]
    called = {"candidate": 0, "in_place": 0}

    class _Rep:
        would_succeed = True
        def summary(self):
            return "fake candidate report"

    monkeypatch.setattr(
        cref, "run_candidate_rebase",
        lambda *a, **k: (called.__setitem__("candidate", called["candidate"] + 1), _Rep())[1])
    monkeypatch.setattr(
        cli.Orchestrator, "rebase",
        lambda self, *a, **k: (called.__setitem__("in_place", called["in_place"] + 1)) or type("R", (), {"escalated": False})())

    cfg_dir = tmp_path / "cfgdir"
    cfg_dir.mkdir()
    (cfg_dir / "capybase.toml").write_text("")

    # The strict calibration gate: resolution commands refuse without a
    # provider. Inject a synthetic ResolvedProvider (in-memory profile)
    # so the DISPATCH is what's under test.
    import capybase.provider_config as pcfg
    from capybase.calibration_profile import ModelProfile
    from capybase.provider_config import ProviderConfig, ResolvedProvider

    _mp = ModelProfile(model="fake-model")
    _fake = ResolvedProvider(
        provider=ProviderConfig(
            name="t", profile="synthetic", base_url="http://x",
            model="fake-model", api_key="k"),
        profile=_mp, profile_path="synthetic",
    )
    monkeypatch.setattr(pcfg, "resolve_provider", lambda **k: _fake)

    cli.main(["--config", str(cfg_dir), "--repo", str(repo), "rebase", "main"])
    assert called["candidate"] == 1 and called["in_place"] == 0

    cli.main(["--config", str(cfg_dir), "--repo", str(repo),
              "rebase", "--in-place", "main"])
    assert called["candidate"] == 1 and called["in_place"] == 1


# ---------------------------------------------------------------------------
# P4: fingerprint-matched reuse + transitions
# ---------------------------------------------------------------------------


def test_reuse_returns_retained_candidate_without_rerunning(
    py_repo_before_rebase,
):
    """The promotable-artifact contract: a second run with identical
    fingerprints returns the retained candidate — ZERO model calls."""
    repo = py_repo_before_rebase["repo"]
    merged = py_repo_before_rebase["merged_block"]
    calls = {"n": 0}

    class CountingClient:
        def complete(self, *a, **k):
            calls["n"] += 1
            return LLMResponse(text=_payload(merged))


    engine = ResolutionEngine(_config().model, client=CountingClient())
    first = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    assert first.would_succeed
    assert calls["n"] > 0
    feat_before = _branch_oid(repo, "feat")

    second = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    assert second.reused  # RR46-34: the subsumed `or` arm deleted
    assert second.candidate_oid == first.candidate_oid
    assert second.llm_calls == 0
    assert _branch_oid(repo, "feat") == feat_before
    assert "reused" in second.summary().lower()
    # One candidate only — reuse didn't create another (the branch is
    # scratch-internal: the main repo has none, the scratch has one).
    assert _candidate_branches(repo) == []
    assert git(Path(second.scratch_repo), "branch", "--list",
               "capybase/candidate/*").stdout.strip()


def test_a_reused_run_leaves_no_empty_claimed_directory(py_repo_before_rebase):
    """A run claims its state directory with an exclusive mkdir before it
    knows whether a retained candidate already answers. A run that reused
    one returned from the reuse check without writing into the directory
    or removing it: one empty directory per reused run, under
    .rebase-agent/candidates/."""
    from capybase.candidate_ref import CANDIDATES_DIR
    repo = py_repo_before_rebase["repo"]
    merged = py_repo_before_rebase["merged_block"]
    engine = ResolutionEngine(
        _config().model, client=CyclingClient([_payload(merged)] * 3))
    first = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    assert first.would_succeed and not first.reused
    root = Path(repo) / CANDIDATES_DIR
    before = sorted(p.name for p in root.iterdir())
    assert before == [Path(first.state_path).parent.name]

    second = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    assert second.reused
    assert sorted(p.name for p in root.iterdir()) == before


def test_fresh_flag_reruns_despite_matching_candidate(py_repo_before_rebase):
    repo = py_repo_before_rebase["repo"]
    merged = py_repo_before_rebase["merged_block"]
    engine = ResolutionEngine(
        _config().model, client=CyclingClient([_payload(merged)]))
    first = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    assert first.would_succeed and not first.reused

    second = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine, reuse=False)
    assert not second.reused and second.would_succeed
    assert second.session_id != first.session_id


def test_toolchain_mismatch_blocks_reuse(py_repo_before_rebase, monkeypatch):
    """Evidence from a different toolchain is not the same evidence —
    the unknown-is-not-pass rule at the artifact level."""
    import capybase.candidate_ref as cref

    repo = py_repo_before_rebase["repo"]
    merged = py_repo_before_rebase["merged_block"]
    engine = ResolutionEngine(
        _config().model, client=CyclingClient([_payload(merged)]))
    first = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    assert first.would_succeed

    # Simulate a changed environment (a compiler appeared/disappeared).
    real = cref._toolchain_fingerprint

    def _changed():
        d = real()
        d["gcc"] = not d["gcc"]
        return d

    monkeypatch.setattr(cref, "_toolchain_fingerprint", _changed)
    second = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    assert not second.reused and second.would_succeed


def test_interrupted_state_is_never_reused(py_repo_before_rebase):
    """outcome=None (worktree died mid-series) is not promotable: git
    only advances the branch at completion, so there IS nothing
    mid-series to resume from — re-run happens instead."""
    repo = py_repo_before_rebase["repo"]
    merged = py_repo_before_rebase["merged_block"]
    engine = ResolutionEngine(
        _config().model, client=CyclingClient([_payload(merged)]))
    first = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    # Corrupt the retained state into an interrupted shape.
    sp = Path(first.state_path)
    state = json.loads(sp.read_text())
    state["outcome"] = None
    sp.write_text(json.dumps(state))

    second = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    assert not second.reused and second.would_succeed


def test_state_records_transitions(py_repo_before_rebase):
    repo = py_repo_before_rebase["repo"]
    merged = py_repo_before_rebase["merged_block"]
    engine = ResolutionEngine(
        _config().model, client=CyclingClient([_payload(merged)]))
    report = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    state = json.loads(Path(report.state_path).read_text())
    names = [t["name"] for t in state["transitions"]]
    assert names == ["snapshot", "completed"]
    assert state["transitions"][0]["source_oid"] == report.source_oid


# ---------------------------------------------------------------------------
# P3 remainder: the tier-table policy gates promotion
# ---------------------------------------------------------------------------


def test_policy_module_tier_table():
    """acceptance.decide's table: deterministic+complete → A; unknown
    oracle → B; verifier disagreement on an accepted unit → C/STOP."""
    from capybase.acceptance import AUTO_APPLY, PROPOSE_FOR_REVIEW, STOP, decide

    class _U:
        unit_id = "u1"
    class _V:
        features = {"syntax_passed": True, "markers_remaining": False}
        warnings = []
    class _C_det:
        provenance = "deterministic_structural"
        suspected_validator_error = False
    class _O:
        def __init__(self, val, cand):
            self.unit = _U(); self.validation = val; self.accepted = cand

    det = decide([_O(_V(), _C_det())], True)
    assert (det.tier, det.decision) == ("A", AUTO_APPLY)

    class _C_model:
        provenance = "plain_llm"
        suspected_validator_error = False
    model = decide([_O(_V(), _C_model())], True)
    assert (model.tier, model.decision) == ("B", PROPOSE_FOR_REVIEW)

    class _V_unknown:
        features = {"syntax_outcome": "unknown"}
        warnings = []
    unk = decide([_O(_V_unknown(), _C_det())], True)
    assert (unk.tier, unk.decision) == ("B", PROPOSE_FOR_REVIEW)
    assert any("unknown" in r.lower() for r in unk.reasons)

    class _C_disagree:
        provenance = "deterministic_structural"
        suspected_validator_error = True
    dis = decide([_O(_V(), _C_disagree())], True)
    assert (dis.tier, dis.decision) == ("C", STOP)
    assert "verifier disagreement" in dis.reasons[0].lower()


def test_promote_refuses_tier_b_without_approve(py_repo_before_rebase):
    """The test fixtures resolve via the LLM (plain_llm provenance) —
    tier B. Promotion refuses; --approve is the review act."""
    repo = py_repo_before_rebase["repo"]
    merged = py_repo_before_rebase["merged_block"]
    engine = ResolutionEngine(
        _config().model, client=CyclingClient([_payload(merged)]))
    report = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    assert report.would_succeed
    assert report.policy_tier == "B", report.policy_reasons

    refused = promote_candidate(repo)
    assert not refused.promoted
    assert "--approve" in refused.summary()
    assert _branch_oid(repo, "feat") != report.candidate_oid  # unmoved

    approved = promote_candidate(repo, approve=True)
    assert approved.promoted, approved.summary()
    assert _branch_oid(repo, "feat") == report.candidate_oid


# ---------------------------------------------------------------------------
# P5: lease-protected remote publication (hermetic bare-repo remote)
# ---------------------------------------------------------------------------


def _repo_with_remote(py_repo_before_rebase, tmp_path):
    """The fixture repo + a bare 'origin' holding the source branch.

    The bare lives OUTSIDE the repo worktree (tmp_path is the repo root
    for these fixtures — a sibling remote.git/ reads as untracked and
    trips the preflight's dirty-tree check).
    """
    import subprocess as sp

    repo = py_repo_before_rebase["repo"]
    # RR46-34: a SIBLING of the case dir INSIDE pytest's tmp tree —
    # auto-cleaned with it (the old mkdtemp leaked five bare repos per
    # run), still outside the repo worktree (the dirty-tree check)
    _remote_root = tmp_path.parent / (tmp_path.name + "-remote")
    _remote_root.mkdir(exist_ok=True)
    bare = _remote_root / "remote.git"
    sp.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    # Push the current branches to the bare remote as the starting state.
    git(repo, "remote", "add", "origin", str(bare))
    git(repo, "push", "-q", "origin", "main")
    git(repo, "push", "-q", "origin", "feat")
    git(repo, "fetch", "-q", "origin")
    return repo, bare


def _remote_ref_oid(bare, ref="refs/heads/feat"):
    import subprocess as sp

    out = sp.run(
        ["git", "--git-dir", str(bare), "rev-parse", ref],
        capture_output=True, text=True, check=True)
    return out.stdout.strip()


def test_publish_lease_pushes_and_local_source_untouched(
    py_repo_before_rebase, tmp_path,
):
    repo, bare = _repo_with_remote(py_repo_before_rebase, tmp_path)
    merged = py_repo_before_rebase["merged_block"]
    engine = ResolutionEngine(
        _config().model, client=CyclingClient([_payload(merged)]))
    report = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    assert report.would_succeed
    feat_before = _branch_oid(repo, "feat")

    from capybase.candidate_ref import publish_candidate
    result = publish_candidate(repo, approve=True)
    assert result.published, result.summary()
    assert _remote_ref_oid(bare) == report.candidate_oid
    # Publishing the remote does NOT move the local source (promote does).
    assert _branch_oid(repo, "feat") == feat_before
    state = json.loads(Path(report.state_path).read_text())
    assert state["published"]["remote"] == "origin"


def test_publish_lease_refuses_when_remote_moved(
    py_repo_before_rebase, tmp_path,
):
    repo, bare = _repo_with_remote(py_repo_before_rebase, tmp_path)
    merged = py_repo_before_rebase["merged_block"]
    engine = ResolutionEngine(
        _config().model, client=CyclingClient([_payload(merged)]))
    report = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    assert report.would_succeed

    # The remote MOVED after the snapshot (someone else pushed).
    git(repo, "fetch", "-q", "origin")
    git(repo, "branch", "-q", "-f", "tmp-remote-head",
        _remote_ref_oid(bare))
    git(repo, "commit", "--allow-empty", "-q", "-m", "remote-side change",
        "--author=a <a@a>")
    # Push the local feat (now with an extra commit) to move the remote.
    git(repo, "push", "-q", "-f", "origin", "feat")
    moved = _remote_ref_oid(bare)

    from capybase.candidate_ref import publish_candidate
    result = publish_candidate(repo, approve=True)
    assert not result.published
    assert "lease" in result.summary().lower()
    assert _remote_ref_oid(bare) == moved  # NOT overwritten — never forced


def test_publish_tier_b_refuses_without_approve(py_repo_before_rebase, tmp_path):
    repo, bare = _repo_with_remote(py_repo_before_rebase, tmp_path)
    merged = py_repo_before_rebase["merged_block"]
    engine = ResolutionEngine(
        _config().model, client=CyclingClient([_payload(merged)]))
    report = run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    assert report.would_succeed and report.policy_tier == "B"

    from capybase.candidate_ref import publish_candidate
    result = publish_candidate(repo)
    assert not result.published
    assert "--approve" in result.summary()
    # The remote is untouched.
    assert _remote_ref_oid(bare) == report.source_oid


def test_publish_dry_run_transfers_nothing(py_repo_before_rebase, tmp_path):
    repo, bare = _repo_with_remote(py_repo_before_rebase, tmp_path)
    merged = py_repo_before_rebase["merged_block"]
    engine = ResolutionEngine(
        _config().model, client=CyclingClient([_payload(merged)]))
    run_candidate_rebase(
        _config(), repo, "main", resolution_engine=engine)
    remote_before = _remote_ref_oid(bare)

    from capybase.candidate_ref import publish_candidate, _latest_candidate_state
    import json as _json

    state_before = _json.loads(_latest_candidate_state(repo).read_text())
    result = publish_candidate(repo, approve=True, dry_run=True)
    assert result.published  # the lease held in rehearsal
    assert result.dry_run is True
    assert "DRY-RUN" in result.summary()
    assert _remote_ref_oid(bare) == remote_before  # nothing transferred
    state_after = _json.loads(_latest_candidate_state(repo).read_text())
    assert "published" not in state_after and state_after == state_before


def test_rr16_24_interrupted_run_writes_a_state_file(py_repo_before_rebase,
                                                     monkeypatch):
    """RR16-24: an interrupt (KeyboardInterrupt/worker crash) skipped
    the success-path state write — the finally salvage copied the
    session bundle but session_state.json never existed, leaving an
    UNPARSEABLE orphan directory (clean cannot attribute it; the
    retained-candidate scan skips it). The salvage writes a fallback
    state with outcome='interrupted' now."""
    from capybase.orchestrator import Orchestrator

    repo = py_repo_before_rebase["repo"]
    merged = py_repo_before_rebase["merged_block"]
    engine = ResolutionEngine(
        _config().model, client=CyclingClient([_payload(merged)]))

    def _boom(self, *a, **k):
        raise KeyboardInterrupt("simulated interrupt")

    monkeypatch.setattr(Orchestrator, "rebase", _boom)
    try:
        run_candidate_rebase(
            _config(), repo, "main", resolution_engine=engine)
    except KeyboardInterrupt:
        pass
    # the retained candidates dir: every candidate dir carries a state
    cand_root = Path(repo) / ".rebase-agent" / "candidates"
    states = list(cand_root.glob("*/session_state.json"))
    assert states, "the interrupted run left no parseable state file"
    outcomes = [json.loads(p.read_text()).get("outcome") for p in states]
    assert "interrupted" in outcomes


def test_rr18_33_promoted_state_never_shadows_unpromoted(tmp_path):
    """RR18-33 (fails pre-fix): promote rewrites the state file it
    promoted (state['promoted'] = {...}, fresh mtime, outcome still
    'success') — _latest_candidate_state sorted by mtime and never
    checked the promoted flag, so the JUST-promoted state kept
    winning selection and the next `capybase promote` re-selected
    it into a false 'source ref DRIFT' refusal (the source is
    already at the candidate OID because the promotion moved it)."""
    import json
    import os
    from capybase.candidate_ref import CANDIDATES_DIR, _latest_candidate_state

    root = tmp_path / CANDIDATES_DIR
    s1 = root / "s1"
    s2 = root / "s2"
    s1.mkdir(parents=True)
    s2.mkdir()
    (s1 / "session_state.json").write_text(json.dumps(
        {"outcome": "success",
         "promoted": {"at": "20260101-000000", "to": "abc"}}))
    (s2 / "session_state.json").write_text(json.dumps(
        {"outcome": "success"}))
    # the promoted state carries the NEWEST mtime (promote just
    # rewrote it); the unpromoted candidate is older
    # (RR53-14: the hasattr fork stood here — `hasattr(os, "time")` is
    # always False, the defensive branch could never fork)
    import time as _time
    old = _time.time()
    old -= 3600
    os.utime(s2 / "session_state.json", (old, old))
    got = _latest_candidate_state(tmp_path)
    assert got == s2 / "session_state.json", got
    # controls: without the promoted flag the newest wins; with ALL
    # promoted nothing is selectable
    (s1 / "session_state.json").write_text(json.dumps(
        {"outcome": "success"}))
    assert _latest_candidate_state(tmp_path) == s1 / "session_state.json"
    for sp in (s1, s2):
        d = json.loads((sp / "session_state.json").read_text())
        d["promoted"] = {"at": "x"}
        (sp / "session_state.json").write_text(json.dumps(d))
    assert _latest_candidate_state(tmp_path) is None
    # failure states are never selected regardless
    (s2 / "session_state.json").write_text(json.dumps(
        {"outcome": "failure"}))
    assert _latest_candidate_state(tmp_path) is None


def test_rr19_78_session_repo_tree_is_self_building(tmp_path):
    """RR19-78 REJECTED (observation-false, and the fix would break a
    live sentinel): the session ODB's only writer (_create_session_odb)
    builds its own tree from nothing — scratch.parent.mkdir(parents=True)
    then 'git init' (which creates the repo dir), then the alternates
    write under .git/objects/info with its OWN parent mkdir — nothing
    writes SessionPaths.repo directly, so mkdirs omitting it never
    crashes. AND the one-line fix has a real victim: cli.py's
    'isolated = not paths.journal.exists() and paths.repo.is_dir()'
    uses the directory's EXISTENCE as the sentinel for a session that
    actually has a scratch repo — eagerly creating it in mkdirs would
    flip the sentinel for every fresh session. This witness freezes the
    self-building contract (no pre-created dirs needed)."""
    import subprocess as _sp
    from pathlib import Path as P
    from capybase.candidate_ref import _create_session_odb
    from capybase.git_backend import GitBackend
    repo = tmp_path / "main"
    repo.mkdir()
    _sp.run(["git", "-C", str(repo), "init", "-q", "-b", "main"],
            check=True, capture_output=True)
    (repo / "f.txt").write_text("x\n")
    _sp.run(["git", "-C", str(repo), "add", "."], check=True,
            capture_output=True)
    _sp.run(["git", "-C", str(repo), "commit", "-qm", "c"],
            check=True, capture_output=True)
    oid = _sp.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                  capture_output=True, text=True).stdout.strip()
    g = GitBackend(repo)
    # no pre-created session dirs anywhere
    scratch_git, scratch = _create_session_odb(g, "s_probe", oid, oid)
    assert (P(scratch) / ".git" / "objects" / "info" / "alternates"
            ).is_file()
    # RR46-34: the dead witness re-armed — the old call checked NOTHING
    # (output discarded) and named a namespace production doesn't use.
    # The real anchors (git_backend.py's ANCHORS_NAMESPACE) are created
    # in the MAIN repo by _create_session_odb itself: <ns>/<sid>/source
    # and <ns>/<sid>/target, pointing at the run's source/target oids.
    _anchors = _sp.run(
        ["git", "-C", str(repo), "for-each-ref", "--format=%(refname)",
         "refs/capybase/anchors/"],
        capture_output=True, text=True).stdout.split()
    assert f"refs/capybase/anchors/s_probe/source" in _anchors, _anchors
    assert f"refs/capybase/anchors/s_probe/target" in _anchors, _anchors


def test_rr21_40_pushdefault_names_its_remote_not_the_literal(tmp_path):
    """RR21-40 (fails pre-fix): the remote-probe loop extracted the
    remote name from the probe KEY whenever it started with
    'remote.' — remote.pushDefault's key yields the LITERAL
    'pushDefault' while its VALUE is the configured remote (probe
    pre-fix on a real repo: 'pushDefault' returned, 'myfork'
    discarded), and publish_candidate then ran 'git push pushDefault
    ...' — fatal for every developer or CI environment with
    remote.pushDefault configured. Only the remote.<name>.url probe
    names its remote in the key; every other probe returns its
    value."""
    import subprocess as sp
    from capybase.git_backend import GitBackend
    from capybase.candidate_ref import _default_remote
    repo = tmp_path / "r"
    repo.mkdir()
    def g(*a):
        r = sp.run(["git", "-C", str(repo), *a],
                   capture_output=True, text=True)
        assert r.returncode == 0, (a, r.stderr)
        return r
    g("init", "-q", "-b", "main")
    g("remote", "add", "origin", "https://example.com/origin.git")
    g("remote", "add", "myfork", "https://example.com/fork.git")
    g("config", "remote.pushDefault", "myfork")
    git = GitBackend(repo)
    assert _default_remote(git, "refs/heads/main") == "myfork"
    # the branch-scoped legs keep their precedence
    g("config", "branch.main.pushRemote", "origin")
    assert _default_remote(git, "refs/heads/main") == "origin"
    g("config", "--unset", "branch.main.pushRemote")
    g("config", "branch.main.remote", "myfork")
    assert _default_remote(git, "refs/heads/main") == "myfork"
    # the url-only fallback extracts the remote from the key
    g("config", "--unset", "branch.main.remote")
    g("config", "--unset", "remote.pushDefault")
    assert _default_remote(git, "refs/heads/main") == "origin"


def test_rr23_19_a_failed_checkout_reset_never_claims_success(
        py_repo_before_rebase, tmp_path,
):
    """RR23-19 (fails pre-fix): the --checkout refresh ran
    `git._run(['reset', '--hard', ...])` with _run's default
    check=False and set checked_out_updated = True UNCONDITIONALLY —
    a competing process holding .git/index.lock made the reset fail
    (rc 128) while the summary claimed 'checked-out worktree
    updated', leaving the developer editing the STALE pre-rebase
    tree (probe pre-fix: GitBackend._run under an index.lock
    returns ok=False rc=128, no exception — the site never looked).
    The claim now follows the command; summary()'s existing NOTE
    leg names the manual refresh and the state audit records the
    truth."""
    repo = py_repo_before_rebase["repo"]
    report, _feat_before = _successful_candidate(
        repo, py_repo_before_rebase["merged_block"])
    git(repo, "checkout", "-q", "feat")
    # the report's exact scenario: a competing tool holds the lock
    git_dir = Path(git(repo, "rev-parse", "--absolute-git-dir")
                   .stdout.strip())
    lock = git_dir / "index.lock"
    lock.write_text("")
    try:
        result = promote_candidate(repo, checkout=True, approve=True)
        assert result.promoted, result.summary()   # the CAS itself held
        assert result.checked_out_updated is False  # pre-fix: True
        assert "git reset --hard" in result.summary()  # the NOTE leg
        state = json.loads(Path(result.state_path).read_text())
        assert state["promoted"]["checkout"] is False  # pre-fix: True
    finally:
        lock.unlink(missing_ok=True)
        # leave the tree clean for any later reader of the fixture
        git(repo, "reset", "-q", "--hard")
    # the control: the same flow with the lock gone updates the tree
    report2, _ = _successful_candidate(
        repo, py_repo_before_rebase["merged_block"])
    result2 = promote_candidate(repo, checkout=True, approve=True)
    assert result2.promoted, result2.summary()
    assert result2.checked_out_updated is True
    assert git(repo, "rev-parse", "HEAD").stdout.strip() \
        == report2.candidate_oid


def test_rr23_20_unfetched_target_remote_refuses_with_its_own_reason(
        py_repo_before_rebase, tmp_path,
):
    """RR23-20 (fails pre-fix): publishing to a DIFFERENT remote that
    has no local tracking ref fell through with the SNAPSHOT remote's
    OID as the lease — the RR16-24 comment's own named hazard
    ('compares unrelated histories') — and the probe showed the
    lying surface: publishing to a never-fetched EMPTY remote
    refused with 'the remote moved since the snapshot ... re-run the
    candidate against the new remote tip' (a remote that never had
    the branch, and a 'tip' that does not exist). The lease cannot
    be established safely: refuse naming the target remote, its
    missing tracking ref, and what establishes it."""
    import subprocess as sp

    from capybase.candidate_ref import publish_candidate
    repo, bare = _repo_with_remote(py_repo_before_rebase, tmp_path)
    merged = py_repo_before_rebase["merged_block"]
    report, _feat_before = _successful_candidate(repo, merged)

    # the victim: a second remote, added but NEVER fetched
    fork = tmp_path / "fork.git"
    sp.run(["git", "init", "-q", "--bare", str(fork)], check=True)
    git(repo, "remote", "add", "fork", str(fork))
    result = publish_candidate(repo, remote="fork", approve=True)
    assert not result.published
    assert "target remote 'fork' has no local tracking ref" \
        in result.summary()                       # pre-fix: 'lease push'
    assert "refs/remotes/fork/feat" in result.summary()
    assert "the remote moved" not in result.summary()  # pre-fix: present

    # control: once fork carries the branch and is FETCHED, the
    # re-resolution finds ITS tracking ref and the lease publishes
    # against fork's own history (the RR16-24 leg, unchanged)
    git(repo, "push", "-q", "fork", "feat")
    git(repo, "fetch", "-q", "fork")
    result2 = publish_candidate(repo, remote="fork", approve=True)
    assert result2.published, result2.summary()
    assert _remote_ref_oid(fork) == report.candidate_oid
