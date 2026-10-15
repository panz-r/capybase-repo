"""C-0A1 (S30-77): THE FLATTENED-MATERIALIZATION BASELINE
CHARACTERIZATION — prove, on the REAL _materialize_conflict, that
today's per-case shape CANNOT REWIND, hence the M13 recovery loop
structurally dead-ends on it and C-0A2 (ancestry-preserving
materialization) is required. THE FACTS pinned: the topic replay
series is exactly ONE synthetic commit; the recovery walk from
that single item's escalation finds NO eligible origins (nothing
earlier exists); the synthetic commits are single-file snapshots
(no intermediate topic work); the upstream side is one synthetic
commit (no step boundaries to rewind to); and the M13 plan over
the case reads the one-item series the recovery machinery cannot
use."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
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

BASE = "def foo():\n    return 1\n"
CUR = "def foo():\n    return 2\n"
REP = "def foo():\n    return 3\n"


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a],
                          capture_output=True, text=True, check=False)


def _materialized(tmp_path):
    case = SimpleNamespace(
        id="c0a1-char", path="a.py", language="python",
        base=BASE, current=CUR, replayed=REP, merge_sha="")
    repo = tmp_path / "r"
    _le._materialize_conflict(case, repo)
    return repo


def test_the_topic_series_is_one_synthetic_commit(tmp_path):
    repo = _materialized(tmp_path)
    # the rebase is IN PROGRESS at the conflict; the replayed
    # branch still names the synthetic topic commit
    base = _git(repo, "rev-parse", "replayed^").stdout.strip()
    replayed = _git(repo, "rev-parse", "replayed").stdout.strip()
    rev_list = _git(repo, "rev-list", "--reverse",
                    f"{base}..{replayed}").stdout.split()
    assert len(rev_list) == 1, rev_list   # ONE commit — the whole
    #                                      # "series"


def test_the_recovery_walk_finds_no_origins(tmp_path):
    """THE CANNOT-REWIND PROOF: the M13 machinery over the
    materialized case — the one-item series, the walk from its
    escalation position finds NOTHING (no earlier commit exists);
    the recovery loop structurally dead-ends."""
    from capybase.backtrack import eligible_suffix
    from capybase.series_plan import build_series_plan
    repo = _materialized(tmp_path)
    base = _git(repo, "rev-parse", "replayed^").stdout.strip()
    replayed = _git(repo, "rev-parse", "replayed").stdout.strip()
    plan = build_series_plan(repo, base, replayed)
    assert len(plan.commits) == 1
    assert plan.replay_order_status == "OK"
    # the escalation IS the series' only item: the walk backward
    # from it collects nothing — no origin, no suffix, no recovery
    suffix, stopped_by = eligible_suffix(plan, 0)
    assert suffix == ()
    assert stopped_by == "exhausted"


def test_the_synthetic_commits_are_single_file_snapshots(tmp_path):
    """The flattened shape: EVERY synthetic commit (base, current,
    replayed) touches ONLY the conflict file — no intermediate
    topic work exists to rewind to."""
    repo = _materialized(tmp_path)
    for ref in ("main", "current", "replayed"):
        sha = _git(repo, "rev-parse", ref).stdout.strip()
        files = _git(repo, "show", "--name-only", "--format=",
                     sha).stdout.split()
        assert files == ["a.py"], (ref, files)


def test_the_upstream_side_is_one_synthetic_commit(tmp_path):
    """The upstream 'series' is a single synthetic commit — no
    step boundaries on the onto-side either."""
    repo = _materialized(tmp_path)
    main = _git(repo, "rev-parse", "main").stdout.strip()
    current = _git(repo, "rev-parse", "current").stdout.strip()
    onto = _git(repo, "rev-list", "--reverse",
                f"{main}..{current}").stdout.split()
    assert len(onto) == 1


def test_the_conflict_is_real_and_the_shape_registered(tmp_path):
    """The materialization DOES produce the working-tree conflict
    (the shape works for its purpose) — the characterization is
    about what it CANNOT do, not that it is broken: the rebase IN
    PROGRESS (the .git/rebase-merge state) and the markers ON DISK
    (asserted directly, not via a generic dirty-status check)."""
    repo = _materialized(tmp_path)
    assert (repo / ".git" / "rebase-merge").exists()
    on_disk = (repo / "a.py").read_text()
    assert "<<<<<<<" in on_disk and ">>>>>>>" in on_disk
    head = _git(repo, "rev-parse", "--verify", "HEAD")
    assert head.returncode == 0   # the S30-63b --verify discipline
