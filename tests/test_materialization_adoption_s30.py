"""C-0A2 SLICE 2 (S30-79): THE HARNESS ADOPTION SEAM —
`_materialize_case` over both materialization modes. Armed
(CAPYBASE_SERIES_MATERIALIZATION=1) and anchored (merge_sha + a
local clone, not a rust case under dep-relax), the case first
materializes from the REAL ancestry; every refusal falls through
to the legacy flattened builder WITH THE REASON RECORDED in
_MATERIALIZATION_DIAG (the row's `materialization` field) — an
anchored case never silently switches representations. Unarmed:
exactly the legacy behavior (the diag untouched). The post-conflict
tail (vendor/prepare) is ONE shared setup both modes run."""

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
                          capture_output=True, text=True, **kw)


def _clean_series_source(tmp_path):
    """A source whose topic touches the anchored path ONLY at the
    tip (t1 edits an unrelated file) — the shape that materializes
    SERIES_CONTEXT; the merge is made ON topic (the parent-order
    law's fixture convention)."""
    repo = Path(tempfile.mkdtemp(prefix="s30-79-cs-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")

    def commit(path, text, msg):
        (repo / path).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("a.py", "def foo():\n    return 0\n", "base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    commit("a.py", "def foo():\n    return 1\n", "u1")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    commit("other.py", "x = 1\n", "t1")
    commit("a.py", "def foo():\n    return 21\n", "t2")
    m = _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "merge", "--no-edit", "upstream", check=False)
    assert m.returncode != 0
    (repo / "a.py").write_text("def foo():\n    return 3\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "merge resolved")
    return repo, _git(repo, "rev-parse", "HEAD").stdout.strip()


def _intermediate_source(tmp_path):
    """A source whose topic changes the anchored path at t1 AND t2
    — the case-equivalence fallback shape."""
    repo = Path(tempfile.mkdtemp(prefix="s30-79-im-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")

    def commit(text, msg):
        (repo / "a.py").write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("def foo():\n    return 0\n", "base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    commit("def foo():\n    return 1\n", "u1")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    commit("def foo():\n    return 20\n", "t1")
    commit("def foo():\n    return 21\n", "t2")
    m = _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "merge", "--no-edit", "upstream", check=False)
    assert m.returncode != 0
    (repo / "a.py").write_text("def foo():\n    return 3\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "merge resolved")
    return repo, _git(repo, "rev-parse", "HEAD").stdout.strip()


def _case(source_merge_sha, language="python"):
    return SimpleNamespace(
        id="s30-79-case", path="a.py", language=language,
        base="def foo():\n    return 0\n",
        current="def foo():\n    return 1\n",
        replayed="def foo():\n    return 21\n",
        expected_resolved="def foo():\n    return 3\n",
        marker_original="", dataset="d", merge_sha=source_merge_sha,
        conflict_path="a.py")


def _run(case, tmp_path, crate_source):
    repo = Path(tempfile.mkdtemp(prefix="s30-79-tgt-",
                                 dir=str(tmp_path))) / "r"
    _le._materialize_case(case, repo, crate_source=crate_source)
    return repo


def test_unarmed_runs_exactly_the_legacy_behavior(
        tmp_path, monkeypatch):
    monkeypatch.setattr(_le, "_SERIES_MATERIALIZATION", False)
    _le._MATERIALIZATION_DIAG.clear()
    src, merge_sha = _clean_series_source(tmp_path)
    repo = _run(_case(merge_sha), tmp_path, src)
    # the FLATTENED shape: the synthetic refs, the diag untouched
    assert _git(repo, "rev-parse", "main").returncode == 0
    assert _git(repo, "rev-parse", "current").returncode == 0
    assert _git(repo, "rev-parse", "replayed").returncode == 0
    assert "s30-79-case" not in _le._MATERIALIZATION_DIAG
    assert "<<<<<<<" in (repo / "a.py").read_text()


def test_armed_and_anchored_materializes_series_context(
        tmp_path, monkeypatch):
    monkeypatch.setattr(_le, "_SERIES_MATERIALIZATION", True)
    _le._MATERIALIZATION_DIAG.clear()
    tail_calls = []
    monkeypatch.setattr(
        _le, "_post_conflict_tail",
        lambda case, repo, crate_source: tail_calls.append(case.id))
    src, merge_sha = _clean_series_source(tmp_path)
    repo = _run(_case(merge_sha), tmp_path, src)
    # the REAL ancestry: local refs naming the REAL commits (the
    # anchor's topic is the merge's FIRST parent — the merge was
    # made ON topic, so the source's topic BRANCH has advanced to
    # the merge itself; the parent-order law, at the ref level)
    assert _git(repo, "rev-parse", "upstream").stdout.strip() == \
        _git(src, "rev-parse", "upstream").stdout.strip()
    assert _git(repo, "rev-parse", "topic").stdout.strip() == \
        _git(src, "rev-parse", f"{merge_sha}^1").stdout.strip()
    assert (repo / ".git" / "rebase-merge").exists()
    on_disk = (repo / "a.py").read_text()
    assert "<<<<<<<" in on_disk
    assert "return 1" in on_disk and "return 21" in on_disk
    # the mode RECORDED — never silent (the row's field reads this);
    # TRIAL-R58 IC-SIBLING-CONFLICTS added the siblings list (empty
    # here — the fixture's topic conflicts only on the case path)
    assert _le._MATERIALIZATION_DIAG["s30-79-case"] == {
        "mode": "series_context",
        "reason": "materialized from the real ancestry",
        "series_length": 2,
        "siblings": []}
    # the shared tail ran ONCE on the series path
    assert tail_calls == ["s30-79-case"]


def test_armed_but_unreproducible_falls_back_with_reason(
        tmp_path, monkeypatch):
    monkeypatch.setattr(_le, "_SERIES_MATERIALIZATION", True)
    _le._MATERIALIZATION_DIAG.clear()
    tail_calls = []
    monkeypatch.setattr(
        _le, "_post_conflict_tail",
        lambda case, repo, crate_source: tail_calls.append(case.id))
    src, merge_sha = _intermediate_source(tmp_path)
    repo = _run(_case(merge_sha), tmp_path, src)
    # the FLATTENED build ran (the synthetic refs exist) and the
    # REASON is the case-equivalence refusal — explicit, not silent
    assert _git(repo, "rev-parse", "replayed").returncode == 0
    assert "<<<<<<<" in (repo / "a.py").read_text()
    diag = _le._MATERIALIZATION_DIAG["s30-79-case"]
    assert diag["mode"] == "legacy_flattened"
    assert "intermediate series commit changed the anchored path" \
        in diag["reason"]
    # the tail ran ONCE — on the flattened path this time
    assert tail_calls == ["s30-79-case"]


def test_armed_without_a_clone_never_attempts(
        tmp_path, monkeypatch):
    monkeypatch.setattr(_le, "_SERIES_MATERIALIZATION", True)
    _le._MATERIALIZATION_DIAG.clear()
    src, merge_sha = _clean_series_source(tmp_path)
    repo = _run(_case(merge_sha), tmp_path, None)   # no crate_source
    assert _git(repo, "rev-parse", "replayed").returncode == 0
    assert "s30-79-case" not in _le._MATERIALIZATION_DIAG


def test_armed_rust_under_dep_relax_never_attempts(
        tmp_path, monkeypatch):
    """The rust carve-out: the yanked-requirement relax rewrites
    the manifest ACROSS the synthetic history — impossible on the
    real one, so rust cases skip the series attempt while
    dep-relax is armed."""
    monkeypatch.setattr(_le, "_SERIES_MATERIALIZATION", True)
    monkeypatch.setattr(_le, "_DEP_RELAX", True)
    _le._MATERIALIZATION_DIAG.clear()
    src, merge_sha = _clean_series_source(tmp_path)
    repo = _run(_case(merge_sha, language="rust"), tmp_path, src)
    assert _git(repo, "rev-parse", "replayed").returncode == 0
    assert "s30-79-case" not in _le._MATERIALIZATION_DIAG
    # ...and the carve-out is rust-ONLY: python still attempts
    repo2 = _run(_case(merge_sha, language="python"),
                 tmp_path, src)
    assert _le._MATERIALIZATION_DIAG["s30-79-case"]["mode"] == \
        "series_context"
    assert _git(repo2, "rev-parse", "upstream").returncode == 0


def test_armed_post_build_refusal_falls_back_clean(tmp_path,
                                                   monkeypatch):
    """THE S30-79 LIVE-PROBE DEFECT, pinned at the seam it broke:
    a series attempt that refuses AFTER building (the
    touch-and-revert shape: the content gate passes, the rebase
    stops at t1's conflict, the REBASE_HEAD gate refuses) used to
    leave a topic-initialized mid-rebase repo behind — and the
    flattened fallback then died on `checkout main`. With the
    leave-no-trace contract the fallback builds CLEAN."""
    monkeypatch.setattr(_le, "_SERIES_MATERIALIZATION", True)
    _le._MATERIALIZATION_DIAG.clear()
    src = Path(tempfile.mkdtemp(prefix="s30-79-tr-",
                                dir=str(tmp_path)))
    _git(src, "init", "-q", "-b", "main")

    def commit(text, msg):
        (src / "a.py").write_text(text)
        _git(src, "add", "-A")
        _git(src, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("def foo():\n    return 0\n", "base")
    _git(src, "checkout", "-q", "-b", "upstream")
    commit("def foo():\n    return 1\n", "u1")
    _git(src, "checkout", "-q", "main")
    _git(src, "checkout", "-q", "-b", "topic")
    commit("def foo():\n    return 20\n", "t1")
    commit("def foo():\n    return 0\n", "t2 revert")
    commit("def foo():\n    return 21\n", "t3")
    m = _git(src, "-c", "user.email=t@t", "-c", "user.name=t",
             "merge", "--no-edit", "upstream", check=False)
    assert m.returncode != 0
    (src / "a.py").write_text("def foo():\n    return 3\n")
    _git(src, "add", "-A")
    _git(src, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "merge resolved")
    merge_sha = _git(src, "rev-parse", "HEAD").stdout.strip()
    repo = _run(_case(merge_sha), tmp_path, src)
    # the flattened build SUCCEEDED (the synthetic refs + markers —
    # exactly what the probe's 7 broken fallbacks could not do)
    assert _git(repo, "rev-parse", "main").returncode == 0
    assert _git(repo, "rev-parse", "current").returncode == 0
    assert _git(repo, "rev-parse", "replayed").returncode == 0
    assert "<<<<<<<" in (repo / "a.py").read_text()
    diag = _le._MATERIALIZATION_DIAG["s30-79-case"]
    assert diag["mode"] == "legacy_flattened"
    assert "stopped before the topic tip" in diag["reason"]
