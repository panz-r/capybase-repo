"""S30-161a/161b/161c — the assembly's faithfulness, the era-ratchet's
coherence signal, and the zero-resolution file round.

161a (redis-0049's fatal defect): the rebase's marker blocks can be
WIDER than the diff3 refinement's tight hunks; the structural rules
consume the refined sides and their refined-width output was spliced
into the full marker_span — silently dropping the in-block common
ground (the loop-header trio before one block, the decrRefCount pair
beside another — the undeclared loop variable / missing-``}`` errors).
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


from types import SimpleNamespace

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.merge_intent import churn_near_tie
from capybase.orchestrator import (
    Orchestrator,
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
        # RR46-71: the inert /tmp/does-not-exist stub attribute deleted
        # (never read — read_stage_blob serves from _blobs)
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
    assert churn_near_tie(11115, 11109) is True    # redis-0049's file churn
    assert churn_near_tie(811, 1052) is True       # 0.23 asymmetry
    assert churn_near_tie(100, 500) is False       # a real asymmetry
    assert churn_near_tie(0, 0) is True            # neither side changed
    assert churn_near_tie(0, 10) is False          # a side identical to base


def test_the_near_tie_ratio_is_written_once():
    """The predicate that judges two sides' churn a near-tie was written at
    seven seats, each with the ratio of its own and a comment pointing at
    the others. One predicate stands beside the churn it reads now, and a
    seat adds what its own doctrine needs beside the call. The census: the
    ratio's division stands in one module, and every seat that judged by it
    reads the one predicate."""
    import inspect
    import re
    from pathlib import Path

    import capybase
    from capybase import (
        adjudication_prompts,
        era_votes,
        mechanisms,
        merge_intent,
        orchestrator,
        resolution_engine,
        whole_file_sides,
    )
    division = re.compile(r"abs\(\s*[\w.]+\s*-\s*[\w.]+\s*\)\s*/\s*max\(")
    divided = [
        path.name for path in sorted(
            Path(capybase.__file__).parent.rglob("*.py"))
        if division.search(path.read_text(encoding="utf-8"))]
    assert divided == ["merge_intent.py"]
    assert merge_intent.CHURN_NEAR_TIE == 0.35
    for mod in (mechanisms, whole_file_sides, resolution_engine,
                adjudication_prompts, orchestrator):
        assert "churn_near_tie(" in inspect.getsource(mod), mod.__name__
    assert "_churn_near_tie" not in inspect.getsource(era_votes)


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


def test_the_stale_model_resolved_latch_declines_by_name(tmp_path):
    """The set of paths whose whole-file repair entered its model leg
    lives for the whole session. At a later stop on the same path, with
    an entirely new buffer, it declined the zero-resolution file round
    before any event. The decline says so now; the latch itself is the
    session's still."""
    orch, accepted, calls = _zm_orch(tmp_path, repair_result=None,
                                     wf_model_paths={"f.c"})
    out = orch._try_zero_resolution_round(
        "f.c", accepted, "orig", None, wall_deadline=None)
    assert out is None and calls == []          # the round never ran
    declined = [payload for kind, payload in orch.journal.events
                if kind == "zero_resolution_file_round_declined"]
    assert len(declined) == 1, orch.journal.events
    assert "model leg" in declined[0]["reason"]
    assert not [1 for kind, _payload in orch.journal.events
                if kind == "zero_resolution_file_round"]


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
    # no round engaged: the latch's decline is the one line (the set is
    # the session's, so it declines a later stop's new buffer too, and
    # says so)
    assert [e for e, _ in orch2.journal.events] == [
        "zero_resolution_file_round_declined"]


# ---------------------------------------------------------------------------
# S30-175b: THE CONTEXT-MERGE LEG (one file-scope model merge when the
# failure is context-owned — every parseable error line outside every
# unit's composed range)
# ---------------------------------------------------------------------------


class _CmResp:
    def __init__(self, text):
        self.text = text


def _cm_orch(tmp_path, *, merged_text, verify_passes,
             context_window=0):
    orch = object.__new__(Orchestrator)
    orch.journal = _RecJournal()
    orch.step = 1
    orch._context_owned_failure = {"f.c"}
    # S30-189: the v2 leg reads the model budget (0 = unbounded)
    orch.config = SimpleNamespace(
        model=SimpleNamespace(context_window=context_window,
                              completion_reserve=1024))
    calls = {"raw": [], "verify": []}

    def _raw_complete(prompt, json_mode=False, max_tokens=None):
        calls["raw"].append(prompt)
        # the v2 region-replacement contract: one region for the
        # small-fixture buffer, the replacement carried verbatim
        import json as _j
        return _CmResp(_j.dumps(
            {"regions": [{"id": 1, "replacement": merged_text}]}))

    def _verify_file(path, language, original, resolutions, **kw):
        calls["verify"].append(kw.get("whole_text"))
        return SimpleNamespace(passed=verify_passes, hard_failures=[])

    orch.resolution_engine = SimpleNamespace(
        raw_complete=_raw_complete,
        config=SimpleNamespace(max_tokens=1024))
    orch.verification = SimpleNamespace(verify_file=_verify_file)
    orch._micro_stage_sides = lambda path: (
        {"current": "int a;\nint cur();\n",
         "replayed": "int a;\nint rep();\n"}, "int a;\n")
    orch.git = SimpleNamespace(repo=str(tmp_path))
    return orch, calls


def test_the_context_merge_ask_stays_inside_the_window(tmp_path):
    """The context merge fits its prompt by the model's budget law and
    then asked for the greater of 4096 and the configured maximum with
    no term for the window — on a server that refuses a budget above the
    window the ask died whatever the fitted prompt's size. The budget is
    capped by what the window leaves; the prompt's own fit stands."""
    from capybase.conflict_model import estimate_tokens
    merged = "int a;\nint cur();\nint rep();"
    orch, calls = _cm_orch(tmp_path, merged_text=merged, verify_passes=True)
    asks: list = []
    real = orch.resolution_engine.raw_complete

    def _recording(prompt, json_mode=False, max_tokens=None):
        asks.append((prompt, max_tokens))
        return real(prompt, json_mode=json_mode, max_tokens=max_tokens)

    orch.resolution_engine.raw_complete = _recording
    orch.resolution_engine.config = SimpleNamespace(max_tokens=60000,
                                                    context_window=8192)
    fv = SimpleNamespace(
        passed=False,
        hard_failures=[SimpleNamespace(message="f.c:9:1: error: boom")])
    out = orch._try_context_merge(
        "f.c", "c", "orig", [_unit()], [], "buffer", fv)
    assert out is not None
    (prompt, asked), = asks
    assert 4096 <= asked <= 8192 - estimate_tokens(prompt)


def test_context_merge_lands_on_build_pass(tmp_path):
    """A context-owned failure: ONE file-scope model merge whose output
    passes the full verify_file lands as a whole-file unit with
    model_context_merge provenance; the pipeline event + applied event
    journal the engagement."""
    merged = "int a;\nint cur();\nint rep();"  # stripped like the leg does
    orch, calls = _cm_orch(tmp_path, merged_text=merged, verify_passes=True)
    fv = SimpleNamespace(
        passed=False,
        hard_failures=[SimpleNamespace(message="f.c:9:1: error: boom")])
    out = orch._try_context_merge(
        "f.c", "c", "orig", [_unit()], [], "buffer", fv)
    assert out is not None
    [(u, c)], buf = out
    assert buf == merged
    assert c.provenance == "model_context_merge"
    assert u.marker_span is None and u.unit_kind == "whole_file"
    assert calls["raw"] and calls["verify"] == [merged]
    kinds = [e for e, _ in orch.journal.events]
    assert "pipeline_mechanism" in kinds
    assert "context_merge_applied" in kinds


def test_context_merge_declines_honestly_on_build_fail(tmp_path):
    orch, calls = _cm_orch(
        tmp_path, merged_text="int broken(;\n", verify_passes=False)
    fv = SimpleNamespace(passed=False, hard_failures=[])
    out = orch._try_context_merge(
        "f.c", "c", "orig", [_unit()], [], "buffer", fv)
    assert out is None
    kinds = [e for e, _ in orch.journal.events]
    assert "context_merge_declined" in kinds
    assert "context_merge_applied" not in kinds
    assert len(calls["raw"]) == 1  # ONE call, then honest decline
    # the decline carries what the model wrote for each region, bounded,
    # so a splice-coherence failure can be read back
    decl = [p for e, p in orch.journal.events
            if e == "context_merge_declined"][-1]
    assert decl["reason"] == "build failed"
    assert decl["regions_returned"] == [1] and decl["regions_total"] == 1
    assert decl["replacements_head"].startswith("--- region 1 ---\nint broken(;")
    assert len(decl["replacements_head"]) <= 2400


def test_context_merge_is_latched_once_per_path(tmp_path):
    merged = "int a;\n"
    orch, calls = _cm_orch(tmp_path, merged_text=merged, verify_passes=True)
    fv = SimpleNamespace(passed=False, hard_failures=[])
    assert orch._try_context_merge(
        "f.c", "c", "orig", [_unit()], [], "b", fv) is not None
    # Second engagement for the same path: never re-fires.
    calls["raw"].clear()
    assert orch._try_context_merge(
        "f.c", "c", "orig", [_unit()], [], "b", fv) is None
    assert calls["raw"] == []


def test_context_merge_requires_the_context_owned_latch(tmp_path):
    merged = "int a;\n"
    orch, calls = _cm_orch(tmp_path, merged_text=merged, verify_passes=True)
    orch._context_owned_failure = set()  # not latched
    fv = SimpleNamespace(passed=False, hard_failures=[])
    assert orch._try_context_merge(
        "f.c", "c", "orig", [_unit()], [], "b", fv) is None
    assert calls["raw"] == []
    # The unlatched decline does NOT consume the one shot.
    orch._context_owned_failure = {"f.c"}
    assert orch._try_context_merge(
        "f.c", "c", "orig", [_unit()], [], "b", fv) is not None


def test_context_merge_declines_marker_bearing_response(tmp_path):
    orch, calls = _cm_orch(
        tmp_path, merged_text="int a;\n<<<<<<< H\n", verify_passes=True)
    fv = SimpleNamespace(passed=False, hard_failures=[])
    assert orch._try_context_merge(
        "f.c", "c", "orig", [_unit()], [], "b", fv) is None
    kinds = [e for e, _ in orch.journal.events]
    assert "context_merge_declined" in kinds
    assert calls["verify"] == []  # never verified a marker-bearing text


def test_context_merge_prompt_carries_hunks_buffer_and_regions():
    """S30-189 v2: the prompt carries the WINDOWED buffer, the original
    conflict-block HUNKS (not three whole files), the real failures, and
    the REGION-REPLACEMENT output contract."""
    from capybase.context_builder import MergeContextBuilder
    _context_merge_prompt = MergeContextBuilder().build_prompt
    base = ("int a;\n<<<<<<< H\nint cur();\n=======\nint rep();\n"
            ">>>>>>> R\nint z;\n")
    p = _context_merge_prompt(
        "f.c", "c", base,
        "int a;\nSPliced BUFFER\nint z;\n",
        [SimpleNamespace(message="f.c:9:1: error: boom")])
    assert "SPliced BUFFER" in p                 # the windowed buffer
    assert "int cur();" in p and "int rep();" in p   # the side HUNKS
    assert "CURRENT (upstream)" in p             # hunk labels
    assert "boom" in p                           # the real failures
    assert "OUTSIDE the conflict markers" in p   # the directive
    assert '"regions"' in p                      # the v2 output contract


def test_context_merge_prompt_fits_the_budget_with_elisions():
    """S30-189: a 1200-line buffer with one far-down failure — the
    windowed prompt (regions + elision markers) fits a small budget, or
    declines with None when nothing fits."""
    from capybase.context_builder import MergeContextBuilder
    _context_merge_prompt = MergeContextBuilder().build_prompt
    from capybase.conflict_model import estimate_tokens
    buf = "\n".join(f"int line_{i};" for i in range(1200))
    fails = [SimpleNamespace(message="f.c:900:1: error: boom")]
    p = _context_merge_prompt(
        "f.c", "c", "int a;\n", buf, fails,
        composed_ranges=[(0, 0)], budget=6000)
    if p is not None:
        assert estimate_tokens(p) <= 6000
        assert "elided" in p                      # the windowing happened
        assert "line_899" in p or "boom" in p     # the failure window kept
        assert '"regions"' in p
    else:
        # the ladder bottomed out — acceptable only if even k=3 cannot fit
        p3 = _context_merge_prompt(
            "f.c", "c", "int a;\n", buf, fails,
            composed_ranges=[(0, 0)], budget=6000, context_k=3)
        assert p3 is None


def test_context_merge_declines_loudly_when_unfittable(tmp_path):
    """THE S30-189 pin: a budget no windowing can satisfy declines with
    prompt_exceeds_context_budget BEFORE any engine call — the swallowed
    HTTP 400 class can never recur."""
    orch, calls = _cm_orch(
        tmp_path, merged_text="int a;\n", verify_passes=True,
        context_window=1100)  # budget 76 tokens after the reserve
    fv = SimpleNamespace(
        passed=False,
        hard_failures=[SimpleNamespace(message="f.c:9:1: error: boom")])
    assert orch._try_context_merge(
        "f.c", "c", "orig", [_unit()], [], "b", fv) is None
    assert calls["raw"] == []                     # NO engine call
    decls = [p for e, p in orch.journal.events
             if e == "context_merge_declined"]
    assert decls and decls[0]["reason"] == "prompt_exceeds_context_budget"


# ---------------------------------------------------------------------------
# S30-175b: the scaffold floor exempts (and journals) model_context_merge
# ---------------------------------------------------------------------------

# S30-243: a realistic conflicted whole-file unit — scaffold around
# ONE marker hunk (a markerless file has no relevant region and the
# windowed judge honestly reads None; production span-None units
# always carry their file's markers)
_FLOOR_WT = (
    "\n".join(f"line{i}" for i in range(9))
    + "\n<<<<<<< HEAD\nint a = 1;\n=======\nint a = 2;\n>>>>>>> side\n"
    + "\n".join(f"line{i}" for i in range(9, 18)) + "\n")


def _floor_unit():
    u = _unit()
    return u.model_copy(update={
        "path": "f.c", "unit_kind": "whole_file", "marker_span": None,
        "original_worktree_text": _FLOOR_WT,
    })


def _floor_orch(tmp_path, monkeypatch):
    import capybase.orchestrator as orch_mod
    from capybase.config import Config
    from capybase.orchestrator import StepResult
    from tests.conftest import git
    repo = tmp_path / f"r{_floor_orch._n}"
    _floor_orch._n += 1
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "k.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-qm", "b")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.journal.store_snapshots = False
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    # monkeypatch (NOT bare assignment): the module function serves every
    # other test in the suite — a bare assignment poisoned them (85 fails).
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides",
        lambda g, path: (
            {"current": _FLOOR_WT, "replayed": _FLOOR_WT}, _FLOOR_WT))
    return orch, StepResult(step_index=1)


_floor_orch._n = 0


def test_scaffold_floor_exempts_and_journals_context_merge(tmp_path, monkeypatch):
    """A build-passed model_context_merge buffer that keeps well under the
    0.90 scaffold bar sails through the floor — with the exemption
    JOURNALED (auditable, never silent) — while the same buffer under a
    plain model provenance still trips the floor."""
    from capybase.conflict_model import CandidateResolution
    low_share = "int merged;\nint only_a_few_lines;\n"
    orch, result = _floor_orch(tmp_path, monkeypatch)
    accepted = [(_floor_unit(), CandidateResolution(
        candidate_id="cm", unit_id="f.c:context_merge",
        model_name="context_merge", prompt_version="v",
        resolved_text=low_share,
        provenance="model_context_merge"))]
    orch._write_and_stage("f.c", low_share, result, accepted=accepted)
    kinds = [e.event_type for e in orch.journal.read_events()]
    assert "scaffold_floor_exempt" in kinds
    assert "semantic_assurance_floor" not in kinds
    assert not result.escalated
    # The contrast: identical buffer, plain provenance — the floor trips.
    orch2, result2 = _floor_orch(tmp_path, monkeypatch)
    accepted2 = [(_floor_unit(), CandidateResolution(
        candidate_id="cm2", unit_id="f.c:1:0",
        model_name="m", prompt_version="v",
        resolved_text=low_share, provenance="plain_llm"))]
    orch2._write_and_stage("f.c", low_share, result2, accepted=accepted2)
    kinds2 = [e.event_type for e in orch2.journal.read_events()]
    assert "semantic_assurance_floor" in kinds2
    assert result2.escalated


# ---------------------------------------------------------------------------
# S30-195: THE duckdb-0002 FIXES — region tolerance (a missing region
# splices verbatim), seed routing by composed-range ownership (never
# seed a unit with a failure line its text cannot own).
# ---------------------------------------------------------------------------

def test_context_merge_region_tolerance_missing_splices_verbatim(
        tmp_path):
    """THE burned-shot pin: a v2 response MISSING one region (the model
    saying "no edit needed") splices that region verbatim, verifies, and
    lands — the applied event carries the region counts. Malformed ids
    still decline."""
    import json as _j
    # two distant failure lines over a 60-line buffer -> two regions
    orch, calls = _cm_orch(tmp_path, merged_text="EDITED", verify_passes=True)
    big_buffer = "\n".join(f"line{i}" for i in range(200))
    fv = SimpleNamespace(passed=False, hard_failures=[
        SimpleNamespace(message="f.c:10:1: error: boom-a"),
        SimpleNamespace(message="f.c:150:1: error: boom-b")])
    # the stub returns ONLY region 1 — region 2 omitted (verbatim)
    def _raw_partial(prompt, json_mode=False, max_tokens=None):
        calls["raw"].append(prompt)
        return _CmResp(_j.dumps(
            {"regions": [{"id": 1, "replacement": "EDITED"}]}))
    orch.resolution_engine.raw_complete = _raw_partial
    out = orch._try_context_merge(
        "f.c", "c", "orig", [_unit()], [], big_buffer, fv)
    assert out is not None
    applied = [p for e, p in orch.journal.events
               if e == "context_merge_applied"]
    assert applied and applied[0]["regions_returned"] == 1
    assert applied[0]["regions_total"] == 2
    merged_text = calls["verify"][0]
    # region 2's verbatim lines survive; region 1's were replaced
    assert "EDITED" in merged_text and "line150" in merged_text


def test_context_merge_malformed_region_ids_decline(tmp_path):
    orch, calls = _cm_orch(tmp_path, merged_text="x", verify_passes=True)
    fv = SimpleNamespace(passed=False, hard_failures=[
        SimpleNamespace(message="f.c:2:1: error: boom")])
    import json as _j
    def _raw_bad(prompt, json_mode=False, max_tokens=None):
        calls["raw"].append(prompt)
        return _CmResp(_j.dumps(
            {"regions": [{"id": 7, "replacement": "x"}]}))
    orch.resolution_engine.raw_complete = _raw_bad
    assert orch._try_context_merge(
        "f.c", "c", "orig", [_unit()], [], "a\nb\nc", fv) is None
    decls = [p for e, p in orch.journal.events
             if e == "context_merge_declined"]
    assert decls and decls[-1]["reason"] == "malformed region ids"
    # the declined reply rides the event, bounded
    assert decls[-1]["reply_head"].startswith('{"regions"')
    assert decls[-1]["reply_chars"] > 0


def test_context_merge_tolerates_over_answer_when_every_region_is_covered(
        tmp_path):
    """php-history-0028's shape: ONE region shown, the model keyed its
    replacements by conflict block as well and answered ids [1, 2]. Every
    shown region present → the extra id is dropped and named, region 1
    splices; a reply that MISSES a region still declines."""
    import json as _j
    orch, calls = _cm_orch(tmp_path, merged_text="EDITED", verify_passes=True)
    fv = SimpleNamespace(passed=False, hard_failures=[
        SimpleNamespace(message="f.c:2:1: error: boom")])

    def _raw_over(prompt, json_mode=False, max_tokens=None):
        calls["raw"].append(prompt)
        return _CmResp(_j.dumps(
            {"regions": [{"id": 1, "replacement": "EDITED"},
                         {"id": 2, "replacement": "block B's text"}]}))
    orch.resolution_engine.raw_complete = _raw_over
    out = orch._try_context_merge(
        "f.c", "c", "orig", [_unit()], [], "a\nb\nc", fv)
    assert out is not None and out[1] == "EDITED"
    dropped = [p for e, p in orch.journal.events
               if e == "context_merge_region_ids_dropped"]
    assert dropped and dropped[0]["dropped"] == [2]
    assert dropped[0]["regions_total"] == 1

    # the under-answer: two regions shown, only the first answered. The
    # merge is latched once per path per session, so this leg gets its own
    # orchestrator.
    orch_u, calls_u = _cm_orch(
        tmp_path, merged_text="EDITED", verify_passes=True)
    big_buffer = "\n".join(f"line{i}" for i in range(200))
    fv2 = SimpleNamespace(passed=False, hard_failures=[
        SimpleNamespace(message="f.c:10:1: error: boom-a"),
        SimpleNamespace(message="f.c:150:1: error: boom-b")])

    def _raw_under(prompt, json_mode=False, max_tokens=None):
        calls_u["raw"].append(prompt)
        return _CmResp(_j.dumps(
            {"regions": [{"id": 1, "replacement": "EDITED"},
                         {"id": 7, "replacement": "elsewhere"}]}))
    orch_u.resolution_engine.raw_complete = _raw_under
    assert orch_u._try_context_merge(
        "f.c", "c", "orig", [_unit()], [], big_buffer, fv2) is None
    decls = [p for e, p in orch_u.journal.events
             if e == "context_merge_declined"]
    assert decls and decls[-1]["reason"] == "malformed region ids"
    assert decls[-1]["regions_total"] == 2 and decls[-1]["ids"] == [1, 7]
    assert not [e for e, _p in orch_u.journal.events
                if e == "context_merge_region_ids_dropped"]


def test_context_merge_declines_a_truncated_reply_before_splicing(tmp_path):
    """php-history-0028: the server cut the reply at finish_reason=length
    (~525 tokens against a ~921-token region). A cut region splices as
    unbalanced braces and read like a model error; it now declines by name
    before the parse, with the reply's head on the event."""
    orch, calls = _cm_orch(tmp_path, merged_text="EDITED", verify_passes=True)
    fv = SimpleNamespace(passed=False, hard_failures=[
        SimpleNamespace(message="f.c:2:1: error: boom")])

    def _raw_cut(prompt, json_mode=False, max_tokens=None):
        calls["raw"].append(prompt)
        return SimpleNamespace(
            text='{"regions": [{"id": 1, "replacement": "int fixed(',
            finish_reason="length")
    orch.resolution_engine.raw_complete = _raw_cut
    assert orch._try_context_merge(
        "f.c", "c", "orig", [_unit()], [], "a\nb\nc", fv) is None
    decls = [p for e, p in orch.journal.events
             if e == "context_merge_declined"]
    assert decls and decls[-1]["reason"] == "reply_truncated"
    assert decls[-1]["finish_reason"] == "length"
    assert decls[-1]["reply_head"].startswith('{"regions"')
    assert calls["verify"] == []  # the cut text never reached the gate


def test_context_merge_prompt_letters_conflict_blocks(tmp_path):
    """The windowed buffer numbers REGIONS; the reference conflict blocks
    are LETTERED and marked as not regions, so a second numbering cannot
    be read as region ids; the contract names the valid region numbers."""
    from capybase.context_builder import MergeContextBuilder
    conflict_text = (
        "top\n<<<<<<< current\nint cur(void);\n=======\nint rep(void);\n"
        ">>>>>>> replayed\nmid\n<<<<<<< current\nint cur2(void);\n=======\n"
        "int rep2(void);\n>>>>>>> replayed\nend\n")
    b = MergeContextBuilder()
    prompt = b.build_prompt(
        "f.c", "c", conflict_text, "x\ny\nz\n",
        [SimpleNamespace(message="f.c:2:1: error: boom")], budget=0)
    assert "-- original conflict block A (reference only; NOT a region) --" in prompt
    assert "-- original conflict block B (reference only; NOT a region) --" in prompt
    assert "conflict block 1" not in prompt and "conflict block 2" not in prompt
    assert '"id" is the REGION number from the windowed buffer above (1)' in prompt


def test_repair_seed_subset_filters_by_exact_bounds():
    """The seed-routing helper's exact-bounds convention (tolerance=0
    is the pure form): only failures whose line falls INSIDE the
    composed range ride (the 0002 shape had the drift at line 94 with
    the range starting at 95; the old ±2 slop owned it). The range is
    the producer's pair, inclusive and 0-based, and a compiler's line is
    1-based, as every other reader of that pair knows: the range (95,
    96) is lines 96 and 97. The unit's last line rides and the context
    line above it does not. An unparseable failure is not
    context-owned and rides — that law is pinned on the subset in
    test_seed_subset_rides_drops_and_keeps_unparseable."""
    from capybase.orchestrator import _repair_seed_subset
    f95 = SimpleNamespace(message="f.c:95:52: error: the context line above")
    f96 = SimpleNamespace(message="f.c:96:52: error: inside")
    f97 = SimpleNamespace(message="f.c:97:52: error: the unit's last line")
    seed, stats = _repair_seed_subset([f95, f96, f97], (95, 96), tolerance=0)
    assert seed == [f96, f97]
    assert stats == {"split": 0, "dropped": 1, "proximal": 0}
    seed2, stats2 = _repair_seed_subset([], (95, 96), tolerance=0)
    assert seed2 == []
    assert stats2 == {"split": 0, "dropped": 0, "proximal": 0}


def test_repair_seed_subset_reads_the_neighbours_in_the_same_frame():
    """The neighbouring units' ranges are the producer's pairs too. A
    unit at lines 11 to 21 beside one at 22 to 31: a failure on the
    first's last line is its own — it used to fall out of the first's
    seed and ride the neighbour's, one line past the neighbour's text —
    and the line above the first is nobody's here. A mixed object keeps
    its in-region error and leaves the far rider with the context."""
    from capybase.orchestrator import _repair_seed_subset
    unit, neighbour = (10, 20), (21, 30)
    last = SimpleNamespace(message="f.c:21:5: error: the unit's last line")
    above = SimpleNamespace(message="f.c:10:5: error: the context line above")
    seed, stats = _repair_seed_subset(
        [last, above], unit, other_ranges=[neighbour], tolerance=0)
    assert seed == [last]
    assert stats == {"split": 0, "dropped": 1, "proximal": 0}
    mixed = SimpleNamespace(
        message="2 new error(s): ...", detail={"new_errors": [
            "f.c:21:5: error: the unit's last line",
            "f.c:60:5: error: far away"]})
    (sub,), stats = _repair_seed_subset(
        [mixed], unit, other_ranges=[neighbour], tolerance=0)
    assert stats == {"split": 1, "dropped": 0, "proximal": 0}
    assert sub.detail["new_errors"] == ["f.c:21:5: error: the unit's last line"]
    # the neighbour's seed does not inherit the first unit's last line
    seed, stats = _repair_seed_subset(
        [last], neighbour, other_ranges=[unit], tolerance=0)
    assert seed == [] and stats == {"split": 0, "dropped": 1, "proximal": 0}


# ---------------------------------------------------------------------------
# FU-S30-SEATS-1: the seed SUBSET (the mixed consolidated failure)
# ---------------------------------------------------------------------------


def test_seed_subset_splits_the_mixed_consolidated_failure():
    """THE polars-0015 shape: ONE cargo failure object carries the
    out-of-region rider (line 355, the scope error) AND the in-region
    fixable error (line 492, into_primitive_array). The old single-
    line filter classified the whole object by line 355 and the seed
    declined ALL-OR-NOTHING — the fixable error was discarded. The
    subset SPLITS: the seed carries a synthesized in-region
    sub-failure, the rider stays with the context-owned latch."""
    from capybase.orchestrator import _repair_seed_subset

    class _F:
        def __init__(self, message, detail=None, validator="syntax"):
            self.message = message
            self.detail = detail or {}
            self.validator = validator
            self.severity = "error"

    mixed = _F(
        "cargo check: 2 new error(s): cannot find tuple struct "
        "`Other` in this scope (line 355); no method named "
        "`into_primitive_array` found (line 492)",
        detail={"new_errors": [
            "cannot find tuple struct `Other` in this scope (line 355)",
            "no method named `into_primitive_array` found (line 492)"],
            "tool": "cargo"})
    seed, stats = _repair_seed_subset([mixed], (489, 499))
    assert stats == {"split": 1, "dropped": 0, "proximal": 0}
    assert len(seed) == 1
    assert "in-region error(s)" in seed[0].message
    assert "into_primitive_array" in seed[0].message
    assert "line 355" not in seed[0].message          # the rider is OUT
    assert seed[0].detail["new_errors"] == [
        "no method named `into_primitive_array` found (line 492)"]
    assert seed[0].validator == "syntax"


def test_seed_subset_rides_drops_and_keeps_unparseable():
    from capybase.orchestrator import _repair_seed_subset

    class _F:
        def __init__(self, message, detail=None):
            self.message = message
            self.detail = detail or {}
            self.validator = "syntax"
            self.severity = "error"

    wholly_in = _F("ok (line 490)",
                   detail={"new_errors": ["a (line 490)", "b (line 491)"]})
    wholly_out = _F("out (line 100)",
                    detail={"new_errors": ["x (line 100)"]})
    unparseable = _F("linker noise with no line at all")
    seed, stats = _repair_seed_subset(
        [wholly_in, wholly_out, unparseable], (489, 499))
    assert stats == {"split": 0, "dropped": 1, "proximal": 0}
    assert seed == [wholly_in, unparseable]           # identity-preserved


def test_seed_subset_empty_when_all_out_and_exact_bounds_hold():
    """The decline path's precondition: everything out-of-range → an
    EMPTY seed (the caller's context-owned decline fires as today).
    And the exact-bounds convention (a boundary line is not this
    unit's): a site one past the range's last line classifies OUT."""
    from capybase.orchestrator import _repair_seed_subset

    class _F:
        def __init__(self, message, detail=None):
            self.message = message
            self.detail = detail or {}
            self.validator = "syntax"
            self.severity = "error"

    out = _F("a (line 100)", detail={"new_errors": ["a (line 100)"]})
    seed, stats = _repair_seed_subset([out], (489, 499))
    assert seed == [] and stats["dropped"] == 1
    # the mixed split at the boundary: the range (489, 499) is lines 490
    # to 500; the line past it rides OUT, the last one rides IN
    boundary = _F("mixed",
                  detail={"new_errors": ["in (line 500)", "edge (line 501)"]})
    seed2, stats2 = _repair_seed_subset([boundary], (489, 499))
    assert stats2["split"] == 1
    assert seed2[0].detail["new_errors"] == ["in (line 500)"]


def test_whole_side_prompt_carries_the_composed_failure_basis():
    """FU-RR45c2: the adjudication prompt carries the COMPOSED merge's
    own validation state — the artifact that actually failed — ahead of
    the sides' standalone blocks, with an explicit judge-against-THIS
    directive. prusaslicer-0089's endorsement reasoned over the
    REPLAYED side's standalone duplicate instead of the composed
    buffer's failure: the wrong comparison basis. Absent composed
    failures → the prompt carries NO composed block (the legacy shape;
    RR46-71: the old docstring overclaimed byte-identity while only the
    block's ABSENCE was asserted)."""
    from capybase.orchestrator import _whole_side_repair_prompt_both
    base = "int f() { return 1; }\n"
    sides = {
        "current": "int f() { return 2; }\n",
        "replayed": "int f() { return 3; }\n",
    }
    p = _whole_side_repair_prompt_both(
        "f.c", "c", base, sides,
        side_failures={"replayed": ["duplicate method `load`"]},
        composed_failures=["`load` defined more than once (line 3106)"])
    assert "merge UNDER ADJUDICATION" in p
    assert "`load` defined more than once (line 3106)" in p
    assert "Judge the choice against THIS artifact's failure" in p
    # the composed block PRECEDES the sides' standalone block
    assert p.index("merge UNDER ADJUDICATION") < p.index(
        "REPLAYED side itself fails")
    # legacy shape: no composed evidence → the composed block is ABSENT
    # (RR46-71: asserted as the block's absence, per the retitled law)
    p2 = _whole_side_repair_prompt_both(
        "f.c", "c", base, sides,
        side_failures={"replayed": ["duplicate method `load`"]})
    assert "merge UNDER ADJUDICATION" not in p2


def test_rr20_65_suffix_only_placement_keeps_its_suffix():
    """RR20-65 (fails pre-fix: the prefix-None early return dropped
    placement['suffix'] entirely — a suffix-only refinement (common
    ground stripped from the END alone) lost its lines from the
    assembled file): an empty prefix with a suffix embeds the
    suffix; both-flanks and neither-flank shapes unchanged."""
    from capybase.conflict_model import reembed_in_placement

    assert reembed_in_placement(
        "    res = calc();",
        {"prefix": None, "suffix": ["}", "return res;"]}) == \
        "    res = calc();\n}\nreturn res;"
    assert reembed_in_placement(
        "x", {"suffix": ["}"]}) == "x\n}"
    # both flanks / neither flank controls
    assert reembed_in_placement(
        "x", {"prefix": ["hdr:"], "suffix": ["}"]}) == "hdr:\nx\n}"
    assert reembed_in_placement("x", None) == "x"
    assert reembed_in_placement("x", {}) == "x"
    assert reembed_in_placement("x", {"prefix": [], "suffix": []}) == "x"
