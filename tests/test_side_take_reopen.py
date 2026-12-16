"""The suite-failure re-open of a side-taken unit (side_take_reopen).

php-history-0050: the source portfolio resolved an add/add block to
current's text, the build passed, the suite failed on the one test that
checks the change the take dropped, and the repair ladder had no unit to
reopen — its cluster was the failing test's file. The rung derives two
candidates from the step's own side-taken units (the other side; one model
weave with the suite's words named) and lets the same gate judge; every
decline restores the pre-rung bytes, the units' accepted candidates and
the gate's verdict on them.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from capybase.adapters.llm_openai import LLMResponse
from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
from capybase.config import Config
from capybase.side_take_reopen import (
    DECLINED,
    EMPTY_SIDE_PROVENANCE,
    REOPENED,
    empty_side_taken_units,
    file_spans,
    other_side,
    parse_weave,
    side_taken_units,
    taken_side,
    try_reopen_side_taken,
    weave_prompt,
)
from capybase.unit_outcomes import StepResult, UnitOutcome

PATH = "lib.py"
CUR = "def a():\n    return 1\n"
REP = "def a():\n    return 2\n"
ORIGINAL = ("x = 0\n<<<<<<< A\n" + CUR + "=======\n" + REP + ">>>>>>> B\ny = 0\n")
SPAN = (1, 7)


def _unit(unit_id: str = "lib.py:1:0", cur: str = CUR, rep: str = REP,
          *, span=SPAN, original: str = ORIGINAL) -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path=PATH, language="python",
        conflict_type="UU", unit_id=unit_id, unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=original, marker_span=span,
        enclosing_symbol=None, risk_tags=[], structural_metadata={},
    )


def _take(unit: ConflictUnit, text: str, side: str) -> UnitOutcome:
    return UnitOutcome(unit=unit, accepted=CandidateResolution(
        candidate_id=f"{unit.unit_id}:{side}_only", unit_id=unit.unit_id,
        model_name="source_portfolio", prompt_version="p", resolved_text=text,
        provenance=f"deterministic_source_{side}_only"))


def _spliced(text: str) -> str:
    from capybase.adapters.parsers import splice_all_resolutions
    return splice_all_resolutions(ORIGINAL, [(SPAN, text)])


class _Journal:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def emit(self, name, payload, **kw):
        self.events.append((name, dict(payload)))


class _Engine:
    """resolution_engine stand-in: one canned raw reply, the window, the ask."""

    def __init__(self, reply: str = "", finish: str = "stop", window: int = 8192):
        self.config = NS(context_window=window, max_tokens=2048)
        self.reply, self.finish, self.asks = reply, finish, []

    def raw_complete(self, prompt, *, json_mode=False, max_tokens=None):
        self.asks.append((prompt, max_tokens))
        if isinstance(self.reply, Exception):
            raise self.reply
        return LLMResponse(text=self.reply, finish_reason=self.finish)


class _FakeOrch:
    """The minimum self the rung touches; every gate is scripted."""

    def __init__(self, tmp: Path, *, reason="suite gate failed: test failed: a_returns_two",
                 failing=("test failed: a_returns_two",), verify=(), gate=(),
                 engine=None, on_disk: str | None = None):
        self.step = 1
        self.journal = _Journal()
        # the landing writes a resolved file through the git backend's
        # write_worktree_file; the fake answers it with a plain write under
        # the repo — a Path.write_bytes, so a test can still make it fail
        self.git = NS(repo=str(tmp),
                      write_worktree_file=lambda path, data:
                      (tmp / path).write_bytes(data))
        self.verification = NS(verify_file=self._verify)
        self.resolution_engine = engine or _Engine()
        self._last_gate_reason = reason
        self._last_gate_error_lines = list(failing)
        self._verify = list(verify) or [True]
        self._gate = list(gate) or [True]
        self.records: list[tuple] = []
        self._micro_patched_paths: list = []
        (tmp / PATH).write_text(_spliced(CUR) if on_disk is None else on_disk)

    def _verify(self, path, language, original, spans, **kw):
        passed = self._verify.pop(0)
        return NS(passed=passed, hard_failures=[] if passed else ["build failed"])

    def _micro_re_gate(self, result):
        ok = self._gate.pop(0)
        on_disk = (Path(self.git.repo) / PATH).read_text()
        self.records.append(("gate", tuple(self._micro_patched_paths), on_disk))
        return ok

    def _record_resolution_attempt(self, ou, **kw):
        self.records.append(("attempt", ou.unit.unit_id, kw["decision"]))

    def _stall_stage_sides(self, path):
        return {"current": "x = 0\n" + CUR + "y = 0\n",
                "replayed": "x = 0\n" + REP + "y = 0\n"}


def _result(*outcomes: UnitOutcome) -> StepResult:
    return StepResult(step_index=1, outcomes=list(outcomes))


def _events(orch, name):
    return [p for n, p in orch.journal.events if n == name]


# ---------------------------------------------------------------------------
# the pure derivations
# ---------------------------------------------------------------------------


def test_a_text_is_a_take_only_when_it_is_one_side_verbatim():
    u = _unit()
    assert taken_side(u, CUR) == "current"
    assert taken_side(u, "  \n" + REP + "\n") == "replayed"
    assert taken_side(u, "def a():\n    return 3\n") is None   # a weave
    assert taken_side(u, "") is None
    assert taken_side(_unit(cur=CUR, rep=CUR), CUR) is None      # arms equal
    assert taken_side(_unit(rep=""), CUR) is None                # one arm blank
    assert other_side("current") == "replayed" and other_side("replayed") == "current"


def test_only_accepted_marker_units_count():
    u = _unit()
    woven = UnitOutcome(unit=u, accepted=CandidateResolution(
        candidate_id="w", unit_id=u.unit_id, model_name="m", prompt_version="p",
        resolved_text="def a():\n    return 3\n", provenance="plain_llm"))
    whole = _unit("lib.py:whole")
    whole.marker_span = None
    out = side_taken_units([_take(u, CUR, "current"), woven,
                            UnitOutcome(unit=u, accepted=None),
                            _take(whole, CUR, "current")])
    assert [(o.unit.unit_id, side) for o, _u, _c, side in out] == [
        ("lib.py:1:0", "current")]


def test_the_file_keeps_every_other_units_accepted_text():
    a, b = _unit("lib.py:1:0"), _unit("lib.py:1:1")
    ca, cb = _take(a, CUR, "current").accepted, _take(b, REP, "replayed").accepted
    spans = file_spans([(a, ca), (b, cb)], {a.unit_id: REP})
    assert spans == [(a.marker_span, REP), (b.marker_span, cb.resolved_text)]


def test_the_weave_reply_must_be_one_new_region_per_unit():
    u = _unit()
    taken = [(u, "current")]
    good = "```python\ndef a():\n    return 3\n```\n"
    assert parse_weave(good, taken) == (["def a():\n    return 3"], None)
    assert parse_weave(good + good, taken)[1].startswith("block_count_mismatch")
    assert parse_weave("no fences here", taken)[1].startswith("block_count_mismatch")
    assert parse_weave(f"```python\n{CUR}```", taken) == (None, "arm_echo")
    assert parse_weave("```python\n   \n```", taken) == (None, "empty_region")
    # one region: a sound weave of a one-line block shares no whole line
    # with either arm; the gate judges it, not the text shape
    assert parse_weave("```python\n    return 3\n```", taken)[1] is None
    # several regions: the same. Nothing is asked about what a fence keeps:
    # a sound weave of two one-line arms carries both changes on a line of
    # its own and shares a whole line with neither, so requiring a shared
    # line with each arm refused exactly the sound weaves
    a, b = _unit("lib.py:1:0", cur=CUR), _unit("lib.py:1:1", cur="def c():\n    x\n")
    woven = "```python\n    return 3\n```\n```python\ndef c():\n    return x + 1\n```"
    assert parse_weave(woven, [(a, "current"), (b, "current")]) == (
        ["    return 3", "def c():\n    return x + 1"], None)
    # a reply that came back swapped, each fence another unit's arm, goes
    # to the gate as well: nothing in its shape is a verdict
    swapped = f"```python\ndef c():\n    x\n```\n```python\n{CUR}```"
    assert parse_weave(swapped, [(a, "current"), (b, "current")]) == (
        ["def c():\n    x", "def a():\n    return 1"], None)
    # what is still refused is the take again and the empty fence
    assert parse_weave(f"```python\n{REP}```\n```python\ndef c():\n    x\n```",
                       [(a, "current"), (b, "current")]) == (None, "arm_echo")


def test_the_weave_reply_is_folded_before_it_is_compared_with_the_arms():
    """The model-space fold is the parser's, before any comparison. An
    arm returned with its spaces turned non-breaking used to pass the
    echo check and turn into the arm at a later fold, and the rung then
    re-spliced the take the gate had already failed."""
    taken = [(_unit(), "current")]
    echoed = f"```python\n{CUR.replace(' ', '\u00a0')}```"
    assert parse_weave(echoed, taken, reference=ORIGINAL) == (None, "arm_echo")
    wove = "```python\ndef\u00a0a():\n    return\u00a03\n```"
    assert parse_weave(wove, taken, reference=ORIGINAL) == (
        ["def a():\n    return 3"], None)
    # a file that owns a non-breaking space: the reply is judged as written
    owned = ORIGINAL.replace("x = 0", "x\u00a0= 0")
    assert parse_weave(wove, [(_unit(original=owned), "current")],
                       reference=owned) == (["def\u00a0a():\n    return\u00a03"],
                                            None)


def test_the_weave_prompt_names_the_failing_tests_and_both_arms():
    u = _unit()
    prompt = weave_prompt(PATH, "python", [(u, "current")], [None],
                          ["test failed: a_returns_two"])
    assert "test failed: a_returns_two" in prompt
    assert "took one side VERBATIM" in prompt and "CURRENT" in prompt
    assert CUR in prompt and REP in prompt and "from CURRENT" in prompt
    assert "Output exactly 1 fenced ```python block(s)" in prompt


# ---------------------------------------------------------------------------
# the rung (every gate scripted)
# ---------------------------------------------------------------------------


def test_nothing_fires_on_a_build_failure_that_indicted_nobody(tmp_path):
    """A build that failed on the environment's own account is not the
    take's to answer for: no indictment, no door."""
    u = _unit()
    orch = _FakeOrch(
        tmp_path, reason="build: infrastructure failure, not a merge defect")
    orch._seam_entry_reason = orch._last_gate_reason
    orch._seam_entry_indicted = False
    assert try_reopen_side_taken(orch, _result(_take(u, CUR, "current"))) is False
    assert orch.journal.events == []


def test_a_build_failure_that_indicted_the_take_opens_the_rung(tmp_path):
    """The gate is one gate with two stages: a failure that indicts the
    candidate opens the door whichever stage failed. The rung read the
    suite stage's reason alone, so a take that failed the build was
    offered nowhere once the build's own repairs had declined (a link
    error names no line for the marker-scoped side pick)."""
    u = _unit()
    orch = _FakeOrch(
        tmp_path, reason="pre-continue build failed: undefined reference to `a'",
        failing=("undefined reference to `a'",))
    orch._seam_entry_reason = orch._last_gate_reason
    orch._seam_entry_indicted = True
    res = _result(_take(u, CUR, "current"))
    assert try_reopen_side_taken(orch, res) is True
    assert (tmp_path / PATH).read_text() == _spliced(REP)
    assert res.outcomes[0].accepted.explanation.startswith(
        "the build failed on the current take; ")
    assert orch.resolution_engine.asks == []          # the flip: no model call


def test_the_weave_is_asked_in_the_words_of_the_stage_that_failed(tmp_path):
    u = _unit()
    weave = "def a():\n    return 3\n"
    engine = _Engine(reply=f"```python\n{weave}```")
    orch = _FakeOrch(
        tmp_path, reason="pre-continue build failed: undefined reference to `a'",
        failing=("undefined reference to `a'",), verify=[True, True],
        gate=[False, True], engine=engine)
    orch._seam_entry_reason = orch._last_gate_reason
    orch._seam_entry_indicted = True
    res = _result(_take(u, CUR, "current"))
    assert try_reopen_side_taken(orch, res) is True
    (prompt, _ask), = engine.asks
    assert "the project's build then failed" in prompt
    assert "What the build said of the take" in prompt
    assert "undefined reference to `a'" in prompt
    assert "the build passed but the project's test suite failed" not in prompt
    assert "What the test suite said" not in prompt
    assert res.outcomes[0].accepted.explanation.startswith(
        "the build failed on the current take; ")
    # the suite's own entry keeps its words
    suite_orch = _FakeOrch(tmp_path, verify=[True, True], gate=[False, True],
                           engine=_Engine(reply=f"```python\n{weave}```"))
    assert try_reopen_side_taken(
        suite_orch, _result(_take(u, CUR, "current"))) is True
    (suite_prompt, _ask), = suite_orch.resolution_engine.asks
    assert "the build passed but the project's test suite failed" in suite_prompt
    assert "What the test suite said of the take" in suite_prompt
    assert suite_orch.records  # the same two gate runs as before


def test_a_suite_failure_with_no_side_taken_unit_declines_by_name(tmp_path):
    u = _unit()
    woven = UnitOutcome(unit=u, accepted=CandidateResolution(
        candidate_id="w", unit_id=u.unit_id, model_name="m", prompt_version="p",
        resolved_text="def a():\n    return 3\n", provenance="plain_llm"))
    orch = _FakeOrch(tmp_path)
    assert try_reopen_side_taken(orch, _result(woven)) is False
    (ev,), = [_events(orch, DECLINED)]
    assert ev["reason"] == "no_side_taken_unit" and ev["stage"] == "entry"


def test_the_other_side_passes_and_lands(tmp_path):
    u = _unit()
    orch = _FakeOrch(tmp_path)
    res = _result(_take(u, CUR, "current"))
    assert try_reopen_side_taken(orch, res) is True
    assert (tmp_path / PATH).read_text() == _spliced(REP)
    cand = res.outcomes[0].accepted
    assert cand.resolved_text == REP
    assert cand.provenance == "deterministic_source_replayed_only"
    assert cand.candidate_id == "lib.py:1:0:side_take_reopen.other_side"
    attempts = [r for r in orch.records if r[0] == "attempt"]
    gates = [r for r in orch.records if r[0] == "gate"]
    assert attempts == [("attempt", "lib.py:1:0", "accept")]
    (gate, paths, text), = gates
    assert list(paths) == [PATH] and text == _spliced(REP)
    (ev,), = [_events(orch, REOPENED)]
    assert ev["candidate"] == "other_side" and ev["units"] == ["lib.py:1:0"]
    assert orch.resolution_engine.asks == []          # no model call
    # latched: the step asks once
    assert try_reopen_side_taken(orch, res) is False
    assert len(orch.records) == 2


def test_a_failed_flip_is_restored_then_the_weave_lands(tmp_path):
    u = _unit()
    weave = "def a():\n    return 3\n"
    engine = _Engine(reply=f"```python\n{weave}```")
    orch = _FakeOrch(tmp_path, verify=[True, True], gate=[False, True],
                     engine=engine)
    res = _result(_take(u, CUR, "current"))
    assert try_reopen_side_taken(orch, res) is True
    assert (tmp_path / PATH).read_text() == _spliced(weave)
    cand = res.outcomes[0].accepted
    assert cand.resolved_text == weave
    assert cand.provenance == "model_side_take_reopen"
    assert cand.candidate_id.endswith("side_take_reopen.model_weave")
    # the flip was gated first, the weave second: two gate runs
    assert [r[0] for r in orch.records if r[0] == "gate"] == ["gate", "gate"]
    (prompt, ask), = engine.asks
    assert "test failed: a_returns_two" in prompt and CUR in prompt and REP in prompt
    assert ask >= 256
    reasons = [(e["candidate"], e["stage"], e["reason"])
               for e in _events(orch, DECLINED)]
    assert reasons == [("other_side", "gate", "the gate still fails")]
    assert [r[2] for r in orch.records if r[0] == "attempt"] == [
        "accept", "skip", "accept"]


def test_a_failed_weave_restores_the_bytes_and_the_take(tmp_path):
    u = _unit()
    before = _spliced(CUR)
    engine = _Engine(reply="```python\ndef a():\n    return 3\n```")
    orch = _FakeOrch(tmp_path, verify=[False, True], gate=[False], engine=engine)
    take = _take(u, CUR, "current")
    res = _result(take)
    assert try_reopen_side_taken(orch, res) is False
    assert (tmp_path / PATH).read_text() == before
    assert res.outcomes[0].accepted is take.accepted
    assert orch._micro_patched_paths == []
    reasons = [(e["candidate"], e["stage"], e["reason"])
               for e in _events(orch, DECLINED)]
    assert reasons == [("other_side", "verify", "build failed"),
                       ("model_weave", "gate", "the gate still fails")]


def test_a_declined_reopen_does_not_leave_its_verdict_standing(tmp_path):
    """The flip's re-gate and the weave's say their piece on files the rung
    then puts back. The verdict on the tree the rung entered on goes back
    with them, or the stall fork's path attribution and the reason of an
    escalation read a verdict about a tree that is gone."""
    from capybase.test_execution import gate_stash
    from tests.gate_verdict import gate_said

    u = _unit()
    before = _spliced(CUR)
    engine = _Engine(reply="```python\ndef a():\n    return 3\n```")
    # both candidates pass the gauntlet and fail the gate
    orch = _FakeOrch(tmp_path, verify=[True, True], gate=[False, False],
                     engine=engine)
    gate_said(orch, "test failed: a_value")
    entry = gate_stash(orch)

    def _micro_re_gate(result):
        gate_said(orch, "lib.py:9:9: error: a declined candidate's")
        orch._last_tests_compiler_indictment = False
        orch.records.append(("gate", (), ""))
        return False
    orch._micro_re_gate = _micro_re_gate
    assert try_reopen_side_taken(orch, _result(_take(u, CUR, "current"))) is False
    assert (tmp_path / PATH).read_text() == before
    assert gate_stash(orch) == entry


def test_the_weave_is_shown_the_seams_own_words_not_a_later_gates(tmp_path):
    """What the weave is shown of the failure is the seam's: what the suite
    said about the take. A later gate's lines (a probe's, a declined
    candidate's) describe a tree that is gone."""
    u = _unit()
    engine = _Engine(reply="```python\ndef a():\n    return 3\n```")
    # the flip passes the gauntlet and fails the gate: the weave is asked
    orch = _FakeOrch(tmp_path, verify=[True, True], gate=[False, False],
                     engine=engine, failing=("test failed: the take's own failure",))
    orch._seam_entry_error_lines = ["test failed: the seam's own words"]
    orch._last_gate_error_lines = ["test failed: a later gate's words"]
    try_reopen_side_taken(orch, _result(_take(u, CUR, "current")))
    ask = engine.asks[0][0]
    assert "the seam's own words" in ask and "a later gate's words" not in ask


def test_the_weave_prompt_does_not_call_the_suites_words_tests():
    """The suite's failure can itself be a compile failure (the build gate
    may be vacuous and the suite builds the tests first): the lines are
    then a compiler's, and the prompt called them the failing tests."""
    prompt = weave_prompt(PATH, "python", [(_unit(), "current")], [None],
                          ["src/other.c:12:3: error: duplicate case value"])
    assert "src/other.c:12:3: error: duplicate case value" in prompt
    assert "failing tests" not in prompt
    assert "the build passed" in prompt and "test suite failed" in prompt


def test_a_decline_removes_the_candidate_when_the_file_was_absent(tmp_path):
    """An absent worktree file is one snapshot case: the gate's candidate
    is written for the gate and leaves with the decline. It used to stay
    on disk, with the outcomes rolled back, against the promise that
    every decline restores the pre-rung bytes."""
    u = _unit()
    engine = _Engine(reply="```python\ndef a():\n    return 3\n```")
    orch = _FakeOrch(tmp_path, verify=[False, False], engine=engine)
    (tmp_path / PATH).unlink()
    res = _result(_take(u, CUR, "current"))
    assert try_reopen_side_taken(orch, res) is False
    assert not (tmp_path / PATH).exists()
    assert res.outcomes[0].accepted is not None   # the take stands


def test_a_write_that_fails_half_way_puts_the_file_back(tmp_path, monkeypatch):
    """The gauntlet builds from disk, so a candidate is written for it. A
    write that failed half-way raised before the gauntlet's own try: the
    truncated file stood and nothing put the snapshot back. The write is
    inside that try now: the candidate declines as one that did not
    verify, and the pre-rung bytes return with the verdict."""
    from capybase.test_execution import gate_stash
    from tests.gate_verdict import gate_said
    u = _unit()
    before = _spliced(CUR)
    engine = _Engine(reply="```python\ndef a():\n    return 3\n```")
    orch = _FakeOrch(tmp_path, verify=[True, True], gate=[False, False],
                     engine=engine)
    gate_said(orch, "test failed: a_value")
    entry = gate_stash(orch)
    real = Path.write_bytes
    writes = []

    def _half(self, data):
        writes.append(len(data))
        if len(writes) == 1:             # the flip's candidate
            real(self, data[:len(data) // 2])
            raise OSError("no space left on device")
        return real(self, data)
    monkeypatch.setattr(Path, "write_bytes", _half)
    assert try_reopen_side_taken(
        orch, _result(_take(u, CUR, "current"))) is False
    assert len(writes) > 1               # the rung went on; nothing escaped it
    assert (tmp_path / PATH).read_text() == before
    assert gate_stash(orch) == entry


def test_a_landing_write_that_fails_half_way_puts_the_file_back(
        tmp_path, monkeypatch):
    """The flip passed the gauntlet, and the landing wrote the flip over
    the file before its own try: a write that failed half-way raised from
    there with the truncated file standing and no restore run. The write
    is inside the landing's try now: the rung declines by name, the
    pre-rung bytes are back with the verdict on them, and the take
    stands."""
    from capybase.test_execution import gate_stash
    from tests.gate_verdict import gate_said
    u = _unit()
    before = _spliced(CUR)
    orch = _FakeOrch(tmp_path, verify=[True, True], gate=[False, False])
    gate_said(orch, "test failed: a_value")
    entry = gate_stash(orch)
    real = Path.write_bytes
    writes = []

    def _half(self, data):
        writes.append(len(data))
        if len(writes) == 3:             # the flip's landing: its gauntlet
            real(self, data[:len(data) // 2])   # and restore came first
            raise OSError("no space left on device")
        return real(self, data)
    monkeypatch.setattr(Path, "write_bytes", _half)
    take = _take(u, CUR, "current")
    res = _result(take)
    assert try_reopen_side_taken(orch, res) is False
    assert (tmp_path / PATH).read_text() == before
    assert res.outcomes[0].accepted is take.accepted
    assert orch._micro_patched_paths == []
    assert gate_stash(orch) == entry
    reasons = [(e["candidate"], e["stage"], e["reason"])
               for e in _events(orch, DECLINED)]
    assert reasons == [(None, "error", "OSError: no space left on device")]
    assert _events(orch, REOPENED) == []


def test_an_unreadable_file_declines_the_rung_before_any_candidate(tmp_path):
    """Only an absent file is a case the rung can restore from. Any other
    read error declines it at once: a candidate would go through the
    gate on a file nothing could put back."""
    u = _unit()
    orch = _FakeOrch(tmp_path, verify=[True, True], gate=[True])
    (tmp_path / PATH).unlink()
    (tmp_path / PATH).mkdir()                    # a directory cannot be read
    assert try_reopen_side_taken(
        orch, _result(_take(u, CUR, "current"))) is False
    reasons = [(e["candidate"], e["stage"], e["reason"])
               for e in _events(orch, DECLINED)]
    assert len(reasons) == 1
    assert reasons[0][:2] == (None, "snapshot")
    assert reasons[0][2].startswith("IsADirectoryError")
    assert (tmp_path / PATH).is_dir()


def test_a_gate_that_raises_unlands_the_candidate_and_declines_the_rung(tmp_path):
    """The landing writes the file and re-points the outcomes before the
    same gate judges. A gate that raises left both behind, the other
    side's bytes on disk and the take replaced, and the error reached the
    run loop with nothing journaled. The landing now puts both back and
    the rung declines by name."""
    u = _unit()
    engine = _Engine(reply="```python\ndef a():\n    return 3\n```")
    orch = _FakeOrch(tmp_path, verify=[True], engine=engine)

    def _explodes(result):
        raise RuntimeError("gate exploded")

    orch._micro_re_gate = _explodes
    take = _take(u, CUR, "current")
    res = _result(take)
    assert try_reopen_side_taken(orch, res) is False
    assert (tmp_path / PATH).read_text() == _spliced(CUR)   # the take's bytes
    assert res.outcomes[0].accepted is take.accepted        # the take stands
    assert orch._micro_patched_paths == []
    reasons = [(e["candidate"], e["stage"], e["reason"])
               for e in _events(orch, DECLINED)]
    assert len(reasons) == 1
    assert reasons[0][:2] == (None, "error")
    assert reasons[0][2].startswith("RuntimeError: gate exploded")
    assert _events(orch, REOPENED) == []


def test_a_splice_that_cannot_place_a_span_declines_the_rung(tmp_path, monkeypatch):
    """The splice raises on a span it cannot place. The error reached the
    run loop; it declines the rung by name now, with nothing written."""
    import capybase.side_take_reopen as mod

    def _bad_splice(original, spans):
        raise ValueError("span out of range")

    monkeypatch.setattr(mod, "splice_all_resolutions", _bad_splice)
    u = _unit()
    orch = _FakeOrch(tmp_path, verify=[True], gate=[True])
    assert try_reopen_side_taken(
        orch, _result(_take(u, CUR, "current"))) is False
    assert (tmp_path / PATH).read_text() == _spliced(CUR)
    assert orch.records == []
    (decline,) = _events(orch, DECLINED)
    assert (decline["candidate"], decline["stage"]) == (None, "error")
    assert decline["reason"] == "ValueError: span out of range"
    assert decline["units"] == [u.unit_id]


def test_the_flips_verify_failure_alone_leaves_the_take(tmp_path):
    u = _unit()
    engine = _Engine(reply="```python\ndef a():\n    return 3\n```")
    orch = _FakeOrch(tmp_path, verify=[False, False], engine=engine,
                     on_disk=_spliced(REP))
    res = _result(_take(u, REP, "replayed"))      # a replayed take flips to CUR
    assert try_reopen_side_taken(orch, res) is False
    assert (tmp_path / PATH).read_text() == _spliced(REP)
    reasons = [(e["candidate"], e["stage"], e["reason"])
               for e in _events(orch, DECLINED)]
    # the engine repeats itself, so the retry repeats the first weave: that
    # end of the retry has its own line
    assert reasons == [("other_side", "verify", "build failed"),
                       ("model_weave_retry", "parse", "same_reply"),
                       ("model_weave", "verify", "build failed")]


@pytest.mark.parametrize("engine, reason", [
    (_Engine(reply=f"```python\n{CUR}```"), "arm_echo"),
    (_Engine(reply=f"```python\n{REP}```"), "arm_echo"),
    (_Engine(reply=f"```python\n{CUR.replace(' ', '\u00a0')}```"), "arm_echo"),
    (_Engine(reply=f"```python\n{REP.replace(' ', '\u00a0')}```"), "arm_echo"),
    (_Engine(reply="```python\ndef a():\n    return 3", finish="length"),
     "truncated_reply"),
    (_Engine(reply="```\ndef a():\n    return 3\n```\n```\nx\n```"),
     None),  # two blocks for one region: a count mismatch
    (_Engine(reply=RuntimeError("endpoint down")), "model_call_failed"),
    (_Engine(reply="```python\ndef a():\n    return 3\n```", window=600),
     "prompt_over_window"),
])
def test_a_reply_that_is_not_a_weave_declines_by_name(tmp_path, engine, reason):
    u = _unit()
    orch = _FakeOrch(tmp_path, verify=[False, True], gate=[False], engine=engine)
    res = _result(_take(u, CUR, "current"))
    assert try_reopen_side_taken(orch, res) is False
    (decline,) = [e for e in _events(orch, DECLINED)
                  if e["candidate"] == "model_weave"]
    if reason is None:
        assert decline["reason"].startswith("block_count_mismatch")
    else:
        assert decline["reason"] == reason
    assert (tmp_path / PATH).read_text() == _spliced(CUR)
    if reason == "prompt_over_window":
        assert engine.asks == [] and decline["window"] == 600


def test_no_configured_window_declines_no_weave(tmp_path):
    """A config that states no context window states no cap: a weave is
    asked whatever its arms weigh, with the larger of the guard's own
    estimate and the configured maximum for its reply. The guard read an
    unstated window as 8192, and declined the ask over a window nobody
    named."""
    big = "def a():\n" + "    x = 1\n" * 6000     # far over any assumed window
    other = big.replace("x = 1", "y = 1")
    u = _unit(cur=big, rep=other)
    engine = _Engine(reply=RuntimeError("endpoint down"), window=0)
    orch = _FakeOrch(tmp_path, verify=[False, True], gate=[False],
                     engine=engine, on_disk=_spliced(big))
    res = _result(_take(u, big, "current"))
    assert try_reopen_side_taken(orch, res) is False
    over = [e for e in _events(orch, DECLINED)
            if e["reason"] == "prompt_over_window"]
    assert over == []
    # the guard's own estimate — half the arms — is past any window it
    # assumed, and it is the reply's budget whole
    assert len(engine.asks) == 1 and engine.asks[0][1] > 8192


TWO_BLOCKS = ("x = 0\n<<<<<<< A\n" + CUR + "=======\n" + REP + ">>>>>>> B\n"
              "z = 0\n<<<<<<< A\ndef b():\n    return 5\n=======\n"
              "def b():\n    return 6\n>>>>>>> B\ny = 0\n")
SPAN_A, SPAN_B = (1, 7), (9, 15)


def test_only_the_side_taken_units_of_the_file_change(tmp_path):
    a = _unit("lib.py:1:0", span=SPAN_A, original=TWO_BLOCKS)
    b = _unit("lib.py:1:1", "def b():\n    return 5\n", "def b():\n    return 6\n",
              span=SPAN_B, original=TWO_BLOCKS)
    take_a, take_b = _take(a, CUR, "current"), _take(b, REP, "replayed")
    woven_b = "def b():\n    return 5\n    return 6\n"
    take_b.accepted = take_b.accepted.model_copy(
        update={"resolved_text": woven_b, "provenance": "deterministic_structural"})
    on_disk = TWO_BLOCKS.replace("<<<<<<< A\n" + CUR + "=======\n" + REP + ">>>>>>> B\n", CUR) \
                           .replace("<<<<<<< A\ndef b():\n    return 5\n=======\n"
                                    "def b():\n    return 6\n>>>>>>> B\n", woven_b)
    orch = _FakeOrch(tmp_path, on_disk=on_disk)
    assert try_reopen_side_taken(orch, _result(take_a, take_b)) is True
    assert take_a.accepted.resolved_text == REP
    assert take_b.accepted.resolved_text == woven_b       # not a take: untouched
    assert (tmp_path / PATH).read_text() == on_disk.replace(CUR, REP)
    (ev,), = [_events(orch, REOPENED)]
    assert ev["units"] == ["lib.py:1:0"]


#: sea-orm-history-0019's shape, in synthetic code: two taken units whose
#: arms are one line each, where the sound weave carries each side's
#: change on a line of its own.
CALL_CUR, CALL_REP = "    run(build(query), db).wait\n", "    run(key, build(query), db)\n"
DEF_CUR, DEF_REP = "    return step(item, db)\n", "    return step(key, item)\n"
CALL_WEAVE = "    run(key, build(query), db).wait\n"
DEF_WEAVE = "    return step(key, item, db)\n"
_CALL_BLOCK = "<<<<<<< A\n" + CALL_CUR + "=======\n" + CALL_REP + ">>>>>>> B\n"
_DEF_BLOCK = "<<<<<<< A\n" + DEF_CUR + "=======\n" + DEF_REP + ">>>>>>> B\n"
TWO_ONE_LINE = "def call():\n" + _CALL_BLOCK + "\ndef work(item, db):\n" + _DEF_BLOCK
SPAN_CALL, SPAN_DEF = (1, 5), (8, 12)


def test_a_weave_of_two_one_line_arms_reaches_the_gate_and_lands(tmp_path):
    """Neither side compiles alone, so the flip fails; each fence of the
    model's weave keeps one change from each arm on a line of its own,
    which is a whole line of neither arm. The gate judges it and it lands."""
    a = _unit("lib.py:1:0", cur=CALL_CUR, rep=CALL_REP, span=SPAN_CALL,
              original=TWO_ONE_LINE)
    b = _unit("lib.py:1:1", cur=DEF_CUR, rep=DEF_REP, span=SPAN_DEF,
              original=TWO_ONE_LINE)
    take_a, take_b = _take(a, CALL_CUR, "current"), _take(b, DEF_CUR, "current")
    on_disk = TWO_ONE_LINE.replace(_CALL_BLOCK, CALL_CUR).replace(_DEF_BLOCK, DEF_CUR)
    reply = f"```python\n{CALL_WEAVE}```\n```python\n{DEF_WEAVE}```"
    orch = _FakeOrch(tmp_path, verify=[False, True], gate=[True], on_disk=on_disk,
                     engine=_Engine(reply=reply))

    assert try_reopen_side_taken(orch, _result(take_a, take_b)) is True
    assert take_a.accepted.resolved_text.rstrip("\n") == CALL_WEAVE.rstrip("\n")
    assert take_b.accepted.resolved_text.rstrip("\n") == DEF_WEAVE.rstrip("\n")
    woven = "model_side_take_reopen"
    assert (take_a.accepted.provenance, take_b.accepted.provenance) == (woven, woven)
    assert (tmp_path / PATH).read_text() == (
        on_disk.replace(CALL_CUR, CALL_WEAVE).replace(DEF_CUR, DEF_WEAVE))
    (ev,), = [_events(orch, REOPENED)]
    assert ev["candidate"] == "model_weave"
    assert ev["units"] == ["lib.py:1:0", "lib.py:1:1"]
    # the flip failed the gate; nothing was refused by shape, and the
    # weave was asked once
    declines = [(e["candidate"], e["stage"]) for e in _events(orch, DECLINED)]
    assert declines == [("other_side", "verify")]
    (prompt, _ask), = orch.resolution_engine.asks
    assert CALL_CUR in prompt and CALL_REP in prompt
    assert DEF_CUR in prompt and DEF_REP in prompt


# ---------------------------------------------------------------------------
# end to end: the real run loop, a real conflicted rebase, a fake model
# ---------------------------------------------------------------------------

OK_LINE = "ALL TESTS PASSED"
SUITE = f"python3 -B check.py && echo {OK_LINE}"   # -B: no bytecode cache


def _repo(tmp_path: Path, expect: str) -> Path:
    """A one-line modification conflict in lib.py; the suite asserts what
    a() returns, so a take of either side fails it unless ``expect`` is
    that side's value."""
    from tests.conftest import git
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "lib.py").write_text("def a():\n    return 0\n")
    # the suite speaks TAP, so the gate's feed names the failed test
    (repo / "check.py").write_text(
        "import lib\n"
        "ok = lib.a() == %s\n"
        "print('ok 1 - a_value' if ok else 'not ok 1 - a_value')\n"
        "raise SystemExit(0 if ok else 1)\n" % expect)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-qb", "feat")
    (repo / "lib.py").write_text("def a():\n    return 2\n")
    git(repo, "commit", "-qam", "feat: a returns two")
    git(repo, "checkout", "-q", "main")
    (repo / "lib.py").write_text("def a():\n    return 1\n")
    git(repo, "commit", "-qam", "main: a returns one")
    git(repo, "checkout", "-q", "feat")
    return repo


def _cfg() -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.journal.store_snapshots = False
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.tests.suite = SUITE
    cfg.tests.suite_ok = OK_LINE
    return cfg


class _WeaveClient:
    """The conflict asks get current's text verbatim (a take); the re-open's
    weave ask gets ``weave``; anything else declines."""

    def __init__(self, cur: str, weave: str) -> None:
        self.cur, self.weave, self.weave_asks = cur, weave, 0

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        prompt = messages[-1]["content"] if messages else ""
        if "re-merging" in prompt and "fenced code block" in prompt:
            self.weave_asks += 1
            return LLMResponse(text=f"```python\n{self.weave}```")
        return LLMResponse(text=json.dumps({
            "resolved_text": self.cur, "explanation": "take current",
            "self_reported_confidence": 0.9}))


def _report_events(report):
    from tests.test_causal_repair_loop import _journal
    return _journal(report)


def test_the_run_loop_flips_the_take_the_suite_failed_on(tmp_path):
    from capybase.candidate_ref import run_candidate_rebase
    from capybase.resolution_engine import ResolutionEngine

    cfg = _cfg()
    repo = _repo(tmp_path, expect=2)          # replayed's value is right
    report = run_candidate_rebase(
        cfg, repo, "main", resolution_engine=ResolutionEngine(
            cfg.model, client=_WeaveClient("    return 1\n", "")))
    assert report.would_succeed, report.summary()
    events = _report_events(report)
    assert [e["payload"]["candidate"] for e in events
            if e["event_type"] == REOPENED] == ["other_side"]
    gates = [e["payload"] for e in events if e["event_type"] == "suite_gate"]
    assert [g["outcome"] for g in gates] == ["fail", "pass"]
    assert gates[0]["failing"] == ["test failed: a_value"]
    from capybase.candidate_ref import promote_candidate
    assert promote_candidate(repo, approve=True).promoted
    assert "return 2" in _show(repo, "feat:lib.py")


def _repo_link(tmp_path: Path) -> Path:
    """The link-error shape. The replayed commit adds a function inside the
    conflict, where the upstream side changed the same line otherwise, and
    a call to the function OUTSIDE the block. The two arms cannot be
    combined (one line, two values), so the upstream arm can be taken
    verbatim; that take leaves the call with nothing to call, and a build
    that imports the module fails on it. The replayed arm alone imports."""
    from tests.conftest import git
    repo = tmp_path / "r"
    repo.mkdir()
    (repo / "lib.py").write_text("x = 0\ny = 0\n")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-qb", "feat")
    (repo / "lib.py").write_text(
        "x = 0\ndef helper():\n    return 3\nx = 1\ny = 0\nB = helper()\n")
    git(repo, "commit", "-qam", "feat: a helper, x is one, B calls it")
    git(repo, "checkout", "-q", "main")
    (repo / "lib.py").write_text("x = 0\nx = 2\ny = 0\n")
    git(repo, "commit", "-qam", "main: x is two")
    git(repo, "checkout", "-q", "feat")
    return repo


def test_the_run_loop_flips_the_take_the_build_failed_on(tmp_path):
    """The gate is one gate with two stages. A side take that failed the
    BUILD was offered nowhere: the rung read the suite stage's reason
    alone, and the whole-file repair's side pick needs an error line in
    the file, which a link error has none of. The same indictment that
    lets the repair ladder run opens the rung now."""
    from capybase.candidate_ref import run_candidate_rebase
    from capybase.resolution_engine import ResolutionEngine

    cfg = _cfg()
    cfg.tests.pre_continue = "python3 -B -c 'import lib'"   # the build alone
    cfg.tests.suite = None
    repo = _repo_link(tmp_path)
    report = run_candidate_rebase(
        cfg, repo, "main", resolution_engine=ResolutionEngine(
            cfg.model, client=_WeaveClient("x = 2\n", "")))
    assert report.would_succeed, report.summary()
    events = _report_events(report)
    assert [e["payload"]["candidate"] for e in events
            if e["event_type"] == REOPENED] == ["other_side"]
    from capybase.candidate_ref import promote_candidate
    assert promote_candidate(repo, approve=True).promoted
    shipped = _show(repo, "feat:lib.py")
    assert "def helper():" in shipped and "B = helper()" in shipped
    assert "x = 1\n" in shipped and "x = 2" not in shipped


#: the guard as CURRENT has it in the empty-side shape below: present, but
#: its comparison is still wrong (it rejects the positive input)
CUR_GUARD = '    if n > 0:\n        raise ValueError("neg")\n'
#: the one region the suite accepts: the guard kept, its comparison fixed
FIXED_GUARD = "    if n < 0:\n        raise ValueError\n"


def _repo_empty_side(tmp_path: Path) -> Path:
    """php-history-0120's shape, in synthetic code: the replayed commit
    DELETES a function's guard, while the current side EDITS that same
    guard (overlapping the deletion, so git leaves replayed's arm blank).
    The empty-side rule resolves the unit by keeping current's block — and
    the suite, which needs the guard's comparison FIXED, fails on that take.

    A blank arm arises only when a deletion overlaps a change, so the
    region is current's block and nothing else. Here that block is still
    wrong, so neither deterministic option passes: the deletion lets a
    negative through, and current's guard rejects a positive. Only a weave
    that keeps the guard and fixes its comparison does.
    """
    from tests.conftest import git
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    # BASE: a guard with the wrong comparison, then the input returned as is
    (repo / "lib.py").write_text(
        "def a(n):\n"
        "    if n > 0:\n"
        "        raise ValueError\n"
        "    return n\n")
    # the suite: a negative must raise, and a positive must come back as itself
    (repo / "check.py").write_text(
        "import lib\n"
        "try:\n"
        "    lib.a(-1)\n"
        "    ok = False\n"
        "except ValueError:\n"
        "    ok = lib.a(3) == 3\n"
        "print('ok 1 - guard' if ok else 'not ok 1 - guard')\n"
        "raise SystemExit(0 if ok else 1)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-qb", "feat")
    # feat (replayed) deletes the guard outright
    (repo / "lib.py").write_text("def a(n):\n    return n\n")
    git(repo, "commit", "-qam", "feat: drop the guard")
    git(repo, "checkout", "-q", "main")
    # main (current) edits the same guard, and leaves it still wrong
    (repo / "lib.py").write_text("def a(n):\n" + CUR_GUARD + "    return n\n")
    git(repo, "commit", "-qam", "main: touch the guard")
    git(repo, "checkout", "-q", "feat")
    return repo


def test_the_run_loop_reopens_an_empty_side_take_the_suite_failed_on(tmp_path):
    """Through the real run loop. The empty-side rule judges the deletion
    the coherent intent and TAKES IT; the suite fails; and the reopen —
    which used to decline with ``no_side_taken_unit`` — offers first
    current's block verbatim, then the weave. The verbatim block still has
    the wrong comparison, so the suite refuses it too; the weave keeps the
    guard and fixes its comparison, and lands through the same gate."""
    from capybase.candidate_ref import run_candidate_rebase, promote_candidate
    from capybase.resolution_engine import ResolutionEngine

    cfg = _cfg()
    repo = _repo_empty_side(tmp_path)
    client = _WeaveClient(cur=CUR_GUARD, weave=FIXED_GUARD)
    report = run_candidate_rebase(
        cfg, repo, "main", resolution_engine=ResolutionEngine(
            cfg.model, client=client))
    assert report.would_succeed, report.summary()
    events = _report_events(report)
    # the rule took the DELETION: the side whose content stands is replayed's
    resolved = [e["payload"] for e in events if e["event_type"] == "empty_side_resolved"]
    assert resolved and resolved[0]["winner"] == "empty"
    # the reopen was no longer blind to that take: the flip (current's block)
    # was judged by the suite and refused, by name
    declines = [(e["payload"]["candidate"], e["payload"]["stage"])
                for e in events if e["event_type"] == DECLINED]
    assert declines == [("other_side", "gate")], declines
    reopened = [e["payload"]["candidate"] for e in events
                if e["event_type"] == REOPENED]
    assert reopened == ["model_weave"]
    # three suite runs on three different contents: the deletion, current's
    # block, the weave — each judged, only the last passing
    gates = [e["payload"] for e in events if e["event_type"] == "suite_gate"]
    assert [g["outcome"] for g in gates] == ["fail", "fail", "pass"]
    assert [g["failing"] for g in gates] == [["test failed: guard"]] * 2 + [[]]
    assert len({g["content_sha"] for g in gates}) == 3
    assert client.weave_asks == 1
    assert promote_candidate(repo, approve=True).promoted
    shipped = _show(repo, "feat:lib.py")
    assert "if n < 0:" in shipped and "if n > 0:" not in shipped


def test_an_empty_side_take_survives_when_the_weave_cannot_pass_the_gate(tmp_path):
    """The control for the shape above: when the model's weave is current's
    block again (an echo — a take, not a merge), the reopen refuses it by
    name, nothing lands, and the step escalates on the suite exactly as it
    did before this rung existed. Nothing is promoted."""
    from capybase.candidate_ref import run_candidate_rebase, promote_candidate
    from capybase.resolution_engine import ResolutionEngine

    cfg = _cfg()
    repo = _repo_empty_side(tmp_path)
    client = _WeaveClient(cur=CUR_GUARD, weave=CUR_GUARD)
    report = run_candidate_rebase(
        cfg, repo, "main", resolution_engine=ResolutionEngine(
            cfg.model, client=client))
    assert not report.would_succeed
    events = _report_events(report)
    assert not [e for e in events if e["event_type"] == REOPENED]
    declines = [(e["payload"]["candidate"], e["payload"]["stage"], e["payload"]["reason"])
                for e in events if e["event_type"] == DECLINED]
    assert declines == [("other_side", "gate", "the gate still fails"),
                        ("model_weave", "prompt", "arm_echo")], declines
    assert not promote_candidate(repo, approve=True).promoted


def test_the_run_loop_weaves_when_neither_side_passes(tmp_path):
    from capybase.candidate_ref import run_candidate_rebase
    from capybase.resolution_engine import ResolutionEngine

    cfg = _cfg()
    repo = _repo(tmp_path, expect=3)          # neither side has it
    # the unit's arms are the conflict block alone (the shared ``def``
    # line sits outside it), so the weave is the block's replacement
    client = _WeaveClient("    return 1\n", "    return 3\n")
    report = run_candidate_rebase(
        cfg, repo, "main", resolution_engine=ResolutionEngine(
            cfg.model, client=client))
    assert report.would_succeed, report.summary()
    events = _report_events(report)
    assert [e["payload"]["candidate"] for e in events
            if e["event_type"] == REOPENED] == ["model_weave"]
    assert [e["payload"]["outcome"] for e in events
            if e["event_type"] == "suite_gate"] == ["fail", "fail", "pass"]
    assert client.weave_asks == 1
    declined = [(e["payload"]["candidate"], e["payload"]["reason"])
                for e in events if e["event_type"] == DECLINED]
    assert ("other_side", "the gate still fails") in declined
    # the weave's round is on record through the real journal: what the
    # model was asked and what it answered, under the taken unit
    session = Path(report.state_path).parent / "session"
    asked = [p.read_text() for p in sorted((session / "prompts").glob("lib.py*"))]
    assert any("re-merging" in t and "return 1" in t for t in asked), asked
    answered = [p.read_text()
                for p in sorted((session / "responses").glob("lib.py*"))]
    assert any("```" in t and "return 3" in t for t in answered), answered
    from capybase.candidate_ref import promote_candidate
    assert promote_candidate(repo, approve=True).promoted
    assert "return 3" in _show(repo, "feat:lib.py")


def test_weave_prompt_recovers_hunk_base_surrounding_context_and_flip_error(tmp_path):
    """When unit.base holds the whole file blob (as in real extraction),
    _reopen_path passes base_file + stage sides to region_base_texts so the
    model receives the hunk-scoped BASE, bounded surrounding context, and
    Candidate 1's compile error."""
    base_hunk = "    old_flag = 1\n    v = fetch()\n"
    cur_hunk = "    mode = NEW_MODE\n    v = fetch()\n"
    rep_hunk = "    old_flag = 1\n    v = fetch_safe()\n"
    head = "def run(mode):\n    setup()\n"
    tail = "    finish(v)\n    return v\n"
    orig = (head + "<<<<<<< A\n" + cur_hunk + "=======\n" + rep_hunk
            + ">>>>>>> B\n" + tail)
    span = (2, 8)
    u = ConflictUnit(
        session_id="s", step_index=1, path=PATH, language="python",
        conflict_type="UU", unit_id="lib.py:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=head + base_hunk + tail,
                          blob_oid="deadbeef"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur_hunk),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep_hunk),
        original_worktree_text=orig, marker_span=span,
        enclosing_symbol=None, risk_tags=[], structural_metadata={},
    )
    weave = "    mode = NEW_MODE\n    v = fetch_safe()\n"
    engine = _Engine(reply=f"```python\n{weave}```")
    orch = _FakeOrch(tmp_path, verify=[False, True], gate=[True],
                     engine=engine, on_disk=head + cur_hunk + tail)
    orch._stall_stage_sides = lambda _p: {
        "current": head + cur_hunk + tail,
        "replayed": head + rep_hunk + tail,
    }
    orch._verify = [False, True]
    orig_verify = orch.verification.verify_file
    def _verify_err(path, language, original, spans, **kw):
        res = orig_verify(path, language, original, spans, **kw)
        if not res.passed:
            return NS(passed=False, hard_failures=["NameError: 'old_flag' undeclared"])
        return res
    orch.verification = NS(verify_file=_verify_err)

    assert try_reopen_side_taken(orch, _result(_take(u, cur_hunk, "current"))) is True
    (prompt, _ask), = engine.asks
    assert "BASE (the region's common ancestor):" in prompt
    assert "old_flag = 1\n    v = fetch()" in prompt
    assert "SURROUNDING CONTEXT BEFORE" in prompt and "def run(mode):" in prompt
    assert "SURROUNDING CONTEXT AFTER" in prompt and "finish(v)" in prompt
    assert "Taking the other side verbatim failed verification/build:" in prompt
    assert "'old_flag' undeclared" in prompt


def test_surrounding_context_stops_at_neighboring_conflict_markers():
    orig = ("top()\n<<<<<<< A\na()\n=======\nb()\n>>>>>>> B\n"
            "mid()\n<<<<<<< A\nc()\n=======\nd()\n>>>>>>> B\nend()\n")
    u = _unit("lib.py:1:1", cur="c()\n", rep="d()\n", span=(7, 11), original=orig)
    prompt = weave_prompt(PATH, "python", [(u, "current")], [None], [],
                          original=orig)
    assert "mid()" in prompt
    assert "end()" in prompt
    assert ">>>>>>> B" not in prompt
    assert "a()" not in prompt


def test_surrounding_context_is_read_on_the_splice_line_axis():
    """``marker_span`` indexes the newline-separated lines the splice
    works on. str.splitlines splits on more than newlines, so a form
    feed above the region shifted every index after it, and the context
    after the region began with the region itself."""
    from capybase.side_take_reopen import _surrounding_context

    text = "l0\nl1\nl2\x0cl3\nREGION\nl5\nl6\n"
    assert _surrounding_context(text, (3, 3)) == ("l0\nl1\nl2\x0cl3",
                                                  "l5\nl6")


def test_flip_error_omitted_when_flip_compiled_cleanly_and_failed_only_at_gate(tmp_path):
    u = _unit()
    weave = "def a():\n    return 3\n"
    engine = _Engine(reply=f"```python\n{weave}```")
    orch = _FakeOrch(tmp_path, verify=[True, True], gate=[False, True],
                     engine=engine)
    assert try_reopen_side_taken(orch, _result(_take(u, CUR, "current"))) is True
    (prompt, _ask), = engine.asks
    assert "Taking the other side verbatim failed verification/build:" not in prompt


def test_model_weave_verify_failure_retries_once_with_compiler_error_and_lands(tmp_path):
    u = _unit()
    bad_weave = "def a():\n    return old_flag + 3\n"
    good_weave = "def a():\n    return 3\n"
    replies = [f"```python\n{bad_weave}```", f"```python\n{good_weave}```"]

    class _SeqEngine(_Engine):
        def raw_complete(self, prompt, *, json_mode=False, max_tokens=None):
            self.asks.append((prompt, max_tokens))
            return LLMResponse(text=replies.pop(0), finish_reason="stop")

    engine = _SeqEngine()
    orch = _FakeOrch(tmp_path, verify=[False, False, True], gate=[True],
                     engine=engine)
    err_seq = ["'old_flag' undeclared", "'old_flag' undeclared"]
    orig_v = orch.verification.verify_file

    def _v(path, language, original, spans, **kw):
        res = orig_v(path, language, original, spans, **kw)
        if not res.passed:
            return NS(passed=False, hard_failures=[err_seq.pop(0)])
        return res

    orch.verification = NS(verify_file=_v)
    assert try_reopen_side_taken(orch, _result(_take(u, CUR, "current"))) is True
    assert len(engine.asks) == 2
    retry_prompt = engine.asks[1][0]
    assert "return old_flag + 3" in retry_prompt
    assert "'old_flag' undeclared" in retry_prompt
    assert (tmp_path / PATH).read_text() == _spliced(good_weave)


class _KeepingJournal(_Journal):
    """A journal whose round store is on: each stored round is recorded."""

    def __init__(self) -> None:
        super().__init__()
        self.rounds: list[tuple] = []

    def store_prompt(self, unit_id, attempt, text):
        self.rounds.append(("prompt", unit_id, attempt, text))

    def store_response(self, unit_id, attempt, text):
        self.rounds.append(("reply", unit_id, attempt, text))


def _keeping(orch) -> None:
    orch.journal = _KeepingJournal()
    orch.config = NS(journal=NS(enabled=True, store_prompts=True))


def test_the_weave_keeps_its_prompt_and_reply_under_each_taken_unit(tmp_path):
    """The first ask and the retry, for every taken unit of the file. The
    seat kept neither: a weave it declined left nothing to read of what
    the model was shown and answered."""
    a = _unit("lib.py:1:0", cur=CALL_CUR, rep=CALL_REP, span=SPAN_CALL,
              original=TWO_ONE_LINE)
    b = _unit("lib.py:1:1", cur=DEF_CUR, rep=DEF_REP, span=SPAN_DEF,
              original=TWO_ONE_LINE)
    take_a, take_b = _take(a, CALL_CUR, "current"), _take(b, DEF_CUR, "current")
    on_disk = TWO_ONE_LINE.replace(_CALL_BLOCK, CALL_CUR).replace(_DEF_BLOCK, DEF_CUR)
    first = "```python\n    run(key, build(query), db).await\n```\n" \
            f"```python\n{DEF_WEAVE}```"
    second = f"```python\n{CALL_WEAVE}```\n```python\n{DEF_WEAVE}```"
    replies = [first, second]

    class _SeqEngine(_Engine):
        def raw_complete(self, prompt, *, json_mode=False, max_tokens=None):
            self.asks.append((prompt, max_tokens))
            return LLMResponse(text=replies.pop(0), finish_reason="stop")

    engine = _SeqEngine()
    orch = _FakeOrch(tmp_path, verify=[False, False, True], gate=[True],
                     on_disk=on_disk, engine=engine)
    _keeping(orch)
    assert try_reopen_side_taken(orch, _result(take_a, take_b)) is True

    rounds = [(k, u, n) for k, u, n, _t in orch.journal.rounds]
    # each ask's prompt for every unit before the call, its reply after
    assert rounds == [("prompt", "lib.py:1:0", 0), ("prompt", "lib.py:1:1", 0),
                      ("reply", "lib.py:1:0", 0), ("reply", "lib.py:1:1", 0),
                      ("prompt", "lib.py:1:0", 1), ("prompt", "lib.py:1:1", 1),
                      ("reply", "lib.py:1:0", 1), ("reply", "lib.py:1:1", 1)]
    text = {(k, u, n): t for k, u, n, t in orch.journal.rounds}
    assert text[("prompt", "lib.py:1:0", 0)] == engine.asks[0][0]
    assert text[("reply", "lib.py:1:0", 0)] == first
    assert text[("prompt", "lib.py:1:1", 1)] == engine.asks[1][0]    # the retry
    assert text[("reply", "lib.py:1:1", 1)] == second


def test_nothing_is_kept_when_the_journal_stores_no_prompts(tmp_path):
    u = _unit()
    weave = "def a():\n    return 3\n"
    orch = _FakeOrch(tmp_path, verify=[True, True], gate=[False, True],
                     engine=_Engine(reply=f"```python\n{weave}```"))
    _keeping(orch)
    orch.config.journal.store_prompts = False
    assert try_reopen_side_taken(orch, _result(_take(u, CUR, "current"))) is True
    assert orch.journal.rounds == []


def test_a_failed_weave_call_still_leaves_what_was_asked(tmp_path):
    u = _unit()
    engine = _Engine(reply=RuntimeError("endpoint down"))
    orch = _FakeOrch(tmp_path, verify=[True, True], gate=[False], engine=engine)
    _keeping(orch)
    assert try_reopen_side_taken(orch, _result(_take(u, CUR, "current"))) is False
    stored = [(k, unit, n, t) for k, unit, n, t in orch.journal.rounds]
    # the flip failed its gate, so the weave was asked once; the call
    # raised, and the prompt is on record without a reply
    (kind, unit, attempt, text), = stored
    assert (kind, unit, attempt) == ("prompt", "lib.py:1:0", 0)
    assert CUR in text and REP in text


def test_a_retry_that_comes_to_nothing_is_journaled_at_its_end(tmp_path):
    """The final decline says only that the weave was not retried. Each way
    the retry can end without a candidate gets a line of its own: on
    sea-orm-history-0019 a 24-second ask left none, and nothing told whether
    the call raised, or the reply was empty or cut off."""
    first = "```python\ndef a():\n    return 3\n```"
    cur_arm = f"```python\n{CUR}```"

    class _Seq(_Engine):
        def __init__(self, replies, raise_at=None):
            super().__init__()
            self.replies, self.raise_at = list(replies), raise_at

        def raw_complete(self, prompt, *, json_mode=False, max_tokens=None):
            self.asks.append((prompt, max_tokens))
            if len(self.asks) == self.raise_at:
                raise RuntimeError("endpoint down")
            text, finish = self.replies.pop(0)
            return LLMResponse(text=text, finish_reason=finish)

    def run(engine):
        # the flip passes verification and fails the gate; the first weave
        # parses and fails verification; then the retry
        orch = _FakeOrch(tmp_path, verify=[True, False, False], gate=[False, True],
                         engine=engine)
        res = _result(_take(_unit(), CUR, "current"))
        assert try_reopen_side_taken(orch, res) is False
        return _events(orch, DECLINED)

    def ends(events):
        return [(e["candidate"], e["stage"], e["reason"]) for e in events]

    flip = ("other_side", "gate", "the gate still fails")
    end = ("model_weave", "verify", "build failed")
    cut = "```python\ndef a():\n    return 3"
    for second, finish, expected in (
            ("", "length", ("model_weave_retry", "reply", "empty_reply")),
            (cut, "length", ("model_weave_retry", "reply", "truncated_reply")),
            (cur_arm, "stop", ("model_weave_retry", "parse", "arm_echo")),
            (first, "stop", ("model_weave_retry", "parse", "same_reply"))):
        events = run(_Seq([(first, "stop"), (second, finish)]))
        assert ends(events) == [flip, expected, end], (second, ends(events))
    events = run(_Seq([(first, "stop")], raise_at=2))
    assert ends(events) == [
        flip, ("model_weave_retry", "call", "model_call_failed"), end]
    failed = [e for e in events if e["candidate"] == "model_weave_retry"]
    assert "RuntimeError" in failed[0]["error"]
    # a first weave so long that the retry's prompt does not fit the window
    padded = "```python\ndef a():\n    return 3\n# " + "x" * 60000 + "\n```"
    events = run(_Seq([(padded, "stop"), (first, "stop")]))
    assert ends(events) == [
        flip, ("model_weave_retry", "prompt", "prompt_over_window"), end]
    # the reply's own end is in its line
    events = run(_Seq([(first, "stop"), ("", "length")]))
    spent = [e for e in events if e["candidate"] == "model_weave_retry"]
    assert spent[0]["finish_reason"] == "length"
    final = [e for e in events if e["candidate"] == "model_weave"]
    assert final[0]["retried"] is False


def test_model_weave_verify_decline_journals_reply_head_and_evidence_flags(tmp_path):
    u = _unit()
    replies = ["```python\ndef a():\n    return bad1\n```",
               "```python\ndef a():\n    return bad2\n```"]

    class _SeqEngine(_Engine):
        def raw_complete(self, prompt, *, json_mode=False, max_tokens=None):
            self.asks.append((prompt, max_tokens))
            return LLMResponse(text=replies.pop(0), finish_reason="stop")

    engine = _SeqEngine()
    orch = _FakeOrch(tmp_path, verify=[False, False, False], engine=engine)
    assert try_reopen_side_taken(orch, _result(_take(u, CUR, "current"))) is False
    decl = [e for e in _events(orch, DECLINED) if e["candidate"] == "model_weave"]
    assert len(decl) == 1
    ev = decl[0]
    assert ev["stage"] == "verify"
    assert ev["retried"] is True
    assert ev["had_flip_error"] is True
    assert ev["has_base"] is False
    assert "return bad2" in ev["reply_head"]


def test_whole_file_side_takeover_reopens_the_region_and_lands(tmp_path):
    """php-history-0037 shape: f1_tier1_takeover replaced the marker unit
    with a marker_span=None whole_file outcome holding current's whole file
    verbatim and marked the marker outcome superseded. On suite failure,
    side_take_reopen recovers the superseded marker unit, weaves it into
    the take, and the take lands re-merged on the whole-file outcome. The
    take here equals the marker text's composition outside the region, so
    the buffer is the composition with the weave."""
    u = _unit()
    wf_u = u.model_copy(update={
        "unit_id": "lib.py:f1_tier1:current", "unit_kind": "whole_file",
        "marker_span": None})
    cur_whole = "x = 0\n" + CUR + "y = 0\n"
    sup_marker = UnitOutcome(
        unit=u,
        accepted=CandidateResolution(
            candidate_id="lib.py:1:0:llm", unit_id=u.unit_id,
            model_name="m", prompt_version="p",
            resolved_text="def a():\n    return 99\n", provenance="plain_llm"),
        superseded=True)
    wf_take = UnitOutcome(
        unit=wf_u,
        accepted=CandidateResolution(
            candidate_id="lib.py:f1_tier1:current", unit_id=wf_u.unit_id,
            model_name="deterministic", prompt_version="f1_tier1",
            resolved_text=cur_whole,
            provenance="deterministic_source_current_only_stage"),
        superseded=False)
    weave = "def a():\n    return 3\n"
    engine = _Engine(reply=f"```python\n{weave}```")
    orch = _FakeOrch(tmp_path, verify=[True, True], gate=[False, True],
                     engine=engine, on_disk=cur_whole)
    res = _result(sup_marker, wf_take)
    assert try_reopen_side_taken(orch, res) is True
    assert wf_take.superseded is False
    assert wf_take.accepted.resolved_text == _spliced(weave)
    assert wf_take.accepted.candidate_id == (
        "lib.py:f1_tier1:current:side_take_reopen.model_weave")
    assert sup_marker.superseded is True
    assert sup_marker.accepted.resolved_text == weave
    assert sup_marker.accepted.provenance == "model_side_take_reopen"
    assert (tmp_path / PATH).read_text() == _spliced(weave)


def test_whole_file_side_takeover_decline_restores_superseded_flags_and_bytes(tmp_path):
    u = _unit()
    wf_u = u.model_copy(update={
        "unit_id": "lib.py:f1_tier1:current", "unit_kind": "whole_file",
        "marker_span": None})
    cur_whole = "x = 0\n" + CUR + "y = 0\n"
    orig_cand = CandidateResolution(
        candidate_id="lib.py:1:0:llm", unit_id=u.unit_id,
        model_name="m", prompt_version="p",
        resolved_text="def a():\n    return 99\n", provenance="plain_llm")
    sup_marker = UnitOutcome(unit=u, accepted=orig_cand, superseded=True)
    wf_take = UnitOutcome(
        unit=wf_u,
        accepted=CandidateResolution(
            candidate_id="lib.py:f1_tier1:current", unit_id=wf_u.unit_id,
            model_name="deterministic", prompt_version="f1_tier1",
            resolved_text=cur_whole,
            provenance="deterministic_source_current_only_stage"),
        superseded=False)
    engine = _Engine(reply="```python\ndef a():\n    return 3\n```")
    orch = _FakeOrch(tmp_path, verify=[True, True], gate=[False, False],
                     engine=engine, on_disk=cur_whole)
    assert try_reopen_side_taken(orch, _result(sup_marker, wf_take)) is False
    assert sup_marker.superseded is True and sup_marker.accepted is orig_cand
    assert wf_take.superseded is False
    assert (tmp_path / PATH).read_text() == cur_whole


def test_whole_file_weave_is_not_treated_as_a_side_takeover(tmp_path):
    u = _unit()
    wf_u = u.model_copy(update={
        "unit_id": "lib.py:context_merge", "unit_kind": "whole_file",
        "marker_span": None})
    sup_marker = UnitOutcome(unit=u, accepted=None, superseded=True)
    wf_weave = UnitOutcome(
        unit=wf_u,
        accepted=CandidateResolution(
            candidate_id="lib.py:context_merge", unit_id=wf_u.unit_id,
            model_name="context_merge", prompt_version="v2",
            resolved_text="x = 0\ndef a():\n    return 3\ny = 0\n",
            provenance="model_context_merge"),
        superseded=False)
    orch = _FakeOrch(tmp_path)
    assert try_reopen_side_taken(orch, _result(sup_marker, wf_weave)) is False
    ev, = _events(orch, DECLINED)
    assert ev["reason"] == "no_side_taken_unit"


# ---------------------------------------------------------------------------
# behind a whole-file takeover: the candidates are composed on the take
# (sqlite-history-0091: a compile-clean takeover wrote a side's whole file
# over a composition that did not build; every reopen candidate was composed
# on that composition and failed the build on its own old line)
# ---------------------------------------------------------------------------

#: the take: current's whole file, which also changed the lines the marker
#: text holds outside the conflict
TAKE = "x = 1\n" + CUR + "y = 1\n"
WEAVE = "def a():\n    return 3\n"


def _takeover(tmp_path, *, take=TAKE, engine=None, gate=(True,), judged=None,
              broken=None):
    """The step behind a whole-file takeover: the marker unit superseded
    beside the active whole-file outcome, and the take on disk. The
    gauntlet records each buffer it judges and fails any that holds the
    marker text's ``x = 0`` — the line the composition has and the take
    does not, as a line the tree no longer builds — and any that
    ``broken`` names: a fault of the candidate's own."""
    u = _unit()
    wf_u = u.model_copy(update={
        "unit_id": "lib.py:f1_tier1:current", "unit_kind": "whole_file",
        "marker_span": None})
    sup_marker = UnitOutcome(
        unit=u,
        accepted=CandidateResolution(
            candidate_id="lib.py:1:0:llm", unit_id=u.unit_id,
            model_name="m", prompt_version="p",
            resolved_text="def a():\n    return 99\n", provenance="plain_llm"),
        superseded=True)
    wf_take = UnitOutcome(
        unit=wf_u,
        accepted=CandidateResolution(
            candidate_id="lib.py:f1_tier1:current", unit_id=wf_u.unit_id,
            model_name="deterministic", prompt_version="f1_tier1",
            resolved_text=take, provenance="deterministic_structural"),
        superseded=False)
    orch = _FakeOrch(tmp_path, gate=list(gate), engine=engine or _Engine(),
                     on_disk=take)
    seen = judged if judged is not None else []

    def verify_file(path, language, original, spans, **kw):
        buffer = (Path(orch.git.repo) / PATH).read_text()
        seen.append((buffer, tuple(span for span, _text in spans)))
        passed = "x = 0" not in buffer and not (broken and broken(buffer))
        return NS(passed=passed, hard_failures=[] if passed else ["build failed"])

    orch.verification = NS(verify_file=verify_file)
    # the stage sides: each side's whole file, which the take is verbatim
    orch._stall_stage_sides = lambda _p: {
        "current": take, "replayed": "x = 1\n" + REP + "y = 1\n"}
    return orch, sup_marker, wf_take


def test_a_taken_regions_span_is_its_own_lines_found_once():
    from capybase.side_take_reopen import take_region
    assert take_region("a\nb\nc\n", "b\n") == (1, 1)
    assert take_region("a\nb\nb\nc\n", "b\n") == "ambiguous"
    assert take_region("a\nc\n", "b\n") == "absent"
    # the file's last line, with and without its terminator
    assert take_region("a\nb", "b") == (1, 1)
    assert take_region("a\nb\n", "b") == (1, 1)
    # a cell keeps its own carriage return: the arm and the take are read
    # on the one axis the splice works on
    assert take_region("a\r\nb\r\n", "b\r\n") == (1, 1)


def test_behind_a_whole_file_takeover_the_candidates_are_composed_on_the_take(
        tmp_path):
    """The course of the stop, in synthetic code. A whole-file takeover
    wrote current's file over a composition that did not build, and the
    suite failed on the take. The flip and the weave replace the taken
    region in the TAKE, the text the suite judged. Composed on the marker
    text, each carried the composition's line back and failed the build
    on it, outside the region the model was asked to rewrite."""
    judged = []
    orch, sup_marker, wf_take = _takeover(
        tmp_path, engine=_Engine(reply=f"```python\n{WEAVE}```"),
        gate=[False, True], judged=judged)
    assert try_reopen_side_taken(orch, _result(sup_marker, wf_take)) is True
    assert [buffer for buffer, _spans in judged] == [
        "x = 1\n" + REP + "y = 1\n", "x = 1\n" + WEAVE + "y = 1\n"]
    # the region's span is the arm's own lines in the take
    assert [spans for _buffer, spans in judged] == [((1, 2),), ((1, 2),)]
    assert (tmp_path / PATH).read_text() == "x = 1\n" + WEAVE + "y = 1\n"


def test_a_remerged_take_lands_on_the_whole_file_outcome(tmp_path):
    """The buffer is the take's text with its region re-merged, not the
    marker text's composition, so it lands as the takeover did: the
    whole-file outcome is re-pointed to it and stays the file's
    resolution, the marker unit stays superseded with its region's text
    for the record, and the step's accepted map says the same."""
    orch, sup_marker, wf_take = _takeover(
        tmp_path, engine=_Engine(reply=f"```python\n{WEAVE}```"),
        gate=[False, True])
    orch._step_accepted_by_path = {
        "lib.py": [(sup_marker.unit, sup_marker.accepted)]}
    assert try_reopen_side_taken(orch, _result(sup_marker, wf_take)) is True
    assert wf_take.superseded is False
    assert wf_take.accepted.resolved_text == "x = 1\n" + WEAVE + "y = 1\n"
    assert wf_take.accepted.candidate_id == (
        "lib.py:f1_tier1:current:side_take_reopen.model_weave")
    assert wf_take.accepted.provenance == "model_side_take_reopen"
    assert wf_take.accepted.model_name == "side_take_reopen"
    assert sup_marker.superseded is True
    assert sup_marker.accepted.resolved_text == WEAVE
    assert sup_marker.accepted.provenance == "model_side_take_reopen"
    assert orch._step_accepted_by_path["lib.py"] == [
        (wf_take.unit, wf_take.accepted)]


def test_the_flip_behind_a_takeover_lands_on_the_take(tmp_path):
    orch, sup_marker, wf_take = _takeover(tmp_path, gate=[True])
    assert try_reopen_side_taken(orch, _result(sup_marker, wf_take)) is True
    assert (tmp_path / PATH).read_text() == "x = 1\n" + REP + "y = 1\n"
    assert wf_take.accepted.resolved_text == "x = 1\n" + REP + "y = 1\n"
    # no model, side lines verbatim: the takeover's own kind of candidate
    assert (wf_take.accepted.provenance, wf_take.accepted.model_name) == (
        "deterministic_structural", "deterministic")
    assert sup_marker.accepted.resolved_text == REP
    assert sup_marker.accepted.provenance == "deterministic_source_replayed_only"


def test_a_remerged_take_that_fails_the_gate_leaves_the_take_standing(tmp_path):
    orch, sup_marker, wf_take = _takeover(
        tmp_path, engine=_Engine(reply=f"```python\n{WEAVE}```"),
        gate=[False, False])
    orig_cand, take_cand = sup_marker.accepted, wf_take.accepted
    assert try_reopen_side_taken(orch, _result(sup_marker, wf_take)) is False
    assert wf_take.accepted is take_cand and wf_take.superseded is False
    assert sup_marker.accepted is orig_cand and sup_marker.superseded is True
    assert (tmp_path / PATH).read_text() == TAKE
    assert [(p["candidate"], p["stage"], p["reason"]) for p in
            _events(orch, DECLINED)] == [
        ("other_side", "gate", "the gate still fails"),
        ("model_weave", "gate", "the gate still fails")]


def test_the_weaves_retry_is_composed_on_the_take_too(tmp_path):
    """The first weave fails the build on a fault of its own; the retry,
    asked again with the compiler's words, is composed on the take like
    the first."""
    class _Two(_Engine):
        def raw_complete(self, prompt, *, json_mode=False, max_tokens=None):
            self.asks.append((prompt, max_tokens))
            if len(self.asks) == 1:
                return LLMResponse(text="```python\ndef a():\n    return 4\n```")
            return LLMResponse(text=f"```python\n{WEAVE}```")

    judged = []
    orch, sup_marker, wf_take = _takeover(
        tmp_path, engine=_Two(), gate=[False, True], judged=judged,
        broken=lambda buffer: "return 4" in buffer)
    assert try_reopen_side_taken(orch, _result(sup_marker, wf_take)) is True
    assert [buffer for buffer, _spans in judged] == [
        "x = 1\n" + REP + "y = 1\n",
        "x = 1\ndef a():\n    return 4\ny = 1\n",
        "x = 1\n" + WEAVE + "y = 1\n"]
    assert len(orch.resolution_engine.asks) == 2
    assert (tmp_path / PATH).read_text() == "x = 1\n" + WEAVE + "y = 1\n"


def test_a_take_whose_file_is_absent_declines_by_name(tmp_path):
    engine = _Engine(reply=f"```python\n{WEAVE}```")
    orch, sup_marker, wf_take = _takeover(tmp_path, engine=engine)
    (tmp_path / PATH).unlink()
    assert try_reopen_side_taken(orch, _result(sup_marker, wf_take)) is False
    assert engine.asks == []
    ev, = _events(orch, DECLINED)
    assert (ev["candidate"], ev["stage"], ev["reason"]) == (
        None, "entry", "take_absent")
    assert not (tmp_path / PATH).exists()


def test_a_taken_region_standing_twice_in_the_take_declines_by_name(tmp_path):
    """No line of the take says which of two is the region: the rung
    derives nothing and asks nothing."""
    twice = "x = 1\n" + CUR + "mid = 0\n" + CUR + "y = 1\n"
    engine = _Engine(reply=f"```python\n{WEAVE}```")
    orch, sup_marker, wf_take = _takeover(tmp_path, take=twice, engine=engine)
    assert try_reopen_side_taken(orch, _result(sup_marker, wf_take)) is False
    assert engine.asks == []
    ev, = _events(orch, DECLINED)
    assert (ev["candidate"], ev["stage"], ev["reason"]) == (
        None, "entry", "take_region_ambiguous")
    assert (tmp_path / PATH).read_text() == twice
    assert wf_take.accepted.resolved_text == twice


def test_a_taken_region_absent_from_the_take_declines_by_name(tmp_path):
    engine = _Engine(reply=f"```python\n{WEAVE}```")
    orch, sup_marker, wf_take = _takeover(
        tmp_path, take="x = 1\ny = 1\n", engine=engine)
    assert try_reopen_side_taken(orch, _result(sup_marker, wf_take)) is False
    assert engine.asks == []
    ev, = _events(orch, DECLINED)
    assert (ev["candidate"], ev["stage"], ev["reason"]) == (
        None, "entry", "take_region_absent")
    assert (tmp_path / PATH).read_text() == "x = 1\ny = 1\n"


# ---------------------------------------------------------------------------
# a whole-file take that resolved no unit (the phase-1 fast path): no marker
# outcome stands behind it, and the regions are the step's own units
# (sqlite-history-0101: three samples adjudged the replayed commit's change
# already contained in the upstream rewrite; the whole side was taken, the
# suite failed on seven tests that need the change, and the reopen saw no
# side-taken unit)
# ---------------------------------------------------------------------------

#: a two-unit file: A's arms differ, B's are the same
ORIG_TWO = (
    "x = 0\n"
    "<<<<<<< A\n" + CUR + "=======\n" + REP + ">>>>>>> B\n"
    "mid = 0\n"
    "<<<<<<< A\nSAME = 1\n=======\nSAME = 1\n>>>>>>> B\n"
    "y = 0\n"
)


def _fast_path(tmp_path, units, *, take=TAKE, engine=None, gate=(True,),
               judged=None):
    """The step as the phase-1 fast path leaves it: the whole-file outcome
    alone, no marker outcome, and the step's own units for the path."""
    orch, _sup_marker, wf_take = _takeover(
        tmp_path, take=take, engine=engine or _Engine(), gate=gate,
        judged=judged)
    res = _result(wf_take)
    res.units_by_path = {PATH: list(units)}
    return orch, res, wf_take


def test_a_whole_file_take_that_resolved_no_unit_is_reopened_from_the_steps_units(
        tmp_path):
    """The course of the stop, in synthetic code. The fast path took
    current's whole file before any unit was resolved, so no marker
    outcome stands behind the take; the suite failed on it. The step's own
    unit is the region: the flip and the weave replace it in the take, and
    the re-merged take lands on the whole-file outcome."""
    judged = []
    orch, res, wf_take = _fast_path(
        tmp_path, [_unit()], engine=_Engine(reply=f"```python\n{WEAVE}```"),
        gate=[False, True], judged=judged)
    assert try_reopen_side_taken(orch, res) is True
    assert [buffer for buffer, _spans in judged] == [
        "x = 1\n" + REP + "y = 1\n", "x = 1\n" + WEAVE + "y = 1\n"]
    assert [spans for _buffer, spans in judged] == [((1, 2),), ((1, 2),)]
    assert wf_take.superseded is False
    assert wf_take.accepted.resolved_text == "x = 1\n" + WEAVE + "y = 1\n"
    assert wf_take.accepted.provenance == "model_side_take_reopen"
    assert (tmp_path / PATH).read_text() == "x = 1\n" + WEAVE + "y = 1\n"
    # no marker outcome to record on: the whole-file outcome is the
    # resolution, as the take left it
    assert [o.unit.unit_id for o in res.outcomes] == [wf_take.unit.unit_id]


def test_only_the_units_whose_arms_differ_stand_behind_such_a_take(tmp_path):
    u_a = _unit(unit_id="lib.py:1:0", span=(1, 7), original=ORIG_TWO)
    u_b = _unit(unit_id="lib.py:2:0", cur="SAME = 1\n", rep="SAME = 1\n",
                span=(9, 13), original=ORIG_TWO)
    u_c = _unit(unit_id="lib.py:3:0", cur="", rep=REP, span=(9, 13),
                original=ORIG_TWO)
    take = "x = 1\n" + CUR + "mid = 0\nSAME = 1\ny = 1\n"
    judged = []
    orch, res, wf_take = _fast_path(
        tmp_path, [u_a, u_b, u_c], take=take, gate=[True], judged=judged)
    assert try_reopen_side_taken(orch, res) is True
    # the flip changed A's region alone and landed
    assert [buffer for buffer, _spans in judged] == [
        "x = 1\n" + REP + "mid = 0\nSAME = 1\ny = 1\n"]
    ev, = _events(orch, REOPENED)
    assert ev["units"] == ["lib.py:1:0"]


def test_the_recovery_reads_the_outcomes_first_and_the_step_units_behind_them(
        tmp_path):
    from capybase.side_take_reopen import takeover_side_taken_units
    u = _unit()
    orch, sup_marker, wf_take = _takeover(tmp_path)
    # a takeover that replaced a resolved unit: its outcome is the region
    entries, by_path = takeover_side_taken_units(
        orch, [sup_marker, wf_take], set(), {PATH: [_unit(unit_id="lib.py:9:9")]})
    assert [(ou, unit.unit_id) for ou, unit, _c, _s in entries] == [
        (sup_marker, "lib.py:1:0")]
    assert by_path == {PATH: (wf_take, "current")}
    # one that resolved no unit: the step's unit, and no outcome
    entries, by_path = takeover_side_taken_units(
        orch, [wf_take], set(), {PATH: [u]})
    assert [(ou, unit.unit_id) for ou, unit, _c, _s in entries] == [
        (None, "lib.py:1:0")]
    assert by_path == {PATH: (wf_take, "current")}
    # no unit for the path: nothing to reopen
    assert takeover_side_taken_units(orch, [wf_take], set(), {}) == ([], {})


def test_a_take_with_no_unit_on_the_step_still_declines_by_name(tmp_path):
    engine = _Engine(reply=f"```python\n{WEAVE}```")
    orch, res, wf_take = _fast_path(tmp_path, [], engine=engine)
    assert try_reopen_side_taken(orch, res) is False
    assert engine.asks == []
    ev, = _events(orch, DECLINED)
    assert (ev["candidate"], ev["stage"], ev["reason"]) == (
        None, "entry", "no_side_taken_unit")


# ---------------------------------------------------------------------------
# behind a whole-file repair (php-history-0028: two blocks had each taken a
# side, the build rejected a call elsewhere in the file, and a whole-file
# arity repair replaced the file; the suite then failed, and both reopen
# rungs saw no active unit)
# ---------------------------------------------------------------------------

#: the marker text's composition carried the call the build rejected
REPAIR_ORIGINAL = ("x = 0\n<<<<<<< A\n" + CUR + "=======\n" + REP
                   + ">>>>>>> B\ncall(1, 2, 3)\n")
#: the repaired file on the tree: the take kept, the call fixed
REPAIRED = "x = 1\n" + CUR + "call(1, 2)\n"
FLIPPED = "x = 1\n" + REP + "call(1, 2)\n"


def _repair(tmp_path, *, shipped=REPAIRED, engine=None, gate=(True,),
            judged=None, taken_text=CUR, taken_side_name="current",
            unit=None):
    """The step behind a whole-file repair: the marker unit superseded with
    its take on record, beside the active whole-file outcome whose text is
    the repair's — no side's whole file — and that text on disk. The
    gauntlet records each buffer it judges and fails any that holds what the
    repair fixed (``call(1, 2, 3)``): a candidate composed on the marker
    text would carry it back."""
    u = unit or _unit(original=REPAIR_ORIGINAL)
    wf_u = u.model_copy(update={
        "unit_id": "lib.py:whole_file_region", "unit_kind": "whole_file",
        "marker_span": None})
    sup_marker = _take(u, taken_text, taken_side_name)
    sup_marker.superseded = True
    wf_repair = UnitOutcome(
        unit=wf_u,
        accepted=CandidateResolution(
            candidate_id="lib.py:whole_file_region", unit_id=wf_u.unit_id,
            model_name="m", prompt_version="v1",
            resolved_text=shipped, provenance="llm_whole_file_region"),
        superseded=False)
    orch = _FakeOrch(tmp_path, gate=list(gate), engine=engine or _Engine(),
                     on_disk=shipped)
    seen = judged if judged is not None else []

    def verify_file(path, language, original, spans, **kw):
        buffer = (Path(orch.git.repo) / PATH).read_text()
        seen.append((buffer, tuple(span for span, _text in spans)))
        passed = "call(1, 2, 3)" not in buffer
        return NS(passed=passed, hard_failures=[] if passed else ["build failed"])
    orch.verification = NS(verify_file=verify_file)
    return orch, sup_marker, wf_repair


def test_behind_a_whole_file_repair_a_units_own_take_is_offered_again(tmp_path):
    """The repair's text is no take, so no side of it says which side a
    region took. The unit's own accepted candidate does, and the arm
    standing once in the repaired text is the region a candidate needs."""
    from capybase.side_take_reopen import takeover_side_taken_units

    orch, sup_marker, wf_repair = _repair(tmp_path)
    entries, by_path = takeover_side_taken_units(
        orch, [sup_marker, wf_repair], set(), {})
    assert entries == [(sup_marker, sup_marker.unit, sup_marker.accepted,
                        "current")]
    assert by_path == {PATH: (wf_repair, None)}
    assert _events(orch, DECLINED) == []


def test_a_repair_that_rewrote_the_taken_arm_leaves_the_unit_behind(tmp_path):
    """An arm the repair rewrote, or one that now stands twice, names no
    region: nothing is derived, and the decline says which units and why."""
    from capybase.side_take_reopen import takeover_side_taken_units

    for shipped, why in [
            ("x = 1\ndef a():\n    return 1 + extra\ncall(1, 2)\n", "absent"),
            ("x = 1\n" + CUR + "mid = 0\n" + CUR + "call(1, 2)\n", "ambiguous")]:
        orch, sup_marker, wf_repair = _repair(tmp_path, shipped=shipped)
        assert takeover_side_taken_units(
            orch, [sup_marker, wf_repair], set(), {}) == ([], {})
        ev, = _events(orch, DECLINED)
        assert (ev["stage"], ev["reason"], ev["units"]) == (
            "entry", f"repaired_region_{why}", [sup_marker.unit.unit_id])


def test_a_composition_the_repair_replaced_is_not_a_take(tmp_path):
    """A superseded unit whose accepted text is neither arm was composed,
    not taken: the repair's text says no side for it, so it is not offered
    here, and nothing is journaled against it."""
    from capybase.side_take_reopen import takeover_side_taken_units

    orch, sup_marker, wf_repair = _repair(
        tmp_path, taken_text="def a():\n    return 1 + 1\n")
    sup_marker.accepted.provenance = "model_context_merge"
    assert takeover_side_taken_units(
        orch, [sup_marker, wf_repair], set(), {}) == ([], {})
    assert _events(orch, DECLINED) == []


def test_the_empty_side_keeps_surviving_arm_is_offered_behind_a_repair(
        tmp_path):
    from capybase.side_take_reopen import takeover_side_taken_units

    u = _unit(cur="", rep=REP, original=REPAIR_ORIGINAL)
    orch, sup_marker, wf_repair = _repair(
        tmp_path, shipped="x = 1\n" + REP + "call(1, 2)\n", unit=u,
        taken_text=REP, taken_side_name="replayed")
    sup_marker.accepted.provenance = "deterministic_empty_side"
    entries, by_path = takeover_side_taken_units(
        orch, [sup_marker, wf_repair], set(), {})
    assert entries == [(sup_marker, u, sup_marker.accepted, "replayed")]
    assert by_path == {PATH: (wf_repair, None)}
    # the rule's other option is the blank arm: the region goes
    assert try_reopen_side_taken(orch, _result(sup_marker, wf_repair)) is True
    assert (tmp_path / PATH).read_text() == "x = 1\ncall(1, 2)\n"


def test_behind_a_whole_file_repair_the_flip_keeps_the_repairs_edits(tmp_path):
    """The flip is composed on the text the suite judged, not on the marker
    text's composition: the call the repair fixed stays fixed, and only the
    region changes."""
    judged = []
    orch, sup_marker, wf_repair = _repair(tmp_path, judged=judged)
    assert try_reopen_side_taken(orch, _result(sup_marker, wf_repair)) is True
    assert [buffer for buffer, _spans in judged] == [FLIPPED]
    # the region is the taken arm's own lines in the repaired text
    assert [spans for _buffer, spans in judged] == [((1, 2),),]
    assert (tmp_path / PATH).read_text() == FLIPPED
    assert orch.resolution_engine.asks == []
    ev, = _events(orch, REOPENED)
    assert (ev["candidate"], ev["units"]) == ("other_side", ["lib.py:1:0"])


def test_a_reopened_region_behind_a_repair_lands_on_the_whole_file_outcome(
        tmp_path):
    """The buffer is the repaired file with its region re-merged, which the
    marker unit's composition cannot hold: it lands on the whole-file
    outcome as a takeover's re-merge does, the marker unit stays superseded
    with its region's text, and the record names what the gate judged."""
    orch, sup_marker, wf_repair = _repair(
        tmp_path, engine=_Engine(reply=f"```python\n{WEAVE}```"),
        gate=[False, True])
    orch._step_accepted_by_path = {"lib.py": [(wf_repair.unit, wf_repair.accepted)]}
    assert try_reopen_side_taken(orch, _result(sup_marker, wf_repair)) is True
    assert wf_repair.superseded is False
    assert wf_repair.accepted.resolved_text == "x = 1\n" + WEAVE + "call(1, 2)\n"
    assert wf_repair.accepted.candidate_id == (
        "lib.py:whole_file_region:side_take_reopen.model_weave")
    assert wf_repair.accepted.explanation == (
        "the suite failed on the repaired file holding the current take; "
        "the model's weave of both arms passes the gate")
    assert sup_marker.superseded is True
    assert sup_marker.accepted.resolved_text == WEAVE
    assert orch._step_accepted_by_path["lib.py"] == [
        (wf_repair.unit, wf_repair.accepted)]
    # the flip went first and was judged on the repaired text as well
    assert (tmp_path / PATH).read_text() == "x = 1\n" + WEAVE + "call(1, 2)\n"


def test_the_repaired_pair_the_flow_records_is_the_shape_the_rung_reads(tmp_path):
    """The repair seats — the coherence rung's ride-out, the import dedup,
    the verifier's repair of a portfolio side — record the repaired buffer
    as one whole-file pair, and the reconciliation supersedes the units they
    replaced. The shape the rung reads is the one its own producers make,
    not one written for the pin."""
    from capybase.orchestrator import _repaired_buffer_pairs
    from capybase.whole_file_outcomes import reconcile_whole_file_outcomes

    u = _unit(original=REPAIR_ORIGINAL)
    stale = _take(u, CUR, "current")
    result = StepResult(step_index=1, outcomes=[stale])
    pairs = _repaired_buffer_pairs(
        PATH, [u], REPAIR_ORIGINAL, REPAIRED,
        provenance="deterministic_coherence_repair",
        model_name="coherence_repair")
    reconcile_whole_file_outcomes(result, {PATH: pairs})
    assert stale.superseded is True and stale.accepted.resolved_text == CUR
    orch = _FakeOrch(tmp_path, gate=[True], on_disk=REPAIRED)
    orch._step_accepted_by_path = {PATH: pairs}
    assert try_reopen_side_taken(orch, result) is True
    assert (tmp_path / PATH).read_text() == FLIPPED
    (wf_unit, wf_cand), = pairs
    landed = [o for o in result.outcomes if o.unit is wf_unit][0]
    assert landed.accepted.candidate_id == (
        "lib.py:repaired_buffer:side_take_reopen.other_side")
    assert landed.accepted.resolved_text == FLIPPED
    assert orch._step_accepted_by_path[PATH] == [(wf_unit, landed.accepted)]
    assert stale.superseded is True and stale.accepted.resolved_text == REP


def test_a_reopened_region_behind_a_repair_that_fails_leaves_the_repair_standing(
        tmp_path):
    orch, sup_marker, wf_repair = _repair(
        tmp_path, engine=_Engine(reply=f"```python\n{WEAVE}```"),
        gate=[False, False])
    orig_cand, repair_cand = sup_marker.accepted, wf_repair.accepted
    assert try_reopen_side_taken(orch, _result(sup_marker, wf_repair)) is False
    assert wf_repair.accepted is repair_cand and wf_repair.superseded is False
    assert sup_marker.accepted is orig_cand and sup_marker.superseded is True
    assert (tmp_path / PATH).read_text() == REPAIRED
    assert [(p["candidate"], p["stage"], p["reason"]) for p in
            _events(orch, DECLINED)] == [
        ("other_side", "gate", "the gate still fails"),
        ("model_weave", "gate", "the gate still fails")]


def test_the_weave_shows_the_suites_unread_lines_as_its_words():
    """A suite whose format names no test still speaks: its failure-shaped
    lines, marked unread, are the failing words the weave is asked over."""
    from capybase.suite_output import UNREAD_SUITE_PREFIX

    lines = [f"{UNREAD_SUITE_PREFIX} FAILED t2",
             f"{UNREAD_SUITE_PREFIX} 120 tests, 117 passed, 3 failed"]
    p = weave_prompt("lib.py", "python", [(_unit(), "current")], [None], lines)
    assert all(line in p for line in lines)


def test_weave_prompt_states_nonzero_agreed_arm_brace_depth():
    cur_c = "\tif (a) {\n\t\tif (b) {\n\t\t\tx = 1;\n"
    rep_c = "\tif (a) {\n\t\tif (b) {\n\t\t\tx = 2;\n"
    u = _unit(cur=cur_c, rep=rep_c)
    p = weave_prompt("ext/f.c", "c", [(u, "current")], [None], [])
    assert "net brace depth +2" in p
    # depth 0: no note
    u0 = _unit(cur="int a = 1;\n", rep="int a = 2;\n")
    assert "net brace depth" not in weave_prompt("ext/f.c", "c", [(u0, "current")], [None], [])
    # arms disagree: no note
    ud = _unit(cur=cur_c, rep="\tif (a) {\n\t\tx = 2;\n\t}\n")
    assert "net brace depth" not in weave_prompt("ext/f.c", "c", [(ud, "current")], [None], [])


def test_land_writes_verify_resolved_text_when_repaired(tmp_path):
    """R1: if verify_file applied coherence repair and passed, _land must write
    val.resolved_text (what actually compiled), not the unrepaired splice."""
    u = _unit()
    weave = "def a():\n    return 3\n"
    repaired = "x = 0\ndef a():\n    return 3  # repaired\ny = 0\n"
    engine = _Engine(reply=f"```python\n{weave}```")
    orch = _FakeOrch(tmp_path, verify=[False, True], gate=[True], engine=engine)
    seen_at_gate: list[str] = []

    def _verify_returning_repaired(*_a, **_kw):
        v = orch._verify.pop(0) if orch._verify else True
        if v:
            return NS(passed=True, hard_failures=[], resolved_text=repaired)
        return NS(passed=False, hard_failures=[NS(message="flip err")],
                  resolved_text=None)

    def _gate_recording(_res):
        seen_at_gate.append((tmp_path / PATH).read_text())
        return True

    orch.verification = NS(verify_file=_verify_returning_repaired)
    orch._micro_re_gate = _gate_recording

    assert try_reopen_side_taken(orch, _result(_take(u, CUR, "current"))) is True
    assert seen_at_gate == [repaired]
    assert (tmp_path / PATH).read_text() == repaired


def test_flip_and_retry_prompts_include_all_real_errors(tmp_path):
    """Both flip_error and retry err1 expand detail['all_real_errors'] so
    secondary conflict-file compiler diagnostics reach the model."""
    u = _unit()
    replies = iter([
        "```python\ndef a():\n    return 3\n```",
        "```python\ndef a():\n    return 4\n```",
    ])
    engine = _Engine()
    engine.raw_complete = lambda prompt, **kw: (
        engine.asks.append((prompt, kw.get("max_tokens")))
        or LLMResponse(text=next(replies), finish_reason="stop")
    )
    orch = _FakeOrch(tmp_path, gate=[True], engine=engine)
    vf_calls = iter([
        NS(passed=False, resolved_text=None, hard_failures=[
            NS(message="lib.py:2: error: flip_err_1",
               detail={"all_real_errors": [
                   "lib.py:2: error: flip_err_1",
                   "lib.py:5: error: flip_err_2",
               ]})
        ]),
        NS(passed=False, resolved_text=None, hard_failures=[
            NS(message="lib.py:2: error: weave_err_1",
               detail={"all_real_errors": [
                   "lib.py:2: error: weave_err_1",
                   "lib.py:6: error: weave_err_2",
               ]})
        ]),
        NS(passed=True, resolved_text=None, hard_failures=[]),
    ])
    orch.verification = NS(verify_file=lambda *_a, **_kw: next(vf_calls))

    assert try_reopen_side_taken(orch, _result(_take(u, CUR, "current"))) is True
    assert len(engine.asks) == 2
    assert "flip_err_1" in engine.asks[0][0]
    assert "flip_err_2" in engine.asks[0][0]
    assert "weave_err_1" in engine.asks[1][0]
    assert "weave_err_2" in engine.asks[1][0]


def test_land_preserves_preexisting_micro_patched_paths_on_accept_and_decline(tmp_path):
    """_land must append to orch._micro_patched_paths and restore the prior
    roster on decline rather than clobbering earlier writers' entries."""
    u = _unit()
    orch = _FakeOrch(tmp_path, verify=[True], gate=[True])
    orch._micro_patched_paths = ["earlier.py"]
    assert try_reopen_side_taken(orch, _result(_take(u, CUR, "current"))) is True
    assert orch._micro_patched_paths == ["earlier.py", PATH]

    # On gate decline, restore ["earlier.py"] rather than wiping to [].
    orch2 = _FakeOrch(tmp_path, verify=[True, False], gate=[False])
    orch2._micro_patched_paths = ["earlier.py"]
    assert try_reopen_side_taken(orch2, _result(_take(u, CUR, "current"))) is False
    assert orch2._micro_patched_paths == ["earlier.py"]


def test_takeover_reopen_keeps_the_whole_file_outcome_for_every_span(tmp_path):
    """A two-unit file behind a whole-file takeover, unit B with equal
    arms. The flip lands on the whole-file outcome and that outcome stays
    active: every span of the file, B's included, has the outcome that owns
    it. The marker units stay superseded; A's record carries its region's
    text, and B, which changed, keeps none."""
    orig2 = (
        "x = 0\n"
        "<<<<<<< A\n" + CUR + "=======\n" + REP + ">>>>>>> B\n"
        "mid = 0\n"
        "<<<<<<< A\nSAME = 1\n=======\nSAME = 1\n>>>>>>> B\n"
        "y = 0\n"
    )
    u_a = _unit(unit_id="lib.py:1:0", span=(1, 7), original=orig2)
    u_b = _unit(unit_id="lib.py:2:0", cur="SAME = 1\n", rep="SAME = 1\n",
                span=(9, 13), original=orig2)
    wf_u = u_a.model_copy(update={
        "unit_id": "lib.py:f1_tier1:current", "unit_kind": "whole_file",
        "marker_span": None})
    cur_whole = "x = 0\n" + CUR + "mid = 0\nSAME = 1\ny = 0\n"
    rep_whole = "x = 0\n" + REP + "mid = 0\nSAME = 1\ny = 0\n"
    sup_a = UnitOutcome(unit=u_a, accepted=None, superseded=True)
    sup_b = UnitOutcome(unit=u_b, accepted=None, superseded=True)
    wf_take = UnitOutcome(
        unit=wf_u,
        accepted=CandidateResolution(
            candidate_id="lib.py:f1_tier1:current", unit_id=wf_u.unit_id,
            model_name="deterministic", prompt_version="f1_tier1",
            resolved_text=cur_whole,
            provenance="deterministic_source_current_only_stage"),
        superseded=False)
    orch = _FakeOrch(tmp_path, verify=[True], gate=[True], on_disk=cur_whole)
    orch._stall_stage_sides = lambda _p: {"current": cur_whole, "replayed": rep_whole}
    assert try_reopen_side_taken(orch, _result(sup_a, sup_b, wf_take)) is True
    assert wf_take.superseded is False
    assert wf_take.accepted.resolved_text == (
        "x = 0\n" + REP + "mid = 0\nSAME = 1\ny = 0\n")
    assert sup_a.superseded is True
    assert sup_a.accepted.resolved_text == REP
    assert sup_b.superseded is True and sup_b.accepted is None


# ---------------------------------------------------------------------------
# the empty-side rule's units: a side was taken, one arm is blank
# (php-history-0120: the replayed side deleted a block the current side had
# fixed; the suite failed on the fix, and the reopen saw no side-taken unit)
# ---------------------------------------------------------------------------

#: the current side's block, which the replayed side deleted
FIX = "def a():\n    if b:\n        return None\n    return 1\n"
#: the conflict still runs from its ``<<<<<<<`` to its ``>>>>>>>``; the
#: blank arm simply contributes no lines between the markers
ORIG_DELETED = "x = 0\n<<<<<<< A\n" + FIX + "=======\n>>>>>>> B\ny = 0\n"
SPAN_DELETED = (1, 7)


def _empty_side_unit(*, cur: str = FIX, rep: str = "", winner: str,
                     original: str = ORIG_DELETED, span=SPAN_DELETED,
                     provenance: str = EMPTY_SIDE_PROVENANCE) -> ConflictUnit:
    u = _unit(cur=cur, rep=rep, span=span, original=original)
    return u, UnitOutcome(unit=u, accepted=CandidateResolution(
        candidate_id=f"{u.unit_id}:empty_side", unit_id=u.unit_id,
        model_name="empty_side", prompt_version="empty_side.v1",
        resolved_text=winner, provenance=provenance))


def test_an_empty_side_winner_is_a_take_even_though_one_arm_is_blank():
    """The rule keeps one arm, so a side was taken. ``side`` is the side
    whose content stands: the survivor's, or — when the deletion won — the
    blank arm's (nothing of the other arm survives)."""
    # the survivor kept: the blank (replayed) side's deletion is what was lost
    _u, ou = _empty_side_unit(winner=FIX)
    assert taken_side(_u, FIX) is None            # the ordinary predicate is blind to it
    (got,) = empty_side_taken_units([ou])
    assert got[0] is ou and got[3] == "current"

    # the deletion kept: the other arm's content is what was lost
    _u2, ou2 = _empty_side_unit(winner="")
    (got2,) = empty_side_taken_units([ou2])
    assert got2[3] == "replayed"

    # mirrored: current is the blank arm
    _u3, ou3 = _empty_side_unit(cur="", rep=REP, winner=REP,
                                original="x = 0\n<<<<<<< A\n=======\n" + REP + ">>>>>>> B\ny = 0\n")
    (got3,) = empty_side_taken_units([ou3])
    assert got3[3] == "replayed"


def test_only_the_empty_side_rules_own_units_are_offered():
    """Keyed on the recorded provenance, never on the text's shape: a unit
    that resolved to empty by any other route, or whose text is neither
    arm, is not a take this rung may reopen."""
    # an LLM candidate that happens to equal the survivor: not the rule's
    _u, ou = _empty_side_unit(winner=FIX, provenance="plain_llm")
    assert empty_side_taken_units([ou]) == []
    # the rule's provenance but the text is a weave, not an arm: not a take
    _u2, ou2 = _empty_side_unit(winner="def a():\n    return 7\n")
    assert empty_side_taken_units([ou2]) == []
    # the rule's provenance but both arms non-blank: outside the rule's
    # precondition, and the ordinary predicate already owns it
    _u3, ou3 = _empty_side_unit(rep=REP, winner=FIX,
                                original="x = 0\n<<<<<<< A\n" + FIX + "=======\n" + REP + ">>>>>>> B\ny = 0\n")
    assert empty_side_taken_units([ou3]) == []
    # superseded units are never offered
    _u4, ou4 = _empty_side_unit(winner=FIX)
    ou4.superseded = True
    assert empty_side_taken_units([ou4]) == []


def test_a_suite_failure_on_an_empty_side_winner_offers_the_weave_and_lands(tmp_path):
    """php-history-0120's shape. The flip (the deletion, verbatim) fails the
    build; the weave keeps the deletion's intent AND the fix, and lands
    through the same gate."""
    u, ou = _empty_side_unit(winner=FIX)
    weave = "def a():\n    return 1\n"
    orch = _FakeOrch(tmp_path, verify=[False, True], gate=[True],
                     on_disk=_spliced(FIX),
                     engine=_Engine(reply=f"```python\n{weave}```"))
    orch._stall_stage_sides = lambda _p: {
        "current": "x = 0\n" + FIX + "y = 0\n", "replayed": "x = 0\ny = 0\n"}

    assert try_reopen_side_taken(orch, _result(ou)) is True
    assert ou.accepted.provenance == "model_side_take_reopen"
    assert ou.accepted.resolved_text.rstrip("\n") == weave.rstrip("\n")
    assert (tmp_path / PATH).read_text() == _spliced(weave)
    ev, = _events(orch, REOPENED)
    assert ev["candidate"] == "model_weave"
    # the flip was offered first, and its failure reached the weave prompt
    flips = [e for e in _events(orch, DECLINED) if e["candidate"] == "other_side"]
    assert flips and flips[0]["stage"] == "verify"
    # the weave was told which arm deleted the region
    assert "REPLAYED is EMPTY" in orch.resolution_engine.asks[0][0]


def test_an_empty_side_weave_decline_restores_the_bytes_and_the_take(tmp_path):
    """The same contract as every other decline: the pre-rung bytes and the
    unit's accepted candidate come back."""
    u, ou = _empty_side_unit(winner=FIX)
    before = ou.accepted
    on_disk = _spliced(FIX)
    orch = _FakeOrch(tmp_path, verify=[False, False], gate=[True], on_disk=on_disk)
    orch._stall_stage_sides = lambda _p: {
        "current": "x = 0\n" + FIX + "y = 0\n", "replayed": "x = 0\ny = 0\n"}
    # the retry echoes the survivor verbatim — a take again, refused
    orch.resolution_engine = _Engine(reply=f"```python\n{FIX}```")

    assert try_reopen_side_taken(orch, _result(ou)) is False
    assert ou.accepted is before and ou.superseded is False
    assert (tmp_path / PATH).read_text() == on_disk


def test_the_empty_side_prompt_says_which_arm_deleted_the_region():
    u, _ou = _empty_side_unit(winner=FIX)
    p = weave_prompt("lib.py", "python", [(u, "current")], [None], [])
    assert "REPLAYED is EMPTY" in p and "that side deleted this region" in p
    # the ordinary prompt carries no such note
    assert "is EMPTY" not in weave_prompt("lib.py", "python", [(_unit(), "current")], [None], [])


def test_an_empty_side_fence_is_judged_by_the_echo_and_empty_refusals():
    """A blank arm has no line a fence could keep, and a fence that keeps
    none of the survivor's lines can still honor the deletion. So a weave
    is never asked what it keeps; the empty fence and the echo of the
    survivor are what is refused."""
    ue, _a = _empty_side_unit(winner=FIX)
    # a weave sharing no line with the survivor's content is sound: the
    # gate judges it
    assert parse_weave("```python\ndef a():\n    return 1\n```", [(ue, "current")])[0] is not None
    # an empty fence for the empty-side region is still refused, and so is
    # an echo of the survivor
    assert parse_weave("```python\n```", [(ue, "current")]) == (None, "empty_region")
    assert parse_weave(f"```python\n{FIX}```", [(ue, "current")]) == (None, "arm_echo")


def test_an_empty_side_region_never_decides_a_multi_region_reply():
    """With an ordinary region beside it, the reply's fate is the ordinary
    region's alone: whatever an ordinary pair does with the same second
    fence, the empty-side + ordinary pair does too. The blank arm adds no
    refusal and removes none."""
    ue, _a = _empty_side_unit(winner=FIX)
    uo = _unit()
    u2 = _unit(unit_id="lib.py:1:1")
    first = "def a():\n    return 5\n"
    for second in ("def a():\n    return 1\n    z = 9\n",      # a line of CUR only
                   "def a():\n    return 1\n    return 2\n",  # a line of each arm
                   "def a():\n    q = 3\n",                   # neither arm's content
                   REP,                                          # an echo
                   ""):                                          # empty
        reply = f"```python\n{first}```\n```python\n{second}```"
        ordinary = parse_weave(reply, [(uo, "current"), (u2, "current")])
        mixed = parse_weave(reply, [(ue, "current"), (uo, "current")])
        assert mixed == ordinary, (second, ordinary, mixed)


def test_an_ordinary_pair_refuses_only_an_echo_or_an_empty_fence():
    """The control, pinned on its own: an ordinary pair takes a fence that
    is neither of its unit's arms nor empty, whether it keeps a line of
    each arm, of one, or of neither; an echo and an empty fence are
    refused. What a fence keeps is the gate's to judge."""
    u1, u2 = _unit(), _unit(unit_id="lib.py:1:1")
    first = "def a():\n    return 5\n"
    def _pair(second):
        return parse_weave(f"```python\n{first}```\n```python\n{second}```",
                           [(u1, "current"), (u2, "current")])
    assert _pair(REP) == (None, "arm_echo")
    assert _pair("") == (None, "empty_region")
    for second in ("def a():\n    return 1\n    return 2\n",   # a line of each
                   "def a():\n    return 1\n    z = 9\n",      # a line of one
                   "def a():\n    q = 3\n"):                   # of neither
        blocks, why = _pair(second)
        assert (blocks, why) == (
            [first.rstrip("\n"), second.rstrip("\n")], None), second


def _show(repo: Path, spec: str) -> str:
    from tests.conftest import git
    return git(repo, "show", spec).stdout


def test_the_retry_shows_the_previous_output_inside_one_fence(tmp_path):
    """The weave's retry carries the model's previous output back with
    the verification's error. It stood raw in the prompt: whatever prose
    the model had written around its block sat at the prompt's own
    level, a line above the instruction that follows, as if the prompt
    had said it. The previous output rides inside one fence longer than
    any run it carries, byte-identical — quoted, not restated."""
    from capybase.adapters.parsers import _iter_fenced_blocks, fence_run_for

    u = _unit()
    bad_weave = "def a():\n    return old_flag + 3\n"
    good_weave = "def a():\n    return 3\n"
    # the model's own prose around its block
    previous = ("Here is the merge, the other arm's identifier kept:\n"
                f"```python\n{bad_weave}```\n")
    replies = [previous, f"```python\n{good_weave}```"]

    class _SeqEngine(_Engine):
        def raw_complete(self, prompt, *, json_mode=False, max_tokens=None):
            self.asks.append((prompt, max_tokens))
            return LLMResponse(text=replies.pop(0), finish_reason="stop")

    engine = _SeqEngine()
    orch = _FakeOrch(tmp_path, verify=[False, False, True], gate=[True],
                     engine=engine)
    err_seq = ["'old_flag' undeclared", "'old_flag' undeclared"]
    orig_v = orch.verification.verify_file

    def _v(path, language, original, spans, **kw):
        res = orig_v(path, language, original, spans, **kw)
        if not res.passed:
            return NS(passed=False, hard_failures=[err_seq.pop(0)])
        return res

    orch.verification = NS(verify_file=_v)
    assert try_reopen_side_taken(orch, _result(_take(u, CUR, "current"))) is True
    retry_prompt = engine.asks[1][0]
    head = "Your previous merged output:\n"
    tail = retry_prompt[retry_prompt.index(head) + len(head):]
    opener = tail.split("\n", 1)[0]
    assert opener == fence_run_for(previous)     # longer than any run it carries
    lang, body, closed = next(_iter_fenced_blocks(tail))
    assert closed is True and lang == ""
    assert body == previous.strip()      # the whole output, its fence inside
    assert retry_prompt.endswith("block(s).")
