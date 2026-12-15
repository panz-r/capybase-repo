"""The submodule fetch fan-out defaults to ONE worker — serial heavy work.

``populate``/``populate_rounds`` run the cache fetches (real
``git fetch`` processes against the network) through a
ThreadPoolExecutor whose width was six by default. The project's law
for heavy work is serial — one build job, one test worker, bounded
memory, deterministic attribution — so the default is one; an explicit
``jobs`` still widens the pool.
"""

from __future__ import annotations

import inspect
import os
import subprocess
from pathlib import Path

from capybase import submodule_content as sc

ENV = {**os.environ,
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
       "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def _git(cwd, *args, check=True):
    return subprocess.run(
        ["git", "-C", str(cwd), "-c", "init.defaultBranch=main", *args],
        capture_output=True, text=True, check=check, env=ENV)


class _PoolSpy:
    """Stands in for the module's ThreadPoolExecutor: records the
    max_workers it was built with and runs the mapped work serially."""

    workers = None

    def __init__(self, max_workers=None):
        _PoolSpy.workers = max_workers

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def map(self, fn, iterable):
        return [fn(item) for item in iterable]


def _repo(tmp_path: Path, n: int):
    """A superproject and n declared links on ABSENT paths: the plan
    passes the target refusal, and the fetch leg is spied out."""
    repo = tmp_path / "super"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "f.txt").write_text("one\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "c1")
    links = [sc.Gitlink(f"ext/lib{i}", "0" * 40, str(tmp_path / "bare"))
             for i in range(n)]
    return repo, links


def test_fetch_fanout_defaults_to_one_worker(tmp_path, monkeypatch):
    """Red pre-fix: the default was 6 — up to six concurrent ``git
    fetch`` processes per round. The default is one."""
    repo, links = _repo(tmp_path, 6)
    monkeypatch.setattr(sc, "ensure_commit",
                        lambda *a, **k: (None, "spied"))
    monkeypatch.setattr(sc, "ThreadPoolExecutor", _PoolSpy)
    res = sc.populate(repo, links, cache_dir=tmp_path / "cache",
                      allow_local_urls=True)
    assert _PoolSpy.workers == 1
    assert [p for p, _w in res.declined] == [lk.path for lk in links]


def test_explicit_jobs_still_reaches_the_executor(tmp_path, monkeypatch):
    """Guard (green both sides): the fan-out honours an explicit jobs
    value — the cap stays max(1, min(jobs, len(plan)))."""
    repo, links = _repo(tmp_path, 6)
    monkeypatch.setattr(sc, "ensure_commit",
                        lambda *a, **k: (None, "spied"))
    monkeypatch.setattr(sc, "ThreadPoolExecutor", _PoolSpy)
    sc.populate(repo, links, cache_dir=tmp_path / "cache",
                allow_local_urls=True, jobs=3)
    assert _PoolSpy.workers == 3


def test_populate_and_populate_rounds_default_jobs_to_one():
    """Both entry points default to one: the rounds entry passes its
    own default down to populate's call."""
    assert inspect.signature(sc.populate).parameters["jobs"].default == 1
    assert (inspect.signature(sc.populate_rounds)
            .parameters["jobs"].default == 1)
