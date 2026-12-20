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


_TRIO_SKIPS = ("signature_tail_weave_skipped", "decldef_alignment_skipped",
               "parameter_coherence_repair_skipped")


def test_sigtail_decldef_and_paramsig_declines_are_marked_tried(tmp_path):
    """Three rungs wrote their own rotation and marked their tried-key
    only after a failed revalidation. A rung that answered None —
    declined, skip journaled — left the key unmarked, and re-ran and
    re-journaled the same skip every round on the unchanged buffer,
    against the law the beam's header states for its siblings."""
    orch = _c4_orch(tmp_path)
    accepted: list = []
    original = "int f() {\n    return 1;\n"

    orch._whole_file_repair(
        "src/f.c", accepted, original, list(_BRACE_FAILURES),
        deterministic_only=True)
    kinds1 = [e[0] for e in orch.journal.events]
    for skipped in _TRIO_SKIPS:
        assert skipped in kinds1, (skipped, kinds1)   # each declined, and said so

    orch._whole_file_repair(
        "src/f.c", accepted, original, list(_BRACE_FAILURES),
        deterministic_only=True)
    kinds2 = [e[0] for e in orch.journal.events]
    for skipped in _TRIO_SKIPS:
        assert kinds2.count(skipped) == 1, (skipped, kinds2.count(skipped))


def test_rr57_62_majority_rescue_decline_is_journaled():
    """The observability half at the gather seat (no loop there — the
    decline journal is the law), pinned at the source grain."""
    import inspect
    from capybase import orchestrator as _src
    assert "majority_side_rescue_declined" in inspect.getsource(_src)


# ---------------------------------------------------------------------------
# The accept-decline half of the same law: a rung that FIRES and is
# declined by the accept's revalidation must mark its key tried, so the
# next round on the unchanged buffer does not re-derive the candidate.
# ---------------------------------------------------------------------------

def _declining_gate():
    from capybase.conflict_model import VerificationResult

    def _decline_verify(*_a, **_k):
        return VerificationResult(
            candidate_id="under-test", unit_id="src/f.py:1:0",
            passed=False, hard_failures=[])

    return SimpleNamespace(verify=_decline_verify,
                           verify_file=_decline_verify)


def _py_dup_unit():
    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit)

    original = "keep_mark = 7\nspare_pad = 0\nspare_pad = 0\n"
    unit = ConflictUnit(
        session_id="s", step_index=1, path="src/f.py", language="python",
        conflict_type="UU", unit_id="src/f.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=original),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=original),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=original),
        original_worktree_text=original, marker_span=(0, 2),
        structural_metadata={})
    cand = CandidateResolution(
        candidate_id="src/f.py:1:0:structural", unit_id="src/f.py:1:0",
        model_name="structural", prompt_version="structural",
        resolved_text=original, provenance="deterministic_structural")
    return [(unit, cand)], original


def test_a_gate_declined_eradication_never_re_derives_same_candidate(
        tmp_path):
    """The dup-eradication rung fires (the python half: two identical
    module assignments), the accept's revalidation declines the
    candidate — the rung must be TRIED for that signature+buffer so the
    next round does not re-splice, re-derive the same candidate, and
    decline it again."""
    orch = _c4_orch(tmp_path)
    orch.verification = _declining_gate()
    accepted, original = _py_dup_unit()
    failures = [SimpleNamespace(
        validator="dup_definition",
        message="line 3: variable 'spare_pad' defined more than once",
        detail={})]

    orch._whole_file_repair(
        "src/f.py", accepted, original, list(failures),
        deterministic_only=True)
    declined = [e for e in orch.journal.events
                if e[0] == "deterministic_dup_eradication_failed_revalidation"]
    assert len(declined) == 1, (
        "the rung must fire once and its candidate be declined once")

    orch._whole_file_repair(
        "src/f.py", accepted, original, list(failures),
        deterministic_only=True)
    declined2 = [e for e in orch.journal.events
                 if e[0] == "deterministic_dup_eradication_failed_revalidation"]
    assert len(declined2) == 1, (
        "the unchanged buffer must not re-derive the declined candidate")


def test_a_gate_declined_gcc_fixit_never_re_runs_the_compiler(tmp_path):
    """The gcc-fixit rung produces a candidate from the compiler's own
    fix-it hint, the accept's revalidation declines it — the rung must
    be TRIED for that signature+buffer; the unmarked seat re-invoked
    gcc on the unchanged buffer every round."""
    import shutil

    if shutil.which("gcc") is None:
        import pytest
        pytest.skip("gcc not available")
    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit)

    orch = _c4_orch(tmp_path)
    orch.verification = _declining_gate()
    original = "int pad_tone(void) {\n    return 1\n}\n"
    unit = ConflictUnit(
        session_id="s", step_index=1, path="src/g.c", language="c",
        conflict_type="UU", unit_id="src/g.c:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=original),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=original),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=original),
        original_worktree_text=original, marker_span=(0, 2),
        structural_metadata={})
    accepted = [(unit, CandidateResolution(
        candidate_id="src/g.c:1:0:structural", unit_id="src/g.c:1:0",
        model_name="structural", prompt_version="structural",
        resolved_text=original, provenance="deterministic_structural"))]
    failures = [SimpleNamespace(
        validator="syntax",
        message="src/g.c:2:12: error: syntax error before '}' token",
        detail={})]

    orch._whole_file_repair(
        "src/g.c", accepted, original, list(failures),
        deterministic_only=True)
    declined = [e for e in orch.journal.events
                if e[0] == "deterministic_gcc_fixit_failed_revalidation"]
    assert len(declined) == 1, (
        "the fixit rung must fire once and its candidate be declined once")

    orch._whole_file_repair(
        "src/g.c", accepted, original, list(failures),
        deterministic_only=True)
    declined2 = [e for e in orch.journal.events
                 if e[0] == "deterministic_gcc_fixit_failed_revalidation"]
    assert len(declined2) == 1, (
        "the unchanged buffer must not re-invoke gcc for the declined "
        "candidate")
