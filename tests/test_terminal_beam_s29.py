"""S29-117 — the terminal beam: the per-unit-stall exit reaches the
full deterministic beam.

The terminal arms carry two rungs (pystring closer + boundary glue);
the mismatch closer, indblock and the rest of the deterministic beam
live in _whole_file_repair, which never starts on the per-unit-stall
population (S28-233 CARRIER-2: whole_file_repair ROUNDS: 0 —
cython-0054's journal: 3 candidates drawn, all rejected per-unit,
terminal_arms_declined x2, escalation). The routing hands the SAME
substrate + failures to the beam, deterministic-only, and its
conservative gate re-verify guards the rescue.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.orchestrator import Orchestrator
from capybase.conflict_model import (
    ConflictSide,
    ConflictUnit,
    CandidateResolution,
)


class _FakeJournal:
    def __init__(self):
        self.events = []

    def emit(self, et, payload, **kw):
        self.events.append((et, payload))


def _unit(path="src/m.py", span=(0, 1)):
    return ConflictUnit(
        session_id="s", step_index=1, path=path, language="python",
        conflict_type="UU", unit_id=f"{path}:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="a\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="b\n"),
        original_worktree_text="a\n",
        marker_span=span,
    )


def _cand(text, cid):
    return CandidateResolution(
        candidate_id=cid, unit_id="u", model_name="deterministic",
        resolved_text=text, prompt_version="p", provenance="structural",
        self_reported_confidence=0.9, explanation="",
    )


def _orch():
    orch = object.__new__(Orchestrator)
    orch.journal = _FakeJournal()
    orch.step = 1
    orch.git = SimpleNamespace(repo=_ISOLATED_REPO)
    orch.config = SimpleNamespace(
        future=SimpleNamespace(),
        policy=SimpleNamespace(max_whole_file_repair_seconds=1),
    )
    return orch


def _gate_accepting(accepted_text):
    def _verify_file(*a, **k):
        ok = (k.get("whole_text") or "") == accepted_text
        return SimpleNamespace(
            passed=ok,
            hard_failures=([SimpleNamespace(message="no")]
                           if not ok else []))
    return _verify_file


def test_routing_returns_beam_output_and_journals_engagement(monkeypatch):
    orch = _orch()
    substrate = [(_unit(), _cand("x\n", "c0"))]
    monkeypatch.setattr(
        Orchestrator, "_whole_file_repair",
        lambda self, *a, **k: [(_unit(), _cand("fixed\n", "c0:mc"))])
    orch.verification = SimpleNamespace(
        verify_file=_gate_accepting("fixed\n"))
    out = orch._terminal_beam_rescue("src/m.py", substrate, [])
    assert out is not None and out[0][1].candidate_id == "c0:mc"
    kinds = [e[0] for e in orch.journal.events]
    # S30-21: the pre-beam assembly-pass check journals its gate decline
    # (the stub accepts only the repaired text, not the substrate).
    assert kinds == ["terminal_beam_engaged",
                     "beam_assembly_gate_declined"]


def test_routing_rescues_a_gate_passed_unchanged_assembly(monkeypatch):
    """S30-20 doctrine amendment (THE ASSEMBLY-PASS RESCUE): the beam can
    echo the substrate back (the echo-strip arm returns the attributed
    unit's own trial verbatim), and an UNCHANGED assembly no longer
    auto-declines — the change requirement guarded UNVERIFIED echo
    content, and an assembly the whole-file gate VERIFIES needs no
    change: it IS the resolution (the sklearn-0005 shape: every per-unit
    splice is poisoned by skeleton noise while the assembly parses).
    Scoped to syntax-family escalations, and it takes one: the per-unit
    failures are the evidence the scope reads — see the M12 beam tests
    for the no-failure and the content-failure declines. The echo-guard
    survives as the two tests below (unchanged+rejected,
    changed+rejected)."""
    orch = _orch()
    substrate = [(_unit(), _cand("x\n", "c0"))]
    monkeypatch.setattr(
        Orchestrator, "_whole_file_repair",
        lambda self, *a, **k: (_ for _ in ()).throw(
            AssertionError("the beam must not run — the assembly-pass "
                           "check precedes it")))
    orch.verification = SimpleNamespace(
        verify_file=_gate_accepting("x\n"))
    skeleton_noise = SimpleNamespace(validator="syntax", severity="error",
                                     message="SyntaxError: skeleton noise")
    out = orch._terminal_beam_rescue("src/m.py", substrate, [skeleton_noise])
    assert out is not None and out[0][1].candidate_id == "c0"
    kinds = [e[0] for e in orch.journal.events]
    assert kinds == ["terminal_beam_engaged", "beam_assembly_pass"]


def test_routing_declines_an_unchanged_assembly_the_gate_rejects(
        monkeypatch):
    """The S29 echo-guard's surviving leg: the beam echoes the substrate
    back AND the whole-file gate rejects that assembly — unverified,
    unchanged, no rescue."""
    orch = _orch()
    substrate = [(_unit(), _cand("x\n", "c0"))]
    monkeypatch.setattr(
        Orchestrator, "_whole_file_repair",
        lambda self, *a, **k: [(_unit(), _cand("x\n", "c0"))])
    orch.verification = SimpleNamespace(
        verify_file=_gate_accepting("never matches"))
    assert orch._terminal_beam_rescue("src/m.py", substrate, []) is None
    kinds = [e[0] for e in orch.journal.events]
    assert kinds == ["terminal_beam_engaged",
                     "beam_assembly_gate_declined",
                     "terminal_beam_declined"]
    assert orch.journal.events[2][1]["reason"] == "unchanged_assembly"


def test_routing_feeds_the_assembly_gate_failures_to_the_rounds(
        monkeypatch):
    """S30-21b: the assembly-pass pre-check's gate failures are the
    LIVE diagnostics of the exact buffer the rounds repair — the stale
    escalated splice diagnostics must not lead the rungs (sklearn-0005:
    the assembly's actual defect is duplicate_definition while the
    escalated failures still say mismatched-closer)."""
    orch = _orch()
    substrate = [(_unit(), _cand("x\n", "c0"))]
    _gate_failure = SimpleNamespace(
        validator="duplicate_definition",
        message="variable 't' defined more than once")

    def _verify_file(*a, **k):
        return SimpleNamespace(passed=False,
                               hard_failures=[_gate_failure])

    orch.verification = SimpleNamespace(verify_file=_verify_file)
    captured = {}

    def _wf(self, path, accepted, original, failures, **k):
        captured["failures"] = failures
        return None

    monkeypatch.setattr(Orchestrator, "_whole_file_repair", _wf)
    escalated = [SimpleNamespace(validator="syntax",
                                 message="mismatched closer")]
    assert orch._terminal_beam_rescue("src/m.py", substrate,
                                      escalated) is None
    # the union: the gate's LIVE failure leads; the stale escalated
    # diagnostic follows (deduped)
    assert captured["failures"][0] is _gate_failure
    assert captured["failures"][1:] == escalated
    kinds = [e[0] for e in orch.journal.events]
    assert kinds == ["terminal_beam_engaged",
                     "beam_assembly_gate_declined",
                     "terminal_beam_declined"]
    assert orch.journal.events[2][1]["reason"] == "no_rung_applied"


def test_routing_revalidates_the_beam_output(monkeypatch):
    """The arms' doctrine at the boundary: a CHANGED assembly that fails
    the whole-file gate does not rescue — the beam's internal gating is
    not trusted (the echo-strip arm returns caller-trust content)."""
    orch = _orch()
    substrate = [(_unit(), _cand("x\n", "c0"))]
    monkeypatch.setattr(
        Orchestrator, "_whole_file_repair",
        lambda self, *a, **k: [(_unit(), _cand("fixed\n", "c0:mc"))])
    orch.verification = SimpleNamespace(
        verify_file=_gate_accepting("never matches"))
    assert orch._terminal_beam_rescue("src/m.py", substrate, []) is None
    kinds = [e[0] for e in orch.journal.events]
    assert kinds == ["terminal_beam_engaged",
                     "beam_assembly_gate_declined",
                     "terminal_beam_declined"]
    assert orch.journal.events[2][1]["reason"] == "gate_rejects"


def test_routing_journals_and_declines_on_beam_exception(monkeypatch):
    orch = _orch()

    def _boom(self, *a, **k):
        raise RuntimeError("beam exploded")
    monkeypatch.setattr(Orchestrator, "_whole_file_repair", _boom)
    assert orch._terminal_beam_rescue(
        "src/m.py", [(_unit(), _cand("x\n", "c0"))], []) is None
    kinds = [e[0] for e in orch.journal.events]
    assert kinds == ["terminal_beam_engaged", "terminal_beam_error"]
    assert "beam exploded" in orch.journal.events[1][1]["error"]


def test_routing_declines_on_empty_substrate():
    orch = _orch()
    assert orch._terminal_beam_rescue("src/m.py", [], []) is None
    assert orch.journal.events == []


def test_beam_reaches_the_python_rungs_on_the_terminal_substrate(
        monkeypatch):
    """THE CARRIER-2 SHAPE, end-to-end: the near-miss assembly (accepted
    splice + the escalated unit's best attempt) carries the mismatched-
    closer defect; the beam's mismatch-close rung splices the fix and
    returns the candidate — the exact population the beam never reached
    before the routing (cython-0054's class)."""
    orch = _orch()
    # the rung's exact shape: a '[' block closed with ')'
    buf = ("def fit(self):\n"
           "    return self.transform[\n"
           "        self.batch,\n"
           "    )\n")
    u1 = _unit("src/m.py", (0, 1))
    u2 = _unit("src/m.py", (2, 3))
    # span-exact texts (no trailing newline): the splice replaces the
    # span's lines verbatim and the diagnostic's line numbers must hold
    substrate = [
        (u1, _cand("def fit(self):\n    return self.transform[", "u1:s0")),
        (u2, _cand("        self.batch,\n    )", "u2:a1")),
    ]

    def _verify_file(*a, **k):
        whole = k.get("whole_text") or ""
        ok = "self.batch,\n    ]" in whole
        return SimpleNamespace(
            passed=ok,
            hard_failures=([SimpleNamespace(message="still broken")]
                           if not ok else []))

    orch.verification = SimpleNamespace(verify_file=_verify_file)
    monkeypatch.setattr(
        "capybase.orchestrator._true_stage_sides",
        lambda git, path: ({"current": ""}, ""))
    monkeypatch.setattr(orch, "_micro_stage_sides", lambda path: ({}, ""))
    monkeypatch.setattr(
        "capybase.orchestrator._whole_file_side_candidates", lambda u: [])
    # the boundary-echo-strip arm precedes mismatchclose and returns the
    # attributed unit's own attempt unchanged on this shape — bench it
    # so the ladder reaches the rung under test
    monkeypatch.setattr(
        "capybase.orchestrator._try_boundary_echo_strip",
        lambda *a, **k: None)
    fail = SimpleNamespace(
        message="src/m.py:4:5: closing parenthesis ')' does not match "
                "opening parenthesis '[' (at line 4)",
        validator="syntax")
    out = orch._whole_file_repair(
        "src/m.py", substrate, buf, [fail], deterministic_only=True)
    assert out is not None
    assert out[0][1].candidate_id.endswith(":mismatchclose")
    assert "self.batch,\n    ]" in out[0][1].resolved_text
    assert not [p for et, p in orch.journal.events
                if et == "repair_rung_error"
                and (p or {}).get("rung") == "mismatchclose"]


# NEVER pin repo=_ISOLATED_REPO: git operations then create /tmp/.git, which
# pollutes the host's SHARED tmp ancestry for unrelated tooling (the
# api-gateway credential-boundary incident). An isolated per-module
# temp dir serves the same purpose. Defined at the file tail — test
# functions resolve it at call time.
import tempfile as _tmpfile_mod
_ISOLATED_REPO = _tmpfile_mod.mkdtemp(prefix="capybase-test-")


def test_the_unsplicable_and_the_raising_gate_decline_by_name(monkeypatch):
    """An unsplicable beam output and a gate that raises each end the
    rescue; each must say so in the journal, like every other decline
    in the function."""
    from capybase import orchestrator as om

    # the beam's output cannot be spliced: _resolved_buffer raises
    orch = _orch()
    substrate = [(_unit(), _cand("x\n", "c0"))]
    monkeypatch.setattr(
        Orchestrator, "_whole_file_repair",
        lambda self, *a, **k: [(_unit(), _cand("fixed\n", "c0:mc"))])
    orch.verification = SimpleNamespace(
        verify_file=lambda *a, **k: SimpleNamespace(passed=False, hard_failures=[]))

    def _boom(*a, **k):
        raise ValueError("no span")

    monkeypatch.setattr(om, "_resolved_buffer", _boom)
    # the pre-check's own splice raises too — it is best-effort
    assert orch._terminal_beam_rescue("src/m.py", substrate, []) is None
    declines = [p for n, p in orch.journal.events
                if n == "terminal_beam_declined"]
    assert [d["reason"] for d in declines] == ["unsplicable_assembly"]
    assert declines[0]["round"] == 1

    # the gate raises on the repaired assembly
    orch = _orch()
    monkeypatch.undo()
    monkeypatch.setattr(
        Orchestrator, "_whole_file_repair",
        lambda self, *a, **k: [(_unit(), _cand("fixed\n", "c0:mc"))])
    orch.verification = SimpleNamespace(
        verify_file=_gate_accepting("fixed\n"))

    def _raise_gate(*a, **k):
        raise OSError("gate unavailable")

    monkeypatch.setattr(orch.verification, "verify_file", _raise_gate)
    assert orch._terminal_beam_rescue("src/m.py", substrate, []) is None
    declines = [p for n, p in orch.journal.events
                if n == "terminal_beam_declined"]
    assert [d["reason"] for d in declines] == ["gate_exception"]
    assert declines[0]["error"].startswith("OSError: gate unavailable")  # exc_text carries the type
