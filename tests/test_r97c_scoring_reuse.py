"""TRIAL-R97-c pins: the sha-exact scoring-reuse door.

duckdb-0370's law (the R97-b/c commission): the case died mid-
SCORING at sim=0.00 — the scoring rebuild re-judged byte-identical
content the session's own pre-continue gate had already passed
(~444s for the tautology, against a case ceiling it didn't fit).
The door reuses the session's verdict ONLY on fingerprint-exact
evidence; every honest-redo case keeps today's behavior:

- an equal-sha FAILING gate is the lying-build divergence class
  (FU-RR45R-d / the SEATS build-reconcile) — the redo must run and
  arbitrate;
- an EXCUSED session pass carries no clean-build evidence;
- a sub-0.15s pass is the vacuous nothing-to-retry shape
  (S30-156b's own census threshold);
- sha drift (any content change since the gate) rebuilds.
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]
                       / "scripts"))

import live_eval_realworld as L  # noqa: E402


def _gates(*rows):
    return [{"site": "pre_continue_gate", **r} for r in rows]


def test_r97c_exact_sha_pass_reuses():
    builds = _gates(
        {"duration_s": 8.2, "outcome": "fail",
         "worktree_diff_sha": "aaa"},
        {"duration_s": 1003.0, "outcome": "pass",
         "worktree_diff_sha": "bbb"},
    )
    row = L._session_verified_reuse_row(builds, "bbb")
    assert row is not None
    assert row["site"] == "runner_c_build"
    assert row["outcome"] == "pass"
    assert row["reused"] == "session_verified_sha:bbb"
    assert row["worktree_diff_sha"] == "bbb"


def test_r97c_equal_sha_fail_keeps_the_redo():
    """The lying-build class: a fail at the same fingerprint means the
    pass and the fail disagree on identical bytes — the scoring build
    MUST re-run and arbitrate honestly."""
    builds = _gates(
        {"duration_s": 5.0, "outcome": "fail",
         "worktree_diff_sha": "bbb"},
        {"duration_s": 1003.0, "outcome": "pass",
         "worktree_diff_sha": "bbb"},
    )
    assert L._session_verified_reuse_row(builds, "bbb") is None


def test_r97c_sha_drift_rebuilds():
    builds = _gates(
        {"duration_s": 1003.0, "outcome": "pass",
         "worktree_diff_sha": "bbb"},
    )
    assert L._session_verified_reuse_row(builds, "ccc") is None
    assert L._session_verified_reuse_row(builds, None) is None
    assert L._session_verified_reuse_row([], "bbb") is None


def test_r97c_excused_and_vacuous_passes_are_not_evidence():
    builds = _gates(
        {"duration_s": 1003.0, "outcome": "pass", "excused": "sibling_only",
         "worktree_diff_sha": "bbb"},
        {"duration_s": 0.1, "outcome": "pass",
         "worktree_diff_sha": "ccc"},
    )
    assert L._session_verified_reuse_row(builds, "bbb") is None
    assert L._session_verified_reuse_row(builds, "ccc") is None
    # a None duration (pre-FU-RR45R-d rows) is not the vacuous shape
    ok = _gates({"duration_s": None, "outcome": "pass",
                 "worktree_diff_sha": "ddd"})
    assert L._session_verified_reuse_row(ok, "ddd") is not None


def test_r97c_the_last_gate_at_the_sha_governs():
    """A pass then a fail at the same sha (the session's later gate
    re-judged and rejected) — the redo runs."""
    builds = _gates(
        {"duration_s": 1003.0, "outcome": "pass",
         "worktree_diff_sha": "bbb"},
        {"duration_s": 5.0, "outcome": "fail",
         "worktree_diff_sha": "bbb"},
    )
    assert L._session_verified_reuse_row(builds, "bbb") is None


_SRC = (Path(__file__).resolve().parent.parent / "scripts"
        / "live_eval_realworld.py").read_text(encoding="utf-8")


def test_r97c_wiring_the_door_precedes_the_redo():
    """RR40-06's shape: the scoring block consults the reuse door
    BEFORE `_timed_harness_build` — and only the else-arm runs the
    honest redo."""
    i_door = _SRC.index("_session_verified_reuse_row(")
    i_door_call = _SRC.index("_session_verified_reuse_row(",
                             i_door + 10)  # the call site, past the def
    i_redo = _SRC.index('"runner_c_build", _c_builds, repo, case)')
    assert i_door_call < i_redo
    block = _SRC[i_door_call:i_redo]
    assert "c_builds_result = True" in block
