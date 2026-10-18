"""S30-161a/161b/161c — the assembly's faithfulness, the era-ratchet's
coherence signal, and the zero-resolution file round.

161a (redis-0049's fatal defect): the rebase's marker blocks can be
WIDER than the diff3 refinement's tight hunks; the structural rules
consume the refined sides and their refined-width output was spliced
into the full marker_span — silently dropping the in-block common
ground (the loop-header trio before one block, the decrRefCount pair
beside another — the ``eleobj undeclared`` / missing-``}`` errors).
The refinement now records its placement (the common-ground frame),
and ``resolve_structurally`` re-embeds every refined-width output in
that frame; no single contiguous placement means the refinement is
declined for that unit (the raw marker sides are always width-safe).

161b: the source portfolio's current-first list order silently decided
the wholesale near-tie while the file's AUTO-MERGED majority already
spoke the other era's API — the file-era evidence now orders the
side-takes on a near-tie, and only pure side-takes cast era votes
(recombinant splices voted by token-mass accident).

161c: an all-deterministic resolution followed by a file-gate failure
earns exactly ONE model-armed whole-file repair round before the
escalation stands (the defer-to-ladder precedent's file-level twin).
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.orchestrator import (
    Orchestrator,
    _churn_near_tie,
    _file_era_evidence,
    _is_pure_side_take,
)
from capybase.structural_resolver import resolve_structurally


class _RecJournal:
    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def emit(self, event, payload, **_kw):
        self.events.append((event, payload))


def _unit(uid="u0", *, cur="int old_api() { return 1; }\n",
          rep="int new_api() { return 2; }\n",
          base="int old_api() { return 0; }\n", span=(1, 3)):
    return ConflictUnit(
        session_id="s", step_index=0, path="f.c", language="c",
        conflict_type="UU", unit_id=uid, unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text="x\n" + cur + "y\n", marker_span=span,
    )


# ---------------------------------------------------------------------------
# 161a: the placement + re-embed contract
# ---------------------------------------------------------------------------

def test_refined_output_is_reembedded_in_the_common_ground_frame():
    """The redis-0049 shape: the worktree block's current side carries
    common lines (the loop header) around the tighter refined hunk; the
    rule's refined-width output must come back wrapped in them."""
    # the WIDER marker block: header trio + blank + the 3-line conflict
    wide_cur = ("batch_begin(batch,&slot);\n"
                "for (entry = batch_peek(&slot); entry; "
                "entry = batch_peek(&slot)) {\n"
                "    note_t *note = entry_payload(entry);\n\n"
                "    rc = write_tag(out,label);\n"
                "    if (rc < 0) goto bail;\n"
                "    rc = write_note(out,note);\n")
    # the REFINED hunk: only the 3 conflict lines (the header is common)
    ref_cur = ("    rc = write_tag(out,label);\n"
               "    if (rc < 0) goto bail;\n"
               "    rc = write_note(out,note);\n")
    unit = _unit(cur=wide_cur, rep=ref_cur, base="common base\n")
    unit.structural_metadata["diff3_refined"] = {
        "current": ref_cur, "base": "common base\n", "replayed": ref_cur}
    unit.structural_metadata["refined_placement"] = {
        "prefix": wide_cur.split("\n")[:4], "suffix": []}
    # identical refined sides -> identical_sides returns the side verbatim
    out = resolve_structurally(unit)
    assert out.resolved
    lines = out.text.split("\n")
    # the common-ground frame survived around the rule output
    assert lines[0] == "batch_begin(batch,&slot);"
    assert lines[1] == (
        "for (entry = batch_peek(&slot); entry; entry = batch_peek(&slot)) {")
    assert lines[2] == "    note_t *note = entry_payload(entry);"
    assert "write_note(out,note)" in out.text


def test_refined_without_placement_passes_through_unwrapped():
    """The pairing contract: refinement WITHOUT placement means the sides
    were not stripped (the recording site declines unplaceable narrower
    hunks) — the output is used as-is, never wrapped."""
    unit = _unit(cur="same();\n", rep="same();\n", base="same();\n")
    unit.structural_metadata["diff3_refined"] = {
        "current": "same();\n", "base": "same();\n",
        "replayed": "same();\n"}
    # NO refined_placement key
    out = resolve_structurally(unit)
    assert out.resolved
    assert out.text == "same();\n"  # identical sides, unwrapped


def test_refined_placement_extraction_declines_multi_region():
    """The extractor's placement helper: a refined hunk that is not one
    contiguous region of the block side yields no placement (and the
    refinement is then not recorded for that unit)."""
    from capybase.conflict_extractor import _refined_placement
    block = SimpleNamespace(ours="b();\n", theirs="b2();\n")
    # 'b();' is a contiguous slice of the current side -> a frame exists
    unit = _unit(cur="a();\nb();\nc();\nd();\n", rep="a();\nb2();\nc();\nd();\n")
    placement = _refined_placement(block, unit)
    assert placement is not None
    assert placement["prefix"] == ["a();"]
    assert placement["suffix"] == ["c();", "d();"]
    # non-contiguous (two separated conflicts inside one wider block): the
    # refined hunk is not a contiguous slice of either side
    block2 = SimpleNamespace(ours="a();\nc();\n", theirs="a2();\nc2();\n")
    unit2 = _unit(cur="a();\nb();\nc();\nd();\n",
                  rep="a2();\nb();\nc2();\nd();\n")
    assert _refined_placement(block2, unit2) is None


# ---------------------------------------------------------------------------
# 161b: the file-era signal
# ---------------------------------------------------------------------------

class _FakeStageGit:
    """read_stage_blob-backed sides for _true_stage_sides."""

    def __init__(self, base, cur, rep):
        self.repo = "/tmp/does-not-exist"
        self._blobs = {1: base, 2: cur, 3: rep}

    def read_stage_blob(self, path, stage):
        return self._blobs[stage].encode()


def test_file_era_evidence_reads_the_auto_merged_majority():
    """redis-0049's shape: the auto-merged (non-conflict) regions carry
    the replayed era's API (dbDelete) while the conflict units disagree —
    the vote must follow the auto-merged majority, and the churn pair
    comes back for the near-tie test."""
    cur_w = ("int calls_old_a() {}\n" * 3
             + "int calls_old_b() {}\n")
    rep_w = ("int calls_new_a() {}\n" * 3
             + "int calls_new_b() {}\n")
    base_w = "int main() {}\n"
    # the worktree: auto-merged regions speak replayed's new API
    original = ("int calls_new_a() {}\n" * 3
                + "<<<<<<<\nold_side();\n=======\nnew_side();\n>>>>>>>\n"
                + "int calls_new_b() {}\n")
    unit = _unit(span=(4, 8))
    unit.original_worktree_text = original
    git = _FakeStageGit(base_w, cur_w, rep_w)
    evd = _file_era_evidence(git, "f.c", [unit])
    assert evd is not None
    assert evd["vote"] == "replayed"
    assert evd["rep_hits"] > evd["cur_hits"]
    assert evd["cur_churn"] > 0 and evd["rep_churn"] > 0


def test_churn_near_tie_matches_the_whole_side_factor():
    assert _churn_near_tie(11115, 11109) is True    # redis-0049's file churn
    assert _churn_near_tie(811, 1052) is True       # 0.23 asymmetry
    assert _churn_near_tie(100, 500) is False       # a real asymmetry
    assert _churn_near_tie(0, 0) is True


def test_only_pure_side_takes_vote():
    unit = _unit()
    take = SimpleNamespace(resolved_text="int old_api() { return 1; }\n")
    weave = SimpleNamespace(resolved_text="int old_api() { return 1; }\n"
                                           "int new_api() { return 2; }\n")
    altered = SimpleNamespace(resolved_text="int old_api() { return 3; }\n")
    assert _is_pure_side_take(unit, take) is True
    assert _is_pure_side_take(unit, weave) is False
    assert _is_pure_side_take(unit, altered) is False


def _portfolio_orch(tmp_path, *, file_era=None):
    """The minimal orchestrator for driving _try_source_candidate_portfolio:
    a recording journal, a passing unit gate, and the file-era cache."""
    import inspect
    orch = object.__new__(Orchestrator)
    orch.journal = _RecJournal()
    orch.step = 1
    orch._step_file_era = file_era or {}
    repo = tmp_path / "r"
    repo.mkdir()
    orch.git = _FakeStageGit("b\n", "c\n", "r\n")
    orch.verification = SimpleNamespace(
        verify=lambda unit, cand, **kw: SimpleNamespace(passed=True))
    orch._strictness_blocks_pre_llm = (
        lambda *a, **k: False)
    orch._record_resolution_attempt = lambda *a, **k: None
    orch._apply_deterministic_closure = (
        lambda unit, cand: cand)
    # the portfolio reads feature flags off the config indirectly — the
    # call path below is invoked directly, so no config is needed
    return orch


def test_portfolio_near_tie_orders_by_the_file_era(tmp_path):
    """The near-tie consult: churn 100 vs 105 (a tie) with the file voting
    replayed -> replayed_only is tried FIRST and accepted; the journal
    carries portfolio_side_order with decided_by=file_era_tie."""
    orch = _portfolio_orch(
        tmp_path, file_era={"f.c": {"vote": "replayed", "cur_hits": 1,
                                    "rep_hits": 9, "cur_churn": 100,
                                    "rep_churn": 105}})
    unit = _unit()
    outcome = orch._try_source_candidate_portfolio(unit)
    assert outcome is not None and outcome.accepted is not None
    assert outcome.accepted.candidate_id.endswith("replayed_only")
    ties = [p for e, p in orch.journal.events
            if e == "portfolio_side_order"]
    assert ties and ties[0]["decided_by"] == "file_era_tie"
    assert ties[0]["side_first"] == "replayed"
    assert ties[0]["near_tie"] is True


def test_portfolio_non_tie_vote_orders_the_side_takes(tmp_path):
    """S30-165b (the duckdb-0127 shape): churn 10 vs 1000 — NOT a tie —
    and the file-era vote says replayed: the vote orders the side-takes
    anyway (the legacy current-first default chose the side that changed
    least, the era-incoherent take). decided_by=file_era, near_tie=False."""
    orch = _portfolio_orch(
        tmp_path, file_era={"f.c": {"vote": "replayed", "cur_hits": 1,
                                    "rep_hits": 9, "cur_churn": 10,
                                    "rep_churn": 1000}})
    unit = _unit()
    outcome = orch._try_source_candidate_portfolio(unit)
    assert outcome is not None and outcome.accepted is not None
    assert outcome.accepted.candidate_id.endswith("replayed_only")
    orders = [p for e, p in orch.journal.events
              if e == "portfolio_side_order"]
    assert orders and orders[0]["decided_by"] == "file_era"
    assert orders[0]["near_tie"] is False


def test_portfolio_without_a_vote_keeps_the_legacy_order(tmp_path):
    """No file-era evidence at all: the legacy current-first order stands
    and NO ordering event fires (the pre-S30-161b default)."""
    orch = _portfolio_orch(tmp_path)  # no _step_file_era entry
    unit = _unit()
    outcome = orch._try_source_candidate_portfolio(unit)
    assert outcome is not None and outcome.accepted is not None
    assert outcome.accepted.candidate_id.endswith("current_only")
    assert not [e for e, _ in orch.journal.events
                if e == "portfolio_side_order"]


# ---------------------------------------------------------------------------
# 161c: the zero-resolution file round
# ---------------------------------------------------------------------------

def _zm_orch(tmp_path, *, repair_result, provenance="deterministic_x",
             wf_model_paths=()):
    orch = object.__new__(Orchestrator)
    orch.journal = _RecJournal()
    orch.step = 1
    orch._write_worktree_only = lambda *a, **k: None
    orch._wf_model_resolved = set(wf_model_paths)
    calls = []

    def _repair(path, accepted, original, failures, **kw):
        calls.append(kw.get("deterministic_only"))
        return repair_result

    orch._whole_file_repair = _repair
    unit = _unit()
    cand = SimpleNamespace(resolved_text="resolved\n",
                           provenance=provenance)
    return orch, [(unit, cand)], calls


def test_zero_resolution_round_fires_once_and_declines_honestly(tmp_path):
    orch, accepted, calls = _zm_orch(tmp_path, repair_result=None)
    out = orch._try_zero_resolution_round(
        "f.c", accepted, "orig", None, wall_deadline=None)
    assert out is None                      # the repair declined
    assert calls == [False]                 # model arm ENABLED (one round)
    kinds = [e for e, _ in orch.journal.events]
    assert "zero_resolution_file_round" in kinds
    assert "zero_resolution_file_round_declined" in kinds
    # latched: a second call never re-fires
    out2 = orch._try_zero_resolution_round(
        "f.c", accepted, "orig", None, wall_deadline=None)
    assert out2 is None and calls == [False]


def test_zero_resolution_round_rescue_returns_the_repair(tmp_path):
    orch, accepted, calls = _zm_orch(
        tmp_path, repair_result=[("new", "pair")])
    out = orch._try_zero_resolution_round(
        "f.c", accepted, "orig", None, wall_deadline=123.0)
    assert out == [("new", "pair")]
    assert "zero_resolution_file_round_rescued" in [
        e for e, _ in orch.journal.events]


def test_zero_resolution_round_skips_when_the_model_already_resolved(
        tmp_path):
    # a model-resolved unit in the accepted list -> ineligible
    orch, accepted, calls = _zm_orch(
        tmp_path, repair_result=[("x", "y")], provenance="plain_llm")
    out = orch._try_zero_resolution_round(
        "f.c", accepted, "orig", None, wall_deadline=None)
    assert out is None and calls == []
    # the whole-file repair already ran its model leg -> ineligible
    orch2, accepted2, calls2 = _zm_orch(
        tmp_path, repair_result=[("x", "y")], wf_model_paths=("f.c",))
    out2 = orch2._try_zero_resolution_round(
        "f.c", accepted2, "orig", None, wall_deadline=None)
    assert out2 is None and calls2 == []
    assert not [e for e, _ in orch2.journal.events
                if e.startswith("zero_resolution")]
