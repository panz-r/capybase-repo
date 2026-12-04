"""--color and --log-prompts reach the orchestrator of every rebase mode.

The in-place constructor got both flags. The two modes that build their
own orchestrator, the candidate mode (the default) and the --dry-run
rehearsal, did not: on the default path each flag silently did nothing.
"""

from __future__ import annotations

import importlib
import json

import pytest

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import run_candidate_rebase
from capybase.config import Config
from capybase.dryrun import rehearse_rebase
from capybase.resolution_engine import ResolutionEngine

LOGS = "/var/tmp/prompts-under-review"


class _Cycling:
    def __init__(self, reply: str):
        self.reply = reply

    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        return LLMResponse(text=self.reply)


def _config() -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False   # the model decides
    return cfg


def _engine(merged_block: str) -> ResolutionEngine:
    return ResolutionEngine(_config().model, client=_Cycling(json.dumps(
        {"resolved_text": merged_block, "explanation": "merge",
         "self_reported_confidence": 0.8})))


def _recording(monkeypatch, module_name: str) -> list:
    """Every constructor's keyword arguments, as the module's Orchestrator
    is asked for them."""
    module = importlib.import_module(module_name)
    seen: list = []

    class _Record(module.Orchestrator):
        def __init__(self, config, **kwargs):
            seen.append(kwargs)
            super().__init__(config, **kwargs)

    monkeypatch.setattr(module, "Orchestrator", _Record)
    return seen


@pytest.mark.parametrize("module_name, entry", [
    ("capybase.candidate_ref", run_candidate_rebase),
    ("capybase.dryrun", rehearse_rebase),
])
def test_the_sessions_constructor_gets_both_flags(py_repo_before_rebase,
                                                  monkeypatch, module_name,
                                                  entry):
    repo = py_repo_before_rebase["repo"]
    seen = _recording(monkeypatch, module_name)
    entry(_config(), repo, "main",
          resolution_engine=_engine(py_repo_before_rebase["merged_block"]),
          color=True, log_prompts_dir=LOGS)
    (kwargs,) = seen
    assert kwargs["color"] is True
    assert kwargs["log_prompts_dir"] == LOGS


def test_the_dispatcher_hands_both_flags_to_each_mode(
        py_repo_before_rebase, monkeypatch, tmp_path):
    """The CLI's own seam: the rebase command resolves --color once and
    gives each mode's entry the colour and the prompt-log directory."""
    import capybase.candidate_ref as cref
    import capybase.dryrun as dry
    import capybase.provider_config as pcfg
    from capybase import cli
    from capybase.calibration_profile import ModelProfile
    from capybase.provider_config import ProviderConfig, ResolvedProvider

    repo = py_repo_before_rebase["repo"]
    seen: dict = {}

    class _Report:
        would_succeed = True

        def summary(self):
            return "candidate"

        def summary_history(self):
            return "rehearsal"

    def _note(mode):
        def _entry(*_a, **kwargs):
            seen[mode] = kwargs
            return _Report()
        return _entry

    monkeypatch.setattr(cref, "run_candidate_rebase", _note("candidate"))
    monkeypatch.setattr(dry, "rehearse_rebase", _note("rehearsal"))
    # the calibration gate: a synthetic resolved provider, in memory
    monkeypatch.setattr(
        pcfg, "resolve_provider", lambda **k: ResolvedProvider(
            provider=ProviderConfig(
                name="t", profile="synthetic", base_url="http://x",
                model="fake-model", api_key="k"),
            profile=ModelProfile(model="fake-model"), profile_path="synthetic"))
    cfg_dir = tmp_path / "cfgdir"
    cfg_dir.mkdir()
    (cfg_dir / "capybase.toml").write_text("")
    logs = str(tmp_path / "prompts")
    # --log-prompts is the command's own option; --color is the rebase's
    front = ["--config", str(cfg_dir), "--repo", str(repo),
             "--log-prompts", logs, "rebase", "--color"]
    assert cli.main([*front, "main"]) == 0
    assert cli.main([*front, "--dry-run", "main"]) == 0
    for mode in ("candidate", "rehearsal"):
        assert seen[mode]["color"] is True, mode
        assert seen[mode]["log_prompts_dir"] == logs, mode
