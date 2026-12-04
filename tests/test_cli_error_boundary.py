"""Two error classes that escaped the CLI as tracebacks.

The CLI's contract for a failure it can name is one line,
``capybase: error: ...``, and exit 2. A GitError raised by a run - a
dirty worktree without --autostash, a refused preflight - left main as a
traceback, and the process exited 1, which is also the escalation code;
the orchestrator's rebase docstring promises the CLI reports it cleanly.
A capybase.toml that does not parse escaped the same way on every
command, since every command loads the config.

Like the other CLI tests, these call the real ``cli.main``.
"""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from tests.conftest import git


@pytest.fixture
def no_provider(monkeypatch):
    """A resolution run refuses to start without a provider; these tests
    are about the error boundary after that gate."""
    from capybase import provider_config as pc
    monkeypatch.setattr(pc, "resolve_provider", lambda **kw: NS())
    monkeypatch.setattr(pc, "apply_to_config", lambda cfg, r: (cfg, None, {}))
    monkeypatch.setattr(pc, "calibration_applied_payload",
                        lambda report, provider=None: {})


@pytest.mark.parametrize("argv, seam", [
    (["run"], ("capybase.orchestrator", "Orchestrator", "run")),
    (["manual"], ("capybase.orchestrator", "Orchestrator", "manual")),
    (["rebase", "HEAD"],
     ("capybase.candidate_ref", None, "run_candidate_rebase")),
])
def test_a_git_error_from_the_run_is_one_clean_line_and_rc_2(
        tmp_path, monkeypatch, capsys, no_provider, argv, seam):
    from capybase import cli
    from capybase.git_backend import GitError

    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")

    def _refuses(*_a, **_k):
        raise GitError("cannot rebase: you have unstaged changes")

    import importlib
    mod = importlib.import_module(seam[0])
    holder = getattr(mod, seam[1]) if seam[1] else mod
    monkeypatch.setattr(holder, seam[2], _refuses)
    # --repo and --quiet are top-level options, before the command; quiet
    # spares the calibration banner, which prints the report's fields
    rc = cli.main(["--quiet", "--repo", str(repo), *argv])
    assert rc == 2
    err = capsys.readouterr().err
    assert "capybase: error: cannot rebase: you have unstaged changes" in err
    assert "Traceback" not in err


def test_a_toml_that_does_not_parse_is_one_clean_line_and_rc_2(
        tmp_path, monkeypatch, capsys):
    from capybase import cli

    (tmp_path / "capybase.toml").write_text(
        '[structural\ndiff_algorithm = "histogram"\n')   # no closing bracket
    monkeypatch.chdir(tmp_path)
    rc = cli.main(["provider", "list"])
    assert rc == 2
    err = capsys.readouterr().err
    assert "capybase: error: invalid capybase config" in err
    assert "Traceback" not in err
