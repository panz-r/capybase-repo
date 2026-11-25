"""The session's build gate gets a build's budget (2026-11-25).

For the C and C++ families the session's gate is a build — the tree's own
build command — and it ran under the product's default test budget of 300
seconds, sized for a test command that answers in seconds. A whole-tree
build was killed mid-build at that cap: php-src's cold build takes 455
seconds at one build job, and ten recorded sessions of php-src and duckdb
cases show the gate killed at exactly 300 seconds. The scoring build of the
same command has no cap of its own, so it finished there, and the session's
resolution was judged on a gate that had merely run out of time.

The product's default is not at fault and does not change: a test command
keeps its 300 seconds. The trial program gives a build gate a build's budget.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

REPO = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_M = _load("live_eval_realworld_build_gate", "scripts/live_eval_realworld.py")

DEFAULT = _M._BUILD_GATE_TIMEOUT_DEFAULT_S


@pytest.fixture
def config_for(monkeypatch):
    """The harness's session config for a synthetic case; no provider is
    resolved for it (the endpoint is not what is under test)."""
    monkeypatch.setattr(_M, "_require_provider", lambda: NS())
    monkeypatch.setattr(_M, "apply_to_config", lambda c, p: (c, None, {}))

    def build(language, path, dataset="php-history"):
        case = _M.Case(id="synth-0001", path=path, language=language,
                       dataset=dataset, base="", current="", replayed="",
                       expected_resolved="", marker_original="a\n")
        return _M._config_for(case, has_crate=False)

    return build


# ---------------------------------------------------------------------------
# the law
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("language, path", [
    ("c", "main/main.c"), ("cpp", "Zend/zend.h"), ("c++", "ext/synth/s.php")])
def test_a_build_gate_gets_the_build_budget(config_for, language, path):
    cfg = config_for(language, path)
    assert cfg.tests.timeout_seconds == _M.BUILD_GATE_TIMEOUT_S == DEFAULT
    assert cfg.tests.final == cfg.tests.pre_continue


def test_the_budget_holds_the_builds_on_record():
    # php-src's pristine tree at one build job, measured 2026-11-25
    php_cold_s = 455
    # the longest scoring build of these commands that has passed on record
    longest_pass_s = 993
    assert DEFAULT > 2 * php_cold_s
    assert DEFAULT > longest_pass_s


def test_a_test_command_keeps_the_products_budget(config_for):
    from capybase.config import Config

    default = Config().tests.timeout_seconds
    assert default == 300
    # a Python gate is a compile check and a Rust gate is no build at all:
    # neither is a whole-tree build, and neither changes
    assert config_for("python", "src/a.py").tests.timeout_seconds == default
    assert config_for("rust", "src/lib.rs").tests.timeout_seconds == default


def test_the_budget_reaches_the_runner_that_runs_the_gate(config_for,
                                                          tmp_path):
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator

    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)],
                   check=True)
    cfg = config_for("c", "main/main.c")
    cfg.model.model = "fake"
    gate = Orchestrator(cfg, repo=str(tmp_path)).tests
    assert gate.timeout == DEFAULT
    # control: a config that names no budget keeps the product's
    plain = Config()
    plain.model.model = "fake"
    assert Orchestrator(plain, repo=str(tmp_path)).tests.timeout == 300


# ---------------------------------------------------------------------------
# the override
# ---------------------------------------------------------------------------

def test_the_budget_reads_its_override():
    assert _M._parse_build_gate_timeout("2400") == 2400
    assert _M._parse_build_gate_timeout(" 900 ") == 900
    # a missing, zero, negative or unparseable value reads as the default:
    # a non-positive budget would time out every valid build at once
    for raw in ("", "0", "-5", "soon"):
        assert _M._parse_build_gate_timeout(raw) == DEFAULT


def test_a_typo_in_the_override_is_said(capsys):
    assert _M._parse_build_gate_timeout("soon") == DEFAULT
    assert "CAPYBASE_BUILD_GATE_TIMEOUT='soon'" in capsys.readouterr().out
    _M._parse_build_gate_timeout("")
    assert capsys.readouterr().out == ""   # an unset override is silent


def test_the_override_name_is_one_the_launch_gate_knows():
    # the program refuses an unknown CAPYBASE_* variable at launch
    assert "CAPYBASE_BUILD_GATE_TIMEOUT" in _M._known_env_names()
