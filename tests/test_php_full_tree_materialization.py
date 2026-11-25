"""A PHP case's tree is the repository's working view (2026-11-25).

The flattened materialization extracts a case's tree with ``git archive``,
which leaves out whatever the repository's .gitattributes marks
``export-ignore``: that is the distribution view a released package is
built from. symfony marks the PHPUnit bridge, the Contracts tree and its
component bridges that way; guzzle marks its sources and tests. The trees
trials materialized for those families held 6,022 of symfony's 14,293
tracked files and 53 of guzzle's 121, and no suite of theirs could run on
what was left.

A PHP case's tree is now checked out from a temporary index: the working
view a clone of the repository has. Other families keep the archive, which
for each of them holds every tracked file.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

CONFLICT = "src/Service.php"
BRIDGE = "src/Bridge/PhpUnit/bootstrap.php"
TEST = "tests/ServiceTest.php"
TOOL = "bin/tool"


def _fixture_crate(d: Path) -> Path:
    """A mini crate_source whose tree marks a bridge and its tests
    export-ignore, with a merge commit for the case to anchor to."""
    crate = d / "crate"
    crate.mkdir()

    def g(*a):
        subprocess.run(["git", "-C", str(crate), *a], check=True,
                       capture_output=True)

    def commit(msg):
        g("add", "-f", "-A")
        g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m",
          msg)

    g("init", "-q", "-b", "main")
    (crate / ".gitattributes").write_text("/src/Bridge/PhpUnit export-ignore\n"
                                          "/tests export-ignore\n")
    (crate / "composer.json").write_text('{"require": {}}\n')
    (crate / CONFLICT).parent.mkdir(parents=True)
    (crate / CONFLICT).write_text("<?php\n// base\n")
    (crate / BRIDGE).parent.mkdir(parents=True)
    (crate / BRIDGE).write_text("<?php\n// the test bridge\n")
    (crate / TEST).parent.mkdir(parents=True)
    (crate / TEST).write_text("<?php\n// the suite\n")
    (crate / TOOL).parent.mkdir(parents=True)
    (crate / TOOL).write_text("#!/bin/sh\necho tool\n")
    (crate / TOOL).chmod(0o755)
    commit("root")
    g("checkout", "-q", "-b", "topic")
    (crate / CONFLICT).write_text("<?php\n// topic edit\n")
    commit("topic change")
    g("checkout", "-q", "main")
    (crate / CONFLICT).write_text("<?php\n// main edit\n")
    commit("main change")
    g("merge", "-q", "--no-ff", "-X", "ours", "-m", "merge", "topic")
    return crate


def _case(crate: Path, language: str):
    sys.path.insert(0, str(REPO / "scripts"))
    import live_eval_realworld as lev

    merge_sha = subprocess.run(
        ["git", "-C", str(crate), "rev-parse", "HEAD"], check=True,
        capture_output=True, text=True).stdout.strip()
    return lev, lev.Case(
        id=f"fixture-{language}-0001", path=CONFLICT, language=language,
        base="<?php\n// base\n", current="<?php\n// current\n",
        replayed="<?php\n// replayed\n",
        expected_resolved="<?php\n// merged\n", marker_original="<<<<<<<\n",
        dataset="fixture-history", conflict_path=CONFLICT,
        merge_sha=merge_sha)


def _materialize(crate: Path, language: str, repo: Path):
    lev, case = _case(crate, language)
    repo.mkdir()
    lev._materialize_conflict(
        case, repo, crate_source=crate, pre_merge_baseline=False)
    return repo


def test_the_archive_leaves_out_what_the_repository_marks_export_ignore(
        tmp_path):
    """The reason for the change, on the fixture: the archive is the
    distribution view."""
    crate = _fixture_crate(tmp_path)
    names = subprocess.run(
        ["git", "-C", str(crate), "archive", "HEAD"], capture_output=True,
        check=True).stdout
    listed = subprocess.run(["tar", "-tf", "-"], input=names, capture_output=True,
                            check=True).stdout.decode().split("\n")
    tracked = subprocess.run(
        ["git", "-C", str(crate), "ls-tree", "-r", "--name-only", "HEAD"],
        capture_output=True, check=True, text=True).stdout.split()
    assert CONFLICT in listed and BRIDGE not in listed
    assert TEST not in listed
    assert {BRIDGE, TEST} < set(tracked)


def test_a_php_case_gets_the_working_view(tmp_path):
    repo = _materialize(_fixture_crate(tmp_path), "php", tmp_path / "r")
    # what the archive leaves out is there, as the commit has it
    assert (repo / BRIDGE).read_text() == "<?php\n// the test bridge\n"
    assert (repo / TEST).read_text() == "<?php\n// the suite\n"
    assert (repo / "composer.json").is_file()
    # the file mode survives the checkout
    assert (repo / TOOL).stat().st_mode & 0o111
    # and the case itself is as it was: the rebase stopped in conflict
    # at the case's path
    status = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"],
                            capture_output=True, text=True).stdout
    assert any(line.startswith("UU") and line.endswith(CONFLICT)
               for line in status.splitlines()), status
    assert "<<<<<<<" in (repo / CONFLICT).read_text()


def test_every_other_family_keeps_the_archive(tmp_path):
    """For each family that is not PHP the archive holds every tracked
    file, so its extraction does not change."""
    repo = _materialize(_fixture_crate(tmp_path), "c", tmp_path / "r")
    assert not (repo / BRIDGE).exists()
    assert not (repo / TEST).exists()
    assert (repo / "composer.json").is_file()


def test_the_clones_own_index_is_not_touched(tmp_path):
    crate = _fixture_crate(tmp_path)
    # something staged in the clone, as a working clone may have
    (crate / "composer.json").write_text('{"require": {"a": "b"}}\n')
    subprocess.run(["git", "-C", str(crate), "add", "composer.json"],
                   check=True, capture_output=True)
    before = subprocess.run(["git", "-C", str(crate), "status", "--porcelain"],
                            capture_output=True, text=True).stdout
    _materialize(crate, "php", tmp_path / "r")
    after = subprocess.run(["git", "-C", str(crate), "status", "--porcelain"],
                           capture_output=True, text=True).stdout
    assert after == before and before.strip()


def _filtered_clone(d: Path) -> Path:
    """The crate as the fetch script clones a dataset: over the local file
    protocol, with a filter that leaves out every file's contents."""
    crate = _fixture_crate(d)
    bare = d / "remote.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(crate), str(bare)],
                   check=True, capture_output=True)
    for key in ("uploadpack.allowFilter", "uploadpack.allowAnySHA1InWant"):
        subprocess.run(["git", "-C", str(bare), "config", key, "true"],
                       check=True, capture_output=True)
    clone = d / "clone"
    subprocess.run(["git", "clone", "-q", "--filter=blob:none", "--no-checkout",
                    f"file://{bare}", str(clone)], check=True, capture_output=True)
    return clone


def _missing(clone: Path, ref: str) -> int:
    """What the clone lacks of the tree at ``ref``, as git counts it without
    fetching anything."""
    listed = subprocess.run(
        ["git", "-C", str(clone), "rev-list", "--objects", "--missing=print",
         "--no-object-names", f"{ref}^{{tree}}"], capture_output=True,
        check=True).stdout
    return sum(1 for line in listed.splitlines() if line.startswith(b"?"))


def _fetch_processes(trace: Path) -> list[str]:
    """The git processes named fetch that ran under the trace, as command
    lines: the ones a Python call started and the ones git started for a
    missing object."""
    out = []
    for line in trace.read_text().splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        argv = event.get("argv") or []
        if event.get("event") in ("start", "child_start") and "fetch" in argv:
            out.append(" ".join(argv))
    return out


def test_a_filtered_clone_gets_the_whole_tree_in_one_request(
        tmp_path, monkeypatch):
    """The fetch script clones a dataset without any file's contents, and a
    mining run brings in only the files it reads. checkout-index then asked
    the remote for each missing file on its own, about four a second, and a
    tree of a few thousand files took half an hour to write. The tree's
    missing contents are now asked for in one request."""
    clone = _filtered_clone(tmp_path)
    lev, case = _case(clone, "php")
    tracked = subprocess.run(
        ["git", "-C", str(clone), "ls-tree", "-r", "--name-only",
         case.merge_sha], capture_output=True, check=True, text=True
        ).stdout.split()
    # every commit and listing is there, and the contents of no file
    assert _missing(clone, case.merge_sha) == len(tracked)
    trace = tmp_path / "trace.json"
    monkeypatch.setenv("GIT_TRACE2_EVENT", str(trace))
    repo = tmp_path / "r"
    repo.mkdir()
    lev._materialize_conflict(
        case, repo, crate_source=clone, pre_merge_baseline=False)
    for path in tracked:
        assert (repo / path).is_file(), path
    assert (repo / BRIDGE).read_text() == "<?php\n// the test bridge\n"
    assert (repo / TOOL).stat().st_mode & 0o111
    fetches = _fetch_processes(trace)
    # one request, and no other: a fetch per missing object would show here
    assert len(fetches) == 1 and "--stdin" in fetches[0], fetches
    assert _missing(clone, case.merge_sha) == 0


def test_a_tree_the_clone_already_holds_costs_no_request(tmp_path, monkeypatch):
    """The second time a tree is written from the clone, nothing is asked
    of the remote; and a clone that was never filtered lacks nothing."""
    clone = _filtered_clone(tmp_path)
    lev, case = _case(clone, "php")
    tracked = subprocess.run(
        ["git", "-C", str(clone), "ls-tree", "-r", "--name-only",
         case.merge_sha], capture_output=True, check=True, text=True
        ).stdout.split()
    trace = tmp_path / "trace.json"
    monkeypatch.setenv("GIT_TRACE2_EVENT", str(trace))
    assert lev._fetch_tree_blobs(clone, case.merge_sha) == len(tracked)
    assert lev._fetch_tree_blobs(clone, case.merge_sha) == 0
    assert lev._fetch_tree_blobs(tmp_path / "crate", case.merge_sha) == 0
    assert len(_fetch_processes(trace)) == 1, _fetch_processes(trace)
