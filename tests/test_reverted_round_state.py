"""A repair round that fails harder than the best known is reverted: the
whole-file repair loop puts the better text back. Two defects in that guard,
one case, one day (php-history-0028, 2026-12-12).

The text only went back. The unit pairs and the validation in the loop's
hands stayed the discarded round's (15:05), so whatever followed the loop
read one text and was handed the diagnostics of another: the final
deterministic repair composed from the discarded pairs, and the repair that
asked the model for a call whose argument count the compiler named (since
removed from the tree) was given the discarded buffer's diagnostic against
the reverted text, found no such call, and declined without asking the
model.

And "fails harder" was read from the hard failures. The gate reports a
failed build as ONE failure that carries the rest in its detail, so a round
whose answer took the build from two errors to seven — adding a fault at
another call — read as one failure before and one after and was kept
(15:51). A repair spliced into that buffer was then declined for the fault
the kept round had added.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from capybase.config import Config
from capybase.orchestrator import Orchestrator
from capybase.resolution_engine import ResolutionEngine
from capybase.verification import VerificationFailure, VerificationResult

_WORSE = "int worse;"
_ONE = "src/f.c:9:1: error: the one failure"
_TWO = ["src/f.c:9:1: error: worse one", "src/f.c:9:5: error: worse two"]
_BUILD = {"source": "whole_file_build", "build_cmd": "make -j1"}


def _failing(messages: list[str]):
    return VerificationResult(
        candidate_id="f.c:file", unit_id="f.c:file", passed=False,
        hard_failures=[
            VerificationFailure(
                validator="build_test", severity="error", message=m,
                detail={"all_real_errors": [m]})
            for m in messages],
        features={"syntax_tool": "cc_build_command",
                  "build_error_count": len(messages)})


def _build_failing(errors: list[str]):
    """The gate's report of a failed build: one failure, the rest of the
    compiler's errors carried in its detail and counted in the features."""
    return VerificationResult(
        candidate_id="f.c:file", unit_id="f.c:file", passed=False,
        hard_failures=[VerificationFailure(
            validator="syntax", severity="error", message=errors[0],
            detail={**_BUILD, "all_real_errors": list(errors[:5])})],
        features={"syntax_tool": "cc_build_command",
                  "build_error_count": len(errors)})


def test_the_tracker_remembers_the_round_it_may_return_to():
    """The best round is remembered whole: its unit pairs and the validation
    that judged it ride with its text, and the round that was discarded is
    remembered by its own objects."""
    from capybase.orchestrator import _BetterBufferTracker
    t = _BetterBufferTracker()
    best_pairs, best_val = [("u", "best")], _failing([_ONE])
    worse_pairs, worse_val = [("u", "worse")], _failing(_TWO)
    assert t.observe("best", 1, best_pairs, best_val) is None
    assert t.state_to_carry("best", best_pairs, best_val) is None
    # a worse round: the text comes back, and with it the round it is from
    assert t.observe("worse", 2, worse_pairs, worse_val) == "best"
    assert t.state_to_carry("best", worse_pairs, worse_val) == (best_pairs, best_val)
    # a newer validation of the text on hand stays
    newer = _failing(["a build's own verdict of the best text"])
    assert t.state_to_carry("best", worse_pairs, newer) == (best_pairs, newer)
    # nothing is replaced once the text or the pairs have moved on
    assert t.state_to_carry("other", worse_pairs, worse_val) is None
    assert t.state_to_carry("best", [("u", "other")], worse_val) is None
    # and nothing after a round that was not reverted
    assert t.observe("other", 1, [("u", "other")], worse_val) is None
    assert t.state_to_carry("best", worse_pairs, worse_val) is None


def test_a_round_is_weighed_by_the_build_s_errors():
    """A failing round's severity: one for each of its hard failures, except
    the whole-file build's, which counts the compiler's errors. Without
    their number the build's failure is one, and a failure that is not the
    build's counts as one beside it."""
    from capybase.orchestrator import _BetterBufferTracker
    two = _build_failing(["a.c:1: error: one", "a.c:2: error: two"])
    seven = _build_failing([f"a.c:{i}: error: {i}" for i in range(7)])
    assert len(two.hard_failures) == len(seven.hard_failures) == 1
    assert _BetterBufferTracker.severity(two) == 2
    assert _BetterBufferTracker.severity(seven) == 7
    # the first five errors ride in the detail; the count is the feature's
    assert len(seven.hard_failures[0].detail["all_real_errors"]) == 5
    no_count = seven.model_copy(update={"features": {"syntax_tool": "cc_build_command"}})
    assert _BetterBufferTracker.severity(no_count) == 1
    beside = two.model_copy(update={"hard_failures": two.hard_failures + [
        VerificationFailure(validator="syntax", severity="error", message="a note")]})
    assert _BetterBufferTracker.severity(beside) == 3
    assert _BetterBufferTracker.severity(_failing([_ONE])) == 1
    # so the guard reverts a round that added compile errors where the
    # count of failures could not tell the two apart
    t = _BetterBufferTracker()
    assert t.observe("two", _BetterBufferTracker.severity(two), [("u", "two")], two) is None
    assert t.observe("seven", _BetterBufferTracker.severity(seven),
                     [("u", "seven")], seven) == "two"


def _in_the_build(errors: list[str]):
    return _build_failing(errors)


def test_a_repair_that_clears_the_resolved_file_is_kept_for_having_cleared_it():
    """The resolved file's own failure outranks any count of the compiler's.

    A text that still fails in the resolved file reports the errors the
    compiler reached before it stopped there; that number is a lower bound.
    The repair that clears the file lets the compiler go on, and what it
    finds behind — other files reading the same defect — is reported once
    per reader. libuv-history-0082 (2026-12-17): one stray backslash against
    four reports of two macro entries numbered alike put the broken header
    back, and the step shipped the text it had already repaired."""
    from capybase.orchestrator import _BetterBufferTracker
    header = "include/uv.h"
    switches = (97, 109, 121, 133)
    stray = _in_the_build([header + ":125:35: error: stray '\\' in program"])
    revealed = _in_the_build(
        [f"src/uv-common.c:{ln}:39: error: duplicate case value"
         for ln in switches])
    t = _BetterBufferTracker()
    assert t.observe("stray", 1, [("u", "stray")], stray, path=header) is None
    # the file is clean now: the four are not a regression over the one
    assert t.observe("revealed", 4, [("u", "revealed")], revealed,
                     path=header) is None
    assert t.best_buffer == "revealed"
    # among texts whose own file is clean, the count still decides
    more = _in_the_build(
        [f"src/uv-common.c:{ln}:39: error: duplicate case value"
         for ln in switches + (145, 157)])
    assert t.observe("more", 6, [("u", "more")], more, path=header) == "revealed"
    # and a round that breaks the resolved file again goes back, for one error
    again = _in_the_build([header + ":130:1: error: expected declaration"])
    assert t.observe("again", 1, [("u", "again")], again, path=header) == "revealed"
    assert t.best_buffer == "revealed"
    # two texts that both fail in the resolved file are weighed by count alone
    three = _in_the_build([f"{header}:{n}:1: error: three" for n in (1, 2, 3)])
    four = _in_the_build([f"{header}:{n}:1: error: four" for n in (1, 2, 3, 4)])
    t2 = _BetterBufferTracker()
    assert t2.observe("three", 3, [("u", "three")], three, path=header) is None
    assert t2.observe("four", 4, [("u", "four")], four, path=header) == "three"


def test_where_a_round_fails_is_read_from_the_locations_its_errors_name():
    """A failure of the flow's own validators is the resolved file's. A
    build's is the file's when one of its errors locates there, by the
    repository's path or by the worktree's; it is elsewhere's when every
    error locates in another file; and an error that locates nowhere the
    reader can tell is not known to be the file's fault or another's, so it
    counts as the file's."""
    from capybase.orchestrator import _BetterBufferTracker
    header = "include/uv.h"
    elsewhere = ["src/uv-common.c:97:39: error: duplicate case value"]
    assert _BetterBufferTracker.fails_in_file(
        _in_the_build(elsewhere), header) is False
    assert _BetterBufferTracker.fails_in_file(
        _in_the_build(elsewhere + [header + ":3:1: error: here too"]), header) is True
    assert _BetterBufferTracker.fails_in_file(
        _in_the_build(["/var/tmp/w/r/" + header + ":125:35: error: stray"]), header) is True
    assert _BetterBufferTracker.fails_in_file(
        _in_the_build(["make: *** [all] Error 2"]), header) is True
    assert _BetterBufferTracker.fails_in_file(_failing([_ONE]), header) is True
    # a path the caller does not name leaves the build's errors unread
    assert _BetterBufferTracker.fails_in_file(_in_the_build(elsewhere), None) is True


def test_where_a_round_fails_is_read_through_the_one_location_grammar():
    """The tracker read coordinates with a grammar of its own, beside the
    one the gate and the stall fork read. It saw no paren dialect — tsc's
    and MSVC's ``src/index.ts(12,5)`` — and admitted any token shaped like
    a coordinate, a prose reference included. With a prose reference the
    only located name and the repaired file's own error in the paren
    dialect, the round was acquitted of its own file's failure, and ranked
    above every round that fails in the file: the inverse of the law the
    method states."""
    from capybase.orchestrator import _BetterBufferTracker
    file = "src/app.ts"
    prose = "see docs/build.md:42"
    assert _BetterBufferTracker.fails_in_file(_in_the_build([
        prose, "src/app.ts(12,5): error TS2304: Cannot find name 'x'"]),
        file) is True
    # the file's error in the colon dialect is the same answer
    assert _BetterBufferTracker.fails_in_file(_in_the_build([
        prose, "src/app.ts:12:5: error TS2304: Cannot find name 'x'"]),
        file) is True
    # and a round whose every error is in another file is still another's
    assert _BetterBufferTracker.fails_in_file(_in_the_build(
        ["src/other.ts(3,1): error TS2322: bad type"]), file) is False


def test_a_note_or_a_warning_does_not_say_a_round_fails_in_the_file():
    """The gate collects every compiler line that carries the word "error",
    and a note can carry it in a name: GCC's "in expansion of macro
    'UV_STRERROR_GEN'" points back into the header that defines the macro.
    The repaired header of libuv-history-0082 failed in the switches that
    read it; its notes were read as errors in the file, and the repair was
    reverted again (a live run on the first form of this law). Only a
    compiler's errors say where a text fails."""
    from capybase.orchestrator import _BetterBufferTracker
    header = "include/uv.h"
    switches = [
        "src/uv-common.c:97:39: error: duplicate case value",
        "src/uv-common.c:109:39: error: duplicate case value",
        header + ":126:3: note: in expansion of macro 'UV_STRERROR_GEN'",
        header + ":125:3: note: in expansion of macro 'UV_STRERROR_GEN'"]
    assert _BetterBufferTracker.fails_in_file(
        _in_the_build(switches), header) is False
    assert _BetterBufferTracker.fails_in_file(
        _in_the_build(switches[:2] + [header + ":130:1: warning: unused variable"]),
        header) is False
    # an error the compiler locates in the file is the file's, notes or not
    assert _BetterBufferTracker.fails_in_file(
        _in_the_build(switches + [header + ":125:35: error: stray '\\' in program"]),
        header) is True
    # and so the repair of the stray backslash is kept, four lines or not
    stray = _in_the_build([header + ":125:35: error: stray '\\' in program"])
    t = _BetterBufferTracker()
    assert t.observe("stray", 1, [("u", "stray")], stray, path=header) is None
    assert t.observe("switches", 4, [("u", "switches")], _in_the_build(switches),
                     path=header) is None
    assert t.best_buffer == "switches"


def test_the_loop_hands_the_tracker_the_file_it_repaired():
    import capybase.orchestrator as orch
    src = Path(orch.__file__).read_text()
    at = src.index("_better_wf.observe(")
    assert "path=path" in src[at:at + 160]


def _conflicted(tmp_path: Path) -> Path:
    repo = tmp_path / "r"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)

    tail = "int shared(int a) { return a; }\n"
    git("init", "-q", "-b", "main")
    (repo / "f.c").write_text("int base(void) { return 0; }\n" + tail)
    git("add", "-A"); git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "current")
    (repo / "f.c").write_text("int current(void) { return 1; }\n" + tail)
    git("add", "-A"); git("commit", "-q", "-m", "current")
    git("checkout", "-q", "main"); git("checkout", "-q", "-b", "replayed")
    (repo / "f.c").write_text("int replayed(void) { return 2; }\n" + tail)
    git("add", "-A"); git("commit", "-q", "-m", "replayed")
    git("checkout", "-q", "replayed")
    git("merge", "--no-ff", "-m", "merge", "current")     # conflicts
    return repo


def _drive(tmp_path, monkeypatch, gate):
    """The real step on a one-round repair budget: the first composition
    fails, the repair round's model answer is judged by ``gate``. Returns
    what the first door after the ladder — the context merge, which takes
    the loop's pairs, text and validation — was handed, with the journal's
    event names."""
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.policy.max_whole_file_repair_retries = 1
    orch = Orchestrator(
        cfg, repo=str(_conflicted(tmp_path)),
        resolution_engine=ResolutionEngine(cfg.model),
        out=lambda *_a, **_k: None)
    orch._step_seeded_files = set()

    def verify_file(*args, **kwargs):
        # the loop validates the splice from the unit pairs; the ship-gate
        # probe and the sides come as whole texts
        if kwargs.get("whole_is_pristine_side"):
            return _failing(["a pristine side that does not build"])
        whole = kwargs.get("whole_text")
        texts = ([whole] if whole is not None
                 else [text for _span, text in (args[3] if len(args) > 3 else [])])
        return gate(any(_WORSE in text for text in texts))

    monkeypatch.setattr(orch.verification, "verify_file", verify_file)
    monkeypatch.setattr(
        orch.verification, "verify",
        lambda unit, cand: VerificationResult(
            candidate_id=cand.candidate_id, unit_id=unit.unit_id, passed=True,
            hard_failures=[], features={}))

    seen: dict = {}

    def model_answer(path, accepted, original, failures, **kwargs):
        """The repair round's model leg, once: an answer that fails harder."""
        if seen.get("asked"):
            return None
        seen["asked"] = True
        seen["best_pairs"] = accepted
        orch._phase2_model_used = True
        (unit, cand), = accepted
        return [(unit, cand.model_copy(update={
            "candidate_id": "worse", "provenance": "plain_llm",
            "resolved_text": cand.resolved_text + _WORSE + "\n"}))]

    monkeypatch.setattr(orch, "_guarded_whole_file_repair", model_answer)
    for door in ("_try_true_side_portfolio", "_try_side_takeover_rescue",
                 "_try_zero_resolution_round",
                 "_try_context_fault_round", "_try_artifact_regeneration",
                 "_wholesale_winner_floor", "_f1_tier2_adjudicate"):
        monkeypatch.setattr(orch, door, lambda *a, **k: None)

    def merge_door(path, language, original, units, accepted, buffer,
                   file_validation, *rest, **kwargs):
        seen["door"] = (accepted, buffer, file_validation)
        return None

    monkeypatch.setattr(orch, "_try_context_merge", merge_door)
    result = orch._resolve_step()
    kinds = [e.event_type for e in orch.journal.read_events()]
    return seen, result, kinds


def _assert_the_door_got_the_reverted_round(seen, expected_failure):
    accepted, buffer, file_validation = seen["door"]
    assert _WORSE not in buffer
    assert accepted == seen["best_pairs"] and all(
        _WORSE not in cand.resolved_text for _unit, cand in accepted), [
        cand.resolved_text for _unit, cand in accepted]
    assert [f.message for f in file_validation.hard_failures] == [expected_failure]


def test_the_loop_hands_on_one_round_after_a_reverted_one(tmp_path, monkeypatch):
    """The first composition fails on one fault; the model's answer fails on
    two and is reverted; the budget ends the loop there. The door must get
    the reverted round's pairs, text and validation, all three."""
    seen, result, kinds = _drive(
        tmp_path, monkeypatch, lambda worse: _failing(_TWO if worse else [_ONE]))
    assert "wf_repair_reverted_worse" in kinds, kinds
    assert result.escalated
    _assert_the_door_got_the_reverted_round(seen, _ONE)
    assert "wf_revert_made_whole" in kinds, kinds


def test_a_round_that_adds_compile_errors_is_reverted(tmp_path, monkeypatch):
    """Both rounds fail the build: the gate reports each as one hard failure,
    the first with two compiler errors, the answer's with seven. Counted by
    failures the rounds read the same and the answer stayed. The answer must
    be reverted, and the door given the first composition."""
    seen, result, kinds = _drive(
        tmp_path, monkeypatch,
        lambda worse: _build_failing(
            [f"src/f.c:{9 + i}:1: error: {i}" for i in range(7 if worse else 2)]))
    assert "wf_repair_reverted_worse" in kinds, kinds
    assert result.escalated
    _assert_the_door_got_the_reverted_round(seen, "src/f.c:9:1: error: 0")
    assert "wf_revert_made_whole" in kinds, kinds
