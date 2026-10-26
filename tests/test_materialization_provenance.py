"""S30-233 — the PROVENANCE pins: the human-fixup surface is measured,
and the series-armed flattened fallback materializes PRE-MERGE states
(the human merge result unreachable by any local ref).

All offline: a synthetic merge repo in tmp_path, the harness's own
``_materialize_conflict`` via importlib, and the audit helper from
scripts/audit_human_fixup_surface.py. No network, no model calls.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def synthetic_merge(tmp_path):
    """base -> (upstream, topic) -> M, where the HUMAN's merge edits
    f_fixup.txt beyond either parent: the exact leak shape."""
    src = tmp_path / "src"
    src.mkdir()
    G = lambda *a: subprocess.run(  # noqa: E731
        ["git", "-C", str(src), *a], capture_output=True, text=True,
        check=True)
    subprocess.run(["git", "-C", str(src), "init", "-q", "-b", "main"],
                   capture_output=True, check=True)
    G("config", "user.email", "t@t")
    G("config", "user.name", "t")

    def commit(msg):
        subprocess.run(["git", "-C", str(src), "add", "-A"], check=True)
        G("commit", "-q", "-m", msg)

    (src / "f_conflict.txt").write_text("base line\n")
    (src / "f_upstream.txt").write_text("upstream base\n")
    (src / "f_topic.txt").write_text("topic base\n")
    (src / "f_fixup.txt").write_text("fixup base\n")
    commit("base")

    G("checkout", "-q", "-b", "upstream")
    (src / "f_upstream.txt").write_text("upstream evolved\n")
    (src / "f_conflict.txt").write_text("current side line\n")
    commit("upstream change")

    G("checkout", "-q", "main")
    G("checkout", "-q", "-b", "topic")
    (src / "f_topic.txt").write_text("topic change\n")
    (src / "f_conflict.txt").write_text("replayed side line\n")
    commit("topic change")

    G("checkout", "-q", "upstream")
    subprocess.run(["git", "-C", str(src), "merge", "--no-commit",
                    "--no-ff", "topic"], capture_output=True)  # conflicts
    # the human resolves the conflict AND fixes another file — the
    # post-merge content the flattened baseline must NOT expose
    (src / "f_conflict.txt").write_text("human resolution\n")
    (src / "f_fixup.txt").write_text("human fixup\n")
    commit("merge M")
    return src


def _case_from(src: Path):
    le = _load("le_prov", _REPO_ROOT / "scripts" / "live_eval_realworld.py")
    show = lambda ref, p: subprocess.run(  # noqa: E731
        ["git", "-C", str(src), "show", f"{ref}:{p}"],
        capture_output=True, text=True, check=True).stdout
    m = subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"],
                       capture_output=True, text=True, check=True).stdout.strip()
    return le, le.Case(
        id="synthetic-0001", path="f_conflict.txt", language="text",
        base=show("main", "f_conflict.txt"),
        current=show("upstream", "f_conflict.txt"),
        replayed=show("topic", "f_conflict.txt"),
        expected_resolved=show("HEAD", "f_conflict.txt"),
        marker_original="", dataset="synthetic",
        conflict_path="f_conflict.txt", merge_sha=m)


def test_fixup_surface_measures_the_human_only_changes(synthetic_merge):
    audit = _load("audit_prov",
                  _REPO_ROOT / "scripts" / "audit_human_fixup_surface.py")
    m = subprocess.run(["git", "-C", str(synthetic_merge), "rev-parse",
                        "HEAD"], capture_output=True, text=True,
                       check=True).stdout.strip()
    _v1, _v2, surface = audit.fixup_surface(
        synthetic_merge, m, "f_conflict.txt")
    assert surface == {"f_fixup.txt"}     # the human's own edit, isolated
    # parent attribution: vs-P1 shows what the TOPIC brought, vs-P2
    # what UPSTREAM brought (each diff is against that parent's tree)
    assert "f_topic.txt" in _v1 and "f_topic.txt" not in _v2
    assert "f_upstream.txt" in _v2 and "f_upstream.txt" not in _v1


def test_default_baseline_carries_the_fixup_pinned_as_today(synthetic_merge,
                                                            tmp_path):
    """The unarmed flattened mode extracts the MERGE tree — the leak,
    pinned byte-for-byte as today's behavior (changing it silently
    would invalidate every recorded baseline)."""
    le, case = _case_from(synthetic_merge)
    dst = tmp_path / "flat_default"
    dst.mkdir()
    le._materialize_conflict(case, dst, crate_source=synthetic_merge)
    assert (dst / "f_fixup.txt").read_text() == "human fixup\n"
    assert le._MATERIALIZATION_DIAG.get(case.id, {}).get("baseline") is None


def test_pre_merge_baseline_excludes_the_human_fixup(synthetic_merge,
                                                     tmp_path):
    """S30-233: the armed fallback's baseline is merge^1 + the topic's
    own other-file changes — the human's post-merge content absent,
    both parents' legitimate changes present, the conflict intact."""
    le, case = _case_from(synthetic_merge)
    dst = tmp_path / "flat_premerge"
    dst.mkdir()
    le._materialize_conflict(case, dst, crate_source=synthetic_merge,
                             pre_merge_baseline=True)
    assert (dst / "f_fixup.txt").read_text() == "fixup base\n"  # NOT human's
    assert (dst / "f_upstream.txt").read_text() == "upstream evolved\n"
    assert (dst / "f_topic.txt").read_text() == "topic change\n"
    conflicted = (dst / "f_conflict.txt").read_text()
    assert "<<<<<<<" in conflicted and "replayed side line" in conflicted
    assert (le._MATERIALIZATION_DIAG[case.id]["baseline"]
            == "pre_merge")


@pytest.fixture()
def synthetic_series_merge(tmp_path):
    """base -> (upstream, topic[TWO commits]) -> M — the topic series
    is MULTI-commit: an INTERMEDIATE commit adds a file the tip never
    touches (the duckdb-0114 shape: parsed_grammar.hpp added mid-topic,
    still present at the tip, absent from the upstream baseline), and
    the TIP carries the conflict-path change."""
    src = tmp_path / "src_series"
    src.mkdir()
    G = lambda *a: subprocess.run(  # noqa: E731
        ["git", "-C", str(src), *a], capture_output=True, text=True,
        check=True)
    subprocess.run(["git", "-C", str(src), "init", "-q", "-b", "main"],
                   capture_output=True, check=True)
    G("config", "user.email", "t@t")
    G("config", "user.name", "t")

    def commit(msg):
        subprocess.run(["git", "-C", str(src), "add", "-A"], check=True)
        G("commit", "-q", "-m", msg)

    (src / "f_conflict.txt").write_text("base line\n")
    (src / "f_upstream.txt").write_text("upstream base\n")
    (src / "f_topic.txt").write_text("topic base\n")
    commit("base")

    G("checkout", "-q", "-b", "upstream")
    (src / "f_upstream.txt").write_text("upstream evolved\n")
    (src / "f_conflict.txt").write_text("current side line\n")
    commit("upstream change")

    G("checkout", "-q", "main")
    G("checkout", "-q", "-b", "topic")
    # the INTERMEDIATE pick: adds a file, never touches the conflict
    # path — invisible to a tip-commit-diff overlay
    (src / "f_intermediate.txt").write_text("intermediate content\n")
    commit("topic intermediate: add f_intermediate")
    # the TIP pick: the case's conflict-path change + one other file
    (src / "f_conflict.txt").write_text("replayed side line\n")
    (src / "f_topic.txt").write_text("topic tip change\n")
    commit("topic tip: the anchored change")

    G("checkout", "-q", "upstream")
    subprocess.run(["git", "-C", str(src), "merge", "--no-commit",
                    "--no-ff", "topic"], capture_output=True)  # conflicts
    (src / "f_conflict.txt").write_text("human resolution\n")
    commit("merge M")
    return src


def test_pre_merge_baseline_carries_intermediate_topic_files(
        synthetic_series_merge, tmp_path):
    """FU-RR45a(b): the armed fallback's overlay is the topic's
    CUMULATIVE changes since the MERGE BASE — the tree a real replay
    stops in at the tip pick (every earlier pick already applied) —
    not the tip commit's diff alone. Files ADDED by intermediate topic
    commits survived nowhere: absent from the upstream baseline,
    absent from the tip diff — duckdb-0114's parsed_grammar.hpp (the
    include matcher.hpp itself needs) made the armed-fallback tree
    UNBUILDABLE, a structural BUILD failure priced to the model.
    Pre-fix: f_intermediate.txt was absent from the materialized
    tree."""
    le, case = _case_from(synthetic_series_merge)
    dst = tmp_path / "flat_series"
    dst.mkdir()
    le._materialize_conflict(case, dst, crate_source=synthetic_series_merge,
                             pre_merge_baseline=True)
    assert (dst / "f_intermediate.txt").read_text() == \
        "intermediate content\n"
    # the tip's own other-file change still carries (no over-rotation
    # the other way)
    assert (dst / "f_topic.txt").read_text() == "topic tip change\n"
    assert (dst / "f_upstream.txt").read_text() == "upstream evolved\n"
    conflicted = (dst / "f_conflict.txt").read_text()
    assert "<<<<<<<" in conflicted and "replayed side line" in conflicted
    assert (le._MATERIALIZATION_DIAG[case.id]["baseline"]
            == "pre_merge")


def test_no_local_ref_reaches_the_merge_commit(synthetic_merge, tmp_path):
    """The exhibit protocol's assertion, pinned: whatever the
    materialized repo contains, no branch reaches the human merge."""
    le, case = _case_from(synthetic_merge)
    render = _load("render_prov",
                   _REPO_ROOT / "scripts" / "render_investigation_requests.py")
    dst = tmp_path / "flat_refcheck"
    dst.mkdir()
    le._materialize_conflict(case, dst, crate_source=synthetic_merge,
                             pre_merge_baseline=True)
    render.assert_no_merge_ref(dst, case.merge_sha)  # must not raise
    # and positively: the merge commit is not even an object here
    # (cat-file -e — rev-parse --verify would accept the bare sha)
    r = subprocess.run(["git", "-C", str(dst), "cat-file", "-e",
                        case.merge_sha], capture_output=True)
    assert r.returncode != 0
