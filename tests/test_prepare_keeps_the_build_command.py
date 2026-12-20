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


def test_the_tree_takes_one_instant_before_its_first_build(tmp_path, monkeypatch):
    """A checkout writes a tree's files one after another and a filesystem
    stamps them in coarse steps, so a committed generated file can carry an
    instant before the file it is generated from. git writes php's
    zend_vm_execute.h before the generator inputs it was produced from;
    where a step boundary falls between them, the build regenerates the
    headers with the host's tools — and the generator of the 8.4 branch run
    by the host's PHP 8.5 stops the tree (php-history-0217, and the four
    cases registered beside it as unbuildable). The tree's content is final
    when the shared tail starts; its timestamps say nothing but the order
    the files were written in. There they all take one instant, before any
    prepare or build, and git's own directory is left alone."""
    import os
    import time
    h = _load_harness()
    monkeypatch.setattr(
        h, "resolve_c_build",
        lambda repo, dataset, default_prepare: ("", "make -j1"))
    repo = tmp_path / "r"
    (repo / "Zend").mkdir(parents=True)
    (repo / ".git").mkdir()
    (repo / "Zend" / "vm_execute.skl").write_text("input\n")
    (repo / "Zend" / "vm_execute.h").write_text("generated from the input\n")
    (repo / ".git" / "index").write_text("")
    step = 0.001
    newest = time.time()
    older = newest - 60 * step          # the checkout's step, sixty times over
    os.utime(repo / "Zend" / "vm_execute.h", (older, older))
    os.utime(repo / ".git" / "index", (older, older))
    case = _case("exit-code-0003")
    h._post_conflict_tail(case, repo, None)
    stamps = {str(p.relative_to(repo)): os.stat(p).st_mtime
              for p in repo.rglob("*") if p.is_file()}
    assert stamps[".git/index"] == older          # git's own state untouched
    one = {v for k, v in stamps.items() if k != ".git/index"}
    assert len(one) == 1, stamps                  # the tree has one instant
    assert one.pop() >= newest
