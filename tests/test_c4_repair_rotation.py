"""C4 (sprint-22): repair-diversity rotation in _whole_file_repair.

A deterministic repair that already failed for a failure signature never
re-runs for the same signature — the round falls through to the next
strategy instead of repeating itself (axum-0013: two whole-file repair
rounds ran the identical failed brace repair to the identical failure).
"""

from types import SimpleNamespace

from capybase.orchestrator import Orchestrator

from tests.test_micro_cegis import _FakeGit, _RecJournal


def _c4_orch(tmp_path):
    orch = object.__new__(Orchestrator)
    orch.journal = _RecJournal()
    orch.step = 1
    repo = tmp_path / "r"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "f.c").write_text("int f() {\n    return 1;\n")
    orch.git = _FakeGit(repo, {
        1: "int f() {\n    return 1;\n",
        2: "int f() {\n    return 1;\n",
        3: "int f() {\n    return 1;\n",
    })
    orch.verification = None
    orch.config = SimpleNamespace(
        policy=SimpleNamespace(max_whole_file_repair_seconds=0),
        future=SimpleNamespace(enable_micro_cegis=True),
    )
    orch._write_worktree_only = lambda *a, **k: None
    return orch


# A brace-shaped failure the deterministic repair cannot fix (two
# unclosed braces — the rung handles a single imbalance only).
def _failure(msg: str) -> SimpleNamespace:
    return SimpleNamespace(validator="syntax", message=msg, detail={})


_BRACE_FAILURES = [_failure(
    "splice coherence: unbalanced braces at line 4 "
    "(missing closing brace — 2 unclosed '{' (add 2 '}' before line 4))")]


def test_failed_repair_never_repeats_for_same_signature(tmp_path):
    orch = _c4_orch(tmp_path)
    accepted: list = []
    original = "int f() {\n    return 1;\n"

    # Round 1: the brace repair runs and fails (journaled), the symbol
    # injection declines (nothing to inject for this signature).
    orch._whole_file_repair(
        "src/f.c", accepted, original, list(_BRACE_FAILURES),
        deterministic_only=True)
    kinds1 = [e[0] for e in orch.journal.events]
    assert "brace_repair_skipped" in kinds1

    # Round 2, identical signature: the brace repair is SKIPPED (rotation),
    # and the symbol injection is skipped too (already declined for this
    # signature). No mechanism repeats itself.
    orch._whole_file_repair(
        "src/f.c", accepted, original, list(_BRACE_FAILURES),
        deterministic_only=True)
    rotations = [e for e in orch.journal.events if e[0] == "repair_rotation"]
    skipped = {e[1].get("skipped") for e in rotations}
    assert "brace" in skipped
    assert "symbol_inject" in skipped

    # A DIFFERENT failure signature re-arms both repairs (a new defect
    # shape deserves fresh deterministic attempts).
    orch.journal.events.clear()
    orch._whole_file_repair(
        "src/f.c", accepted, original,
        [_failure("splice coherence: unbalanced braces at "
                  "line 9 (extra closing brace)")],
        deterministic_only=True)
    kinds3 = [e[0] for e in orch.journal.events]
    assert "repair_rotation" not in kinds3


def test_rr45rc_better_buffer_tracker_reverts_worsening_rounds():
    """FU-RR45R-c (keep-the-better-buffer): a wf-repair round that fails
    HARDER than the best known reverts the loop to the better buffer.
    polars-0015's live shape: round 0 failed with 1 cargo error, the
    shattered-repair splice made it 5, and the loop kept repairing —
    and finally escalated — the WORSE text while mechanism_effect read
    REDUCED (signature comparison cannot see counts)."""
    from capybase.orchestrator import _BetterBufferTracker

    t = _BetterBufferTracker()
    # round 0: first failing buffer becomes the best (no revert)
    assert t.observe("buf_three_errors", 3) is None
    # round 1: strictly worse → revert to the best
    assert t.observe("buf_five_errors", 5) == "buf_three_errors"
    # round 2 (on the reverted buffer): strictly BETTER than the best
    # → adopted as the new best, no revert
    assert t.observe("buf_two_errors", 2) is None
    assert (t.best_buffer, t.best_count) == ("buf_two_errors", 2)
    # equal-count rounds never revert (different text, same severity —
    # the loop's signature machinery owns same-shape handling)
    assert t.observe("buf_other_two", 2) is None
    # a worse round whose text EQUALS the best needs no swap
    assert t.observe("buf_two_errors", 4) is None
    # and the best survives for the next worse round to revert to
    assert t.observe("buf_four_errors", 4) == "buf_two_errors"


def test_rr57_62_phase2_rungs_decline_journaled_never_repeated(tmp_path):
    """RR57-62: the phase-2 rungs' declines are JOURNALED (never the
    old silent bare None) and MARKED TRIED for the failure signature —
    a failed revalidation re-ran every rung on the unchanged buffer
    every round (the C4 anti-repeat law bypassed by exactly the rungs
    the phase-1 family had already learned to rotate)."""
    orch = _c4_orch(tmp_path)
    accepted: list = []
    original = "int f() {\n    return 1;\n"

    # Round 1: the phase-2 rungs decline LOUDLY for this signature.
    orch._whole_file_repair(
        "src/f.c", accepted, original, list(_BRACE_FAILURES),
        deterministic_only=True)
    declined1 = [e[1]["rung"] for e in orch.journal.events
                 if e[0] == "wf_rung_declined"]
    assert declined1, "the phase-2 declines must be journaled"
    assert "det_pp" in declined1 and "det_cc" in declined1, declined1

    # Round 2, identical signature + unchanged buffer: no phase-2 rung
    # re-runs — the silent-skip path emits NOTHING for them again.
    orch._whole_file_repair(
        "src/f.c", accepted, original, list(_BRACE_FAILURES),
        deterministic_only=True)
    declined2 = [e[1]["rung"] for e in orch.journal.events
                 if e[0] == "wf_rung_declined"]
    assert set(declined2) <= set(declined1), (declined1, declined2)

    # A DIFFERENT failure signature re-arms the rungs (C4b's law — a
    # new defect shape earns fresh deterministic attempts).
    orch.journal.events.clear()
    orch._whole_file_repair(
        "src/f.c", accepted, original,
        [_failure("splice coherence: unbalanced braces at "
                  "line 9 (extra closing brace)")],
        deterministic_only=True)
    declined3 = [e[1]["rung"] for e in orch.journal.events
                 if e[0] == "wf_rung_declined"]
    assert "det_pp" in declined3


def test_rr57_62_majority_rescue_decline_is_journaled():
    """The observability half at the gather seat (no loop there — the
    decline journal is the law), pinned at the source grain."""
    import inspect
    from capybase import orchestrator as _src
    assert "majority_side_rescue_declined" in inspect.getsource(_src)
