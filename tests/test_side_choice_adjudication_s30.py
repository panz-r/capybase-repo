"""S30-42: THE SIDE-CHOICE ADJUDICATION — (a) the both-rewrite gate: a
designed one-side take on a both-rewrite shape (churn_ratio below the
asymmetry bar, both sides with real churn — where a one-side take drops
real work) gets ONE whole-side adjudication (the shared prompt:
accept / flip / neither at >= 0.70); the flip substitutes and verifies
the other pristine side. The inert-side shapes keep the designed-take
exemption (the 79-case woven band's protection). (b) THE
ABSTENTION-HANDOFF GUARD: a confident `neither` BINDS the exhaustion
arms — no nearest_side substitution after the semantic layer said no
side is right (duckdb-0094: a confidence-1.0 neither overridden by a
zero-evidence heuristic). The deterministic wrong-take class this
fixes: S30-41's specimens (0012/0046 — per-unit compile validation
cannot see intent; s29 sims reproduced to four decimals)."""

from __future__ import annotations

import tempfile
from pathlib import Path
from types import SimpleNamespace

import capybase.orchestrator as orch_mod
from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.config import Config
from capybase.orchestrator import Orchestrator
from tests.conftest import git

# A both-rewrite file: base 30 scaffold lines; current edits region A;
# replayed edits region B — both sides carry real churn, near-symmetric.
def _mk_texts():
    base = "".join(f"line {i:02d}\n" for i in range(30))
    cur = base.replace("line 08\n", "line 08 cur-edit\n").replace(
        "line 09\n", "line 09 cur-edit\n").replace(
        "line 10\n", "line 10 cur-edit\n")
    rep = base.replace("line 20\n", "line 20 rep-edit\n").replace(
        "line 21\n", "line 21 rep-edit\n").replace(
        "line 22\n", "line 22 rep-edit\n")
    return base, cur, rep


BASE, CUR, REP = _mk_texts()


def _orch():
    repo = Path(tempfile.mkdtemp(prefix="s30-42-")) / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "k.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-qm", "b")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.journal.store_validations = False
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    orch._true_sides = lambda p: ({"current": CUR, "replayed": REP}, BASE)
    return orch


def _patch_stage_sides(fn):
    """Route the module-level _true_stage_sides to the fixture."""
    return lambda git, path: fn(path)


class _Engine:
    def __init__(self, payload=None, error=None):
        self.payload = payload
        self.error = error
        self.calls = 0
        self.config = SimpleNamespace(max_tokens=512)

    def raw_complete(self, prompt, **kw):
        self.calls += 1
        if self.error is not None:
            raise self.error
        import json
        return SimpleNamespace(text=json.dumps(self.payload))


class _Ver:
    def __init__(self):
        pass

    def verify_file(self, *a, **kw):
        return SimpleNamespace(passed=True, warnings=[],
                               hard_failures=[], resolved_text=None)


def _unit():
    return ConflictUnit(
        session_id="s", step_index=1, path="m.txt", language="python",
        unit_id="m.txt:1:0", unit_kind="whole_file", marker_span=None,
        base=ConflictSide(label="BASE", text=BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=CUR),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=REP),
        original_worktree_text=BASE)


def _designed_accepted(unit, text, side="current"):
    return [(unit, CandidateResolution(
        candidate_id=f"m.txt:{side}_only_wf", unit_id=unit.unit_id,
        model_name="whole_file_portfolio", resolved_text=text,
        provenance=f"deterministic_source_{side}_only",
        prompt_version="wf_portfolio.current"))]


def _gate(orch, buffer):
    unit = _unit()
    return orch._both_rewrite_take_gate(
        "m.txt", "python", buffer, _designed_accepted(unit, buffer))


def test_the_gate_flips_on_a_confident_other_side(monkeypatch):
    orch = _orch()
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides", lambda git, path: orch._true_sides(path))
    orch.resolution_engine = _Engine(
        {"choice": "replayed", "confidence": 0.9, "reason": "supersedes"})
    orch.verification = _Ver()
    got = _gate(orch, CUR)  # the designed CURRENT take
    assert isinstance(got, tuple) and got[0] == "flip"
    new_accepted, new_buffer = got[1], got[2]
    assert new_buffer == REP
    assert new_accepted[0][1].provenance == \
        "deterministic_side_flip_adjudicated"
    evs = [e.payload for e in orch.journal.read_events()
           if e.event_type == "side_collapse_flipped"]
    assert evs and evs[0]["from"] == "current" and evs[0]["to"] == "replayed"


def test_the_gate_endorses_keeps_and_neithers(monkeypatch):
    orch = _orch()
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides", lambda git, path: orch._true_sides(path))
    for payload, want in (
            ({"choice": "current", "confidence": 0.9}, "endorsed"),
            ({"choice": "neither", "confidence": 1.0}, "kept_neither"),
            ({"choice": "replayed", "confidence": 0.5}, "kept"),
            (None, "kept")):
        o = _orch()
        monkeypatch.setattr(
            orch_mod, "_true_stage_sides",
            lambda git, path: o._true_sides(path))
        o.resolution_engine = _Engine(
            payload or {"choice": "x", "confidence": 0.1},
            error=RuntimeError("no endpoint") if payload is None else None)
        o.verification = _Ver()
        assert _gate(o, CUR) is None, payload
        evs = [e.payload for e in o.journal.read_events()
               if e.event_type == "side_collapse_adjudicated"]
        assert evs and evs[0]["outcome"] == want, (payload, evs)


def test_the_gate_skips_inert_side_shapes(monkeypatch):
    orch = _orch()
    # one side inert: replayed == base (zero churn) -> not both-rewrite
    orch._true_sides = lambda p: ({"current": CUR, "replayed": BASE}, BASE)
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides", lambda git, path: orch._true_sides(path))
    orch.resolution_engine = _Engine({"choice": "replayed",
                                      "confidence": 0.99})
    assert _gate(orch, CUR) is None
    assert orch.resolution_engine.calls == 0  # the exemption, untouched
def test_the_neither_binds_the_rescue():
    orch = _orch()
    orch._wsr_neither_paths = {"m.txt": orch.step}
    got = orch._try_side_takeover_rescue(
        "m.txt", "python", BASE, [_unit()], CUR)
    assert got is None
    evs = [e.payload for e in orch.journal.read_events()
           if e.event_type == "side_takeover_rescue_declined"]
    assert evs and evs[0]["reason"] == "adjudicated_neither"
    # without the record, the guard does not fire (the arm proceeds
    # to its own decline paths — never this reason)
    orch2 = _orch()
    got2 = orch2._try_side_takeover_rescue(
        "m.txt", "python", BASE, [_unit()], CUR)
    reasons = [e.payload.get("reason") for e in orch2.journal.read_events()
               if e.event_type == "side_takeover_rescue_declined"]
    assert "adjudicated_neither" not in reasons


def test_the_adjudication_helper_parses_and_fails_closed():
    orch = _orch()
    orch.resolution_engine = _Engine(
        {"choice": "neither", "confidence": 1.0, "reason": "woven"})
    adj = orch._adjudicate_whole_side_pick(
        "m.txt", "python", BASE, {"current": CUR, "replayed": REP})
    assert adj == {"choice": "neither", "confidence": 1.0,
                   "reason": "woven"}
    orch.resolution_engine = _Engine(error=RuntimeError("down"))
    assert orch._adjudicate_whole_side_pick(
        "m.txt", "python", BASE, {}) is None


def test_the_neither_binds_same_step_only(monkeypatch):
    """S30-42b: the binding is keyed path -> STEP — a later step's
    re-conflict of the same path is new content and a stale neither
    must not bind it."""
    orch = _orch()
    orch.step = 2
    orch._wsr_neither_paths = {"m.txt": 1}  # adjudicated in step 1
    got = orch._try_side_takeover_rescue(
        "m.txt", "python", BASE, [_unit()], CUR)
    reasons = [e.payload.get("reason") for e in orch.journal.read_events()
               if e.event_type == "side_takeover_rescue_declined"]
    assert "adjudicated_neither" not in reasons  # the stale one inert
    # same step: binds
    orch2 = _orch()
    orch2.step = 3
    orch2._wsr_neither_paths = {"m.txt": 3}
    assert orch2._try_side_takeover_rescue(
        "m.txt", "python", BASE, [_unit()], CUR) is None
    reasons2 = [e.payload.get("reason")
                for e in orch2.journal.read_events()
                if e.event_type == "side_takeover_rescue_declined"]
    assert "adjudicated_neither" in reasons2


def test_the_adjudication_latches_per_path(monkeypatch):
    """S30-42b: ONE adjudication per path per session — repair-loop
    re-entry must not re-bill a verdict the unchanged sides cannot
    change."""
    orch = _orch()
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides", lambda git, path: orch._true_sides(path))
    engine = _Engine({"choice": "current", "confidence": 0.9})
    orch.resolution_engine = engine
    orch.verification = _Ver()
    from types import SimpleNamespace as _NS
    result = _NS(escalated=False, reason="")
    unit = _unit()
    for _ in range(2):  # two passes over the same file
        got = orch._check_side_collapse(
            "m.txt", "python", [unit], CUR, result,
            accepted=_designed_accepted(unit, CUR))
        assert got is False
    assert engine.calls == 1  # the second pass rode the latch
    adjudicated = [e.payload for e in orch.journal.read_events()
                   if e.event_type == "side_collapse_adjudicated"]
    assert len(adjudicated) == 1


# -- S30-43: the flip-rescue + the adjudicator's evidence --


def test_the_side_failure_block_rends_and_stays_honest():
    from capybase.orchestrator import _side_failure_block
    assert _side_failure_block(None) == ""
    assert _side_failure_block({}) == ""
    out = _side_failure_block({
        "current": ["passes validation standalone"],
        "replayed": ["line 55: method 'custom_options' defined "
                     "more than once in the same scope"],
    })
    assert "CURRENT side itself fails" in out
    assert "custom_options" in out


DUP_TEXT = (
    "struct Wrapper {\n"
    "    int custom_options() { return 1; }\n"
    "    int custom_options() { return 2; }\n"
    "};\n"
    "int tail() { return 3; }\n")


def test_the_flip_dup_eradication_cuts_the_later_block():
    from capybase.orchestrator import _flip_dup_eradication
    from capybase.adapters import structural
    if not structural.is_available("cpp"):
        import pytest
        pytest.skip("abstract parser unavailable")
    failures = [SimpleNamespace(
        message="line 3: method 'custom_options' defined more than "
                "once in the same scope (at lines 2, 3)")]
    out = _flip_dup_eradication("cpp", DUP_TEXT, failures)
    assert out is not None
    assert out.count("custom_options") == 1  # the survivor only
    assert "return 1" in out  # the FIRST kept
    assert "return 2" not in  out  # the later cut
    assert "tail()" in out  # the rest of the file intact
    # the rails: no dup-shaped failure -> None; wrong language -> None
    assert _flip_dup_eradication("cpp", DUP_TEXT, []) is None
    assert _flip_dup_eradication("python", DUP_TEXT, failures) is None


def test_the_gate_retries_the_flip_through_the_repair(monkeypatch):
    """0012's shape: the adjudicator picks the other side; the other
    side fails verify on the duplicate; the eradication repairs it;
    the flip LANDS on the repaired text."""
    orch = _orch()
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides", lambda git, path: orch._true_sides(path))

    class _GateVer:
        def verify_file(self, *a, **kw):
            wt = kw.get("whole_text") or ""
            if kw.get("pristine_side_texts"):
                # the pristine-side probe: the raw side fails on the
                # duplicate; anything repaired passes
                ok = wt.count("custom_options") <= 1
                from capybase.verification import VerificationFailure
                return SimpleNamespace(
                    passed=ok, warnings=[], resolved_text=None,
                    hard_failures=[] if ok else [VerificationFailure(
                        validator="duplicate_definition", severity="error",
                        message="line 3: method 'custom_options' defined "
                                "more than once in the same scope "
                                "(at lines 2, 3)")])
            return SimpleNamespace(passed=True, warnings=[],
                                   hard_failures=[], resolved_text=None)

    orch.verification = _GateVer()
    # the fixture's replayed side carries a genuine duplicate
    dup_rep = REP + (
        "struct D {\n"
        "    int custom_options() { return 1; }\n"
        "    int custom_options() { return 2; }\n"
        "};\n")
    orch._true_sides = lambda p: ({"current": CUR, "replayed": dup_rep}, BASE)
    orch.resolution_engine = _Engine(
        {"choice": "replayed", "confidence": 0.95, "reason": "supersedes"})
    unit = _unit()
    got = orch._both_rewrite_take_gate(  # cpp: the eradication's family
        "m.txt", "cpp", CUR, _designed_accepted(unit, CUR))
    assert isinstance(got, tuple) and got[0] == "flip", got
    assert got[2].count("custom_options") <= 1  # the REPAIRED text
    kinds = [e.event_type for e in orch.journal.read_events()]
    assert "side_collapse_flip_repaired" in kinds
    assert "side_collapse_flipped" in kinds


def test_the_prompt_carries_the_sides_failures(monkeypatch):
    orch = _orch()
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides", lambda git, path: orch._true_sides(path))
    prompts = []

    class _CapEngine(_Engine):
        def raw_complete(self, prompt, **kw):
            prompts.append(prompt)
            return super().raw_complete(prompt, **kw)

    orch.resolution_engine = _CapEngine(
        {"choice": "current", "confidence": 0.9})
    orch.verification = _Ver()
    assert _gate(orch, CUR) is None
    assert prompts and "side itself fails our validators" in prompts[0]


def test_a_repair_that_still_fails_declines_honestly(monkeypatch):
    """The rail: when the eradication's product STILL fails verify,
    the flip declines (flip_declined_verify) — never lands an
    unverified substitution."""
    orch = _orch()
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides", lambda git, path: orch._true_sides(path))

    class _AlwaysFailVer:
        def verify_file(self, *a, **kw):
            from capybase.verification import VerificationFailure
            return SimpleNamespace(
                passed=False, warnings=[], resolved_text=None,
                hard_failures=[VerificationFailure(
                    validator="duplicate_definition", severity="error",
                    message="line 3: method 'x' defined more than "
                            "once in the same scope")])

    orch.verification = _AlwaysFailVer()
    dup_rep = REP + (
        "struct D {\n"
        "    int custom_options() { return 1; }\n"
        "    int custom_options() { return 2; }\n"
        "};\n")
    orch._true_sides = lambda p: ({"current": CUR, "replayed": dup_rep}, BASE)
    orch.resolution_engine = _Engine(
        {"choice": "replayed", "confidence": 0.95, "reason": "sup"})
    got = orch._both_rewrite_take_gate(  # cpp: the eradication's family
        "m.txt", "cpp", CUR, _designed_accepted(_unit(), CUR))
    assert got is None
    kinds = [e.event_type for e in orch.journal.read_events()]
    assert "side_collapse_flip_repaired" in kinds  # the repair ran
    assert "side_collapse_flipped" not in kinds    # but never landed
    adjud = [e.payload for e in orch.journal.read_events()
             if e.event_type == "side_collapse_adjudicated"]
    assert adjud[0]["outcome"] == "flip_declined_verify"


def _orch_with_retention(monkeypatch):
    orch = _orch()
    orch.config.future.enable_series_choice_points = True
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides", lambda git, path: orch._true_sides(path))
    return orch


def test_the_flip_retains_the_original_take(monkeypatch):
    """S30-73: M13-9's retention law at the adjudication seat —
    the flip discards a VALIDATED realization (the original take);
    both sides verified at the same acceptance level, so the
    original take is retained as the unused valid alternative,
    with the adjudication verdict as the pick evidence."""
    orch = _orch_with_retention(monkeypatch)
    orch.resolution_engine = _Engine(
        {"choice": "replayed", "confidence": 0.9, "reason": "supersedes"})
    orch.verification = _Ver()
    got = _gate(orch, CUR)              # the designed CURRENT take
    assert isinstance(got, tuple) and got[0] == "flip"
    store = getattr(orch.journal, "series_choice_points", None)
    assert store is not None
    points = store.points()
    assert len(points) == 1
    p = points[0]
    assert p.accepted_identity == "flip:replayed"
    assert [a.candidate_identity
            for a in p.alternatives] == ["take:current"]
    # the retention journaled with the seat's evidence
    evs = [e.payload for e in orch.journal.read_events()
           if e.event_type == "series_choice_point_retained"]
    assert evs and evs[0]["evidence"]["seat"] == \
        "both_rewrite_adjudication"
    assert evs[0]["evidence"]["flipped_to"] == "replayed"


def test_endorsements_and_neithers_retain_nothing(monkeypatch):
    """Only the FLIP holds two verified candidates at the same
    acceptance level — endorsements (the other side never
    verified) and neithers retain nothing."""
    orch = _orch_with_retention(monkeypatch)
    orch.resolution_engine = _Engine(
        {"choice": "current", "confidence": 0.9, "reason": "right"})
    orch.verification = _Ver()
    got = _gate(orch, CUR)              # endorsed: keep the take
    assert got is False or got is None
    assert getattr(orch.journal, "series_choice_points", None) is None
    orch2 = _orch_with_retention(monkeypatch)
    orch2.resolution_engine = _Engine(
        {"choice": "neither", "confidence": 0.9, "reason": "both bad"})
    orch2.verification = _Ver()
    _gate(orch2, CUR)
    assert getattr(orch2.journal, "series_choice_points", None) is None


def test_the_collapse_seats_share_one_adjudication_event_name(monkeypatch):
    """The both-rewrite take gate and the collapse check are two seats
    of ONE decision family: they journal ONE event name, and the
    payload names the seat — a reader of the family does not track two
    near-identical names."""
    # the take-gate seat (an endorsed take)
    orch = _orch()
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides",
        lambda git, path: orch._true_sides(path))
    orch.resolution_engine = _Engine({"choice": "current",
                                      "confidence": 0.9, "reason": "right"})
    orch.verification = _Ver()
    assert _gate(orch, CUR) is None
    evs = [e.payload for e in orch.journal.read_events()
           if e.event_type == "side_collapse_adjudicated"]
    assert evs and evs[0]["seat"] == "both_rewrite_take_gate"
    assert evs[0]["outcome"] == "endorsed"

    # the collapse-check seat (a detected one-side drop, adjudicated
    # superseded — the silent-accept arm)
    base = "\n".join(f"orig_{i} = {i}" for i in range(40)) + "\n"
    cur = ("\n".join(f"cur_{i} = {i}" for i in range(30)) + "\n"
           + "\n".join(f"orig_{i} = {i}" for i in range(30, 40)) + "\n")
    rep = ("\n".join(f"rep_{i} = {i}" for i in range(30)) + "\n"
           + "\n".join(f"orig_{i} = {i}" for i in range(30, 40)) + "\n")
    o2 = _orch()
    o2._true_sides = lambda p: ({"current": cur, "replayed": rep}, base)
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides",
        lambda git, path: o2._true_sides(path))
    o2._adjudicate_subsumption = lambda *a, **k: {
        "verdict": "superseded", "confidence": 0.95, "reason": "replay"}
    unit = _unit()
    cand = CandidateResolution(
        candidate_id="m.txt:plain", unit_id=unit.unit_id, model_name="m",
        resolved_text=rep, prompt_version="t", provenance="plain_llm")
    from capybase.orchestrator import StepResult
    res = StepResult(step_index=1)
    fired = o2._check_side_collapse(
        "m.txt", "python", [unit], rep, res, accepted=[(unit, cand)])
    assert fired is False
    evs2 = [e.payload for e in o2.journal.read_events()
            if e.event_type == "side_collapse_adjudicated"]
    assert evs2 and evs2[0]["seat"] == "collapse_check"
    assert evs2[0]["collapsed_to"] == "replayed"
