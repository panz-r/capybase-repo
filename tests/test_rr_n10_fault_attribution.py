"""RR-N-10 (REVIEW-REPORT round 2, HIGH): three precision defects in the
splice-fault attribution and the post-stop model round.

1. The refined base was compared UNFRAMED against a frame-embedded
   candidate (S30-161a re-embeds refined resolutions in the
   refined_placement frame) — any net brace in the stripped common
   ground read as the candidate's doing (a false "region" that blocked
   the context-owned "edge" repair).
2. Unrefined marker units fell back to ``u.base.text`` — the WHOLE
   stage-1 base file — so a hunk-sized candidate was delta-compared
   against lines mostly outside the hunk.
3. ``_try_post_stop_model_round`` passed ``failures=[]`` to
   ``_whole_file_repair``: every fault-exemption scan saw nothing and
   fault_idx -1 flipped ``_skip_model_re_resolve`` on multi-unit files
   — the documented "ONE model-armed whole-file repair" silently
   degraded to deterministic-only (the zero-resolution sibling passes
   ``file_validation.hard_failures``).
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.orchestrator import (
    Orchestrator,
    _splice_fault_attribution,
)


def _mk_unit(*, span=(1, 5), base_text="", meta=None, language="c"):
    return ConflictUnit(
        session_id="s", step_index=1, path="src/f.c", language=language,
        conflict_type="UU", unit_id="src/f.c:1:0",
        unit_kind="text_marker_block" if span else "whole_file",
        base=ConflictSide(label="BASE", text=base_text),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="c"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="r"),
        original_worktree_text="orig", marker_span=span,
        structural_metadata=dict(meta or {}),
    )


def _cand(text):
    return CandidateResolution(
        candidate_id="c0", unit_id="src/f.c:1:0", model_name="t",
        prompt_version="v", resolved_text=text, provenance="plain_llm")


# ---------------------------------------------------------------------------
# leg 1a: the refined base is framed with the placement's prefix/suffix
# ---------------------------------------------------------------------------


def test_rr_n10_framed_refined_base_not_falsely_region_attributed():
    """The stripped common ground opens a scope whose close lives INSIDE
    the refined hunk: the unframed base's delta is -1 while the
    frame-embedded candidate's is 0 — the old comparison blamed the
    region for the frame's own braces."""
    u = _mk_unit(meta={
        "diff3_refined": {"base": "stmt;\n}"},
        "refined_placement": {"prefix": ["if (cond) {"], "suffix": []},
    })
    resolved = "if (cond) {\nstmt;\n}"     # framed like the splice ships it
    assert _splice_fault_attribution("orig", [(u, _cand(resolved))]) == \
        ("edge", None)


def test_rr_n10_refinement_without_placement_still_blames_deviant_region():
    """The corollary: refinement WITHOUT placement stripped nothing, so
    the unframed comparison stays — a genuinely deviant region still
    blames 'region' (the framing must not become a blanket excuse)."""
    u = _mk_unit(meta={"diff3_refined": {"base": "stmt;\n}"}})
    deviant = "stmt;\n}\n}"               # one brace MORE than the base
    assert _splice_fault_attribution("orig", [(u, _cand(deviant))]) == \
        ("region", u)


# ---------------------------------------------------------------------------
# leg 1b: the unrefined marker unit's whole-file base is unjudgeable
# ---------------------------------------------------------------------------


def test_rr_n10_unrefined_marker_unit_skipped_not_compared_to_whole_file():
    """u.base.text is the whole stage-1 file for marker units: its own
    imbalance (outside the hunk) leaked into the old hunk-vs-whole-file
    delta — a balanced hunk was blamed for the file's braces."""
    whole_base = "int main() {\n    launch();\n    run();\n"   # delta +1
    u = _mk_unit(span=(1, 3), base_text=whole_base)            # no refinement
    balanced_hunk = "x;\ny;\nz;"                                # delta 0
    assert _splice_fault_attribution("orig", [(u, _cand(balanced_hunk))]) == \
        ("edge", None)


def test_rr_n10_whole_file_unit_still_judged():
    """marker_span=None (whole-file units) compare file-vs-file — the one
    shape where the base.text comparison is valid, and it stays."""
    u = _mk_unit(span=None, base_text="int a;\nint b;\n")       # delta 0
    deviant = "int a;\nint b;\nint c() {\n"                     # delta +1
    assert _splice_fault_attribution("orig", [(u, _cand(deviant))]) == \
        ("region", u)


# ---------------------------------------------------------------------------
# leg 2: the post-stop round passes the COLLECTED failures, not []
# ---------------------------------------------------------------------------


class _Journal:
    def __init__(self) -> None:
        self.events: list = []

    def emit(self, name, payload, **kw):
        self.events.append((name, payload))


class _FakeOrch:
    step = 1

    def __init__(self):
        self.journal = _Journal()
        self.git = SimpleNamespace(repo="/tmp/fake-repo")
        self.verification = self._Verification()
        self._repair_calls: list = []

    class _Verification:
        def __init__(self):
            self.calls: list = []

        def verify_file(self, path, language, original, spans, *,
                        repo_root="", whole_text=None, **kw):
            self.calls.append({"path": path, "whole_text": whole_text})
            _fail = SimpleNamespace(
                validator="syntax", severity="error",
                message="src/f.c:2:1: expected ';'",
                detail={})
            return SimpleNamespace(
                passed=False, hard_failures=[_fail],
                features={}, warnings=[])

    def _post_stop_spend_gate(self, path):
        return True, {"solve_rate": 0.5}

    def _whole_file_repair(self, path, accepted, original, failures, **kw):
        self._repair_calls.append(
            {"path": path, "failures": list(failures or []),
             "wall_deadline": kw.get("wall_deadline")})
        return accepted          # a rescue-shaped outcome (not None)


# the unbound-method driving convention
_FakeOrch._try_post_stop_model_round = (
    Orchestrator.__dict__["_try_post_stop_model_round"])


_ORIG = "a\n<<<<<<< H\nb\n=======\nc\n>>>>>>> b\nd\n"


def test_rr_n10_post_stop_round_collects_real_failures():
    """The round verify_files the CURRENT buffer and hands its hard
    failures to _whole_file_repair — the old [] made every fault
    exemption scan see nothing and flipped the model skip on multi-unit
    files."""
    orch = _FakeOrch()
    u = _mk_unit(span=(1, 5))
    accepted = [(u, _cand("B"))]
    out = orch._try_post_stop_model_round("src/f.c", accepted, _ORIG)
    assert out is accepted                     # the rescue shape rides out
    assert orch.verification.calls, "the buffer was never verified"
    # the spliced buffer (a\nB\nd + the original's trailing newline)
    assert orch.verification.calls[0]["whole_text"] == "a\nB\nd\n"
    # THE contract: the collected failure reached the repair, not []
    assert len(orch._repair_calls) == 1
    passed = orch._repair_calls[0]["failures"]
    assert passed and passed[0].message == "src/f.c:2:1: expected ';'"
    # the latch holds: a second round does not re-ask
    orch._try_post_stop_model_round("src/f.c", accepted, _ORIG)
    assert len(orch._repair_calls) == 1


def test_post_stop_round_threads_the_wall_deadline():
    """The carried wall deadline reaches _whole_file_repair, the same
    thread the zero-resolution sibling runs: without it this
    exhaustion-tail door can spend past the wall."""
    orch = _FakeOrch()
    u = _mk_unit(span=(1, 5))
    accepted = [(u, _cand("B"))]
    orch._try_post_stop_model_round("src/f.c", accepted, _ORIG,
                                    wall_deadline=1234.5)
    assert len(orch._repair_calls) == 1
    assert orch._repair_calls[0]["wall_deadline"] == 1234.5
