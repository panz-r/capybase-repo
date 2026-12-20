"""P37+P38 (S29-235): the bounded causal CEGIS loop — wiring pins and
the GOLDEN duckdb-0100-shape fixture, end to end through a real gate.
"""

from __future__ import annotations

import json
from pathlib import Path

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import run_candidate_rebase
from capybase.config import Config
from capybase.orchestrator import Orchestrator, StepResult
from capybase.resolution_engine import ResolutionEngine
from capybase.repair_loop import (
    CONTINUE,
    DECLINED,
    EXHAUSTED,
    NOVELTY,
    STALL,
    LoopState,
    RootLineage,
    candidate_fingerprint,
    delta_progress_key,
    lineage_progress_key,
    progress_key,
)

from tests.conftest import git


import pytest


@pytest.fixture(autouse=True)
def _no_side_picker(monkeypatch):
    """These fixtures exercise the resolver -> gate -> causal-loop
    path; the side-picker would otherwise legitimately accept main's
    verbatim side (its tree is consistent) and bypass the arc."""
    monkeypatch.setenv("CAPYBASE_DISABLE_TEST_GATED_SIDE", "1")


def _config(repo: Path, gate: str) -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = gate
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    return cfg


def _golden_repo(tmp_path: Path, name: str) -> Path:
    """The duckdb-0100 shape in python: feat renames a method; main
    edits the same region (the conflict); caller.py keeps the stale
    call; the gate IMPORTS caller — the AttributeError is the real
    cross-file diagnostic."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "manager.py").write_text(
        "class DatabaseManager:\n"
        "    def HasDefaultDatabase(self):\n"
        "        return 'default'\n")
    (repo / "caller.py").write_text(
        "from manager import DatabaseManager\n"
        "m = DatabaseManager()\n"
        "print(m.HasDefaultDatabase())\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "manager.py").write_text(
        "class DatabaseManager:\n"
        "    def GetDefaultDatabase(self):\n"
        "        return 'default'\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: rename Has->Get")
    git(repo, "checkout", "-q", "main")
    # main renames the method AND its own caller (its tree stays
    # consistent): feat's replayed rename then conflicts on the def
    # line, and the model's merged resolution leaves the REBASED caller
    # (main's name) stale — the cross-file break, with a clean T
    (repo / "manager.py").write_text(
        "class DatabaseManager:\n"
        "    def CurrentDefaultDatabase(self):\n"
        "        return 'default'\n")
    (repo / "caller.py").write_text(
        "from manager import DatabaseManager\n"
        "m = DatabaseManager()\n"
        "print(m.CurrentDefaultDatabase())\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: rename Has->Current everywhere")
    git(repo, "checkout", "-q", "feat")
    return repo


def _golden_repo_stalled(tmp_path: Path, name: str) -> Path:
    """ZERO-FLAGS PURGE variant for the ladder's decline laws: both
    sides' manager.py carry a syntax error in the conflict region, so
    the (now unguarded) stall fork probes NEITHER side clean and
    declines — with the fork flag-gated off this shape was the
    default world; the graduation removed the isolation lever and a
    clean side hands the fork a gate-passing rescue instead. Main's
    caller stays consistent with its own (broken-syntax) manager, so
    the pristine target's failure set differs from the merge's and
    the no-new-regression continuation does not fire either."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "manager.py").write_text(
        "class DatabaseManager:\n"
        "    def HasDefaultDatabase(self):\n"
        "        return 'default'\n")
    (repo / "caller.py").write_text(
        "from manager import DatabaseManager\n"
        "m = DatabaseManager()\n"
        "print(m.HasDefaultDatabase())\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "manager.py").write_text(
        "class DatabaseManager:\n"
        "    def GetDefaultDatabase(self:\n"      # syntax error
        "        return 'default'\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: rename (broken syntax)")
    git(repo, "checkout", "-q", "main")
    (repo / "manager.py").write_text(
        "class DatabaseManager:\n"
        "    def CurrentDefaultDatabase(self:\n"  # syntax error
        "        return 'default'\n")
    (repo / "caller.py").write_text(
        "from manager import DatabaseManager\n"
        "m = DatabaseManager()\n"
        "print(m.CurrentDefaultDatabase())\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: rename (broken syntax)")
    git(repo, "checkout", "-q", "feat")
    return repo


def _journal(report) -> list[dict]:
    j = Path(report.state_path).parent / "session" / "journal.jsonl"
    return [json.loads(ln) for ln in j.read_text().splitlines()]


class ConflictThenRepairClient:
    """Call 1: the conflict resolution (the rename + main's body).
    Later calls: repair proposals (overridable)."""

    def __init__(self, repair_responses: list[str] | None = None):
        self.calls = 0
        self.repair_asks = 0
        self.repair_responses = list(repair_responses or [])

    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        self.calls += 1
        prompt = messages[-1]["content"] if messages else ""
        if "NOT a re-merge" in prompt:
            # a repair-proposal ask
            self.repair_asks += 1
            if self.repair_responses:
                return LLMResponse(text=self.repair_responses.pop(0))
            return LLMResponse(text="not json")
        # the conflict REGION (the def line + body — the unit's
        # granularity), producing the renamed method
        return LLMResponse(text=json.dumps({
            "resolved_text": ("    def GetDefaultDatabase(self):\n"
                              "        return 'default'"),
            "explanation": "merge", "self_reported_confidence": 0.9}))


GATE = "python3 caller.py"


def test_p38_golden_deterministic_repair_end_to_end(tmp_path):
    """THE golden fixture: conflict -> model resolves -> the gate fails
    on the cross-file stale call (a REAL AttributeError diagnostic) ->
    attribution -> cluster -> M2 edit-rename repair -> re-gate clean ->
    accepted rebase. Zero model repair calls (determinism closes it)."""
    repo = _golden_repo(tmp_path, "golden")
    client = ConflictThenRepairClient()
    report = run_candidate_rebase(
        _config(repo, GATE), repo, "main",
        resolution_engine=ResolutionEngine(
            _config(repo, GATE).model, client=client))
    assert report.would_succeed, report.summary()
    events = _journal(report)
    kinds = [e["event_type"] for e in events]
    assert "causal_validation" in kinds
    assert "causal_repair_round" in kinds
    assert "causal_repair_succeeded" in kinds
    round_ev = next(e for e in events
                    if e["event_type"] == "causal_repair_round")
    assert round_ev["payload"]["origin"] == "deterministic"
    assert round_ev["payload"]["plan_id"]
    app = round_ev["payload"]["applications"][0]
    assert app["file"] == "caller.py"
    assert app["mechanism"] in ("edit_rename_propagation",
                                "diagnostic_suggested_substitution")
    assert client.repair_asks == 0  # determinism closed it, no model ask
    from capybase.candidate_ref import promote_candidate
    promoted = promote_candidate(repo, approve=True)
    assert promoted.promoted
    # the PROMOTED BRANCH carries the repair (the worktree may sit on
    # the pre-promotion checkout)
    text = git(repo, "show", "feat:caller.py").stdout
    assert "GetDefaultDatabase" in text
    assert "HasDefaultDatabase" not in text


def test_model_path_repair_when_determinism_declines(tmp_path):
    """Determinism declines (the resolution changed TWO identifiers, so
    no single-token rename); the model proposes UPDATE_CALL; the guards
    apply it; the re-gate is clean."""
    repo = _golden_repo(tmp_path, "modelpath")
    # make the conflict resolution a two-identifier change so
    # derive_rename declines
    class TwoTokenClient(ConflictThenRepairClient):
        def complete(self, messages, *, model, temperature, max_tokens,
                     json_mode):
            prompt = messages[-1]["content"] if messages else ""
            if "NOT a re-merge" in prompt:
                assert "UPDATE_CALL" in prompt  # the typed vocabulary ask
                return LLMResponse(text=json.dumps({
                    "kind": "UPDATE_CALL", "file": "caller.py",
                    "old_call": "m.CurrentDefaultDatabase()",
                    "new_call": "m.dflt()",
                    "rationale": "the renamed API"}))
            self.calls += 1
            return LLMResponse(text=json.dumps({
                "resolved_text": ("    def dflt(self):\n"
                                  "        return 'x'"),
                "explanation": "merge",
                "self_reported_confidence": 0.9}))

    client = TwoTokenClient()
    report = run_candidate_rebase(
        _config(repo, GATE), repo, "main",
        resolution_engine=ResolutionEngine(
            _config(repo, GATE).model, client=client))
    assert report.would_succeed, report.summary()
    events = _journal(report)
    round_ev = next(e for e in events
                    if e["event_type"] == "causal_repair_round")
    assert round_ev["payload"]["applications"][0]["mechanism"] == \
        "typed_UPDATE_CALL"
    assert "caller.py" in round_ev["payload"]["applications"][0]["file"]


def test_stall_escalates_honestly(tmp_path):
    """The model returns garbage: no application, the loop declines, the
    rebase escalates — never a weakened gate."""
    repo = _golden_repo_stalled(tmp_path, "stall")

    class SuggestionProofClient(ConflictThenRepairClient):
        def complete(self, messages, *, model, temperature, max_tokens,
                     json_mode):
            prompt = messages[-1]["content"] if messages else ""
            if "NOT a re-merge" in prompt:
                return LLMResponse(text="garbage {")
            return LLMResponse(text=json.dumps({
                "resolved_text": ("    def dflt(self):\n"
                                  "        return 'x'"),
                "explanation": "merge",
                "self_reported_confidence": 0.9}))

    client = SuggestionProofClient(repair_responses=["garbage {"])
    report = run_candidate_rebase(
        _config(repo, GATE), repo, "main",
        resolution_engine=ResolutionEngine(
            _config(repo, GATE).model, client=client))
    assert not report.would_succeed
    events = _journal(report)
    kinds = [e["event_type"] for e in events]
    assert "causal_repair_succeeded" not in kinds
    assert "causal_repair_declined" in kinds or \
        "causal_repair_model_declined" in kinds


# ---------------------------------------------------------------------------
# The pure controller.
# ---------------------------------------------------------------------------

def test_progress_key_lexicographic_ordering():
    assert progress_key(root_new=1, severity_weight=2) < \
        progress_key(root_new=2, severity_weight=1)
    assert progress_key(root_new=1, severity_weight=1) < \
        progress_key(root_new=1, severity_weight=2)
    assert progress_key(root_new=1, severity_weight=1,
                        unsatisfied_obligations=0) < \
        progress_key(root_new=1, severity_weight=1,
                     unsatisfied_obligations=1)


def test_loop_state_verdicts():
    """The pre-apply gate declines on zero applications and refuses a
    repeat candidate; progress/caps live in the POST-repair verdict."""
    s = LoopState(max_rounds=2)
    assert s.verdict("fp1", applications=0) == DECLINED
    assert s.verdict("fp1", applications=1) == "proceed"
    s.record("fp1", (2, 2, 0, 0))
    assert s.verdict("fp1", applications=1) == NOVELTY
    # strict improvement earns another round; equality/regression stalls
    assert s.post_repair_verdict((1, 1, 0, 0), (2, 2, 0, 0)) == CONTINUE
    assert s.post_repair_verdict((2, 2, 0, 0), (2, 2, 0, 0)) == STALL
    assert s.post_repair_verdict((3, 3, 0, 0), (2, 2, 0, 0)) == STALL


def test_two_round_case_gets_its_second_round():
    """THE review catch, as a simulation: fix-A-creates-B needs TWO
    rounds — (2,2) -> (1,1) -> (0,0). The old pre-apply verdict
    compared the round's PRE-key against the recorded best and stalled
    round 2 unconditionally (prev_key == best_key by construction);
    the corrected sequencing lets strict improvement earn the round."""
    s = LoopState(max_rounds=2)
    prev_key = (2, 2, 0, 0)
    assert s.verdict("fp1", applications=1) == "proceed"
    s.record("fp1", (1, 1, 0, 0))              # round 1 re-gate
    assert s.post_repair_verdict((1, 1, 0, 0), prev_key) == CONTINUE
    prev_key = (1, 1, 0, 0)
    assert s.verdict("fp2", applications=1) == "proceed"
    s.record("fp2", (0, 0, 0, 0))              # round 2 re-gate — at the
    # floor the gate is CLEAN and the loop returns success BEFORE any
    # verdict; exhaustion is only consulted when a round improved but
    # the gate still fails (a would-be round 3):
    s3 = LoopState(max_rounds=2)
    s3.record("a", (3, 3, 0, 0))
    assert s3.post_repair_verdict((2, 2, 0, 0), (3, 3, 0, 0)) == CONTINUE
    s3.record("b", (2, 2, 0, 0))
    assert s3.post_repair_verdict((1, 1, 0, 0), (2, 2, 0, 0)) == EXHAUSTED


def test_candidate_fingerprint_stability():
    a = candidate_fingerprint({"x": "1", "y": "2"})
    b = candidate_fingerprint({"y": "2", "x": "1"})   # order-insensitive
    c = candidate_fingerprint({"x": "1", "y": "3"})
    assert a == b and a != c


# ---------------------------------------------------------------------------
# P39's remaining adversarial pair.
# ---------------------------------------------------------------------------

def _compound_gate() -> str:
    """Y first (the cross-file python break), X after (the non-era
    pre-existing flag failure baked into main)."""
    return ("sh -c 'python3 caller.py && { grep -q KEEP flag.txt || "
            "{ echo \"error: PRE-EXISTING flag gate is broken\"; "
            "exit 1; }; }'")


def test_p39a_x_plus_y_repaired_to_exactly_x(tmp_path):
    """baseline T fails X; the candidate fails X+Y (the compound gate
    short-circuits at Y); the repair removes Y; the re-gate fails
    EXACTLY X -> NO_NEW_REGRESSION (P30's doctrine) carries the
    degraded continue -> the loop succeeds and the rebase completes
    with Y gone and X honestly inherited from main."""
    repo = _golden_repo(tmp_path, "p39a")
    # bake the non-era pre-existing failure into MAIN (T)
    git(repo, "checkout", "-q", "main")
    (repo / "flag.txt").write_text("BREAK\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: flag BREAK")
    git(repo, "checkout", "-q", "feat")
    client = ConflictThenRepairClient()
    cfg = _config(repo, _compound_gate())
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model, client=client))
    assert report.would_succeed, report.summary()
    events = _journal(report)
    kinds = [e["event_type"] for e in events]
    assert "causal_repair_succeeded" in kinds
    assert "causal_gate_continue" in kinds      # the X-only degraded path
    from capybase.candidate_ref import promote_candidate
    assert promote_candidate(repo, approve=True).promoted
    text = git(repo, "show", "feat:caller.py").stdout
    assert "GetDefaultDatabase" in text         # Y repaired
    assert git(repo, "show", "feat:flag.txt").stdout.strip() == "BREAK"


def test_p39b_obligation_violating_repair_fails(tmp_path):
    """The repair fixes the NEW diagnostic by REVERTING the merge (a
    FREEFORM manager.py back at the old API — the gate passes, the
    replay obligation is erased). The obligation guard must decline
    the application; the rebase escalates — never a silent intent
    loss."""
    repo = _golden_repo_stalled(tmp_path, "p39b")

    class RevertingClient(ConflictThenRepairClient):
        def complete(self, messages, *, model, temperature, max_tokens,
                     json_mode):
            prompt = messages[-1]["content"] if messages else ""
            if "NOT a re-merge" in prompt:
                assert "FREEFORM" in prompt
                return LLMResponse(text=json.dumps({
                    "kind": "FREEFORM", "file": "manager.py",
                    # reverting to MAIN's API fixes the gate by undoing
                    # the merged rename — the obligation violation
                    "code": ("class DatabaseManager:\n"
                             "    def CurrentDefaultDatabase(self):\n"
                             "        return 'default'\n"),
                    "rationale": "make the caller work again"}))
            return LLMResponse(text=json.dumps({
                # a suggestion-proof rename so determinism declines and
                # the model task is posed
                "resolved_text": ("    def dflt(self):\n"
                                  "        return 'x'"),
                "explanation": "merge",
                "self_reported_confidence": 0.9}))

    client = RevertingClient()
    cfg = _config(repo, GATE)
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model, client=client))
    assert not report.would_succeed           # the honest escalation
    events = _journal(report)
    kinds = [e["event_type"] for e in events]
    assert "causal_repair_obligation_guard" in kinds
    assert "causal_repair_succeeded" not in kinds
    # and the source branch was never touched (feat's own rename
    # stands; the candidate was discarded on escalation)
    text = git(repo, "show", "feat:manager.py").stdout
    assert "GetDefaultDatabase" in text and "dflt" not in text


# ---------------------------------------------------------------------------
# P54 (S29-253): transactional repair attempts — the snapshot/restore
# mechanism and the artifact-independence guarantee.
# ---------------------------------------------------------------------------

def test_p54_snapshot_restore_round_trip(tmp_path):
    """The transactional unit: modify a tracked file, CREATE a new one,
    snapshot, mutate further — restore returns the tree OID and the
    worktree bytes to EXACTLY the pre-attempt state (the P58-style
    property, pinned directly)."""
    import subprocess

    from tests.test_causal_gate import _value_conflict_repo
    repo = _value_conflict_repo(tmp_path, "p54")
    cfg = _config(repo, "true")
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)

    def tree_oid() -> str:
        return git(repo, "write-tree").stdout.strip()

    before_tree = tree_oid()
    before_cfg = (repo / "cfg.py").read_bytes()

    # production order: SNAPSHOT FIRST (write-tree reads the index —
    # pre-attempt), then the attempt modifies AND stages
    snapshot = orch._snapshot_candidate_state(["cfg.py",
                                               "generated-artifact.txt"])
    (repo / "cfg.py").write_bytes(b"mutated\n")
    (repo / "generated-artifact.txt").write_bytes(b"build output\n")
    git(repo, "add", "-A")
    mid_tree = tree_oid()
    assert mid_tree != before_tree           # the attempt changed state

    orch._restore_candidate_state(snapshot,
                                  ["cfg.py", "generated-artifact.txt"])
    after_tree = tree_oid()
    assert after_tree == before_tree         # byte/OID identical
    assert (repo / "cfg.py").read_bytes() == before_cfg
    # the attempt-CREATED file is deleted by the restore
    assert not (repo / "generated-artifact.txt").exists()


def test_p54_gate_artifacts_never_enter_the_fingerprint(tmp_path):
    """The draft's contamination guarantee: files a gate writes
    (untracked artifacts) never enter the candidate fingerprint —
    the fingerprint covers only the candidate's own file set."""
    from capybase.repair_loop import candidate_fingerprint
    base = {"caller.py": "print(1)\n"}
    with_artifact = dict(base)
    with_artifact["build/output.o"] = "\x00\x01binary"   # a gate artifact
    assert candidate_fingerprint(base) == \
        candidate_fingerprint(dict(base))     # stability
    # RR57-21: the law EXERCISES production code now. The helper half:
    # the fingerprint IS sensitive to an artifact key — so the
    # driver's exclusion is load-bearing, never vacuous.
    assert candidate_fingerprint(base) != \
        candidate_fingerprint(with_artifact)
    # The driver half (source grain): the causal loop's candidate set
    # derives from the cluster's merged + diagnostic paths ONLY — an
    # untracked gate artifact can never enter through a worktree
    # listing.
    import inspect
    from capybase import orchestrator as _orch_src
    assert ("paths = sorted(set(merged) | set(diag_paths))"
            in inspect.getsource(_orch_src))


def test_p54_stall_declines_before_applying(tmp_path, monkeypatch):
    """The garbage-model flow DECLINES before any application — nothing
    to roll back (the rollback path itself is pinned by the round-trip
    test). The escalated rebase leaves the source untouched and the
    journal carries the decline, never a success."""
    repo = _golden_repo_stalled(tmp_path, "p54-stall")

    class SuggestionProofClient(ConflictThenRepairClient):
        def complete(self, messages, *, model, temperature, max_tokens,
                     json_mode):
            prompt = messages[-1]["content"] if messages else ""
            if "NOT a re-merge" in prompt:
                return LLMResponse(text="garbage {")
            return LLMResponse(text=json.dumps({
                "resolved_text": ("    def dflt(self):\n"
                                  "        return 'x'"),
                "explanation": "merge",
                "self_reported_confidence": 0.9}))

    client = SuggestionProofClient(repair_responses=["garbage {"])
    monkeypatch.delenv("CAPYBASE_CAUSAL_VALIDATION", raising=False)
    monkeypatch.setenv("CAPYBASE_DISABLE_TEST_GATED_SIDE", "1")
    report = run_candidate_rebase(
        _config(repo, GATE), repo, "main",
        resolution_engine=ResolutionEngine(
            _config(repo, GATE).model, client=client))
    assert not report.would_succeed
    events = _journal(report)
    kinds = [e["event_type"] for e in events]
    assert "causal_repair_declined" in kinds
    assert "causal_repair_succeeded" not in kinds
    assert "causal_repair_rolled_back" not in kinds   # nothing applied
    # the source branch never carried a repair
    assert "dflt" not in git(repo, "show", "feat:manager.py").stdout


def test_p54_stale_snapshot_cleared_on_entry(tmp_path):
    """The transactional seam: a snapshot from a PREVIOUS invocation
    must never be restored against the CURRENT candidate — the loop
    clears the stash before anything can throw."""
    repo = _golden_repo(tmp_path, "p54-stale")
    cfg = _config(repo, "true")
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    orch._last_causal_snapshot = {"tree": None,
                                  "files": {"manager.py": b"stale"}}
    result = StepResult(step_index=1)
    assert orch._try_causal_repair(result) is False   # no delta: declines
    assert orch._last_causal_snapshot is None         # cleared on entry


# ---------------------------------------------------------------------------
# P58 (S29-253): the exact-rollback PROPERTY — any failed attempt leaves
# tree OID + index + worktree EXACTLY at the pre-attempt state. Not
# example-tested: seeded-random states and attempts, full equivalence
# every iteration. Complements P54's mechanism tests with the property.
# ---------------------------------------------------------------------------

def _p58_content(rng) -> bytes:
    kind = rng.randrange(6)
    if kind == 0:
        return b""                                   # empty file
    if kind == 1:                                    # arbitrary binary
        return bytes(rng.randrange(256)
                     for _ in range(rng.randrange(1, 64)))
    if kind == 2:
        return ("héllo wörld # %d\n" % rng.randrange(1000)) \
            .encode() * rng.randrange(1, 4)          # non-ascii
    if kind == 3:
        return b"line\r\n" * rng.randrange(1, 6)     # CRLF
    if kind == 4:
        return b"\x00" + b"Z" * rng.randrange(1, 40)  # NUL-leading
    return ("def f%d():\n    return %d\n"
            % (rng.randrange(100), rng.randrange(100))).encode()


def test_p58_rollback_property_random_states(tmp_path):
    """Over seeded-random pre-attempt states (absent / clean / staged-vs-
    worktree divergence; empty, binary, NUL-leading, CRLF, unicode bytes)
    and seeded-random attempts (overwrite, delete, create, stage -A),
    restore returns tree OID, `git status --porcelain`, and every
    touched path's existence+bytes to EXACTLY the pre-attempt state."""
    import random

    from tests.test_causal_gate import _value_conflict_repo
    rng = random.Random(0xC0FFEE)
    paths = ["cfg.py", "src/deep/mod.rs", "data.bin", "empty.txt",
             "uni.md"]
    for i in range(12):
        base = tmp_path / f"p58-{i}"
        base.mkdir()
        repo = _value_conflict_repo(base, "p58")
        cfg = _config(repo, "true")
        orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)

        # a random PRE-ATTEMPT state: each path absent, clean, or
        # dirty (index content C, diverging worktree content D)
        for p in paths:
            if rng.random() < 0.2:
                continue                              # absent
            target = repo / p
            target.parent.mkdir(parents=True, exist_ok=True)
            staged = _p58_content(rng)
            target.write_bytes(staged)
            git(repo, "add", "--", p)
            if rng.random() < 0.4:                    # unstaged divergence
                work = _p58_content(rng)
                if work != staged:
                    target.write_bytes(work)
        before_tree = git(repo, "write-tree").stdout.strip()
        before_status = git(repo, "status", "--porcelain").stdout
        snapshot = orch._snapshot_candidate_state(paths)
        assert snapshot["tree"] == before_tree

        # a random ATTEMPT: overwrite / delete / create per path, then
        # stage everything (production order: the attempt mutates AND
        # stages). Force at least one real mutation per iteration.
        mutated = False
        for p in paths:
            target = repo / p
            roll = rng.random()
            if roll < 0.4 and target.exists():
                target.write_bytes(_p58_content(rng))
                mutated = True
            elif roll < 0.6 and target.exists():
                target.unlink()
                mutated = True
            elif roll < 0.8 and not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(_p58_content(rng))
                mutated = True
        if not mutated:
            (repo / paths[0]).write_bytes(_p58_content(rng) + b"# t")
        git(repo, "add", "-A")
        assert git(repo, "write-tree").stdout.strip() != before_tree

        orch._restore_candidate_state(snapshot, paths)

        # THE PROPERTY: full equivalence, every iteration
        assert git(repo, "write-tree").stdout.strip() == before_tree
        assert git(repo, "status", "--porcelain").stdout == before_status
        for p in paths:
            data = snapshot["files"].get(p)
            target = repo / p
            if data is None:
                assert not target.exists(), (i, p)
            else:
                assert target.exists(), (i, p)
                assert target.read_bytes() == data, (i, p)


def test_p58_rollback_leaves_untouched_paths_alone(tmp_path):
    """The contract boundary: restore is exact ON THE TOUCHED SET — a
    pre-existing file outside it survives the rollback byte-for-byte,
    and junk the attempt created outside it is the caller's to name in
    `touched` (pinned deliberately, not an accident)."""
    from tests.test_causal_gate import _value_conflict_repo
    repo = _value_conflict_repo(tmp_path, "p58-boundary")
    cfg = _config(repo, "true")
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    bystander = repo / "bystander.txt"
    bystander.write_bytes(b"untouched by the repair\n")

    snapshot = orch._snapshot_candidate_state(["cfg.py"])
    (repo / "cfg.py").write_bytes(b"repaired\n")
    (repo / "stray-artifact.txt").write_bytes(b"attempt junk\n")
    git(repo, "add", "-A")

    orch._restore_candidate_state(snapshot, ["cfg.py"])

    assert (repo / "cfg.py").read_bytes() == b"header\nvalue = 111\nfooter\n"
    assert bystander.read_bytes() == b"untouched by the repair\n"
    assert (repo / "stray-artifact.txt").exists()   # outside the touched set


def test_p58_degraded_snapshot_still_restores_worktree(tmp_path):
    """The degraded mode: when write-tree failed pre-attempt (tree=None),
    restore still repairs every touched worktree byte and deletes the
    attempt's creations — only the index reset is unavailable (pinned:
    no exception, exact bytes)."""
    from tests.test_causal_gate import _value_conflict_repo
    repo = _value_conflict_repo(tmp_path, "p58-degraded")
    orch = Orchestrator(_config(repo, "true"), repo=str(repo),
                        resolution_engine=None)
    original = (repo / "cfg.py").read_bytes()
    snapshot = {"tree": None, "files": {"cfg.py": original,
                                        "created.txt": None}}

    (repo / "cfg.py").write_bytes(b"half-applied repair\n")
    (repo / "created.txt").write_bytes(b"attempt artifact\n")
    git(repo, "add", "-A")

    orch._restore_candidate_state(snapshot, ["cfg.py", "created.txt"])

    assert (repo / "cfg.py").read_bytes() == original
    assert not (repo / "created.txt").exists()


# ---------------------------------------------------------------------------
# P66 (S29-253's M6-C): ROOT-LINEAGE progress — the vector becomes
# (persistent_previous_roots, UNRELATED_new_roots, unsatisfied
# obligations, unresolved residuals, severity, cumulative_scope):
# DOWNSTREAM new roots (the same family) do not count against
# progress; unrelated ones do; elimination of the original causal
# root dominates. The frontier tests carry over; the downstream/
# unrelated split is the new pin.
# RR39-89 MOVED-LAW CARRY: the fifth/sixth slots swapped — the
# round-differential repair_scope_growth once sat at slot 4 ahead of
# severity and a stalled round that touched fewer files read as
# strict progress; the scope metric now rides as the TAIL as a
# monotone cumulative footprint.
# ---------------------------------------------------------------------------

class _FakeRoot:
    def __init__(self, path, symbol, severity="error"):
        self.path = path
        self.symbol = symbol
        self.severity = severity


class _FakeDelta:
    def __init__(self, roots):
        self.root_new_diagnostics = roots


def _lineage(*roots):
    from capybase.repair_loop import RootLineage
    return RootLineage(original=tuple(
        (r.path, r.symbol) for r in roots))


def test_p66_the_legacy_key_is_unchanged_without_a_lineage():
    d = _FakeDelta([_FakeRoot("a.py", "foo")])
    assert delta_progress_key(d) == (1, 2, 0, 0)   # the legacy 4-slot
    d2 = _FakeDelta([_FakeRoot("a.py", "foo", "warning")])
    assert delta_progress_key(d2) == (1, 1, 0, 0)


def test_p66_frontier_downstream_reveal_earns_the_round():
    """The draft's first frontier test, previously FAILING: the old
    root removed + one downstream root revealed — the legacy key saw
    1->1 and stalled; the lineage key sees the elimination."""
    lineage = _lineage(_FakeRoot("a.py", "foo"))
    entry = _FakeDelta([_FakeRoot("a.py", "foo")])
    after = _FakeDelta([_FakeRoot("b.py", "foo")])   # same symbol:
    lineage.note_rewrite_family((("foo", "foo2"),))  # downstream
    assert delta_progress_key(entry, lineage=lineage) == \
        (1, 0, 0, 0, 2, 0)                     # RR39-89 moved-law carry
    assert delta_progress_key(after, lineage=lineage) == \
        (0, 0, 0, 0, 0, 0)
    assert delta_progress_key(after, lineage=lineage) < \
        delta_progress_key(entry, lineage=lineage)    # CONTINUE


def test_p66_frontier_two_downstream_reveals_earn_the_round():
    """+2 downstream roots (raw counts WORSEN 1->3) — the frontier
    moved; the round is earned."""
    lineage = _lineage(_FakeRoot("a.py", "foo"))
    lineage.note_rewrite_family((("foo", "foo2"),))
    entry = _FakeDelta([_FakeRoot("a.py", "foo")])
    after = _FakeDelta([_FakeRoot("b.py", "foo"),
                        _FakeRoot("c.py", "foo"),
                        _FakeRoot("d.py", "foo")])
    assert delta_progress_key(after, lineage=lineage) < \
        delta_progress_key(entry, lineage=lineage)


def test_p66_unrelated_new_roots_count_against_progress():
    """The unrelated/downstream split — the new pin: a persistent
    original root PLUS an unrelated new root is a STALL."""
    lineage = _lineage(_FakeRoot("a.py", "foo"))
    entry = _FakeDelta([_FakeRoot("a.py", "foo")])
    after = _FakeDelta([_FakeRoot("a.py", "foo"),
                        _FakeRoot("z.py", "unrelated")])
    assert delta_progress_key(after, lineage=lineage) > \
        delta_progress_key(entry, lineage=lineage)    # STALL


def test_p66_elimination_dominates_even_with_unrelated_noise():
    """Elimination of the previous causal root earns STRONG priority:
    the original gone + two unrelated new roots still beats the
    original failing."""
    lineage = _lineage(_FakeRoot("a.py", "foo"))
    entry = _FakeDelta([_FakeRoot("a.py", "foo")])
    after = _FakeDelta([_FakeRoot("x.py", "u1"),
                        _FakeRoot("y.py", "u2")])
    assert delta_progress_key(after, lineage=lineage) < \
        delta_progress_key(entry, lineage=lineage)    # CONTINUE


def test_p66_persistent_root_with_nothing_new_stalls():
    lineage = _lineage(_FakeRoot("a.py", "foo"))
    entry = _FakeDelta([_FakeRoot("a.py", "foo")])
    after = _FakeDelta([_FakeRoot("a.py", "foo")])
    assert delta_progress_key(after, lineage=lineage) == \
        delta_progress_key(entry, lineage=lineage)    # not <


def test_p66_scope_growth_penalizes_a_growing_footprint():
    """The scope slot (RR39-89 moved-law carry: now the TAIL, and
    CUMULATIVE, not the per-round differential): the same roots but
    a bigger repair footprint is NOT progress. A union never
    shrinks, so the tail can never counterfeit progress — the
    differential form could (a stalled round touching fewer files
    read as strict improvement)."""
    lineage = _lineage(_FakeRoot("a.py", "foo"))
    entry = _FakeDelta([_FakeRoot("a.py", "foo")])
    after_same_scope = _FakeDelta([_FakeRoot("a.py", "foo")])
    k_entry = delta_progress_key(entry, lineage=lineage)
    k_same = delta_progress_key(after_same_scope, lineage=lineage,
                                cumulative_scope=0)
    k_grown = delta_progress_key(after_same_scope, lineage=lineage,
                                 cumulative_scope=3)
    assert k_same == k_entry
    assert k_grown > k_same                           # growth stalls


def test_p66_severity_rides_at_slot_4_ahead_of_the_scope_tail():
    """S29-234's severity STATE split: equal root counts break ties on
    the counting roots' severity. (Renamed by the second review — the
    old 'tail tiebreaker' name dated from the pre-RR39-89 order where
    severity sat last; it now rides slot 4, ahead of the monotone
    cumulative-scope tail.)"""
    lineage = _lineage(_FakeRoot("a.py", "foo"))
    entry = _FakeDelta([_FakeRoot("a.py", "foo", "error")])
    after = _FakeDelta([_FakeRoot("a.py", "foo", "warning")])
    assert delta_progress_key(after, lineage=lineage) < \
        delta_progress_key(entry, lineage=lineage)    # de-escalated


def test_p66_note_rewrite_family_scopes_downstream():
    """Only the lineage's OWN old names join the family — a rewrite
    of an unrelated name does not make its roots downstream, and a
    rewrite OF a lineage name makes its roots downstream."""
    lineage = _lineage(_FakeRoot("a.py", "foo"))
    lineage.note_rewrite_family((("bar", "bar2"),))   # not the lineage
    after_bar = _FakeDelta([_FakeRoot("z.py", "bar")])
    assert delta_progress_key(after_bar, lineage=lineage)[1] == 1
    lineage.note_rewrite_family((("foo", "foo2"),))
    after_foo = _FakeDelta([_FakeRoot("z.py", "foo")])
    assert delta_progress_key(after_foo, lineage=lineage)[1] == 0


def test_p66_identity_is_path_plus_symbol():
    """A root at a DIFFERENT path with the lineage's symbol is
    downstream; a root with a different symbol at the SAME path is
    unrelated."""
    lineage = _lineage(_FakeRoot("a.py", "foo"))
    downstream = _FakeDelta([_FakeRoot("b.py", "foo")])
    unrelated = _FakeDelta([_FakeRoot("a.py", "qux")])
    assert delta_progress_key(downstream, lineage=lineage)[1] == 0
    assert delta_progress_key(unrelated, lineage=lineage)[1] == 1


# ---------------------------------------------------------------------------
# P67 (S29-253's M6-C): the CONDITIONAL third round — allowed only when
# the previous root was eliminated, the surfaced roots are the family's
# own, obligations/residuals are not regressing, and the repair scope
# has not exploded; otherwise two remains the cap. Capability without
# agent-loop drift: the ceiling is absolute at three.
# ---------------------------------------------------------------------------

# RR39-89's order: severity slot 4, the MONOTONE cumulative scope tail
def _k(persistent=0, unrelated=0, obl=0, res=0, sev=0, cum=0):
    return (persistent, unrelated, obl, res, sev, cum)


def _state_after_two_rounds():
    st = LoopState()
    st.record("fp1", _k())
    st.record("fp2", _k())
    return st


def test_p67_grant_the_textbook_case():
    """Round 2 eliminated the original root and the surfaced roots are
    the family's own, scope bounded -> the third round is earned."""
    st = _state_after_two_rounds()
    lineage = RootLineage(original=(("a.py", "foo"),))
    v = st.post_repair_verdict(
        _k(persistent=0, unrelated=0), _k(persistent=1),
        lineage=lineage, cumulative_scope=3)
    assert v == CONTINUE


def test_p67_no_grant_when_the_original_persists():
    st = _state_after_two_rounds()
    lineage = RootLineage(original=(("a.py", "foo"),))
    assert st.post_repair_verdict(
        _k(persistent=1, unrelated=0), _k(persistent=1),
        lineage=lineage, cumulative_scope=2) == EXHAUSTED


def test_p67_no_grant_when_an_unrelated_root_surfaced():
    st = _state_after_two_rounds()
    lineage = RootLineage(original=(("a.py", "foo"),))
    assert st.post_repair_verdict(
        _k(persistent=0, unrelated=2), _k(persistent=1),
        lineage=lineage, cumulative_scope=2) == EXHAUSTED


def test_p67_no_grant_when_obligations_regress():
    st = _state_after_two_rounds()
    lineage = RootLineage(original=(("a.py", "foo"),))
    assert st.post_repair_verdict(
        _k(persistent=0, unrelated=0, obl=2), _k(obl=1),
        lineage=lineage, cumulative_scope=2) == EXHAUSTED


def test_p67_no_grant_when_the_scope_exploded():
    st = _state_after_two_rounds()
    lineage = RootLineage(original=(("a.py", "foo"),))
    from capybase.repair_loop import SCOPE_EXPLOSION_LIMIT
    assert st.post_repair_verdict(
        _k(persistent=0, unrelated=0), _k(persistent=1),
        lineage=lineage,
        cumulative_scope=SCOPE_EXPLOSION_LIMIT + 1) == EXHAUSTED
    # exactly at the limit is still grantable
    assert st.post_repair_verdict(
        _k(persistent=0, unrelated=0), _k(persistent=1),
        lineage=lineage,
        cumulative_scope=SCOPE_EXPLOSION_LIMIT) == CONTINUE


def test_p67_no_lineage_no_grant():
    """Without a lineage the legacy semantics hold exactly: two is the
    cap, unconditionally."""
    st = _state_after_two_rounds()
    assert st.post_repair_verdict(
        _k(persistent=0, unrelated=0), _k(persistent=1)) == EXHAUSTED


def test_p67_the_ceiling_is_absolute():
    """Three rounds, never a fourth: even a perfect round-3 key gets
    EXHAUSTED once three rounds have run."""
    st = LoopState()
    for fp in ("f1", "f2", "f3"):
        st.record(fp, _k())
    lineage = RootLineage(original=(("a.py", "foo"),))
    assert st.post_repair_verdict(
        _k(persistent=0, unrelated=0), _k(persistent=1),
        lineage=lineage, cumulative_scope=1) == EXHAUSTED


def test_p67_progress_still_earns_rounds_inside_the_cap():
    """The grant machinery does not disturb the first two rounds: a
    strictly better key at round 1 still CONTINUEs."""
    st = LoopState()
    st.record("fp1", _k(persistent=1))
    v = st.post_repair_verdict(
        _k(persistent=0, unrelated=0), _k(persistent=1),
        lineage=None)   # no lineage: the legacy 4-slot shape compares
    # NOTE: keys of different shapes are never mixed within one
    # invocation — this assertion pins that the cap logic alone does
    # not block an in-cap improvement (rounds=1 < max_rounds=2).
    assert v == CONTINUE


def test_p67_a_stalled_round_2_stays_stalled():
    """A round-2 key that is not strictly better stalls regardless of
    the grant conditions (the grant extends the CAP, not the
    progress rule)."""
    st = _state_after_two_rounds()
    lineage = RootLineage(original=(("a.py", "foo"),))
    assert st.post_repair_verdict(
        _k(persistent=0, unrelated=0), _k(persistent=0),
        lineage=lineage, cumulative_scope=1) == STALL


def test_p67_denial_reasons_name_each_failed_condition():
    """The census must distinguish a condition-denial from a plain cap
    exhaustion: the reasons name EACH failed condition, and an empty
    list means the third round is earned."""
    st = _state_after_two_rounds()
    lineage = RootLineage(original=(("a.py", "foo"),))
    reasons = st.third_round_denial_reasons(
        _k(persistent=1, unrelated=2, obl=3, res=1), _k(obl=2, res=0),
        lineage, cumulative_scope=99)
    assert any("persists" in r for r in reasons)
    assert any("unrelated" in r for r in reasons)
    assert any("obligations regressed" in r for r in reasons)
    assert any("residuals regressed" in r for r in reasons)
    assert any("exploded" in r for r in reasons)
    assert st.third_round_denial_reasons(
        _k(persistent=0, unrelated=0), _k(), lineage,
        cumulative_scope=1) == []
    # no lineage: the named reason is the absence of the anchor
    assert st.third_round_denial_reasons(_k(), _k(), None, 0) == \
        ["no lineage"]


# ---------------------------------------------------------------------------
# S30-154a: THE PROBLEM-PACE BOUNDS. duckdb-0063's spin: ~62 single-root
# problems each spent one model call banking an accepted operation, and
# build_repair_plan then declined the WHOLE plan (op count > 6) — doomed
# from the 7th banked app, ~55 more calls followed. The problems loop is
# now bank-bounded (MAX_PLAN_OPERATIONS), count-bounded (2x capacity),
# and wall-bounded (CAUSAL_REPAIR_WALL_CEILING_S).
# ---------------------------------------------------------------------------

class _SpinOrch:
    """A minimal orchestrator shell driving _try_causal_repair with the
    cluster machinery faked at the module level (the method imports its
    helpers function-locally, so module-attr monkeypatching applies)."""

    def __init__(self, real_orch, n_problems, model_apps=1):
        self._real = real_orch
        self.n_problems = n_problems
        self.model_calls = 0
        self.model_apps = model_apps

    def __getattr__(self, name):
        return getattr(self._real, name)


def _spin_journal_events(orch):
    return [json.loads(ln) for ln in
            orch.paths.journal.read_text(encoding="utf-8").splitlines()]


def test_bank_full_bounds_the_spin(tmp_path, monkeypatch):
    """20 single-root problems whose model repairs each bank one op:
    the loop stops at the plan capacity (6 banked), journals
    causal_repair_bank_full with the truncation counts, and the plan
    builder sees at most the bankable set — never 20 model calls for a
    plan guaranteed to decline."""
    import capybase.cluster_repair as cr_mod
    import capybase.coalesce as co_mod
    import capybase.repair_graph as rg_mod
    import capybase.orchestrator as orch_mod
    from types import SimpleNamespace as NS

    repo = _golden_repo(tmp_path, "spinbank")
    cfg = _config(repo, GATE)
    real = Orchestrator(cfg, repo=str(repo), resolution_engine=None)

    def fake_coalesce(keys, diagnostics, clusters):
        return [
            NS(keys=(k,), evidence=(f"e{i}",),
               diagnostics=[d],
               cluster=NS(file_paths={f"f{i}.py"}, edits=[1], symbols=[]))
            for i, (k, d) in enumerate(zip(keys, diagnostics))
        ]

    def fake_graph(*_a, **_k):
        return NS(nodes={}, edges=[], expanded_tier=99,
                   ensure_include_tier=lambda: None)

    def fake_attempt(*_a, **_k):
        return []  # determinism declines — the model path is the spender

    apps_banked = []

    def fake_model_repair(self, cluster, graph, roots, cand, target):
        apps_banked.append(1)
        return [NS(file=next(iter(cluster.file_paths)),
                   mechanism="typed_UPDATE_CALL", evidence=["e"],
                   new_text="x = 1\n", rewrites=[], changed_lines=[1])]
    monkeypatch.setattr(co_mod, "coalesce_roots", fake_coalesce)
    monkeypatch.setattr(rg_mod, "build_repair_graph", fake_graph)
    monkeypatch.setattr(rg_mod, "extract_repair_cluster",
                        lambda *a, **k: NS(file_paths={"f.py"}, edits=[1],
                                           symbols=[]))
    monkeypatch.setattr(cr_mod, "attempt_cluster_repairs", fake_attempt)
    monkeypatch.setattr(orch_mod.Orchestrator, "_causal_model_repair",
                        fake_model_repair)
    # delta plumbing: 20 root diagnostics, a gate command, and the
    # downstream plan builder declining (the E4 shape — with the caps
    # it now declines SIX banked ops, not twenty)
    real._last_causal_delta = NS(
        root_new_diagnostics=[
            NS(path=f"f{i}.py", symbol=f"sym{i}", severity="error",
               message=f"err {i}") for i in range(20)])
    real._last_gate_cmd = "true"
    monkeypatch.setattr(cr_mod, "build_repair_plan",
                        lambda *_a, **_k: None)

    result = NS(units_by_path={})
    got = orch_mod.Orchestrator._try_causal_repair(real, result)
    assert got is False  # the honest decline (plan builder said no)
    assert len(apps_banked) == 6, len(apps_banked)  # the capacity, not 20
    events = _spin_journal_events(real)
    bank = [e for e in events if e["event_type"] == "causal_repair_bank_full"]
    assert bank, "the truncation must be journaled"
    assert bank[0]["payload"]["problems_total"] == 20
    assert bank[0]["payload"]["banked"] == 6
    assert bank[0]["payload"]["problems_processed"] == 6


def test_problem_cap_bounds_a_decline_stream(tmp_path, monkeypatch):
    """A pure decline stream banks nothing — the problem-count bound
    (2x plan capacity) is what stops it."""
    import capybase.cluster_repair as cr_mod
    import capybase.coalesce as co_mod
    import capybase.repair_graph as rg_mod
    import capybase.orchestrator as orch_mod
    from types import SimpleNamespace as NS

    repo = _golden_repo(tmp_path, "spindecl")
    cfg = _config(repo, GATE)
    real = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    asks = []

    def fake_coalesce(keys, diagnostics, clusters):
        return [
            NS(keys=(k,), evidence=(),
               diagnostics=[d],
               cluster=NS(file_paths={f"f{i}.py"}, edits=[1], symbols=[]))
            for i, (k, d) in enumerate(zip(keys, diagnostics))
        ]

    monkeypatch.setattr(co_mod, "coalesce_roots", fake_coalesce)
    monkeypatch.setattr(rg_mod, "build_repair_graph",
                        lambda *_a, **_k: NS(
                            nodes={}, edges=[], expanded_tier=99,
                            ensure_include_tier=lambda: None))
    monkeypatch.setattr(rg_mod, "extract_repair_cluster", lambda *a, **k: NS(file_paths={"f.py"}, edits=[], symbols=[]))
    monkeypatch.setattr(cr_mod, "attempt_cluster_repairs", lambda *_a, **_k: [])
    monkeypatch.setattr(
        orch_mod.Orchestrator, "_causal_model_repair",
        lambda self, *a, **k: asks.append(1) or [])
    real._last_causal_delta = NS(
        root_new_diagnostics=[
            NS(path=f"f{i}.py", symbol=f"s{i}", severity="error",
               message="e") for i in range(30)])
    real._last_gate_cmd = "true"

    result = NS(units_by_path={})
    got = orch_mod.Orchestrator._try_causal_repair(real, result)
    assert got is False
    assert len(asks) == 12, len(asks)  # the problem cap, not 30
    events = _spin_journal_events(real)
    cap = [e for e in events if e["event_type"] == "causal_repair_problem_cap"]
    assert cap and cap[0]["payload"]["problems_total"] == 30
    assert cap[0]["payload"]["problems_processed"] == 12


def test_wall_ceiling_stops_the_ladder(tmp_path, monkeypatch):
    """The invocation wall ceiling: with the binding at ~0 the first
    problem check fires causal_repair_wall_stop and the invocation
    returns promptly (the 33-minute spin class, backstopped)."""
    import capybase.cluster_repair as cr_mod
    import capybase.coalesce as co_mod
    import capybase.repair_graph as rg_mod
    import capybase.orchestrator as orch_mod
    from types import SimpleNamespace as NS

    repo = _golden_repo(tmp_path, "spinwall")
    cfg = _config(repo, GATE)
    real = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    monkeypatch.setattr(orch_mod, "_CAUSAL_REPAIR_WALL_CEILING_S", 0.0)
    monkeypatch.setattr(
        co_mod, "coalesce_roots",
        lambda keys, diagnostics, clusters: [
            NS(keys=(k,), evidence=(), diagnostics=[d],
               cluster=NS(file_paths={"f.py"}, edits=[1], symbols=[]))
            for k, d in zip(keys, diagnostics)])
    monkeypatch.setattr(rg_mod, "build_repair_graph",
                        lambda *_a, **_k: NS(
                            nodes={}, edges=[], expanded_tier=99,
                            ensure_include_tier=lambda: None))
    monkeypatch.setattr(rg_mod, "extract_repair_cluster",
                        lambda *a, **k: NS(file_paths={"f.py"}, edits=[1],
                                           symbols=[]))
    real._last_causal_delta = NS(
        root_new_diagnostics=[NS(path="f.py", symbol="s",
                                 severity="error", message="e")])
    real._last_gate_cmd = "true"
    calls = []
    monkeypatch.setattr(
        orch_mod.Orchestrator, "_causal_model_repair",
        lambda self, *a, **k: calls.append(1) or [])

    result = NS(units_by_path={})
    got = orch_mod.Orchestrator._try_causal_repair(real, result)
    assert got is False
    assert calls == []  # stopped BEFORE the model path
    events = _spin_journal_events(real)
    stop = [e for e in events if e["event_type"] == "causal_repair_wall_stop"]
    # RR-F-04-REVIEW: the ceiling is 0 so the FIRST check stops; the
    # elapsed assert tolerates scheduler jitter under a loaded gate
    # (round(elapsed, 1) read 0.1+ once in a full-suite run — the
    # promptness property is pinned, not the exact 0.0).
    assert stop and stop[0]["payload"]["elapsed_s"] <= 0.5


def _banked_round_orch(tmp_path, monkeypatch, round_word, diag_path="f.py"):
    """The causal loop on a golden repo, its graph, plan and verification
    stubbed: round 0 applies a plan and earns CONTINUE, round 1 declines.
    The pre-apply round gate answers ``round_word`` — a word, or a
    callable answering one. The root diagnostic names ``diag_path``."""
    import capybase.cluster_repair as cr_mod
    import capybase.coalesce as co_mod
    import capybase.orchestrator as orch_mod
    import capybase.repair_graph as rg_mod
    import capybase.repair_loop as rl_mod
    from types import SimpleNamespace as NS
    from capybase.repair_loop import CONTINUE

    repo = _golden_repo(tmp_path, "rr28-banked")
    cfg = _config(repo, "true")
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)

    _diag = NS(path=diag_path, symbol="s", severity="error", message="e")
    _cluster = NS(file_paths={"f.py"}, edits=[1], symbols=[])
    monkeypatch.setattr(
        co_mod, "coalesce_roots",
        lambda keys, diagnostics, clusters: [
            NS(keys=(k,), evidence=(), diagnostics=[d], cluster=_cluster)
            for k, d in zip(keys, diagnostics)])
    monkeypatch.setattr(rg_mod, "build_repair_graph",
                        lambda *_a, **_k: NS(
                            nodes={}, edges=[], expanded_tier=99,
                            ensure_include_tier=lambda: None))
    monkeypatch.setattr(rg_mod, "extract_repair_cluster",
                        lambda *a, **k: _cluster)
    monkeypatch.setattr(rg_mod, "edits_from_diffs",
                        lambda *a, **k: [])
    _app = NS(
        file="manager.py",
        new_text=("class DatabaseManager:\n"
                  "    def Repaired(self):\n"
                  "        return 'repaired'\n"),
        mechanism="stub", evidence=("e",), changed_lines=(1,),
        rewrites=(("HasDefaultDatabase", "Repaired"),))
    _plan = NS(plan_id="p1", origin="model", operations=[_app],
               expected_effect="eliminate D0", scope=("manager.py",))
    monkeypatch.setattr(cr_mod, "attempt_cluster_repairs",
                        lambda *a, **k: [])
    monkeypatch.setattr(cr_mod, "build_repair_plan",
                        lambda *a, **k: _plan)
    monkeypatch.setattr(cr_mod, "verify_plan", lambda *a, **k: [])
    monkeypatch.setattr(cr_mod, "repair_erases_edits",
                        lambda a, e: [])

    class _State:
        def __init__(self):
            self.rounds = 0
            self.max_rounds = 2

        def verdict(self, fp, n):
            return round_word() if callable(round_word) else round_word

        def record(self, fp, key):
            self.rounds += 1

        def post_repair_verdict(self, *a, **k):
            return CONTINUE
    monkeypatch.setattr(rl_mod, "LoopState", _State)
    monkeypatch.setattr(rl_mod, "candidate_fingerprint",
                        lambda d: "fp")
    monkeypatch.setattr(rl_mod, "delta_progress_key",
                        lambda *a, **k: (0, 0))
    monkeypatch.setattr(rl_mod, "lineage_progress_key",
                        lambda *a, **k: (0, 0))
    monkeypatch.setattr(orch_mod, "_run_shadows",
                        lambda *a, **k: None)

    model_calls = {"n": 0}

    def _model_repair(cluster, graph, roots, cand, target):
        model_calls["n"] += 1
        return [_app] if model_calls["n"] == 1 else []
    orch._causal_model_repair = _model_repair
    orch._portfolio_chooser = lambda: None
    orch._repair_registry = lambda: None
    orch._run_tests = lambda label, result, causal_decides=False: False
    orch._last_causal_delta = NS(root_new_diagnostics=[_diag])
    orch._last_gate_cmd = "true"
    return orch, repo


def test_rr_f28_banked_mutation_restored_on_later_decline(
        tmp_path, monkeypatch):
    """RR-F-28: round 0 applies a plan and earns CONTINUE (progress);
    round 1 declines. The old flow exited False with round 0's banked,
    gate-failing mutation STAGED on disk and in the index — the caller
    judged a mutated tree. The invocation-level snapshot restores the
    pre-seam state byte/OID-identically at every decline exit."""
    orch, repo = _banked_round_orch(tmp_path, monkeypatch, "proceed")

    before_tree = git(repo, "write-tree").stdout.strip()
    before_bytes = (repo / "manager.py").read_bytes()
    before_status = git(repo, "status", "--porcelain").stdout

    out = orch._try_causal_repair(StepResult(step_index=1))
    assert out is False
    kinds = [e["event_type"] for e in _spin_journal_events(orch)]
    assert "causal_repair_round" in kinds        # round 0 DID apply+stage
    assert "causal_repair_declined" in kinds     # round 1 declined
    assert "causal_repair_rolled_back" in kinds  # the invocation restore
    # byte/OID identical to the pre-invocation state
    assert (repo / "manager.py").read_bytes() == before_bytes
    assert git(repo, "write-tree").stdout.strip() == before_tree
    assert git(repo, "status", "--porcelain").stdout == before_status


def test_the_healthy_round_is_read_in_the_module_s_own_word(
        tmp_path, monkeypatch):
    """The round gate's sixth decision is the repair-loop module's word
    for a healthy round, and the orchestrator reads that word — it
    used to keep a spelling of its own beside the module's closed
    vocabulary. Rename either and every healthy round restored the
    initial state as a stall."""
    import capybase.repair_loop as rl_mod
    monkeypatch.setattr(rl_mod, "PROCEED", "go on", raising=False)
    orch, _repo = _banked_round_orch(
        tmp_path, monkeypatch, lambda: rl_mod.PROCEED)
    orch._try_causal_repair(StepResult(step_index=1))
    kinds = [e["event_type"] for e in _spin_journal_events(orch)]
    assert "causal_repair_round" in kinds, kinds      # round 0 applied
    assert "causal_repair_stalled" not in kinds, kinds
    assert "causal_repair_declined" in kinds          # round 1 declined


def test_the_round_gate_answers_the_module_s_own_word(monkeypatch):
    """``LoopState.verdict`` speaks the constant, not a literal."""
    import capybase.repair_loop as rl_mod
    state = LoopState(max_rounds=2)
    monkeypatch.setattr(rl_mod, "PROCEED", "go on", raising=False)
    assert state.verdict("fp1", applications=1) == "go on"


def test_a_failed_tree_read_declines_the_path_instead_of_a_deletion(
        tmp_path, monkeypatch):
    """A causal round reads HEAD's tree for each path's target text.
    ``read_blob`` answers None for a path the tree does not hold AND
    for a read that failed; mapped to "" the failure read as a file
    HEAD never held, and the diff derived the candidate's whole text
    as an addition — a repair the round could act on. The worktree arm
    guards the same conflation; the tree arm asks the tree before it
    maps."""
    import capybase.repair_graph as rg_mod
    orch, _repo = _banked_round_orch(
        tmp_path, monkeypatch, "proceed", diag_path="manager.py")
    seen = {}
    monkeypatch.setattr(rg_mod, "edits_from_diffs",
                        lambda target, cand, **_k: seen.update(
                            target=dict(target), cand=dict(cand)) or [])
    monkeypatch.setattr(orch.git, "read_blob", lambda rev, path: None)
    orch._try_causal_repair(StepResult(step_index=1))
    assert seen, "the round derived no edits"
    # HEAD's tree names manager.py and its blob would not read
    assert "manager.py" not in seen["target"], seen["target"]
    assert "manager.py" not in seen["cand"], seen["cand"]


def test_an_unread_new_file_is_still_the_candidate_s_addition(
        tmp_path, monkeypatch):
    """The other half of the same read: a path HEAD's tree does not
    name reads as absent — the diff states the candidate's addition,
    as it always did."""
    import capybase.repair_graph as rg_mod
    orch, repo = _banked_round_orch(
        tmp_path, monkeypatch, "proceed", diag_path="brand_new.py")
    (repo / "brand_new.py").write_text("added = 1\n")
    seen = {}
    monkeypatch.setattr(rg_mod, "edits_from_diffs",
                        lambda target, cand, **_k: seen.update(
                            target=dict(target), cand=dict(cand)) or [])
    orch._try_causal_repair(StepResult(step_index=1))
    assert seen["target"].get("brand_new.py") == ""
    assert seen["cand"].get("brand_new.py") == "added = 1\n"


def test_a_rollback_puts_the_gate_s_stashes_back_with_the_tree(
        tmp_path, monkeypatch):
    """sea-orm-history-0021, twice: a repair round was applied, its gate
    failed worse, and the invocation restore put the pre-seam tree back.
    The gate's own stashes still held the undone round's failing lines,
    and the side-take reopen, entered next, showed the model an error
    from a tree that no longer existed. The tree comes back together
    with what the last gate had said about it."""
    import capybase.cluster_repair as cr_mod
    import capybase.coalesce as co_mod
    import capybase.orchestrator as orch_mod
    import capybase.repair_graph as rg_mod
    import capybase.repair_loop as rl_mod
    from types import SimpleNamespace as NS
    from capybase.test_execution import _SuiteRun

    repo = _golden_repo(tmp_path, "rollback-stashes")
    cfg = _config(repo, "true")
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)

    _diag = NS(path="f.py", symbol="s", severity="error", message="e")
    _cluster = NS(file_paths={"f.py"}, edits=[1], symbols=[])
    monkeypatch.setattr(
        co_mod, "coalesce_roots",
        lambda keys, diagnostics, clusters: [
            NS(keys=(k,), evidence=(), diagnostics=[d], cluster=_cluster)
            for k, d in zip(keys, diagnostics)])
    monkeypatch.setattr(
        rg_mod, "build_repair_graph",
        lambda *_a, **_k: NS(
            nodes={}, edges=[], expanded_tier=99,
            ensure_include_tier=lambda: None))
    monkeypatch.setattr(rg_mod, "extract_repair_cluster",
                        lambda *a, **k: _cluster)
    monkeypatch.setattr(rg_mod, "edits_from_diffs",
                        lambda *a, **k: [])
    _app = NS(
        file="manager.py",
        new_text=("class DatabaseManager:\n"
                  "    def Repaired(self):\n"
                  "        return 'repaired'\n"),
        mechanism="stub", evidence=("e",), changed_lines=(1,),
        rewrites=(("HasDefaultDatabase", "Repaired"),))
    _plan = NS(plan_id="p1", origin="model", operations=[_app],
               expected_effect="eliminate D0", scope=("manager.py",))
    monkeypatch.setattr(
        cr_mod, "attempt_cluster_repairs", lambda *a, **k: [])
    monkeypatch.setattr(
        cr_mod, "build_repair_plan", lambda *a, **k: _plan)
    monkeypatch.setattr(cr_mod, "verify_plan", lambda *a, **k: [])
    monkeypatch.setattr(cr_mod, "repair_erases_edits",
                        lambda a, e: [])

    class _State:
        def __init__(self):
            self.rounds = 0
            self.max_rounds = 2

        def verdict(self, fp, n):
            return "proceed"

        def record(self, fp, key):
            self.rounds += 1

        def post_repair_verdict(self, *a, **k):
            return STALL
    monkeypatch.setattr(rl_mod, "LoopState", _State)
    monkeypatch.setattr(rl_mod, "candidate_fingerprint",
                        lambda d: "fp")
    monkeypatch.setattr(rl_mod, "delta_progress_key",
                        lambda *a, **k: (0, 0))
    monkeypatch.setattr(rl_mod, "lineage_progress_key",
                        lambda *a, **k: (0, 0))
    monkeypatch.setattr(orch_mod, "_run_shadows",
                        lambda *a, **k: None)

    def _gate_said(line):
        """One failing line, left where the gates leave theirs: the
        suite stage's own writer."""
        record = _SuiteRun(outcome="fail", passed=False, returncode=1,
                           duration_s=0.0, sha=None, failing=[line], tail="",
                           delta=None, errors=[line],
                           reason="suite gate failed: " + line,
                           verdict_text=line)
        orch._suite_stage_apply(StepResult(step_index=1), "true", record)

    _gate_said("manager.py:1:1: error: the tree's own failure")
    orch._last_causal_delta = NS(root_new_diagnostics=[_diag])
    orch._last_gate_cmd = "true"
    _entry_delta = orch._last_causal_delta
    gates = {"n": 0}

    def _run_tests(label, result, causal_decides=False):
        gates["n"] += 1
        _gate_said("manager.py:9:9: error: the undone round's failure")
        return False
    orch._run_tests = _run_tests
    orch._causal_model_repair = lambda *a, **k: [_app]
    orch._portfolio_chooser = lambda: None
    orch._repair_registry = lambda: None

    out = orch._try_causal_repair(StepResult(step_index=1))
    assert out is False
    kinds = [e["event_type"] for e in _spin_journal_events(orch)]
    assert "causal_repair_round" in kinds
    assert "causal_repair_rolled_back" in kinds
    assert "causal_repair_stalled" in kinds
    assert gates["n"] >= 1            # the round's gate ran, and said its piece
    assert orch._last_gate_error_lines == [
        "manager.py:1:1: error: the tree's own failure"]
    assert orch._last_gate_reason == (
        "suite gate failed: manager.py:1:1: error: the tree's own failure")
    assert orch._last_attributed_merge_errors == [
        "manager.py:1:1: error: the tree's own failure"]
    assert orch._last_causal_delta is _entry_delta
    assert orch._last_gate_cmd == "true"


def test_rr5_25_unmeasured_failed_gate_never_earns_progress():
    """RR5-25 (wiring half; fails pre-fix): when the re-gate FAILS and
    causal validation produced no delta (fail-open, disabled, or
    nothing parseable), the site synthesized the PERFECT lineage key
    (persistent=0, unrelated=0) — strictly less than any measured
    prev_key — so post_repair_verdict returned CONTINUE and the loop
    iterated on broken state it had no evidence about (and the P75
    journal booked phantom root eliminations). The synthesis is now
    EQUALITY (prev_key) on the failed-unmeasured shape: equality is a
    STALL — the loop restores and escalates honestly."""
    import inspect
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._try_causal_repair)
    # RR57-22: the pin anchors the SEMANTIC shape (a conditional
    # expression whose arms carry the previous key and a fresh
    # synthesis), not a local's spelling — a rename broke the old
    # substring with no behavior change.
    import re as _re_pin
    assert _re_pin.search(
        r"\w+ if not \w+ else\s+lineage_progress_key", src), (
        "the unmeasured failed gate must synthesize the PREVIOUS key "
        "(equality -> STALL), not the perfect key")
    # the contract through the real verdict: equality never continues
    from capybase.repair_loop import LoopState, STALL
    s = LoopState(max_rounds=2)
    prev_key = (2, 1, 0, 0, 0, 0)         # a measured, dirty key
    assert s.post_repair_verdict(prev_key, prev_key) == STALL
    # and the phantom shape it must never be: the perfect key CONTINUES
    # against any dirty prev_key — exactly why synthesizing it was a bug
    from capybase.repair_loop import CONTINUE
    assert s.post_repair_verdict((0, 0, 0, 0, 0, 0), prev_key) == CONTINUE


def test_rr12_52_identifier_rewrites_use_boundaries():
    """RR12-52 (fails pre-fix): the obligation guard dispatched on
    whether the whole-word form HAPPENED to match — an identifier
    rename (ctx -> exec_ctx) whose old name rides as a SUBSTRING of
    another identifier (init_ctx) fell into the plain-containment
    branch, rewrote expected to init_exec_ctx, and the guard falsely
    rejected the valid rename (the applier's own _rewrite_identifier
    boundaries had left init_ctx untouched). The dispatch is on the
    PAIR'S SHAPE now: identifier-shaped pairs always take word
    boundaries; call-text pairs keep containment."""
    from types import SimpleNamespace as NS
    from capybase.cluster_repair import repair_erases_edits
    app = NS(file="a.c", rewrites=[("ctx", "exec_ctx")],
             new_text="ctx_old = exec_ctx(q);\nint k = init_ctx(y);\n")
    edits = [NS(id="e1", file="a.c", before="x",
                after="int k = init_ctx(y);")]
    assert repair_erases_edits(app, edits) == []
    # a whole-word occurrence still rewrites (the genuine rename case)
    app2 = NS(file="a.c", rewrites=[("ctx", "exec_ctx")],
              new_text="r = exec_ctx(1);\n")
    edits2 = [NS(id="e2", file="a.c", before="x", after="r = ctx(1);")]
    assert repair_erases_edits(app2, edits2) == []
    # call-text rewrites keep containment semantics
    app3 = NS(file="a.c", rewrites=[("foo(x)", "bar(x)")],
              new_text="int r = bar(x);\n")
    edits3 = [NS(id="e3", file="a.c", before="x", after="int r = foo(x);")]
    assert repair_erases_edits(app3, edits3) == []


def test_rr12_53_lineage_advances_and_call_rewrites_join():
    """RR12-53 (fails pre-fix): the root lineage stayed frozen at round
    0 while the frontier moved — round 2's key measured against the
    already-eliminated round-0 roots: a STALLED round 2 read
    persistent=0 (falsely granting the conditional third round), and a
    round 2 that legitimately eliminated the revealed root read its
    scope growth as fresh regression (falsely stalling + rolling back).
    And note_rewrite_family's exact-match test was a NO-OP for
    call/region rewrites (full expressions, not bare identifiers) —
    the new call form's symbol read as an unrelated root."""
    from types import SimpleNamespace as NS
    from capybase.repair_loop import RootLineage, delta_progress_key
    # LEG 1: the advance — a stalled round 2 counts persistent
    lin = RootLineage(original=(("a.c", "R0"),))
    lin.note_rewrite_family([("R0()", "R1()")])
    d1 = NS(root_new_diagnostics=[
        NS(path="a.c", symbol="R1", severity="error")])
    lin.advance(d1.root_new_diagnostics)
    k = delta_progress_key(d1, lineage=lin, cumulative_scope=0)
    assert k[0] == 1, f"a stalled round-2 root is persistent; got {k}"
    # LEG 2: a call rewrite whose old side mentions the family name —
    # the new call form's symbol is downstream, not unrelated
    lin2 = RootLineage(original=(("db.go", "HasDefaultDatabase"),))
    lin2.note_rewrite_family(
        [("db.HasDefaultDatabase(ctx)", "db.GetDefaultDatabase(ctx)")])
    d2 = NS(root_new_diagnostics=[
        NS(path="db.go", symbol="GetDefaultDatabase", severity="error")])
    assert delta_progress_key(d2, lineage=lin2)[1] == 0
    # a name in NEITHER side of the rewrite stays unrelated (the new
    # side's tokens db/ctx DO join — the revealed frontier may name the
    # new call form's qualifiers; old-side-only bystanders cannot)
    d3 = NS(root_new_diagnostics=[
        NS(path="other.go", symbol="totally_other", severity="error")])
    assert delta_progress_key(d3, lineage=lin2)[1] == 1


def test_rf23_projection_helper_is_the_one_law():
    """RF-23 (the RR12-52 law centralized): identifier-shaped pairs
    project on word boundaries — an old name inside a longer
    identifier stays untouched; non-identifier pairs (call texts) keep
    exact-substring semantics; absent and empty olds are no-ops. And
    BOTH former inline copies route through the helper — the guard's
    and the orchestrator's obligations accounting (the drift-back
    hazard is the whole point of the extraction)."""
    from capybase.cluster_repair import project_expected_after_rewrites as P
    # identifier: boundary-true occurrence rewrites, the substring
    # inside init_ctx does NOT
    assert P("r = ctx(1); int k = init_ctx(y);",
             [("ctx", "exec_ctx")]) == "r = exec_ctx(1); int k = init_ctx(y);"
    # call text: exact substring replacement
    assert P("int r = foo(x);", [("foo(x)", "bar(x)")]) == "int r = bar(x);"
    # absent old and empty old are no-ops
    assert P("unchanged", [("absent", "x"), ("", "y")]) == "unchanged"
    # the wiring: both sites call the shared helper, no inline dispatch
    import inspect
    from capybase import cluster_repair, orchestrator
    guard_src = inspect.getsource(cluster_repair.repair_erases_edits)
    assert "project_expected_after_rewrites(" in guard_src
    assert "_IDENT_LINE_RE.fullmatch" not in guard_src
    orch_src = inspect.getsource(
        orchestrator.Orchestrator._try_causal_repair)
    assert "project_expected_after_rewrites(" in orch_src
    assert 're.fullmatch(r"[A-Za-z_]\\w*", o2)' not in orch_src


def test_obligations_accounting_projects_within_the_operation_s_scope():
    """The obligations accounting hands the projection the operation's
    changed lines, mapped into the edit's after-text by the guard's own
    mapping. It called the projection with no scope: a rename confined to
    its stale lines left the edit's other lines standing in the applied
    text, the unscoped projection rewrote them too, and the preserved
    obligation counted as regressed — into the progress key."""
    import inspect
    from capybase import cluster_repair, orchestrator

    loop = inspect.getsource(orchestrator.Orchestrator._try_causal_repair)
    seat = loop.split("obl_preserved = obl_regressed = 0", 1)[1][:3000]
    call = seat.index("project_expected_after_rewrites(")
    window = seat[call:call + 400]
    assert "target_lines=changed_lines_in_after(" in window
    assert "changed_lines" in window          # the operation's own scope
    guard = inspect.getsource(cluster_repair.repair_erases_edits)
    assert "changed_lines_in_after(" in guard      # one mapping, two readers


def test_rr17_43_the_obligation_slots_reach_the_third_round_gate():
    """RR17-43 (fails pre-fix): delta_progress_key never fed
    unsatisfied_obligations/unresolved_residuals — both slots
    defaulted 0 since P66, so third_round_denial_reasons'
    'obligations regressed' / 'residuals regressed' checks were
    structurally dead (0 > 0 never fires) and a regressing candidate
    earned its third round unconditionally. The slots are now
    CALLER-fed (the orchestrator's per-round obligation accounting)
    — the DeltaReport carries no such fields (the blueprint's
    getattr(delta, ...) was a no-op on the live structure)."""
    from types import SimpleNamespace as NS
    from capybase.repair_loop import delta_progress_key

    delta = NS(root_new_diagnostics=[])
    prev = delta_progress_key(delta, unsatisfied_obligations=1)
    new = delta_progress_key(delta, unsatisfied_obligations=4)
    assert prev[2] == 1 and new[2] == 4        # slots carry the counts
    assert prev[3] == 0 and new[3] == 0        # residuals default 0

    st = _state_after_two_rounds()
    lineage = RootLineage(original=(("a.py", "foo"),))
    reasons = st.third_round_denial_reasons(new, prev, lineage, 0)
    assert "obligations regressed" in reasons   # pre-fix: unreachable
    # and the no-regression control stays grant-eligible on that axis
    flat = delta_progress_key(delta, unsatisfied_obligations=1)
    reasons2 = st.third_round_denial_reasons(flat, prev, lineage, 0)
    assert "obligations regressed" not in reasons2


# ---------------------------------------------------------------------------
# The transactional contract's floor: the invocation declines over an
# unmerged index — its snapshot takes no tree there, and a declined
# repair would leave the last round's staged text in the index.
# ---------------------------------------------------------------------------

def _banked_round_then_decline(monkeypatch, orch):
    """The doubles of the banked-mutation pin above: round 0 applies and
    stages one repair on manager.py, round 1 declines."""
    import capybase.cluster_repair as cr_mod
    import capybase.coalesce as co_mod
    import capybase.orchestrator as orch_mod
    import capybase.repair_graph as rg_mod
    import capybase.repair_loop as rl_mod
    from types import SimpleNamespace as NS

    _diag = NS(path="f.py", symbol="s", severity="error", message="e")
    _cluster = NS(file_paths={"f.py"}, edits=[1], symbols=[])
    monkeypatch.setattr(
        co_mod, "coalesce_roots",
        lambda keys, diagnostics, clusters: [
            NS(keys=(k,), evidence=(), diagnostics=[d], cluster=_cluster)
            for k, d in zip(keys, diagnostics)])
    monkeypatch.setattr(rg_mod, "build_repair_graph",
                        lambda *_a, **_k: NS(
                            nodes={}, edges=[], expanded_tier=99,
                            ensure_include_tier=lambda: None))
    monkeypatch.setattr(rg_mod, "extract_repair_cluster",
                        lambda *a, **k: _cluster)
    monkeypatch.setattr(rg_mod, "edits_from_diffs",
                        lambda *a, **k: [])
    _app = NS(
        file="manager.py",
        new_text=("class DatabaseManager:\n"
                  "    def Repaired(self):\n"
                  "        return 'repaired'\n"),
        mechanism="stub", evidence=("e",), changed_lines=(1,),
        rewrites=(("HasDefaultDatabase", "Repaired"),))
    _plan = NS(plan_id="p1", origin="model", operations=[_app],
               expected_effect="eliminate D0", scope=("manager.py",))
    monkeypatch.setattr(cr_mod, "attempt_cluster_repairs",
                        lambda *a, **k: [])
    monkeypatch.setattr(cr_mod, "build_repair_plan",
                        lambda *a, **k: _plan)
    monkeypatch.setattr(cr_mod, "verify_plan", lambda *a, **k: [])
    monkeypatch.setattr(cr_mod, "repair_erases_edits",
                        lambda a, e: [])

    class _State:
        def __init__(self):
            self.rounds = 0
            self.max_rounds = 2

        def verdict(self, fp, n):
            return "proceed"

        def record(self, fp, key):
            self.rounds += 1

        def post_repair_verdict(self, *a, **k):
            return CONTINUE
    monkeypatch.setattr(rl_mod, "LoopState", _State)
    monkeypatch.setattr(rl_mod, "candidate_fingerprint",
                        lambda d: "fp")
    monkeypatch.setattr(rl_mod, "delta_progress_key",
                        lambda *a, **k: (0, 0))
    monkeypatch.setattr(rl_mod, "lineage_progress_key",
                        lambda *a, **k: (0, 0))
    monkeypatch.setattr(orch_mod, "_run_shadows",
                        lambda *a, **k: None)

    model_calls = {"n": 0}

    def _model_repair(cluster, graph, roots, cand, target):
        model_calls["n"] += 1
        return [_app] if model_calls["n"] == 1 else []
    orch._causal_model_repair = _model_repair
    orch._portfolio_chooser = lambda: None
    orch._repair_registry = lambda: None
    orch._run_tests = lambda label, result, causal_decides=False: False
    orch._last_causal_delta = NS(root_new_diagnostics=[_diag])
    orch._last_gate_cmd = "true"


def _stage_three_ways(repo: Path, path: str, sides) -> None:
    """The three stages of ``path`` in the index, as a conflicted merge
    leaves a path the policy skipped. The worktree is not written."""
    recs = []
    for stage, text in enumerate(sides, start=1):
        oid = git(repo, "hash-object", "-w", "--stdin",
                  input_text=text).stdout.strip()
        recs.append(f"100644 {oid} {stage}\t{path}\n")
    git(repo, "update-index", "--index-info", input_text="".join(recs))


def test_a_declined_repair_over_an_unmerged_index_leaves_the_index(
        tmp_path, monkeypatch):
    """The repair is entered at the pre-continue gate while a skipped
    path still holds its unmerged entry. There the snapshot's write-tree
    refuses and no tree is taken, so the decline's restore put the
    worktree bytes back and skipped the index: the touched file kept the
    last round's staged text — the bytes the continue commits, judged
    by no gate — while the journal said the rollback happened. The
    invocation declines before anything is applied."""
    repo = _golden_repo(tmp_path, "unmerged-index")
    orch = Orchestrator(_config(repo, "true"), repo=str(repo),
                        resolution_engine=None)
    _banked_round_then_decline(monkeypatch, orch)
    _stage_three_ways(repo, "skipped.py", ("base\n", "ours\n", "theirs\n"))
    assert git(repo, "write-tree", check=False).returncode != 0
    # ^ the refusal the snapshot meets: "error building trees"
    before_bytes = (repo / "manager.py").read_bytes()
    before_entry = git(repo, "ls-files", "-s", "--", "manager.py").stdout
    before_unmerged = git(repo, "ls-files", "-u", "--", "skipped.py").stdout

    assert orch._try_causal_repair(StepResult(step_index=1)) is False

    assert git(repo, "ls-files", "-s", "--", "manager.py").stdout \
        == before_entry                     # pre-fix: the staged repair
    assert git(repo, "ls-files", "-u", "--", "skipped.py").stdout \
        == before_unmerged
    assert (repo / "manager.py").read_bytes() == before_bytes
    events = _spin_journal_events(orch)
    kinds = [e["event_type"] for e in events]
    assert "causal_repair_round" not in kinds        # nothing was applied
    assert "causal_repair_rolled_back" not in kinds  # nothing to roll back
    assert any(e["event_type"] == "causal_repair_declined"
               and e["payload"].get("unmerged") == ["skipped.py"]
               for e in events), kinds
