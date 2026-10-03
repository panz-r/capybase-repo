"""S29-109 — the final-buffer preservation (the flight content gap).

The divergence study could reconstruct the final content of only 13 of
50 sampled rows: the accept-report carries per-unit notes and the
validations store resolved_text on repair-rung fires only, so an
accepted row's scored text was unrecoverable post-hoc. The harness now
writes the buffer into the session's final/ (resolved-<path>) and pins
its sha256 + byte length on the results row.
"""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_preservation",
        Path(__file__).resolve().parent.parent / "scripts"
        / "live_eval_realworld.py",
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_preservation"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    return mod


_M = _load_module()


def _case(**kw):
    base = {
        "id": "duckdb-history-0141", "path": "src/ops.cpp", "language": "cpp",
        "base": "int a;\n", "current": "int a = 1;\n",
        "replayed": "int a = 2;\n", "expected_resolved": "int a = 3;\n",
        "marker_original": "<<<<<<<\n=======\n>>>>>>>\n",
        "dataset": "duckdb-history",
    }
    base.update(kw)
    return _M.Case(**base)


def _orch(tmp_path, final_name="final"):
    root = tmp_path / "session"
    root.mkdir()
    return SimpleNamespace(paths=SimpleNamespace(final=root / final_name))


def test_buffer_written_with_sha(tmp_path):
    case = _case()
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "ops.cpp").write_text("resolved body\n")
    res = _M.CaseResult(id=case.id, language=case.language,
                        dataset=case.dataset)
    orch = _orch(tmp_path)
    content = _M._preserve_final_buffer(orch, case, repo, res)
    assert content == "resolved body\n"
    assert res.resolved_sha256 == hashlib.sha256(
        b"resolved body\n").hexdigest()
    assert res.resolved_bytes == len(b"resolved body\n")
    out = orch.paths.final / "resolved-src__ops.cpp"
    assert out.read_text() == "resolved body\n"


def test_missing_file_leaves_row_unpinned(tmp_path):
    case = _case()
    repo = tmp_path / "repo"
    repo.mkdir()
    res = _M.CaseResult(id=case.id, language=case.language,
                        dataset=case.dataset)
    orch = _orch(tmp_path)
    assert _M._preserve_final_buffer(orch, case, repo, res) == ""
    assert res.resolved_sha256 == "" and res.resolved_bytes == 0
    assert not orch.paths.final.exists()


def test_write_failure_is_advisory(tmp_path):
    class Boom:
        @property
        def final(self):
            raise RuntimeError("no session root")
    case = _case()
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "ops.cpp").write_text("body\n")
    res = _M.CaseResult(id=case.id, language=case.language,
                        dataset=case.dataset)
    res.reason = "escalated: x"
    orch = SimpleNamespace(paths=Boom())
    content = _M._preserve_final_buffer(orch, case, repo, res)
    assert content == "body\n"  # the read survives; the row keeps scoring
    assert res.resolved_sha256  # the pin still lands
    assert "final-buffer write failed" in res.reason


def test_flattened_path_convention(tmp_path):
    case = _case(path="tests/storage/sync_storage.rs", language="rust")
    repo = tmp_path / "repo"
    (repo / "tests" / "storage").mkdir(parents=True)
    (repo / "tests" / "storage" / "sync_storage.rs").write_text("fn m() {}\n")
    res = _M.CaseResult(id=case.id, language=case.language,
                        dataset=case.dataset)
    orch = _orch(tmp_path)
    _M._preserve_final_buffer(orch, case, repo, res)
    assert (orch.paths.final
            / "resolved-tests__storage__sync_storage.rs").exists()


def test_row_serialization_carries_the_pins():
    r = _M.CaseResult(id="x", language="rust", dataset="d",
                      resolved_sha256="ab" * 32, resolved_bytes=17)
    d = r.__dict__
    assert d["resolved_sha256"] == "ab" * 32 and d["resolved_bytes"] == 17


def test_dep_relax_rounds_ride_the_row():
    """S29-122: the resolution rows carry the relax diagnostics (the
    merged table must see which trees the pass rewired)."""
    r = _M.CaseResult(id="x", language="rust", dataset="d",
                      dep_relax_rounds=['ahash="^0.5" -> "*"'])
    assert r.__dict__["dep_relax_rounds"] == ['ahash="^0.5" -> "*"']
    assert _M.CaseResult(
        id="y", language="rust", dataset="d").dep_relax_rounds is None
