"""Tests for ``capybase check`` — the pre-flight confidence command.

``check`` aggregates git-state, calibration-presence, tooling, and an LLM ping
into one "ready to rebase?" report. The LLM ping uses an injectable
``client_factory`` (mirroring ``_run_calibrate``) so these tests are hermetic.

Exit-code contract: 0 when ready (warnings allowed), non-zero on any blocking
failure.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from capybase.adapters.llm_openai import LLMResponse
from capybase.cli import _run_check
from capybase.config import Config

from tests.conftest import git


class Reachable:
    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        return LLMResponse(text="ok")


class Unreachable:
    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        raise ConnectionError("boom")


def _cfg() -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    return cfg


def _init_repo(repo: Path) -> None:
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")


def _resolving_provider(monkeypatch) -> None:
    """A bare config dir resolves no provider — a blocking state now — so
    the ready-path tests patch the run's own resolution chain the same way
    the blocking pins do: one provider that resolves and applies."""
    import types

    resolved = types.SimpleNamespace(
        provider=types.SimpleNamespace(name="env"),
        profile_path="stored/model_profile.json",
    )
    monkeypatch.setattr(
        "capybase.provider_config.resolve_provider", lambda **kw: resolved
    )
    monkeypatch.setattr(
        "capybase.provider_config.apply_to_config", lambda config, r: config
    )


def test_check_ready_when_llm_reachable(repo: Path, monkeypatch):
    _init_repo(repo)
    _resolving_provider(monkeypatch)
    buf = io.StringIO()
    rc = _run_check(_cfg(), repo=str(repo), out=buf, client_factory=lambda mc: Reachable())
    text = buf.getvalue()
    assert rc == 0
    assert "ready to rebase" in text
    # The git-state checks pass.
    assert "[ok  ] git-repo" in text
    assert "[ok  ] on-branch" in text
    assert "[ok  ] llm-reachable" in text


def test_check_blocks_when_llm_unreachable(repo: Path):
    _init_repo(repo)
    buf = io.StringIO()
    rc = _run_check(_cfg(), repo=str(repo), out=buf, client_factory=lambda mc: Unreachable())
    text = buf.getvalue()
    assert rc != 0
    assert "[FAIL ] llm-reachable" in text
    assert "NOT ready to rebase" in text


def test_check_reports_config_source_and_tools(repo: Path, monkeypatch):
    _init_repo(repo)
    _resolving_provider(monkeypatch)
    buf = io.StringIO()
    rc = _run_check(_cfg(), repo=str(repo), out=buf, client_factory=lambda mc: Reachable())
    text = buf.getvalue()
    assert "config source" in text
    assert "tools" in text and "pyright" in text
    assert rc == 0


def test_check_blocks_when_no_calibration_resolves(repo: Path, monkeypatch):
    """A calibration profile is required for resolution runs — `run` refuses to
    start (exit 2) when none resolves. `check` runs the run's own resolution
    chain, so a state it already names as "`run` will refuse" is a blocking
    failure: the verdict is NOT ready and the exit code is 1 (red before the
    fix: the profile line printed the refusal and the command still answered
    ready and exited 0)."""
    from capybase.provider_config import ProviderError

    _init_repo(repo)

    def refuse(**kw):
        raise ProviderError("no calibration profile resolves for this selection")

    monkeypatch.setattr("capybase.provider_config.resolve_provider", refuse)
    buf = io.StringIO()
    rc = _run_check(_cfg(), repo=str(repo), out=buf, client_factory=lambda mc: Reachable())
    text = buf.getvalue()
    assert "no calibration resolves" in text
    assert "`run` will refuse" in text
    assert rc == 1
    assert "NOT ready to rebase" in text


def test_check_blocks_when_profile_fails_to_apply(repo: Path, monkeypatch):
    """A profile that resolves but fails to apply is the same story: `run`
    would refuse, so `check`'s "(present — NOT applied)" line must gate the
    verdict — NOT ready, exit 1."""
    import types

    _init_repo(repo)

    def refuse(config, resolved):
        raise ValueError("profile validation failed: max_tokens must be positive")

    monkeypatch.setattr("capybase.provider_config.apply_to_config", refuse)
    monkeypatch.setattr(
        "capybase.provider_config.resolve_provider",
        lambda **kw: types.SimpleNamespace(
            profile_path="stored/model_profile.json",
            provider=types.SimpleNamespace(name="env"),
        ),
    )
    buf = io.StringIO()
    rc = _run_check(_cfg(), repo=str(repo), out=buf, client_factory=lambda mc: Reachable())
    text = buf.getvalue()
    assert "NOT applied" in text
    assert rc == 1
    assert "NOT ready to rebase" in text


def test_check_warns_on_missing_profile(repo: Path):
    _init_repo(repo)
    cfg = _cfg()
    # Point profile at a path that doesn't exist. RR33-02 moved the
    # law: check reports the RUN's own resolution chain, never
    # config.calibration.model_profile_path (the dead flag's field)
    # — the stale field below is invisible now; with nothing
    # resolving, the honest line is the run's own refusal.
    cfg.calibration.model_profile_path = str(Path(repo) / "nope" / "model_profile.json")
    buf = io.StringIO()
    rc = _run_check(cfg, repo=str(repo), out=buf, client_factory=lambda mc: Reachable())
    text = buf.getvalue()
    assert "no calibration resolves" in text
    assert "`run` will refuse" in text
    # Nothing resolving is a failure `run` refuses to start on, so the
    # verdict is blocking: exit 1 (not a warning).
    assert rc == 1


def test_check_blocks_on_in_progress_operation(repo: Path):
    _init_repo(repo)
    git(repo, "branch", "feat")
    git(repo, "checkout", "-q", "feat")
    # feat changes the SAME line main will change → cherry-pick conflicts.
    (repo / "a.txt").write_text("from feat\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "feat")
    git(repo, "checkout", "-q", "main")
    (repo / "a.txt").write_text("from main\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "main")
    # Cherry-pick feat onto main — conflicts, leaving CHERRY_PICK_HEAD.
    feat = git(repo, "rev-parse", "feat").stdout.strip()
    git(repo, "cherry-pick", feat, check=False)

    buf = io.StringIO()
    rc = _run_check(_cfg(), repo=str(repo), out=buf, client_factory=lambda mc: Reachable())
    text = buf.getvalue()
    assert rc != 0
    assert "cherry-pick" in text
    git(repo, "cherry-pick", "--abort", check=False)


def test_evidence_replay_refuses_missing_path(tmp_path, capsys):
    from capybase.cli import main

    missing = tmp_path / "does-not-exist.jsonl"
    rc = main(["evidence", "replay", str(missing)])
    assert rc == 2
    assert "no journal" in capsys.readouterr().err


def test_provider_list_respects_config_dir(tmp_path, capsys):
    from capybase.cli import main

    pdir = tmp_path / "providers"
    pdir.mkdir()
    (pdir / "demo-prov.json").write_text(
        '{"profile": "p", "llm": {"base_url": "http://127.0.0.1:9999/v1", "model": "m"}}\n'
    )
    rc = main(["--config", str(tmp_path), "provider", "list"])
    assert rc == 0
    assert "demo-prov" in capsys.readouterr().out
