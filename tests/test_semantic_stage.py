"""M9 / SA21 (S29-313h's registration): the semantic-stage
hook — the four-version capture at its correct seams (S the
stopped pick's parent, T the HEAD tree, R the TRANSIENT staged
post-resolution state, C the gate-pass candidate) and the
SHADOW pass after the gates (journal, never enforce).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from tests.conftest import git

from capybase.config import Config
from capybase.resolution_engine import ResolutionEngine
from capybase.candidate_ref import run_candidate_rebase


class _Client:
    """The fake model (the gate-parity harness's shape): a
    splice answer for value conflicts."""

    def complete(self, messages, *, model, temperature,
                 max_tokens, json_mode):
        from capybase.adapters.llm_openai import LLMResponse
        return LLMResponse(text=json.dumps(
            {"resolved_text": "t = 20",
             "explanation": "splice",
             "self_reported_confidence": 0.8}))


def _config(tmp_path, *, required=False) -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = required
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    return cfg


def _repo(tmp_path: Path, name: str) -> Path:
    """A python value conflict: S t=10; feat t=20; main's footer
    diverged — the pick conflicts and the flow resolves."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("t = 10\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("t = 20\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("t = 30\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T: the footer diverged")
    git(repo, "checkout", "-q", "feat")
    return repo


def _drive(repo, cfg, *, kill=None, client=None):
    saved = {k: os.environ.get(k) for k in
             ("CAPYBASE_REPLAY_PLANNER",
              "CAPYBASE_PATCH_MAP_TRANSPORT",
              "CAPYBASE_SEMANTIC_ASSURANCE")}
    os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"] = "0"
    os.environ.pop("CAPYBASE_REPLAY_PLANNER", None)
    if kill is not None:
        os.environ["CAPYBASE_SEMANTIC_ASSURANCE"] = kill
    else:
        # RR49-06: an INHERITED assurance flag would silently flip
        # every kill=None drive to the off-ramp — popped so the
        # ambient environment cannot steer this file's A/B (the
        # restore below puts the operator's value back)
        os.environ.pop("CAPYBASE_SEMANTIC_ASSURANCE", None)
    try:
        return run_candidate_rebase(
            cfg, repo, "main",
            resolution_engine=ResolutionEngine(
                cfg.model, client=client or _Client()))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _events(report) -> list:
    journal = Path(report.state_path).parent / "session" \
        / "journal.jsonl"
    return [json.loads(line) for line in
            journal.read_text().splitlines()]


def _count_objects(repo: Path) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), "count-objects", "-v"],
        capture_output=True, text=True,
        check=True).stdout
    # S30-130b: the size line is filesystem-block quantization
    # (tmpfs pages vs zfs blocks — the basetemp relocation exposed
    # it); the ZERO-GROWTH claim is about OBJECTS, so normalize
    # the byte-size fields out of the comparison
    return "\n".join(
        ln for ln in out.splitlines()
        if not ln.startswith(("size:", "size-pack:",
                              "garbage-size:")))


def test_the_shadow_pass_on_a_live_flow(tmp_path):
    """THE ACCEPTANCE: a live flow journals the four-version
    CAPTURE for a probe with every version at its correct seam
    (four DISTINCT oids: S the pick's parent tree, T the HEAD
    tree, R the transient staged state, C the gate-pass
    candidate), emits the semantic_assurance_shadow event in
    SA17's shape, NEVER enforces (the flow completes with the
    same outcome a switch-off run has), and the capture adds
    ZERO objects to the user's ODB."""
    repo = _repo(tmp_path, "live")
    before = _count_objects(repo)
    report = _drive(repo, _config(tmp_path))
    after = _count_objects(repo)
    assert report.escalated is False

    events = _events(report)
    types = [e["event_type"] for e in events]
    captures = [e["payload"] for e in events
                if e["event_type"]
                == "semantic_assurance_capture"]
    shadows = [e["payload"] for e in events
               if e["event_type"]
               == "semantic_assurance_shadow"]
    assert captures and shadows
    capture = captures[-1]
    versions = capture["versions"]
    assert set(versions) == {"source", "replay", "target",
                             "candidate"}
    oids = list(versions.values())
    # three distinct trees minimum (S the pre-fork base, T the
    # evolved target, R=C the staged resolution — R and C are
    # the SAME tree when no repair ran between the seams, the
    # honest no-repair shape; a repair would split them)
    assert len(set(oids)) == 3
    # S is the pick's parent tree (the pre-fork state)
    s_expect = subprocess.run(
        ["git", "-C", str(repo), "rev-parse",
         "feat~1^{tree}"],
        capture_output=True, text=True,
        check=True).stdout.strip()
    assert versions["source"] == s_expect
    # the probe ran the step's python file
    assert capture["probe_file"] == "f.py"

    shadow = shadows[-1]
    assert shadow["subject"].startswith("step-")
    assert shadow["normal_accepted"] is True
    assert shadow["levels_run"] == [2]
    # RR48-20: the fixture is CLEAN — pinned exactly like the C twin
    # and the L0 test, not a disjunction (a differ regression minting
    # a SPURIOUS witness read counterexample_found and passed)
    assert shadow["would_reject"] is False
    assert shadow["counterexample_ids"] == []
    assert shadow["stop_reason"] == "sufficiently_evidenced"
    # the pass NEVER enforced — no escalation, the rebase completed
    assert "semantic_assurance_error" not in types

    # ZERO main-ODB growth from the capture (count-objects -v
    # unchanged except nothing: the trees landed in the
    # discarded scratch)
    assert before == after


def test_the_kill_switch(tmp_path):
    """CAPYBASE_SEMANTIC_ASSURANCE=0 removes the pass entirely
    (no capture, no shadow, no error) — the byte-identical
    off-ramp, and the flow's outcome is unchanged either way."""
    repo = _repo(tmp_path, "killed")
    report = _drive(repo, _config(tmp_path), kill="0")
    types = [e["event_type"] for e in _events(report)]
    assert "semantic_assurance_capture" not in types
    assert "semantic_assurance_shadow" not in types
    assert "semantic_assurance_error" not in types
    assert report.escalated is False


def test_the_switch_matrix(tmp_path):
    """The full matrix: the CONFIG flag alone disables the pass
    (the env unset), and the ENV overrides a config-off — the
    one-switch A/B wins at both ends (RP16's precedent)."""
    repo = _repo(tmp_path, "cfg-off")
    cfg = _config(tmp_path)
    cfg.features.semantic_assurance = False
    report = _drive(repo, cfg, kill=None)
    types = [e["event_type"] for e in _events(report)]
    # RR48-20: both event seats checked (the old arm witnessed the
    # capture's absence alone — a capture-less shadow leak passed)
    assert "semantic_assurance_capture" not in types
    assert "semantic_assurance_shadow" not in types
    assert report.escalated is False

    repo = _repo(tmp_path, "env-overrides")
    cfg = _config(tmp_path)
    cfg.features.semantic_assurance = False
    report = _drive(repo, cfg, kill="1")
    types = [e["event_type"] for e in _events(report)]
    assert "semantic_assurance_capture" in types
    assert "semantic_assurance_shadow" in types


def test_l0_runs_the_step_tests_beside_the_import_probe(tmp_path):
    """S29-347 — L0 WIRED (the S29-346b answer): SA4's selected
    existing tests EXECUTE beside the import probe (a test
    file's BODY runs only when the test RUNS), the selection
    and the levels ride the events, and the command is
    DETERMINISTIC by construction — direct execution, because
    the debug loop probed pytest's summary carrying wall-time
    text ("1 passed in 0.01s") into the observation digest and
    MANUFACTURING SPURIOUS witnesses (the SA15 law: unstable
    probes never authorize). This fixture's splice breaks the
    branch's own test — and R (the pre-repair resolution
    stamp) ABSORBS the splice, C==R preserves it: the honest
    verdict is NO witness, deterministically (under the pytest
    command this same fixture fired flaky witnesses).

    The splice names a value that is neither side's. The drop-a-side
    warning refuses it at the unit, so this config turns the warning
    off: the pin is about the stage's wiring, and its splice is
    accepted at the unit, as the pin always assumed it was."""
    repo = tmp_path / "l0"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "m.py").write_text("t = 10\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "m.py").write_text("t = 20\n")
    (repo / "test_r.py").write_text(
        "import m\nassert m.t == 20\nprint('ok')\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R: the branch moved t + its test")
    git(repo, "checkout", "-q", "main")
    # T diverges ON THE SAME LINE (the proven fixture's trick:
    # a three-way value conflict the planner cannot transport
    # exactly — the resolver must take the step)
    (repo / "m.py").write_text("t = 30\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T")
    git(repo, "checkout", "-q", "feat")

    from capybase.adapters.llm_openai import LLMResponse

    class _BadSplice:
        def complete(self, messages, *, model, temperature,
                     max_tokens, json_mode):
            return LLMResponse(text=json.dumps(
                {"resolved_text": "t = 99",
                 "explanation": "splice",
                 "self_reported_confidence": 0.8}))

    saved = {k: os.environ.get(k) for k in
             ("CAPYBASE_REPLAY_PLANNER",
              "CAPYBASE_PATCH_MAP_TRANSPORT",
              "CAPYBASE_SEMANTIC_ASSURANCE")}
    os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"] = "0"
    os.environ.pop("CAPYBASE_REPLAY_PLANNER", None)
    cfg = _config(tmp_path)
    cfg.validation.reject_if_drops_a_side = False
    try:
        report = run_candidate_rebase(
            cfg, repo, "main",
            resolution_engine=ResolutionEngine(
                cfg.model,
                client=_BadSplice()))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    # NEVER enforced: the flow completes whatever the shadow saw
    assert report.escalated is False

    events = _events(report)
    captures = [e["payload"] for e in events
                if e["event_type"] == "semantic_assurance_capture"]
    shadows = [e["payload"] for e in events
               if e["event_type"] == "semantic_assurance_shadow"]
    assert captures and shadows
    capture = captures[-1]
    # the import probe is the conflicted module; L0 selected
    # the step's own branch-added test (SA4's interesting set,
    # present in C)
    assert capture["probe_file"] == "m.py"
    assert capture["tests"] == ["test_r.py"]
    shadow = shadows[-1]
    assert shadow["levels_run"] == [0, 2]
    # the honest verdict: R absorbed the splice, C==R preserves
    # it — NO witness, and deterministically so
    assert shadow["would_reject"] is False
    assert shadow["counterexample_ids"] == []
    assert shadow["stop_reason"] == "sufficiently_evidenced"
    # the BLINDNESS is visible in the shapes: the import probe
    # captured no surface (rc-0, silent -> UNKNOWN -> honestly
    # not_relatable); the L0 record RAN the test (its shape is
    # classified — the test's pass at R and C observed)
    shapes = shadow["shapes"]
    assert "sa-step-1" in shapes and "sa-step-1-l0-0" in shapes
    assert shapes["sa-step-1"] == "not_relatable"
    assert shapes["sa-step-1-l0-0"] == "preserved"
    # S29-350: the per-probe result kinds RIDE (the journal is
    # the only survivor of the observation detail — the objects
    # live in the discarded scratch): the import probe's kinds
    # are all UNKNOWN (m.py is silent at import — the S29-346b
    # blindness visible in the KINDS now, not just the shape);
    # the L0 kinds are REAL observations
    kinds = shadow["kinds"]
    assert set(kinds["sa-step-1"].values()) == {"unknown"}
    assert set(kinds["sa-step-1-l0-0"].values()) <= {
        "output", "exception", "exit_status", "timeout"}
    assert set(kinds["sa-step-1-l0-0"]) == {
        "source", "replay", "target", "candidate"}
    # S29-352: the exception CLASSES ride beside the kinds —
    # the silent import raised nothing (all empty); the
    # splice-absorbed test's failure names its class
    excs = shadow["exceptions"]
    assert set(excs["sa-step-1"].values()) == {""}
    assert excs["sa-step-1-l0-0"]["candidate"] == \
        "AssertionError"



def test_l0_catches_a_repair_split_the_import_probe_cannot_see(
        tmp_path):
    """S29-347 — the CATCH, at the component seam (the four
    versions are DATA — hand-built trees, no mocks of the code
    under test): when C genuinely diverges from R — the
    repair-split shape the corpus observed live (sk-learn-0037,
    S29-344b) — the L0 probe SEES the test-body change
    (replay_behavior_lost) while the import probe stays blind
    (not_relatable). The exact probe shape the hook builds
    (direct execution, the discovered-test origin)."""
    import sys as _sys
    # RR50-03: the local `import subprocess` (shadowing the module
    # import at the top) deleted — RR49-06 named it, the fix dropped
    # the leg without landing or registering it

    from capybase.differ import differential_run
    from capybase.git_backend import GitBackend
    from capybase.semantic_probes import (
        KIND_DISCOVERED_TEST, ProbeSpec)

    repo = tmp_path / "cmp"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "m.py").write_text("t = 10\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "m.py").write_text("t = 20\n")
    (repo / "test_r.py").write_text(
        "import m\nassert m.t == 20\nprint('ok')\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R")
    # T its OWN tree (an unrelated evolution): S and T then
    # agree by OBSERVATION (both lack the test), not by oid —
    # the s==t the table reads is behavioral, not identity
    git(repo, "checkout", "-q", "-b", "tgt", "main")
    (repo / "g.py").write_text("G = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T: evolved elsewhere")
    git(repo, "checkout", "-q", "-b", "cand", "main")
    (repo / "m.py").write_text("t = 30\n")
    (repo / "test_r.py").write_text(
        "import m\nassert m.t == 20\nprint('ok')\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "C: the repair broke the branch test")

    def oid(ref):
        return subprocess.run(
            ["git", "-C", str(repo), "rev-parse", ref],
            capture_output=True, text=True,
            check=True).stdout.strip()

    from capybase.semantic_assurance import BehaviorVersion
    versions = {
        BehaviorVersion.SOURCE: oid("main^{tree}"),
        BehaviorVersion.REPLAY: oid("feat^{tree}"),
        BehaviorVersion.TARGET: oid("tgt^{tree}"),
        BehaviorVersion.CANDIDATE: oid("cand^{tree}"),
    }
    assert len({v for v in versions.values()}) == 4
    # the hook's exact probe shapes: the import probe on the
    # module, the L0 direct-execution probe on the test
    specs = [
        ProbeSpec(probe_id="sa-step-1",
                  command=(_sys.executable, "m.py"),
                  cwd_rel="", focus="m.py", input_value=None,
                  input_class="file_import",
                  origin_kind="live_surface",
                  provenance="", region="", detail=""),
        ProbeSpec(probe_id="sa-step-1-l0-0",
                  command=(_sys.executable, "test_r.py"),
                  cwd_rel="", focus="test_r.py", input_value=None,
                  input_class="none",
                  origin_kind=KIND_DISCOVERED_TEST,
                  provenance="replay_added",
                  region="", detail=""),
    ]
    report = differential_run(GitBackend(repo), specs,
                              versions=versions, top_k=2)
    by_id = {r.probe_id: r for r in report.records}
    # the import probe is BLIND: m.py is silent at import
    assert by_id["sa-step-1"].shape == "not_relatable"
    # the L0 probe SEES the loss: the branch's test passed on R
    # and fails on C — replay_behavior_lost, a candidate
    assert by_id["sa-step-1-l0-0"].shape == \
        "replay_behavior_lost"
    assert by_id["sa-step-1-l0-0"].candidate_id
    assert report.candidates
    # S29-350: the KINDS ride the records (the journaled
    # observation detail): S/T hit the missing-file error, R
    # produced output ('ok'), C raised the AssertionError —
    # the loss's anatomy survives in the record
    kinds = by_id["sa-step-1-l0-0"].kinds
    assert kinds == {"source": "exit_status",
                     "replay": "output",
                     "target": "exit_status",
                     "candidate": "exception"}
    # S29-352: the exception classes ride too — the missing-
    # file errors parse no class ("" — not an exception shape)
    # and the candidate names its AssertionError
    exc = by_id["sa-step-1-l0-0"].exc
    assert exc == {"source": "", "replay": "",
                   "target": "", "candidate": "AssertionError"}
    # the record's dict round-trip carries them (a pre-S29-350
    # record loads with empty kinds, never garbled)
    from capybase.differ import DifferentialRecord
    back = DifferentialRecord.from_dict(
        by_id["sa-step-1-l0-0"].to_dict())
    assert back.kinds == kinds and back.exc == exc
    legacy = DifferentialRecord.from_dict(
        {"probe_id": "p", "shape": "preserved",
         "classification": "no_behavior"})
    assert legacy.kinds == {} and legacy.exc == {}


def test_the_r_uncapture_decline_names_the_git_error(
        tmp_path, monkeypatch):
    """THE CORPUS LEG'S FIND (S29-342): the R-uncapture decline
    named the stage but not the git error — flask-history-0006's
    corpus row could not say WHY the stamp failed. The
    write-tree stderr rides the skip payload now (the
    _semantic_scratch_error precedent). The failure here is
    REAL: the index path points nowhere, so git write-tree
    fails on its own; only the gitdirs feed is bent."""
    repo = _repo(tmp_path, "r-uncaptured")
    from capybase.orchestrator import Orchestrator

    orig = Orchestrator._semantic_git_dirs

    def broken_dirs(self):
        objects, _index = orig(self)
        return objects, Path("/nonexistent/index")

    monkeypatch.setattr(Orchestrator, "_semantic_git_dirs",
                        broken_dirs)
    report = _drive(repo, _config(tmp_path))
    assert report.escalated is False  # fail-open, never a gate
    events = _events(report)
    types = [e["event_type"] for e in events]
    skips = [e["payload"] for e in events
             if e["event_type"] == "semantic_assurance_skipped"]
    r_skips = [s for s in skips
               if "R uncaptured" in s.get("reason", "")]
    assert r_skips, "the decline must be observable"
    # the GIT STDERR, not the "write-tree failed" fallback —
    # a fallback riding here would mean the stash silently
    # failed and the row is undiagnosable again
    detail = r_skips[-1].get("detail", "")
    assert detail and detail != "write-tree failed"
    assert "nonexistent" in detail
    # no capture -> no shadow; the step continued regardless
    assert "semantic_assurance_shadow" not in types
    assert "semantic_assurance_error" not in types

class _CClient:
    def complete(self, messages, *, model, temperature,
                 max_tokens, json_mode):
        from capybase.adapters.llm_openai import LLMResponse
        return LLMResponse(text=json.dumps(
            {"resolved_text": "int t = 20;",
             "explanation": "splice",
             "self_reported_confidence": 0.8}))


def _c_repo(tmp_path: Path, name: str) -> Path:
    """A C value conflict: S t=10; feat t=20; main t=30 — the
    pick conflicts, the model splices, and the step's only
    conflicted file is .c (the class S29-376's flights proved
    sat outside the .py-only shadow's denominator)."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.c").write_text("#include <stdio.h>\n"
                              "int t = 10;\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.c").write_text("#include <stdio.h>\n"
                              "int t = 20;\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat")
    git(repo, "checkout", "-q", "main")
    (repo / "f.c").write_text("#include <stdio.h>\n"
                              "int t = 30;\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T")
    git(repo, "checkout", "-q", "feat")
    return repo


def _c_config(tmp_path) -> Config:
    """The config for a C rebase. A C/C++ rebase is lawful only with a
    compile command for the files it touches (the preflight refuses one
    without): this file's own compile stands for the project's build."""
    cfg = _config(tmp_path)
    cfg.tests.pre_continue = "cc -fsyntax-only f.c"
    return cfg


def test_the_c_conflict_shadows_s29_377(tmp_path):
    """S29-377's ACCEPTANCE: a C conflict — a whole class that
    declined 'no python surface' since SA21 — now runs the
    four-version probe (cc -fsyntax-only), journals the
    capture + the shadow verdict, and NEVER enforces (parity
    with the kill-switch run)."""
    repo = _c_repo(tmp_path, "clive")
    saved = {k: os.environ.get(k) for k in
             ("CAPYBASE_REPLAY_PLANNER",
              "CAPYBASE_PATCH_MAP_TRANSPORT",
              "CAPYBASE_SEMANTIC_ASSURANCE")}
    os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"] = "0"
    os.environ.pop("CAPYBASE_REPLAY_PLANNER", None)
    try:
        report = run_candidate_rebase(
            _c_config(tmp_path), repo, "main",
            resolution_engine=ResolutionEngine(
                _c_config(tmp_path).model, client=_CClient()))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    assert report.escalated is False
    events = _events(report)
    captures = [e["payload"] for e in events
                if e["event_type"]
                == "semantic_assurance_capture"]
    shadows = [e["payload"] for e in events
               if e["event_type"]
               == "semantic_assurance_shadow"]
    skips = [e["payload"] for e in events
             if e["event_type"]
             == "semantic_assurance_skipped"]
    assert captures and shadows and not skips
    assert captures[-1]["probe_file"] == "f.c"
    assert set(captures[-1]["versions"]) == {
        "source", "replay", "target", "candidate"}
    # a self-contained C file parses on all four versions:
    # agreed + preserved, normal accepted, zero witnesses
    sh = shadows[-1]
    assert sh["normal_accepted"] is True
    assert sh["would_reject"] is False  # zero witnesses
    # never a gate: the kill-switch run resolves identically
    repo2 = _c_repo(tmp_path, "coff")
    saved = {k: os.environ.get(k) for k in
             ("CAPYBASE_REPLAY_PLANNER",
              "CAPYBASE_PATCH_MAP_TRANSPORT",
              "CAPYBASE_SEMANTIC_ASSURANCE")}
    os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"] = "0"
    os.environ["CAPYBASE_SEMANTIC_ASSURANCE"] = "0"
    os.environ.pop("CAPYBASE_REPLAY_PLANNER", None)
    try:
        report2 = run_candidate_rebase(
            _c_config(tmp_path), repo2, "main",
            resolution_engine=ResolutionEngine(
                _c_config(tmp_path).model, client=_CClient()))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    assert report2.escalated is False
    # RR49-03: the parity carrier is the RESOLUTION CONTENT — each
    # run's rebased candidate tip's TREE in its own isolation scratch
    # (run_candidate_rebase never touches the user-side main, so the
    # old main^{tree} comparison read two identical seed trees and a
    # shadow-enforce regression could not fail it)
    def _tree(scratch, oid):
        out = subprocess.run(
            ["git", "-C", scratch, "rev-parse", f"{oid}^{{tree}}"],
            capture_output=True, text=True, check=True).stdout.strip()
        assert out, (scratch, oid)
        return out

    assert report.candidate_oid and report2.candidate_oid, (
        report.candidate_oid, report2.candidate_oid)
    assert _tree(report.scratch_repo,
                 report.candidate_oid) == _tree(
        report2.scratch_repo, report2.candidate_oid)


def test_the_rust_conflict_declines_named_s29_377(tmp_path):
    """Rust is RECORDED-OUT (single-file rustc is uniform-error
    noise): a .rs conflict resolves and the shadow declines
    with the reason naming rust — observable, never silent."""
    repo = tmp_path / "rlive"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.rs").write_text("fn main() {\n"
                               "    let t = 10;\n"
                               "}\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.rs").write_text("fn main() {\n"
                               "    let t = 20;\n"
                               "}\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat")
    git(repo, "checkout", "-q", "main")
    (repo / "f.rs").write_text("fn main() {\n"
                               "    let t = 30;\n"
                               "}\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T")
    git(repo, "checkout", "-q", "feat")

    class _BothSidesClient(_Client):
        """ZERO-FLAGS PURGE: with the hatch side-share bar graduated
        ON, the shared one-sided answer ("t = 20") scores side-share
        0.00 and the convergence escape hatch correctly declines it —
        the rust recorded-out law needs a both-sides answer."""

        def complete(self, messages, *, model, temperature,
                     max_tokens, json_mode):
            from capybase.adapters.llm_openai import LLMResponse
            return LLMResponse(text=json.dumps(
                {"resolved_text": "let t = 20;\n    let t2 = 30;",
                 "explanation": "splice",
                 "self_reported_confidence": 0.8}))

    report = _drive(repo, _config(tmp_path), client=_BothSidesClient())
    assert report.escalated is False
    skips = [e["payload"] for e in _events(report)
             if e["event_type"]
             == "semantic_assurance_skipped"]
    assert skips and "rust" in skips[-1]["reason"]
    assert not any(e["event_type"]
                   == "semantic_assurance_shadow"
                   for e in _events(report))
