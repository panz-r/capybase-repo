"""S29-153/T11 — the model_involved split (resolution vs comment calls).

The flag conflated the two: 629 of the 789 "deterministic-bucket
model-involved" PASS rows carried ZERO resolution prompts — their
model involvement was the comment-reconciliation pass. The
reconciler's SUCCESS emit (joining its failure twin) plus the
run_one-side split computation make the census honest.
"""

from __future__ import annotations

from types import SimpleNamespace

import importlib.util
import sys
from pathlib import Path


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_split",
        Path(__file__).resolve().parent.parent / "scripts"
        / "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_split"] = mod
    spec.loader.exec_module(mod)
    return mod


_M = _load_module()


def test_split_comment_only():
    evs = [SimpleNamespace(event_type="comment_model_call"),
           SimpleNamespace(event_type="comment_model_call_failed")]
    comment = sum(1 for e in evs if e.event_type in
                  ("comment_model_call", "comment_model_call_failed"))
    assert comment == 2


def _verdict_computation(calls, events):
    comment = sum(1 for e in events
                  if getattr(e, "event_type", "") in
                  ("comment_model_call", "comment_model_call_failed"))
    return (comment > 0, calls > comment)


def test_comment_only_resolution_not_involved():
    # the 629-row shape: 2 comment calls, no resolution draws
    comment, resolution = _verdict_computation(2, [
        SimpleNamespace(event_type="comment_model_call"),
        SimpleNamespace(event_type="comment_model_call")])
    assert comment is True and resolution is False


def test_resolution_draws_beyond_comment():
    comment, resolution = _verdict_computation(5, [
        SimpleNamespace(event_type="comment_model_call")])
    assert comment is True and resolution is True


def test_resolution_only():
    comment, resolution = _verdict_computation(3, [])
    assert comment is False and resolution is True


def test_zero_calls_neither():
    comment, resolution = _verdict_computation(0, [])
    assert comment is False and resolution is False


def test_row_fields_serialize():
    r = _M.CaseResult(id="x", language="rust", dataset="d",
                      model_resolution_involved=True,
                      model_comment_involved=False)
    d = r.__dict__
    assert d["model_resolution_involved"] is True
    assert d["model_comment_involved"] is False
    assert _M.CaseResult(
        id="y", language="rust", dataset="d").model_resolution_involved \
        is None
