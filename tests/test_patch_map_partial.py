"""P17 (the M3 arc): partial transport — the pure layer.

The canonical mixed shape: one file, one change git merged cleanly
(APPLY), one change git stopped on (target_diverged residual). The
reconstruction is pristine T + the APPLY postimage + the resolver's
resolution for the residual — one forward pass, independently
re-verified.
"""

from __future__ import annotations

from pathlib import Path

from capybase.git_backend import GitBackend
from capybase.patch_map.mapper import rescue_bundle
from capybase.patch_map.partial import (
    account,
    construct_partial,
    match_residual_units,
)
from capybase.patch_map.transport import plan_transport

from tests.conftest import git


def _mixed_repo(repo: Path) -> tuple[Path, str, str]:
    """feat edits two distant regions; main rewrites one differently —
    change0 APPLY (clean merge), change1 residual (the stop)."""
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("h1\nx = 1\nmid\ny = 2\ntail\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("h1\nX = 10\nmid\nY = 20\ntail\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat edits both")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("h1\nx = 1\nmid\ny = 99\ntail\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main rewrites y")
    tree = git(repo, "rev-parse", "main").stdout.strip()
    git(repo, "checkout", "-q", "feat")
    return repo, head, tree


def _plan_of(repo: Path, head: str, tree: str):
    g = GitBackend(repo)
    b = rescue_bundle(g, head, tree)
    groups, mpp, tt, _tb = b
    return (plan_transport(groups, mpp, tt, commit=head, target=tree),
            mpp, tt)


def test_account_the_mixed_shape(tmp_path):
    repo, head, tree = _mixed_repo(tmp_path / "m")
    plan, _mpp, _tt = _plan_of(repo, head, tree)
    acc = account(plan)
    assert acc.as_dict() == {"applies": 1, "satisfied": 0,
                             "residuals": 1, "blocking": 0}
    assert acc.eligible


def test_account_pure_residual_is_not_partial(tmp_path):
    """A value-conflict-only plan has no deterministic portion: the
    ordinary fall-through (the resolver's own file is already right)."""
    repo = tmp_path / "v"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("header\nt = 10\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("header\nt = 20\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("header\nt = 30\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main")
    tree = git(repo, "rev-parse", "main").stdout.strip()
    git(repo, "checkout", "-q", "feat")
    plan, _mpp, _tt = _plan_of(repo, head, tree)
    acc = account(plan)
    assert acc.as_dict() == {"applies": 0, "satisfied": 0,
                             "residuals": 1, "blocking": 0}
    assert not acc.eligible


def test_construct_partial_the_mixed_shape(tmp_path):
    """THE reconstruction: pristine T + the APPLY postimage + the
    resolver's resolution — and byte-identical outside the declared
    regions."""
    repo, head, tree = _mixed_repo(tmp_path / "c")
    plan, _mpp, tt = _plan_of(repo, head, tree)
    res_id = next(ch.change_id for fp in plan.files
                  for ch in fp.changes
                  if ch.eligibility.kind.value == "blocked")
    results = construct_partial(
        plan, tt, {res_id: ("y = 42",)})
    assert results is not None
    assert results["f.py"] == "h1\nX = 10\nmid\ny = 42\ntail\n"


def test_construct_declines_missing_resolution(tmp_path):
    repo, head, tree = _mixed_repo(tmp_path / "d")
    plan, _mpp, tt = _plan_of(repo, head, tree)
    assert construct_partial(plan, tt, {}) is None


def test_construct_declines_unknown_target_text(tmp_path):
    repo, head, tree = _mixed_repo(tmp_path / "e")
    plan, _mpp, _tt = _plan_of(repo, head, tree)
    res_id = next(ch.change_id for fp in plan.files
                  for ch in fp.changes
                  if ch.eligibility.kind.value == "blocked")
    assert construct_partial(plan, {}, {res_id: ("y = 42",)}) is None


def test_match_residual_units_exact_and_mismatch():
    from types import SimpleNamespace as NS

    def unit(uid, cur, rep):
        return NS(unit_id=uid,
                  current=NS(text=cur), replayed=NS(text=rep))

    ev = [{"change_id": "f.py:replace:1",
           "current": ["y = 99"], "replayed": ["Y = 20"]}]
    m = match_residual_units(
        ev, [unit("u0", "x = 1\n", "X = 10\n"),
             unit("u1", "y = 99\n", "Y = 20\n")])
    assert m == {"f.py:replace:1": "u1"}
    # granularity mismatch: no unit matches exactly -> decline
    assert match_residual_units(
        ev, [unit("u0", "y = 99\nextra\n", "Y = 20\n")]) is None
    # one unit carrying TWO residual regions -> decline
    ev2 = [{"change_id": "a", "current": ["y = 99"], "replayed": ["Y"]},
           {"change_id": "b", "current": ["y = 99"], "replayed": ["Y"]}]
    assert match_residual_units(
        ev2, [unit("u1", "y = 99\n", "Y\n")]) is None


# ---------------------------------------------------------------------------
# P17b: the orchestrator wiring — end-to-end over the canonical mixed
# shape. The resolver resolves the residual unit; partial transport then
# reconstructs from pristine T and installs; the continue completes.
# ---------------------------------------------------------------------------


def test_partial_transport_installs_end_to_end(tmp_path):
    from capybase.adapters.llm_openai import LLMResponse
    from capybase.candidate_ref import promote_candidate, run_candidate_rebase
    from capybase.config import Config
    from capybase.resolution_engine import ResolutionEngine
    import json

    class ResolvingClient:
        def __init__(self):
            self.calls = 0

        def complete(self, messages, *, model, temperature, max_tokens,
                     json_mode):
            self.calls += 1
            return LLMResponse(text=json.dumps(
                {"resolved_text": "y = 42", "explanation": "m",
                 "self_reported_confidence": 0.9}))

    repo, head, tree = _mixed_repo(tmp_path / "e2e")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    cfg.features.structural_resolution = False
    client = ResolvingClient()
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model, client=client))
    assert report.would_succeed, report.summary()
    from pathlib import Path as P
    journal = P(report.state_path).parent / "session" / "journal.jsonl"
    events = [json.loads(ln) for ln in journal.read_text().splitlines()]
    partial = [e["payload"] for e in events
               if e.get("event_type") == "patch_map_partial"]
    assert partial, "partial transport never fired"
    assert partial[0]["applies"] == 1 and partial[0]["residuals"] == 1
    # the promoted tree carries the CONSTRUCTED content: T + the APPLY
    # postimage + the resolver's resolution
    result = promote_candidate(repo, approve=True)
    assert result.promoted, result.summary()
    text = git(repo, "show", "feat:f.py").stdout
    assert text == "h1\nX = 10\nmid\ny = 42\ntail\n"


def test_kill_switch_disables_partial_transport(tmp_path):
    from capybase.adapters.llm_openai import LLMResponse
    from capybase.candidate_ref import run_candidate_rebase
    from capybase.config import Config
    from capybase.resolution_engine import ResolutionEngine
    import json
    import os

    class ResolvingClient:
        def complete(self, messages, *, model, temperature, max_tokens,
                     json_mode):
            return LLMResponse(text=json.dumps(
                {"resolved_text": "y = 42", "explanation": "m",
                 "self_reported_confidence": 0.9}))

    repo, head, tree = _mixed_repo(tmp_path / "off")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    cfg.features.structural_resolution = False
    os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"] = "0"
    try:
        report = run_candidate_rebase(
            cfg, repo, "main",
            resolution_engine=ResolutionEngine(cfg.model,
                                               client=ResolvingClient()))
    finally:
        del os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"]
    assert report.would_succeed, report.summary()
    from pathlib import Path as P
    journal = P(report.state_path).parent / "session" / "journal.jsonl"
    events = [json.loads(ln) for ln in journal.read_text().splitlines()]
    assert not [e for e in events
                if e.get("event_type") == "patch_map_partial"]
