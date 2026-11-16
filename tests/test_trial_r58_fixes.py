"""TRIAL-R58 fix — IC-SIBLING-CONFLICTS (protobuf-0046's forensics).

A multi-conflict topic (a Piper sync) stops the armed series rebase
with EVERY sibling file marker-laden; the case models only its own
conflict path, and the sibling markers stood into the toolchain
probe — all three texts failed identically on descriptor.pb.cc, a
file whose REAL commits (the merge, both parents, the base) are all
clean: the tree_unbuildable verdict read OUR construction. The fix:
every unmerged path that is NOT the case path gets the MERGE
COMMIT's blob — the human's fix to files outside the case's
conflict, the S30-233 leak doctrine the both_changed overlays
already follow.

The fixture is the class in miniature: upstream and topic BOTH
change case.txt AND sib.txt; the merge resolves both with its own
woven texts; the series rebase must stop with both conflicted and
the materializer must hand the orchestrator a tree where sib.txt
carries the merge's text and case.txt keeps its markers.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace


def _load():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld",
        Path(__file__).resolve().parent.parent
        / "scripts" / "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    return mod


_le = _load()


def _git(repo, *a, **kw):
    kw.setdefault("check", True)
    return subprocess.run(["git", "-C", str(repo), *a],
                          capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, **kw)


def _source(tmp_path, delete_sibling_in_merge=False):
    repo = Path(tempfile.mkdtemp(prefix="r58-sib-src-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")

    def commit(msg):
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)

    (repo / "case.txt").write_text("base\n")
    (repo / "sib.txt").write_text("sib base\n")
    commit("base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    (repo / "case.txt").write_text("upstream version\n")
    (repo / "sib.txt").write_text("sib upstream\n")
    commit("u1")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    (repo / "case.txt").write_text("topic version\n")
    (repo / "sib.txt").write_text("sib topic\n")
    commit("t1")
    # the corpus parent-order convention: merge topic INTO upstream
    _git(repo, "checkout", "-q", "upstream")
    m = _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "merge", "--no-edit", "topic", check=False)
    assert m.returncode != 0  # BOTH files conflict
    (repo / "case.txt").write_text("merged case\n")
    if delete_sibling_in_merge:
        _git(repo, "rm", "-q", "--", "sib.txt")
    else:
        (repo / "sib.txt").write_text("merged sib\n")
        _git(repo, "add", "--", "sib.txt")
    _git(repo, "add", "--", "case.txt")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "merge resolved")
    return repo, _git(repo, "rev-parse", "HEAD").stdout.strip()


def _materialize(tmp_path, source, merge_sha, delete=False):
    from capybase.materialization import materialize_series_context
    target = Path(tempfile.mkdtemp(prefix="r58-sib-tgt-",
                                   dir=str(tmp_path))) / "r"
    result = materialize_series_context(
        source, merge_sha, target,
        conflict_path="case.txt",
        current_text="upstream version\n",
        replayed_text="topic version\n")
    return result, target


def test_sibling_conflicts_resolve_from_the_merge(tmp_path):
    """The gold seat: the rebase stops with BOTH files conflicted;
    the materializer writes the MERGE's sib.txt (no markers), keeps
    case.txt's markers for the orchestrator, and reports the sibling."""
    source, merge_sha = _source(tmp_path)
    result, target = _materialize(tmp_path, source, merge_sha)

    assert result.mode == "series_context", result.reason
    assert result.siblings == ["sib.txt"]
    assert "sibling conflict(s) resolved" in result.reason
    # the sibling carries the MERGE's text — not markers
    assert (target / "sib.txt").read_text() == "merged sib\n"
    # the case path keeps its conflict for the orchestrator
    assert "<<<<<<<" in (target / "case.txt").read_text()
    # the porcelain truth: case UU, the sibling staged-resolved
    st = _git(target, "status", "--porcelain")
    assert "UU case.txt" in st.stdout
    assert "UU sib.txt" not in st.stdout


def test_sibling_deleted_in_the_merge_gets_removed(tmp_path):
    """The merge DELETED the sibling — the human's resolution is its
    absence: the materializer rm's it from the stopped rebase."""
    source, merge_sha = _source(tmp_path, delete_sibling_in_merge=True)
    result, target = _materialize(tmp_path, source, merge_sha)
    assert result.mode == "series_context"
    assert result.siblings == ["-sib.txt"]
    assert not (target / "sib.txt").exists()


def test_diag_carries_the_sibling_list(tmp_path, monkeypatch):
    """The harness's materialization diag carries the sibling list
    (the row's audit trail — protobuf-0046's class was invisible
    before)."""
    monkeypatch.setattr(_le, "_SERIES_MATERIALIZATION", True)
    _le._MATERIALIZATION_DIAG.clear()
    source, merge_sha = _source(tmp_path)
    case = SimpleNamespace(
        id="r58-sib", path="case.txt", language="python",
        base="base\n", current="upstream version\n",
        replayed="topic version\n", expected_resolved="merged case\n",
        marker_original="", dataset="d", merge_sha=merge_sha,
        conflict_path="case.txt")
    repo = Path(tempfile.mkdtemp(prefix="r58-sib-diag-",
                                 dir=str(tmp_path))) / "r"
    _le._materialize_case(case, repo, crate_source=source)
    diag = _le._MATERIALIZATION_DIAG.get("r58-sib", {})
    assert diag.get("mode") == "series_context"
    assert diag.get("siblings") == ["sib.txt"]
