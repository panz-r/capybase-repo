"""A global flag keeps its value wherever on the command line it was given.

argparse parses a subcommand into a fresh namespace and copies every value
of it over the parent's — the subparser's own defaults included. A subparser
that re-declares a global flag with a default therefore overwrites the value
parsed before the subcommand: `--repo /some/B clean` ran on `.` (the current
directory) and force-removed the wrong repository's capybase state.
"""

from __future__ import annotations

import pytest

from capybase.cli import build_parser


@pytest.mark.parametrize("command", ["promote", "publish", "clean"])
def test_repo_before_the_subcommand_survives_the_subparser(command, tmp_path):
    args = build_parser().parse_args(["--repo", str(tmp_path), command])
    assert args.repo == str(tmp_path)


@pytest.mark.parametrize("command", ["promote", "publish", "clean"])
def test_repo_after_the_subcommand_is_the_same_flag(command, tmp_path):
    args = build_parser().parse_args([command, "--repo", str(tmp_path)])
    assert args.repo == str(tmp_path)


@pytest.mark.parametrize("command", ["promote", "publish", "clean"])
def test_the_default_stays_the_current_directory(command):
    args = build_parser().parse_args([command])
    assert args.repo == "."


def test_session_before_the_subcommand_survives_the_status_subparser():
    """The status command declares the global --session again so its help
    reads beside the command, and its default overwrote the value parsed
    before the subcommand: a global --session naming a session showed
    the latest one instead."""
    args = build_parser().parse_args(["--session", "foo", "status"])
    assert args.session == "foo"


def test_the_session_flags_agree_after_the_subcommand():
    args = build_parser().parse_args(["status", "--session", "bar"])
    assert args.session == "bar"


def test_an_unnamed_session_stays_unnamed_for_status():
    args = build_parser().parse_args(["status"])
    assert args.session is None
