"""Round 42 (REVIEW-REPORT-30) pins — base report findings RR42-01..18.

Each pin was driven red against the pre-fix code before its fix landed.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.drift import DriftMonitor
from capybase.orchestrator import Orchestrator
from capybase.provenance import PROVENANCE_VALUES


# ---------------------------------------------------------------------------
# RR42-01 — the drift gate's fall-through is the least-trusted class
# ---------------------------------------------------------------------------

def _step(*provenances, superseded=()):
    outs = []
    for i, p in enumerate(provenances):
        outs.append(SimpleNamespace(
            accepted=SimpleNamespace(provenance=p),
            superseded=i in superseded))
    return SimpleNamespace(outcomes=outs)


def _mech(*provenances):
    return Orchestrator._step_mechanism(None, _step(*provenances))


def test_rr42_01_manual_and_mechanical_stamps_are_unknown_not_deterministic():
    # Pre-fix every provenance outside the closed sets fell through to
    # "deterministic" — the one class whose regressions feed pre_existing.
    for p in ("manual", "patch_map_transport", "replay_planner", ""):
        assert _mech(p) == "unknown", p


def test_rr42_01_manual_step_regression_fires_and_is_never_laundered():
    # The coordinator's end-to-end probe: a manual-stamped step breaks
    # t::a, a later llm step re-breaks it. Pre-fix: total_regressions 0 and
    # the summary read "no model-induced drift".
    mon = DriftMonitor()
    r1 = mon.observe(commit_index=1, mechanism=_mech("manual"),
                     regressed_tests=["t::a"])
    mon.observe(commit_index=2, mechanism=_mech("plain_llm"),
                regressed_tests=["t::a"])
    assert r1.is_drift
    assert mon.total_regressions == 1
    assert "no model-induced drift" not in mon.summary()


def test_rr42_01_every_registered_value_classifies_exactly_once():
    from capybase.provenance import provenance_mechanism
    kinds = {p: provenance_mechanism(p) for p in PROVENANCE_VALUES}
    assert set(kinds.values()) <= {"llm", "deterministic", "unknown"}
    # The unknown-BY-DESIGN members are exactly the non-replay,
    # non-model mechanisms; a new value must be classified consciously.
    assert {p for p, k in kinds.items() if k == "unknown"} == {
        "manual", "patch_map_transport", "replay_planner"}


def test_rr42_01_controls_the_vocabulary_holds():
    # Every deterministic_* rung reached "deterministic" through the
    # fall-through pre-fix; the vocabulary now names them, so none starts
    # false-firing on pre-existing failures.
    for p in PROVENANCE_VALUES:
        if p.startswith("deterministic_"):
            assert _mech(p) == "deterministic", p
    for p in ("exact_history_reuse", "combination_search",
              "test_gated_side", "block_capture", "ordered_splice"):
        assert _mech(p) == "deterministic", p
    assert _mech("plain_llm") == "llm"
    assert _mech("plain_llm+intent_coverage") == "llm"  # RR29-82
    assert _mech("micro_patch_repair") == "llm"
    assert _mech("plain_llm", "deterministic_structural") == "mixed"
    assert Orchestrator._step_mechanism(
        None, SimpleNamespace(outcomes=[])) == "none"  # RR33-31
    # a superseded outcome never votes
    assert Orchestrator._step_mechanism(
        None, _step("manual", "deterministic_structural",
                    superseded=(0,))) == "deterministic"


def test_rr42_01_any_unknown_member_makes_the_step_unknown():
    assert _mech("manual", "deterministic_structural") == "unknown"
    assert _mech("deterministic_structural", "no_such_mechanism") == "unknown"


# ---------------------------------------------------------------------------
# RR42-02 — diff3 block transitions are git's own markers, never content
# ---------------------------------------------------------------------------

import shutil  # noqa: E402

import pytest  # noqa: E402

from capybase.adapters.git_diff3 import Diff3Block, merge_file_diff3  # noqa: E402

_needs_git = pytest.mark.skipif(shutil.which("git") is None,
                                reason="git not available")


@_needs_git
def test_rr42_02_rst_underline_in_ours_stays_ours():
    # The coordinator's probe: ours adds an RST setext underline (exactly
    # seven '='). Pre-fix the content line flipped the section to theirs.
    base = "Intro\n\nOld section\nbody\n"
    ours = "New intro\n\nRelease\n=======\nbody\n"
    theirs = "Intro\n\nOld section\nRewritten\n"
    assert merge_file_diff3(base, ours, theirs) == [Diff3Block(
        ours="Release\n=======\nbody", base="Old section\nbody",
        theirs="Old section\nRewritten")]


@_needs_git
def test_rr42_02_quote_line_never_closes_the_block():
    # Pre-fix: one phantom EMPTY block, the real conflict swallowed (and
    # closed=True bypassed the RR20-21 truncation refusal).
    base = "start\nmid\nend\n"
    ours = "start\n>>>>>>> forwarded quote\nmid ours\nend\n"
    theirs = "start\nmid theirs\nend\n"
    assert merge_file_diff3(base, ours, theirs) == [Diff3Block(
        ours=">>>>>>> forwarded quote\nmid ours", base="mid",
        theirs="mid theirs")]


@_needs_git
def test_rr42_02_divider_disambiguated_by_position_not_shape():
    # Base AND theirs carry a seven-'=' content line inside the hunk: three
    # '=======' lines follow the base marker; only one is git's divider.
    base = "x\n=======\ny\n"
    ours = "x1\ny1\n"
    theirs = "x2\n=======\ny2\n"
    assert merge_file_diff3(base, ours, theirs) == [Diff3Block(
        ours="x1\ny1", base="x\n=======\ny", theirs="x2\n=======\ny2")]


@_needs_git
def test_rr42_02_control_plain_conflict_and_clean_merge():
    assert merge_file_diff3("a\nb\nc\n", "a\nB1\nc\n", "a\nB2\nc\n") == [
        Diff3Block(ours="B1", base="b", theirs="B2")]
    assert merge_file_diff3("a\nb\nc\n", "A\nb\nc\n", "a\nb\nC\n") == []


def test_rr42_02_parse_must_agree_with_gits_conflict_count(monkeypatch):
    # git's exit code is its conflict count; a parse finding a different
    # number of labeled blocks read something other than git's markers.
    import capybase.adapters.git_diff3 as g3
    labs = ("capy-ours-n", "capy-base-n", "capy-theirs-n")
    one_block = (f"<<<<<<< {labs[0]}\nX\n||||||| {labs[1]}\nb\n=======\n"
                 f"Y\n>>>>>>> {labs[2]}\n")
    monkeypatch.setattr(g3, "_run_merge_file",
                        lambda *a, **k: (2, one_block, labs))
    assert g3.merge_file_diff3("b\n", "X\n", "Y\n") is None
    assert g3.merge_file_diff3_with_skeleton("b\n", "X\n", "Y\n") is None
    # zero labeled blocks on a conflicted run is NEVER the clean verdict
    monkeypatch.setattr(g3, "_run_merge_file",
                        lambda *a, **k: (1, "plain text\n", labs))
    assert g3.merge_file_diff3("b\n", "X\n", "Y\n") is None
    # control: agreement passes
    monkeypatch.setattr(g3, "_run_merge_file",
                        lambda *a, **k: (1, one_block, labs))
    assert g3.merge_file_diff3("b\n", "X\n", "Y\n") == [
        g3.Diff3Block(ours="X", base="b", theirs="Y")]


# ---------------------------------------------------------------------------
# RR42-03 — the fabric's tier A demands a marker oracle that ran
# ---------------------------------------------------------------------------

from capybase.acceptance import decide  # noqa: E402
from capybase.acceptance_fabric_adapter import (  # noqa: E402
    adapt_acceptance,
    fabric_tier,
    shadow_parity,
)
from capybase.evidence_fabric import EntityRef  # noqa: E402

_CAND = EntityRef("candidate", "sess-42:step1")


def _fab_outcome(features, provenance="exact_history_reuse"):
    return SimpleNamespace(
        unit=SimpleNamespace(unit_id="u1"),
        accepted=SimpleNamespace(provenance=provenance,
                                 suspected_validator_error=False),
        validation=SimpleNamespace(features=features, warnings=[]),
        superseded=False)


def test_rr42_03_no_marker_oracle_caps_the_fabric_at_b_like_legacy():
    # The reviewer's drive: syntax passed, a D0 provenance, NO marker
    # keys. Pre-fix: legacy ('B', PROPOSE) vs fabric ('A', AUTO_APPLY).
    outs = [_fab_outcome({"syntax_passed": True, "syntax_checked": True})]
    policy = decide(outs, None)
    assert (policy.tier, policy.decision) == ("B", "PROPOSE_FOR_REVIEW")
    fab, ev = adapt_acceptance(outs, step=1, candidate_ref=_CAND)
    assert fabric_tier(fab, [e.unit_id for e in ev], _CAND) == (
        "B", "PROPOSE_FOR_REVIEW")
    assert shadow_parity(policy, fab, [e.unit_id for e in ev], _CAND)[0]


def test_rr42_03_control_a_marker_key_reads_a_on_both_sides():
    outs = [_fab_outcome({"syntax_passed": True, "syntax_checked": True,
                          "markers_remaining": False})]
    policy = decide(outs, None)
    fab, ev = adapt_acceptance(outs, step=1, candidate_ref=_CAND)
    assert (policy.tier, policy.decision) == ("A", "AUTO_APPLY")
    assert fabric_tier(fab, [e.unit_id for e in ev], _CAND) == (
        "A", "AUTO_APPLY")


# ---------------------------------------------------------------------------
# RR42-04 — the counterfactual's "structural" counts count structure
# ---------------------------------------------------------------------------

from capybase.counterfactual_probe import marker_counts  # noqa: E402

_REAL = ("fn f() {\n<<<<<<< HEAD\n    a();\n=======\n    b();\n"
         ">>>>>>> topic\n}\n")
_LITERAL = 'doc!("uses a <<<<<<< marker literal in prose");\n'


def test_rr42_04_a_doc_literal_is_not_a_conflict_hunk(tmp_path):
    # The coordinator's probe: a file whose ONLY marker is a docstring
    # literal counted 1, like a real conflict (bytes, not structure).
    (tmp_path / "lit.rs").write_text(_LITERAL)
    (tmp_path / "real.rs").write_text(_REAL)
    (tmp_path / "clean.rs").write_text("fn f() {}\n")
    assert marker_counts(tmp_path, ["lit.rs", "real.rs", "clean.rs",
                                    "gone.rs"]) == {
        "lit.rs": 0, "real.rs": 1, "clean.rs": 0, "gone.rs": -1}


def test_rr42_04_a_literal_riding_the_alternative_reads_unchanged(tmp_path):
    # The reviewer's chain: an alternative differing from the
    # authoritative fork ONLY by a literal read 'changed' ({1} -> {2}) —
    # fabricated counter-evidence at the PROVEN_INTERACTION rung.
    auth, fork = tmp_path / "auth", tmp_path / "fork"
    auth.mkdir(); fork.mkdir()
    (auth / "f.rs").write_text(_REAL)
    (fork / "f.rs").write_text(_LITERAL + _REAL)
    assert marker_counts(auth, ["f.rs"]) == marker_counts(fork, ["f.rs"])


def test_rr42_04_control_two_real_hunks_count_two(tmp_path):
    (tmp_path / "two.rs").write_text(_REAL + _REAL)
    assert marker_counts(tmp_path, ["two.rs"]) == {"two.rs": 2}


# ---------------------------------------------------------------------------
# RR42-05 / RR42-06 — both speculative-path _git twins take the canonical
# runner (wall, stdin, replace-decode); the close teardown is unskippable
# ---------------------------------------------------------------------------

import subprocess  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402


def _mkrepo(tmp_path, name="r"):
    repo = tmp_path / name
    repo.mkdir()
    run = lambda *a: subprocess.run(["git", "-C", str(repo), *a],  # noqa: E731
                                    capture_output=True)
    run("init", "-q", "-b", "main")
    (repo / "a.txt").write_text("one\n")
    run("add", "-A")
    run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "c1")
    return repo


def _sleep_hook(repo, hook, seconds):
    h = repo / ".git" / "hooks" / hook
    h.write_text(f"#!/bin/sh\nsleep {seconds}\n")
    h.chmod(0o755)


@_needs_git
def test_rr42_05_counterfactual_git_cuts_a_sleeping_hook_at_the_wall(
        tmp_path, monkeypatch):
    # The reviewer's drive: a repo-local hook parks the probe's git leg
    # for as long as it likes (the escalation tail's containment is an
    # `except Exception` a hang never fires). The canonical wall cuts.
    from capybase import counterfactual_probe as cp
    repo = _mkrepo(tmp_path)
    _sleep_hook(repo, "pre-commit", 6)
    monkeypatch.setenv("CAPYBASE_GIT_WALL", "1")
    t0 = time.monotonic()
    r = cp._git(repo, "commit", "--allow-empty", "-qm", "x")
    assert time.monotonic() - t0 < 4.0
    assert r.returncode != 0


@_needs_git
def test_rr42_06_speculative_git_cuts_the_wall_and_never_strict_decodes(
        tmp_path, monkeypatch):
    from capybase import speculative_branch as sb
    repo = _mkrepo(tmp_path)
    # (b) a raw 0xE9 byte on git's stdout (a latin-1 log of a "café"
    # subject — the twin's own documented class; the filesystem here
    # refuses non-UTF-8 NAMES): pre-fix text=True strict-decoded it
    # into UnicodeDecodeError
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t",
                    "-c", "user.name=t", "commit", "--allow-empty",
                    "-qm", "café"], capture_output=True)
    out = sb._git(repo, "-c", "i18n.logOutputEncoding=ISO-8859-1",
                  "log", "-1", "--format=%s")
    assert out.returncode == 0 and "caf\ufffd" in out.stdout
    # (a) the wall: a sleeping hook no longer runs unbounded
    _sleep_hook(repo, "pre-commit", 6)
    monkeypatch.setenv("CAPYBASE_GIT_WALL", "1")
    t0 = time.monotonic()
    sb._git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
            "commit", "--allow-empty", "-qm", "x")
    assert time.monotonic() - t0 < 4.0


@_needs_git
def test_rr42_06_a_raising_teardown_git_still_removes_worktree_and_ref(
        tmp_path, monkeypatch):
    # The MECHANISM leg: a raise in the close path's first _git skipped
    # the rmtree belt, the prune and the ref deletion — with closed
    # already True, the caller's belt re-close hit the double-close
    # ValueError: a permanent leak (RR-N-50's leave-no-trace law).
    from capybase import speculative_branch as sb
    from capybase.escalation_snapshot import BridgedSpeculationJournal
    repo = _mkrepo(tmp_path)
    j = BridgedSpeculationJournal("sess", lambda e: None)
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    b = sb.open_speculative_branch(repo, j, head, tmp_path / "spec")
    real = sb._git

    def _hostile(r, *a):
        if a[:2] == ("worktree", "remove"):
            raise UnicodeDecodeError("utf-8", b"\xe9", 0, 1, "hostile")
        return real(r, *a)

    monkeypatch.setattr(sb, "_git", _hostile)
    rep = sb.close_speculative_branch(repo, j, b)
    assert not Path(b.worktree).exists()
    assert rep["worktree_removed"] is True
    assert rep["ref_deleted"] is True
    assert b.closed is True


# ---------------------------------------------------------------------------
# RR42-07 / RR42-08 — the contribution fold's integrity (RF-874)
# ---------------------------------------------------------------------------

import json  # noqa: E402

from capybase.contribution_labels import (  # noqa: E402
    NO_EFFECT,
    REDUNDANT,
    UNIQUE,
    UNKNOWN,
    fold_contributions,
    label_attempts,
)


def _journal(tmp_path, events):
    d = tmp_path / "sess"
    d.mkdir()
    # the canonical writer emits U+2028 RAW (RR41-07's writer proof)
    (d / "journal.jsonl").write_text(
        "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events),
        encoding="utf-8")
    return d


def test_rr42_07_a_u2028_payload_folds_once(tmp_path):
    # Pre-fix: splitlines() tore the event at U+2028 into two non-JSON
    # fragments — rows=[] and the mechanism vanished from waste_ratio.
    d = _journal(tmp_path, [
        {"event_type": "mechanism_attempt", "seq": 1, "unit_id": "U1",
         "path": "conf\u2028lict.py",
         "payload": {"mechanism": "combination_search",
                     "outcome": "solved"}},
        {"event_type": "candidate_accepted", "seq": 2, "unit_id": "U1",
         "path": "conf\u2028lict.py",
         "payload": {"via": "combination_search"}},
        {"event_type": "session_completed", "seq": 3, "payload": {}},
    ])
    out = fold_contributions([d])
    assert out["unreadable"] == 0
    assert [r["contribution"] for r in out["rows"]] == [UNIQUE]


def test_rr42_07_a_solve_with_no_acceptance_is_unknown_not_no_effect():
    # The torn case at the labeling layer: absence of the acceptance leg
    # is not evidence the solve had no effect (the affirmative mislabel).
    rows = label_attempts(
        [{"mechanism": "combination_search", "outcome": "solved",
          "unit_id": "U1", "path": "a.py"}], [], "completed")
    assert [r["contribution"] for r in rows] == [UNKNOWN]


def test_rr42_07_control_declines_and_supersessions_stay_no_effect():
    acc = [{"via": "plain_llm", "unit_id": "U1", "path": "a.py"}]
    rows = label_attempts([
        {"mechanism": "combination_search", "outcome": "declined",
         "unit_id": "U1", "path": "a.py"},
        {"mechanism": "combination_search", "outcome": "solved",
         "unit_id": "U1", "path": "a.py"},
    ], acc, "completed")
    assert [r["contribution"] for r in rows] == [NO_EFFECT, NO_EFFECT]


def test_rr42_08_cover_resolves_through_both_identities():
    # The coordinator's probe: a unit-id-only counterfactual against a
    # path-only acceptance dropped the cover — UNIQUE where the module's
    # own doctrine says REDUNDANT.
    cf = [{"unit_id": "U1", "via": "combination_search",
           "alternatives": [{"proposal_outcome": "would_have_solved"}]}]
    acc = [{"via": "combination_search", "path": "a.py"}]
    att = [{"mechanism": "combination_search", "outcome": "solved",
            "unit_id": "U1", "path": "a.py"}]
    rows = label_attempts(att, acc, "completed", counterfactuals=cf)
    assert [r["contribution"] for r in rows] == [REDUNDANT]


def test_rr42_08_control_cover_of_another_contributor_is_not_a_cover():
    cf = [{"unit_id": "U1", "via": "structural_resolve",
           "alternatives": [{"proposal_outcome": "would_have_solved"}]}]
    acc = [{"via": "combination_search", "path": "a.py"}]
    att = [{"mechanism": "combination_search", "outcome": "solved",
            "unit_id": "U1", "path": "a.py"}]
    rows = label_attempts(att, acc, "completed", counterfactuals=cf)
    assert [r["contribution"] for r in rows] == [UNIQUE]


# ---------------------------------------------------------------------------
# RR42-09 — the oracle record identity is complete (digested tool AND
# candidate content), so a refuting run can never share a passing id
# ---------------------------------------------------------------------------

def _oracle_outcome(tool, passed, text="x = 1\n"):
    return SimpleNamespace(
        unit=SimpleNamespace(unit_id="u1"),
        accepted=SimpleNamespace(provenance="exact_history_reuse",
                                 suspected_validator_error=False,
                                 resolved_text=text),
        validation=SimpleNamespace(features={
            "syntax_passed": passed, "syntax_checked": True,
            "syntax_tool": tool, "syntax_scope": "unit",
            "markers_remaining": False}, warnings=[]),
        superseded=False)


def _oracle_ids(fab):
    return [r.id for r in fab.records
            if r.id.startswith(f"{_CAND.stable_id}:oracle:")]


def test_rr42_09_same_prefix_tools_keep_the_refuting_record():
    # The reviewer's drive: two tool versions sharing a 24-char prefix,
    # pass then fail — the FAIL record's id collided with the PASS
    # record's and first-wins kept the pass: fabric A over legacy C.
    outs = [_oracle_outcome("python-3.11.4-64bit-build-AAA", True),
            _oracle_outcome("python-3.11.4-64bit-build-BBB", False)]
    policy = decide(outs, None)
    fab, ev = adapt_acceptance(outs, step=1, candidate_ref=_CAND)
    assert len(_oracle_ids(fab)) == 2
    assert (policy.tier, policy.decision) == ("C", "STOP")
    assert fabric_tier(fab, ["u1"], _CAND) == ("C", "STOP")


def test_rr42_09_same_tool_different_candidate_is_a_new_pass():
    # The MECHANISM-only leg: one tool, two candidate texts (a repaired
    # re-acceptance), pass then fail — the candidate content is part of
    # the pass identity (the repair adapter's own law).
    outs = [_oracle_outcome("py 3.11", True, "a = 1\n"),
            _oracle_outcome("py 3.11", False, "a = (\n")]
    fab, _ev = adapt_acceptance(outs, step=1, candidate_ref=_CAND)
    assert len(_oracle_ids(fab)) == 2
    assert fabric_tier(fab, ["u1"], _CAND) == ("C", "STOP")


def test_rr42_09_control_a_true_replay_still_dedups():
    # The substrate's pinned duplicate law stands: the same observation
    # twice (same tool, same text, same verdict) is one record.
    outs = [_oracle_outcome("py 3.11", True), _oracle_outcome("py 3.11", True)]
    fab, _ev = adapt_acceptance(outs, step=1, candidate_ref=_CAND)
    assert len(_oracle_ids(fab)) == 1


# ---------------------------------------------------------------------------
# RR42-10 — test discovery covers the jest/vitest default family
# ---------------------------------------------------------------------------

from capybase.test_discovery import _is_test_path  # noqa: E402


def test_rr42_10_tsx_and_dunder_tests_are_test_paths():
    # The coordinator's three probes (all False pre-fix: zero discovered
    # tests for the dominant React/TypeScript convention).
    for p in ("src/App.test.tsx", "src/App.spec.tsx", "web/__tests__/a.js",
              "lib/util.test.mjs", "lib/util.spec.cts"):
        assert _is_test_path(p), p


def test_rr42_10_control_the_landed_legs_hold():
    for p in ("src/App.test.ts", "x_test.go", "test_mod.py", "pkg/a_test.py",
              "a_test.rs", "b_test.cc", "tests/data.json", "test/unit/r.py",
              "src/a.spec.jsx"):
        assert _is_test_path(p), p
    for p in ("src/App.tsx", "speedtests/a.js", "src/testing.ts",
              "src/contest.py", "src/latest.js"):
        assert not _is_test_path(p), p
