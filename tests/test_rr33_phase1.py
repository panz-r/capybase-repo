"""REVIEW-REPORT-21 Round 33 — Phase 1 pins (the calibration-truth
family, RF-699): RR33-01 (the dead --profile flag), RR33-02 (check
asserting the opposite of the run gate), RR33-06 (the application
report dying in a quiet-muted print), RR33-11 (recovery/shattered
versions untagged)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _install_provider(xdg: Path, *, file_profile="A",
                      also: tuple[str, ...] = ()) -> None:
    from capybase.calibration_profile import ModelProfile
    from capybase.provider_config import profile_path_for
    root = xdg / "capybase"
    (root / "providers").mkdir(parents=True, exist_ok=True)
    for name in (file_profile, *also):
        ModelProfile(model=f"probe-model-{name}",
                     max_tokens=1111).save(profile_path_for(name, root))
    (root / "providers" / "main.json").write_text(json.dumps({
        "profile": file_profile,
        "llm": {"base_url": "http://server-a.example:8086/v1",
                "model": "chat"}}))


def _clean_env(xdg: Path) -> dict:
    env = {k: "" for k in ("CAPYBASE_PROVIDER", "CAPYBASE_PROFILE")}
    env["XDG_CONFIG_HOME"] = str(xdg)
    env["PATH"] = os.environ["PATH"]
    return env


def _drive_cli(repo: Path, env: dict, *flags: str):
    r = subprocess.run(
        [sys.executable, "-m", "capybase.cli", "--repo", str(repo),
         "--provider", "main", *flags, "inspect"],
        env=env, capture_output=True, text=True, cwd=str(REPO))
    js = sorted((repo / ".rebase-agent").rglob("journal*"))
    events = []
    if js:
        _j = max(js, key=lambda p: p.stat().st_mtime)
        for ln in _j.read_text().splitlines():
            ev = json.loads(ln)
            if ev.get("event_type") == "calibration_applied":
                events.append(ev["payload"])
    return r, events


def test_rr33_01_and_06_the_flag_is_live_and_the_report_is_journaled():
    """RR33-01 (fails pre-fix): --profile B under a provider file
    naming A ran under A — the flag was dead on every resolution
    command. RR33-06 (fails pre-fix): the application report existed
    only as a stderr banner (quiet mutes it); the journal now carries
    calibration_applied with path/model/sections/layout — the
    which-calibration-was-in-force law, on the artifact forensics
    actually reads."""
    tmp = Path(tempfile.mkdtemp())
    repo = tmp / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "a.txt").write_text("x\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-q", "-m", "init"], cwd=repo, check=True)
    xdg = tmp / "xdg"
    _install_provider(xdg, file_profile="A", also=("B",))
    env = _clean_env(xdg)

    r, events = _drive_cli(repo, env)
    assert events, "no calibration_applied event in the journal"
    assert events[0]["model"] == "probe-model-A"
    assert events[0]["path"].endswith("model_profile.A.json")
    assert events[0]["provider"] == "main"

    # the flag is LIVE: B (the explicit CLI selection) outranks the
    # provider file's A — the precedence statute, per field
    r, events = _drive_cli(repo, env, "--profile", "B")
    assert events
    assert events[0]["model"] == "probe-model-B"
    assert events[0]["path"].endswith("model_profile.B.json")


def test_rr33_02_check_reports_the_runs_own_chain(
        tmp_path, monkeypatch, real_profile_loader):
    """RR33-02 (fails pre-fix): check read profile presence from
    config.calibration.model_profile_path — the chain the run never
    loads — so a valid provider install printed '(absent — resolution
    still works with built-in defaults)': both halves false (the run
    loads the provider's profile and refuses without one)."""
    from tests.conftest import git
    from capybase.cli import _run_check
    from capybase.config import Config

    repo = tmp_path / "r"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")

    xdg = tmp_path / "xdg"
    _install_provider(xdg)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    for k in ("CAPYBASE_PROVIDER", "CAPYBASE_PROFILE"):
        monkeypatch.delenv(k, raising=False)

    class _Ok:
        def complete(self, *a, **k):
            from capybase.adapters.llm_openai import LLMResponse
            return LLMResponse(text="ok")

    buf = io.StringIO()
    _run_check(Config(), repo=str(repo), out=buf, provider="main",
               client_factory=lambda mc: _Ok())
    text = buf.getvalue()
    assert "loaded by `run` via provider main" in text
    assert "model_profile.A.json" in text
    # the false promise is gone (the config-source line's "<built-in
    # defaults>" is a different, true statement and stays)
    assert "resolution still works with built-in defaults" not in text

    # the refused leg: nothing resolves → the run's own truth
    xdg2 = tmp_path / "xdg-empty"
    xdg2.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg2))
    buf2 = io.StringIO()
    _run_check(Config(), repo=str(repo), out=buf2,
               client_factory=lambda mc: _Ok())
    text2 = buf2.getvalue()
    assert "no calibration resolves" in text2
    assert "`run` will refuse" in text2
    assert "resolution still works with built-in defaults" not in text2


def test_rr33_11_recovery_and_shattered_versions_carry_the_tag():
    """RR33-11 (fails pre-fix): the recovery and shattered draws
    returned bare cegis_recovery.v1 / shattered_repair.v1 while the
    repair/retry branches append active_profile().tag() — a
    calibrated candidate landing on those draws journaled as baseline
    framing, breaking the version tag's attribution contract."""
    from capybase.config import ModelConfig
    from capybase.conflict_model import VerificationFailure
    from capybase.prompt_profile import (
        OutputLayout, PromptProfile, set_active_profile)
    from capybase.resolution_engine import ResolutionEngine

    # a non-default axis makes tag() non-empty (the "#md" class)
    set_active_profile(
        PromptProfile(output_layout=OutputLayout.MARKDOWN_CODE))
    try:
        from tests.test_near_miss_seeding import _ctx, _engine, _unit
        eng = _engine()
        _, pv, _ = eng.build_attempt_prompt(
            _unit(), _ctx(), failures=[
                VerificationFailure(validator="syntax", severity="error",
                                    message="m")],
            pending_recovery=True)
        assert pv.startswith("cegis_recovery.v1#")
        _, pv2, _ = eng.build_attempt_prompt(
            _unit(), _ctx(), failures=[
                VerificationFailure(validator="syntax", severity="error",
                                    message="m")],
            pending_recovery=True, recovery_reduced_context=True)
        assert pv2.startswith("cegis_recovery_rc.v1#")
    finally:
        set_active_profile(None)
    # the wiring: pre-fix the builder had three tag sites (repair/
    # retry and one more); the recovery, shattered, and size-cap
    # returns join them — six in the one builder
    src = (REPO / "src/capybase/resolution_engine.py").read_text()
    i = src.index("def build_attempt_prompt")
    j = src.index("\n    def ", i + 100)
    assert src[i:j].count(
        "prof_tag = active_profile().tag()") == 6
