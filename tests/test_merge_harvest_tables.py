"""S29-141 — tests for scripts/merge_harvest_tables.py.

The correction-layer tool's logic pinned: later layers win by id,
verdict CHANGES are counted (not raw replacements), identical re-runs
are counted separately, and the denominator excludes SAFE_SKIP by
terminal reason (the S29-131 fix).
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


def _load_tool():
    spec = importlib.util.spec_from_file_location(
        "merge_harvest_tables",
        Path(__file__).resolve().parent.parent
        / "scripts" / "merge_harvest_tables.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["merge_harvest_tables"] = mod
    spec.loader.exec_module(mod)
    return mod


_M = _load_tool()


def _row(rid, verdict, term=None):
    return {"id": rid, "verdict": verdict, "terminal_reason": term or ""}


def test_identical_reruns_counted_separately_from_changes(tmp_path, capfd,
                                                          monkeypatch):
    base = [_row("a", "ESCALATE_TOOLCHAIN"), _row("b", "PASS")]
    layer = [_row("a", "ESCALATE_TOOLCHAIN"), _row("b", "PASS")]  # identical
    bf = tmp_path / "base.json"
    lf = tmp_path / "layer.json"
    bf.write_text(json.dumps(base))
    lf.write_text(json.dumps(layer))
    out = tmp_path / "merged.json"
    monkeypatch.setattr(sys, "argv", ["merge", "--base", str(bf),
                                      "--layer", str(lf), "--out", str(out)])
    _M.main()
    merged = json.loads(out.read_text())
    assert [r["id"] for r in merged] == ["a", "b"]
    assert "identical re-runs: 2" in capfd.readouterr().out


def test_later_layers_win_by_id(tmp_path, capfd):
    base = [_row("a", "ESCALATE_TOOLCHAIN")]
    l1 = [_row("a", "ESCALATE")]
    l2 = [_row("a", "PASS")]
    bf = tmp_path / "base.json"
    bf.write_text(json.dumps(base))
    l1f = tmp_path / "l1.json"
    l1f.write_text(json.dumps(l1))
    l2f = tmp_path / "l2.json"
    l2f.write_text(json.dumps(l2))
    out = tmp_path / "merged.json"
    sys.argv = ["merge", "--base", str(bf), "--layer", str(l1f),
                "--layer", str(l2f), "--out", str(out)]
    _M.main()
    merged = json.loads(out.read_text())
    assert merged[0]["verdict"] == "PASS"  # the LAST layer wins


def test_denominator_excludes_safe_skip_by_terminal_reason(tmp_path,
                                                           capfd):
    rows = [
        _row("a", "PASS"),
        _row("b", "ESCALATE"),
        # SAFE_SKIP is a terminal_reason; the verdict reads ESCALATE
        _row("c", "ESCALATE", term="SAFE_SKIP"),
    ]
    bf = tmp_path / "base.json"
    bf.write_text(json.dumps(rows))
    out = tmp_path / "merged.json"
    sys.argv = ["merge", "--base", str(bf), "--out", str(out)]
    _M.main()
    captured = capfd.readouterr().out
    # RR45-04 (RF-917): the exclusion names itself by terminal reason
    assert "infra rows excluded from the denominator: SAFE_SKIP=1"         in captured
    assert "real-conflict PASS: 1/2" in captured


def test_verdict_changes_reported_not_replacements(tmp_path, capfd):
    base = [_row("a", "ESCALATE_TOOLCHAIN"), _row("b", "PASS")]
    layer = [_row("a", "PASS"), _row("b", "PASS")]  # a changed, b identical
    bf = tmp_path / "base.json"
    bf.write_text(json.dumps(base))
    lf = tmp_path / "layer.json"
    lf.write_text(json.dumps(layer))
    out = tmp_path / "merged.json"
    sys.argv = ["merge", "--base", str(bf), "--layer", str(lf),
                "--out", str(out)]
    _M.main()
    captured = capfd.readouterr().out
    assert "ESCALATE_TOOLCHAIN->PASS" in captured
    assert "identical re-runs: 1" in captured
