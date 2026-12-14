"""The harness's prepare step reports how it went; it does not read the
tree for a build system.

A build command stands as registered and its exit code decides. The
harness used to look for the build system's own files after prepare — a
build directory for a cmake command, a Makefile for make — and replace
the build command with ``true`` when it did not find them. A build
system is not those files: what the tree builds with is the project's
own business, and whether the command can build the tree is what the
command's exit code says.

A prepare that fails is different: the harness ran it and it did not
succeed, so no build command stands for the case. The case is era-dead
at setup and its session never runs.
"""

from __future__ import annotations

from types import SimpleNamespace

from tests.test_live_eval import _load_harness

_DATASET = "exit-code"


def _case(cid: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=cid, path="main.c", language="c", dataset=_DATASET,
        base="int t = 1;\n", current="int t = 2;\n", replayed="int t = 3;\n",
        merge_sha="")


def test_a_tree_without_a_makefile_keeps_its_make_command(tmp_path, monkeypatch):
    """The prepare step succeeded and left no Makefile; the build command
    is ``make``. The command stands: the case's builds fail and nothing
    resolves — the tree is the project's to configure."""
    h = _load_harness()
    monkeypatch.setattr(
        h, "resolve_c_build",
        lambda repo, dataset, default_prepare: ("true", "make -j1"))
    case = _case("exit-code-0001")
    monkeypatch.setitem(h._DETECTED_BUILD_CMD, case.id, "")
    h._materialize_conflict(case, tmp_path / "r")
    assert not (tmp_path / "r" / "Makefile").exists()
    assert h._DETECTED_BUILD_CMD[case.id] == "make -j1"


def test_a_failed_prepare_leaves_no_build_command(tmp_path, monkeypatch):
    """The prepare step itself failed: nothing can build this tree here,
    so no build command stands for the case."""
    h = _load_harness()
    monkeypatch.setattr(
        h, "resolve_c_build",
        lambda repo, dataset, default_prepare: ("sh -c 'exit 3'", "make -j1"))
    case = _case("exit-code-0002")
    monkeypatch.setitem(h._DETECTED_BUILD_CMD, case.id, "")
    monkeypatch.setitem(h._PREPARE_DIAG, case.id, {})
    h._materialize_conflict(case, tmp_path / "r")
    assert h._DETECTED_BUILD_CMD[case.id] == "true"
