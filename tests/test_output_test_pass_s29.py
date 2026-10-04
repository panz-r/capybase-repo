"""S29-161c/T14 — the output-test PASS upgrade.

The verdict ladder stopped at WORKING: an output-test pass (the
project's own suite accepting the merge) upgraded to WORKING and
stopped — 3 measured rows carried output_tests=True and read as
failures. Under the relabel, a test-passing WORKING row at sim >= 0.70
reads PASS: the project's verdict outranks the 0.90 jaccard proxy.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_otp",
        Path(__file__).resolve().parent.parent / "scripts"
        / "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_otp"] = mod
    spec.loader.exec_module(mod)
    return mod


_M = _load_module()


def _row(sim, output_tests=True, marker_free=True, compiles=True):
    return _M.CaseResult(
        id="x", language="rust", dataset="sea-orm-history",
        escalated=False, matches_oracle=sim, marker_free=marker_free,
        compiles=compiles, output_tests=output_tests,
        loser_preservation=0.9, winner_preservation=0.9)


def test_test_passing_working_row_reads_pass(monkeypatch):
    monkeypatch.setattr(_M, "_OUTPUT_TEST_PASS", True)
    assert _M._verdict_chain(_row(0.735)) == "PASS"
    assert _M._verdict_chain(_row(0.858)) == "PASS"


def test_flag_explicit_off_stays_working(monkeypatch):
    """S29-161d: the default is ON (the acceptance); the explicit 0
    disables."""
    monkeypatch.setattr(_M, "_OUTPUT_TEST_PASS", False)
    assert _M._verdict_chain(_row(0.735)) == "WORKING"


def test_default_on_reads_pass():
    assert _M._verdict_chain(_row(0.735)) == "PASS"


def test_sub_070_stays_working(monkeypatch):
    """The honesty floor: a degenerate merge that coincidentally passes
    the suite at sim 0.5 is not a PASS."""
    monkeypatch.setattr(_M, "_OUTPUT_TEST_PASS", True)
    assert _M._verdict_chain(_row(0.5)) == "WORKING"


def test_no_output_tests_unaffected(monkeypatch):
    monkeypatch.setattr(_M, "_OUTPUT_TEST_PASS", True)
    r = _row(0.735, output_tests=None)
    assert _M._verdict_chain(r) == "WORKING"
    r2 = _row(0.735, output_tests=False)
    assert _M._verdict_chain(r2) == "WORKING"


def test_high_sim_rows_were_already_pass(monkeypatch):
    """The upgrade only moves the sub-threshold band; rows at sim >=
    0.90 read PASS with the flag off too."""
    monkeypatch.setattr(_M, "_OUTPUT_TEST_PASS", False)
    assert _M._verdict_chain(_row(0.95)) == "PASS"
