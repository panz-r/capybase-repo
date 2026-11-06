"""REVIEW-REPORT-21 Round 33 — Phase 3 group A+B pins: RR33-07
(classify_deletion_stability's unguarded non-finite threshold),
RR33-08 (the subject heuristic's pre-transform guard), RR33-09/14/15
(RF-700: atomic state writes, tolerant sorts, the anchor pair)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace as NS

REPO = Path(__file__).resolve().parent.parent

_BLOCK = ["int gone_fn(void) {", "    return 7;", "}"]
_BLOBS = ["pre\n" + "\n".join(_BLOCK) + "\npost\n",        # present
          "pre\npost\n"]                                    # deleted


def test_rr33_07_stability_classifies_under_a_non_finite_threshold():
    """RR33-07 (fails pre-fix): detect_resurrection sanitizes a
    non-finite min_coverage (RR26-19) but the very next call in the
    chain compares >= min_coverage UNGUARDED — nan fails every
    comparison in IEEE-754, every blob read 'absent', and the
    resurrection guard went blind with no error named. The same
    sanitization (finite-else-default, clamped) now lives here."""
    import math
    from capybase.merge_intent import classify_deletion_stability

    r = classify_deletion_stability(
        _BLOCK, _BLOBS, min_coverage=math.nan)
    assert r == "stable"        # present early, gone at tip, never back
    # pre-fix: nan → every present False → 'absent' (the blindness)
    assert classify_deletion_stability(
        _BLOCK, _BLOBS) == "stable"          # the finite default agrees
    # a finite out-of-domain value clamps (same law as the
    # caller): +5.0 clamps to 1.0 — full membership still matches,
    # partial still misses (the classification unchanged)
    assert classify_deletion_stability(
        _BLOCK, _BLOBS, min_coverage=5.0) == "stable"


def test_rr33_08_an_anonymous_signature_degrades_not_raises():
    """RR33-08 (fails pre-fix): the subject heuristic guarded
    key.name PRE-transform — a truthy raw name like '<anonymous>'
    transforms to an empty list and the chained [-1] raised
    IndexError out of the degrade-to-empty contract, escaping the
    unguarded future-apply probe into the step loop. The twin's
    post-transform guard now lives here."""
    from capybase.history import HistoryQueryService

    h = object.__new__(HistoryQueryService)
    h._git = None                      # diff strategy off → heuristic
    commit = NS(subject="refactor things", body_summary="", oid="o",
                subject_oid="s")
    key = NS(name="(anonymous namespace)::<anonymous>", kind="function",
             start_line=None, end_line=None, path="f.cpp")
    touches, method = h._touches_region(commit, key)
    assert (touches, method) == (False, "none")   # pre-fix: IndexError


def test_rr33_09_state_writes_are_atomic(tmp_path):
    """RR33-09: a plain write_text truncated mid-write leaves a
    session_state.json that EXISTS — defeating the interrupt-salvage
    guard's exists() checks (RR16-24). The write is tmp+replace."""
    from capybase.candidate_ref import _write_state
    p = tmp_path / "cand" / "session_state.json"
    _write_state(p, {"session_id": "s1", "stage": "tested"})
    assert json.loads(p.read_text())["session_id"] == "s1"
    assert not list(tmp_path.rglob("*.tmp"))     # no residue
    src = (REPO / "src/capybase/candidate_ref.py").read_text()
    i = src.index("def _write_state")
    # MOVED-LAW PIN (RR35-38/RF-721): the atomic form rides the ONE
    # shared helper (atomic_write_json — pid-tagged tmp + os.replace
    # + finally-cleanup + allow_nan=False); the inline spelling is
    # gone, the law unchanged.
    assert "atomic_write_json(path, state, indent=2)" \
        in src[i:i + 800]


def test_rr33_14_the_sorts_tolerate_a_vanished_candidate():
    """RR33-14: both state-file scans sorted by p.stat().st_mtime
    OUTSIDE any tolerance — a candidate dir deleted between glob and
    stat raised FileNotFoundError and aborted run_candidate_rebase
    before the worktree exists. _mtime degrades to the oldest."""
    from capybase.candidate_ref import _mtime
    assert _mtime(Path("/nonexistent/xyz/session_state.json")) == 0.0
    live = REPO / "src/capybase/candidate_ref.py"
    assert _mtime(live) > 0.0
    src = (REPO / "src/capybase/candidate_ref.py").read_text()
    assert "key=_mtime, reverse=True" in src    # both scans converted
    assert "p.stat().st_mtime, reverse=True" not in src


def test_rr33_15_a_failed_target_anchor_cleans_the_source():
    """RR33-15 (fails pre-fix): the source-anchor create_ref sat
    BEFORE the cleanup try — a failed target create leaked
    refs/capybase/anchors/<sid>/source forever. Both creates inside
    the try: the raise reaches the teardown and BOTH anchors are
    deleted (best-effort) before the re-raise."""
    from capybase.candidate_ref import (
        ANCHORS_NAMESPACE, GitError, _create_session_odb,
    )
    from capybase.git_backend import GitBackend

    class _FakeGB(GitBackend):
        def __init__(self):  # noqa: D107
            self.calls: list = []

        def create_ref(self, ref, oid):
            self.calls.append(("create", ref))
            if ref.endswith("/target"):
                raise GitError("boom")

        def _run_ok(self, args, what=None):
            self.calls.append(("run", args))
            return ""

    fake = _FakeGB()
    try:
        _create_session_odb(fake, "sess-1", "aaa", "bbb")
        raised = False
    except GitError:
        raised = True
    assert raised
    creates = [c for op, c in fake.calls if op == "create"]
    assert f"{ANCHORS_NAMESPACE}/sess-1/source" in creates
    # the teardown ran for the session's anchors (list + deletes)
    assert any(a[0] == "for-each-ref" for op, a in fake.calls
               if op == "run")
