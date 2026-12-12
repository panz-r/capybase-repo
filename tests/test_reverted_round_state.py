"""A repair round that fails harder than the best known is reverted: the
whole-file repair loop puts the better text back. The unit pairs and the
validation in its hands stayed the discarded round's, so whatever followed
the loop read one text and was handed the diagnostics of another.

php-history-0028 (2026-12-12): after the revert the final deterministic
repair composed from the discarded pairs, and the arity door — one surgical
ask for a call whose argument count the compiler named — was given the
discarded buffer's diagnostic against the reverted text, found no such
call, and declined without asking the model. The session escalated on a
tree whose one fault was that call.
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


def test_the_loop_hands_on_one_round_after_a_reverted_one(tmp_path, monkeypatch):
    """The real step, a one-round repair budget. The first composition fails
    on one fault; the repair round's model answer fails on two and is
    reverted; the budget ends the loop there. The arity door is the first
    door after the ladder and takes the loop's pairs, text and validation:
    it must get the reverted round's, all three."""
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
        return _failing(_TWO if any(_WORSE in text for text in texts) else [_ONE])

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
                 "_try_context_merge", "_try_zero_resolution_round",
                 "_try_context_fault_round", "_try_artifact_regeneration",
                 "_wholesale_winner_floor", "_f1_tier2_adjudicate"):
        monkeypatch.setattr(orch, door, lambda *a, **k: None)

    def arity_door(path, language, original, units, accepted, buffer,
                   file_validation, *rest, **kwargs):
        seen["door"] = (accepted, buffer, file_validation)
        return None

    monkeypatch.setattr(orch, "_try_arity_repair", arity_door)
    result = orch._resolve_step()

    kinds = [e.event_type for e in orch.journal.read_events()]
    assert "wf_repair_reverted_worse" in kinds, kinds
    assert result.escalated
    accepted, buffer, file_validation = seen["door"]
    assert _WORSE not in buffer
    assert accepted == seen["best_pairs"] and all(
        _WORSE not in cand.resolved_text for _unit, cand in accepted), [
        cand.resolved_text for _unit, cand in accepted]
    assert [f.message for f in file_validation.hard_failures] == [_ONE]
    assert "wf_revert_made_whole" in kinds, kinds
