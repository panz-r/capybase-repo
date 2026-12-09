"""REVIEW-REPORT-22 Round 34 — Phase 2 pins (the boundary class):
RR34-08 (the teardown race), 11 (signal-death sentinels), 12 (the
unresolved census at the producer twin), 13 (the tab strip — source
form per RR32-23's own precedent), 14 (the include anchor seats),
31 (honest unknown presence), 33 (the lock phrase vs the run)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

REPO = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- 08

def test_rr34_08_teardown_never_fails_the_run(tmp_path, monkeypatch):
    """RR34-08: the race — a concurrent session creates a directory
    between the emptiness check and the rmdir, so the rmdir raises
    OSError inside the FINALLY and destroys the already-computed
    successful return. The guarded twin's verbatim law (RR27-05),
    now ONE shared form at all four sites."""
    from capybase import candidate_ref

    sessions = tmp_path / "sessions"
    session = sessions / "s1"
    session.mkdir(parents=True)
    scratch = session / "repo"
    scratch.mkdir()

    def _race(self):
        raise OSError("concurrent session created a directory")

    monkeypatch.setattr(Path, "rmdir", _race)
    # the whole point: the race never escapes the teardown
    candidate_ref.discard_session_scratch(scratch)
    monkeypatch.undo()
    assert not session.exists()          # the rmtree still ran

    # the wiring: both teardown sites ride the shared form (the bare
    # twins are gone; the sites the oracle and the plan simulation
    # once had went with them)
    import re
    for mod in ("semantic_assurance", "dryrun"):
        src = (REPO / "src/capybase" / f"{mod}.py").read_text()
        assert "discard_session_scratch(scratch_repo)" in src, mod
        assert not re.search(r"sessions_dir\.rmdir\(\)", src), mod


# ---------------------------------------------------------------- 11

def test_rr34_11_signal_deaths_are_not_timeouts():
    """RR34-11 (fails pre-fix): subprocess reports signal deaths as
    -signum — SIGHUP is -1 and collided with the timeout sentinel,
    so a SIGHUP-killed probe set read as four TIMEOUT observations
    and the table derived authority from an infra crash; SIGINT (-2)
    read UNKNOWN under a docstring claiming the command never ran."""
    from capybase.semantic_assurance import BehaviorVector, _classify
    from capybase.semantic_assurance import ResultKind

    # SIGHUP with partial output: infra, never behavior, never TIMEOUT
    sighup = BehaviorVector(exit_code=-1, stdout="partial work")
    assert _classify(sighup) is ResultKind.UNKNOWN
    # SIGINT: its own kind, not the never-ran claim shape
    assert _classify(BehaviorVector(exit_code=-2)) is ResultKind.UNKNOWN
    # the timeout is the EXPLICIT flag now (partial output included —
    # the review's catch preserved) and fingerprints apart from SIGHUP
    tmo = BehaviorVector(exit_code=-1, stdout="partial work",
                         timed_out=True)
    assert _classify(tmo) is ResultKind.TIMEOUT
    assert tmo.fingerprint() != sighup.fingerprint()
    # controls (green both sides)
    assert _classify(BehaviorVector(
        exit_code=1, stderr="ValueError: bad")) is ResultKind.EXCEPTION
    assert _classify(BehaviorVector(
        exit_code=0, stdout="ok")) is ResultKind.OUTPUT


# ---------------------------------------------------------------- 12

def test_rr34_12_unresolved_decisions_are_not_consumed(tmp_path):
    """RR34-12 (fails pre-fix): the producer-scan twin kept only
    parse_claim_keys(dec)[0] — a decision with one bad key and one
    good key was counted via the surviving key (touched > 0, no
    flips) and the producer read redundant_support over a decision
    the same report marks UNRESOLVED. The shared law's own words:
    never decide over the surviving subset."""
    import json

    from capybase.cluster_repair import (
        RepairApplication, build_repair_plan,
    )
    from capybase.evidence_attribution import attribute
    from capybase.evidence_fabric import EntityRef, emit_decision
    from capybase.policies import RepairPolicy
    from capybase.repair_fabric_adapter import adapt_repair_plan

    cand = EntityRef("candidate", "s:step1")
    texts = {"caller.py": "def f():\n    return compute(cfg)\n"}
    app = RepairApplication(
        file="caller.py",
        new_text=texts["caller.py"].replace("compute(cfg)",
                                            "compute_fast(cfg)"),
        mechanism="model_operations", evidence=("e",),
        changed_lines=(2,),
        rewrites=(("compute(cfg)", "compute_fast(cfg)"),))
    plan = build_repair_plan([app], origin="model",
                             scope=("caller.py",),
                             expected_effect="eliminate D0:x")
    events: list[tuple[str, dict]] = []
    fab = adapt_repair_plan(
        plan, candidate_texts=texts, candidate_ref=cand,
        plan_reasons=[], recorder=lambda et, p: events.append((et, p)))
    emit_decision(lambda et, p: events.append((et, p)),
                  RepairPolicy().decide(fab, plan, cand))
    # inject the unresolved shape: one unparseable key + the real one
    good = None
    for et, p in events:
        if et == "evidence_observed" and isinstance(p, dict):
            claims = p.get("claims") or []
            if claims:
                c = claims[0]
                good = "|".join(str(x) for x in c) \
                    if isinstance(c, (list, tuple)) else str(c)
            break
    assert good, "the harness emitted no claims"
    for et, p in events:
        if et == "decision_made" and isinstance(p, dict):
            p["input_claims"] = ["bogus-key-without-pipes", good]
    path = tmp_path / "journal.jsonl"
    path.write_text("\n".join(json.dumps({
        "seq": i + 1, "timestamp": "2026-11-06T00:00:00",
        "session_id": "s", "event_type": et, "payload": p})
        for i, (et, p) in enumerate(events)) + "\n", encoding="utf-8")

    report = attribute(path)
    assert report["unresolved_key_decisions"] == 1
    for prod in report["producers"]:
        assert prod["decisions_consuming"] == 0, prod
        assert prod["redundant_support"] is False, prod


# ---------------------------------------------------------------- 13

def test_rr34_13_the_strip_is_the_gate():
    """RR34-13 (fails pre-fix): the gate's \\s accepts a tab after
    the colon; the literal 'N: ' compare stripped NOTHING on a
    tab-echoed answer — the gate fired and the numbered text shipped.
    The strip now CUTS the gate's own regex match, so the pair
    cannot diverge by construction (source-form pin — RR32-23's own
    precedent at this seat; the tab law is the new spelling). The
    helper lives at module level (the micro-patch arm shares it)
    and spells the gate's regex against the module's own `re`."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    i = src.index("def _strip_expected(ln: str, num: int) -> str:")
    seg = src[i:i + 900]
    assert 're.match(rf"(\\s*){num}:\\s", ln)' in seg
    assert "_m.group(1) + ln[_m.end():]" in seg


# ---------------------------------------------------------------- 14

def test_rr34_14_the_anchor_seats_take_the_spelling_law():
    """RR34-14 (fails pre-fix): the include spelling law landed at
    the two membership seats; the ANCHOR seats stayed literal/raw —
    a spaced-hash LAST include ('#  include') anchored stale in
    member_lookup, and families' anchor matched RAW lines so a
    decorative include inside a block comment bound the anchor."""
    from capybase.families import import_insert_at
    from capybase.member_lookup import apply_include_rows

    # the spaced-hash last include anchors (insert follows IT, not an
    # earlier plain include)
    whole = ('#include "a.h"\n'
             '#  include "z.h"\n'
             'int f(void);\n')
    out = apply_include_rows(whole, ["n.h"])
    assert out.index('#include "n.h"') > out.index('#  include "z.h"')
    # families: a decorative include inside a block comment does NOT
    # bind the anchor — the insert lands OUTSIDE the comment
    ghost = ('/* legacy block:\n'
             '#include "old.h"\n'
             ' */\n'
             'int f(void);\n')
    idx = import_insert_at(ghost.split("\n"))
    assert idx == ghost.split("\n").index(" */") + 1
    # controls (green both sides): plain includes anchor normally
    plain = '#include "a.h"\n#include "b.h"\nint f(void);\n'
    out2 = apply_include_rows(plain, ["n.h"])
    assert out2.index('#include "n.h"') > out2.index('#include "b.h"')


# ---------------------------------------------------------------- 31

def test_rr34_31_unknown_is_not_absent_presence():
    """RR34-31 (fails pre-fix): the candidate leg swallowed the
    _ls_tree_blobs ValueError into c_blobs={} while candidate_oid
    stayed truthy — presence became a NON-EMPTY all-False dict,
    RR16-37's empty-presence guard PASSED, and every interesting
    test was fabricated into a transplant obligation."""
    import capybase.test_discovery as td
    from capybase.test_discovery import discover_tests

    def _fake_ls(git, oid):
        if oid == "deadbeef":
            raise ValueError("not a valid object name")
        return {"tests/test_x.py": "aaa"}

    class _Git:
        pass

    orig = td._ls_tree_blobs
    td._ls_tree_blobs = _fake_ls
    try:
        inv = discover_tests(
            _Git(), source_oid="s", replay_oid="r", target_oid="t",
            candidate_oid="deadbeef")
        # the docstring's own promise: EMPTY presence (unknown), not
        # a decisive all-False lie
        assert inv.candidate_presence == {}
        assert inv.transplant_signals() == []
        # control: a healthy candidate oid reports real presence
        inv2 = discover_tests(
            _Git(), source_oid="s", replay_oid="r", target_oid="t",
            candidate_oid="feedface")
        assert inv2.candidate_presence == {"tests/test_x.py": True}
    finally:
        td._ls_tree_blobs = orig


# ---------------------------------------------------------------- 33

def test_rr34_33_the_completed_run_outranks_the_lock_phrase():
    """RR34-33 (fails pre-fix): parse_cargo returned lock_contention
    whenever the phrase matched — BEFORE any completion check — so a
    run that waited on the lock, then ran and FAILED was retried as
    transient and the regression never named; and any tool's output
    carrying the phrase routed into parse_cargo (tool='cargo')."""
    from capybase.test_output import classify_test_output, parse_cargo

    out = ("Blocking waiting for file lock on build directory\n"
           "running 2 tests\n"
           "test result: FAILED. 1 passed; 1 failed\n")
    v = parse_cargo(out, "", returncode=101)
    assert v.kind == "failed", v.kind
    # the lock-only run is STILL transient (the control)
    v2 = parse_cargo(
        "Blocking waiting for file lock on build directory\n", "",
        returncode=101)
    assert v2.kind == "lock_contention"
    # the dispatch rides the tool: a pytest command whose output
    # carries the cargo phrase is not parse_cargo's to label
    v3 = classify_test_output(
        "python -m pytest tests/", out, "", returncode=101)
    assert v3.tool != "cargo"
