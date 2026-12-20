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
    # inspect drives the same fail-closed git plumbing as its three
    # siblings, so a plumbing failure must get the same clean line.
    (["inspect"], ("capybase.orchestrator", "Orchestrator", "inspect")),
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


@pytest.mark.parametrize("argv, seam", [
    (["promote", "--checkout"],
     ("capybase.candidate_ref", "promote_candidate")),
    (["publish"], ("capybase.candidate_ref", "publish_candidate")),
])
def test_a_git_error_from_promote_or_publish_is_one_clean_line_and_rc_2(
        tmp_path, monkeypatch, capsys, argv, seam):
    """The promote/publish seats do real git plumbing (a worktree
    cleanliness probe, a ref update) and a held index.lock raises
    GitError out of them. The clean sibling wraps the call in the
    house boundary — one line, rc 2 (the refusal code) — because a
    raw traceback exits 1, the code the CLI uses for a refusal; the
    same wrapper belongs on every command that drives git."""
    from capybase import cli
    from capybase.git_backend import GitError

    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")

    def _refuses(*_a, **_k):
        raise GitError("cannot check the worktree: index.lock held")

    import capybase.candidate_ref as cr
    monkeypatch.setattr(cr, seam[1], _refuses)
    rc = cli.main(["--quiet", "--repo", str(repo), *argv])
    assert rc == 2
    err = capsys.readouterr().err
    assert "index.lock held" in err
    assert "Traceback" not in err


@pytest.mark.parametrize("argv, refusal", [
    (["semantic-enforcement", "--rate-bar", "-1", "."],
     "--rate-bar must be a positive finite number"),
    (["semantic-enforcement", "--min-shadowed", "0", "."],
     "--min-shadowed must be a positive integer"),
])
def test_the_enforcement_flag_refusals_use_the_error_prefix(
        capsys, no_provider, argv, refusal):
    """The semantic-enforcement command's two flag refusals printed
    under a prefix of their own; every other refusal the file prints by
    hand carries ``capybase: error:``."""
    from capybase.cli import main

    assert main(argv) == 2
    line = capsys.readouterr().out.strip()
    assert line.startswith("capybase: error: "), line
    assert refusal in line
