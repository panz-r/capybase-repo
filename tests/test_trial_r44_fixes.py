"""TRIAL-R44 improvement-candidate pins (the trial's forensics).

Every pin was driven red against the pre-fix code before its fix landed;
the trial's flight artifacts (/var/tmp/m15abc/flightsR44) are the
fixtures' provenance, reduced here to the exact shapes the flight
produced:

- IC17 (php-history-0024, the sole ESCALATE): the harness's own rebase
  materialized a 49-line conflict block that cleared the entity-split
  gate; the lopsided split broadcast CURRENT (the old version of the
  block) into sub-unit #s0 beside REPLAYED's slice (its rewrite), and
  _fragment_base degraded the sub-unit base to "" — so BOTH sbcr scope
  guards read "addition" and the interleave search concatenated the two
  versions (fitness 0.6492): the block duplicated, the stale copy's
  ``if (...) {`` unclosed (its closers live outside the fragment), brace
  COUNT unchanged so no counter saw it, gcc reporting the nesting damage
  ~540 lines downstream. The splice coordinates were never mis-based —
  the forensics' first attribution is corrected by the reproduction.
- IC18: the wfregion repair fed the model a blind ±12 around gcc's
  SYMPTOM line; the window now follows the brace depth to the unmatched
  opener (extend when near, relocate to the construct's seam when far).

The side texts below are NEW synthetic C carrying those shapes (no
corpus text is reproduced; the case ids stay as the provenance
pointers).
"""

from __future__ import annotations

import ast
import inspect

from capybase.conflict_model import ConflictSide, ConflictUnit

# ---------------------------------------------------------------------------
# IC17 — sbcr never concatenates two versions of one region
# ---------------------------------------------------------------------------

# php-history-0024's split sub-unit #s0, reduced to synthetic C. The
# flight's block was 49 lines of the harness's own rebase (NOT the
# dataset's 42-line marker_original, which never cleared the 40-line
# split gate). Kept here: CURRENT is the stale old version — its last
# ``if (...) {`` and the loop around it never close inside the
# fragment — and REPLAYED is its rewrite, the same skeleton one indent
# deeper, closed, and running on past the block with the next statement.
_PHP0024_S0_CURRENT = "\n".join((
    '\t\t\twhile (cur != NULL) {',
    '\t\t\t\tcount++;',
    '\t\t\t\tsum += cur->weight;',
    '\t\t\t\tif (sum > limit) {',
    '\t\t\t\t\treturn;',
    '\t\t\t\t}',
    '\t\t\t\tif ((cur = pick_next(cur)) == NULL) {',
    '\t\t\t\t\tdiagnose(scan_report, 0,',
    '\t\t\t\t\t\t"Nothing left after %d", sum);',
))
_PHP0024_S0_REPLAYED = "\n".join((
    '\t\t\t\twhile (cur != NULL) {',
    '\t\t\t\t\tcount++;',
    '\t\t\t\t\tsum += cur->weight;',
    '\t\t\t\t\tif (sum > limit) {',
    '\t\t\t\t\t\treturn;',
    '\t\t\t\t\t}',
    '\t\t\t\t\tif ((cur = pick_next(cur)) == NULL) {',
    '\t\t\t\t\t\t// the message is kept in a variable: spelled inline, its wide',
    '\t\t\t\t\t\t// placeholder makes the format checker reject the call',
    '\t\t\t\t\t\tconst char *layout = "Nothing left after %ls";',
    '\t\t\t\t\t\tdiagnose(scan_report, 0,',
    '\t\t\t\t\t\t\tlayout, sum);',
    '\t\t\t\t\t\treset_scan(cur);',
    '\t\t\t\t\t\tbail_out();',
    '\t\t\t\t\t}',
    '\t\t\t\t\treset_scan(cur);',
    '\t\t\t\t}',
    '',
    '\t\t\t\tslot = next_slot(row);',
))
_PHP0024_PATH = "lib/table/row_scan.c"


def _unit(cur: str, rep: str, base: str = "", lang: str = "c") -> ConflictUnit:
    return ConflictUnit(
        session_id="pin", step_index=1, path=_PHP0024_PATH,
        language=lang, conflict_type="UU",
        unit_id=_PHP0024_PATH + ":1:1#s0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text="x\n", marker_span=(0, 0), risk_tags=[],
    )


def test_ic17_the_php0024_shape_is_declined_not_concatenated():
    # HEAD: the search concatenated both versions (fitness 0.6492) and
    # the Frankenstein candidate shipped into the composed buffer
    from capybase.sbcr import resolve_by_combination_search
    r = resolve_by_combination_search(
        _unit(_PHP0024_S0_CURRENT, _PHP0024_S0_REPLAYED),
        floor=0.55, max_iterations=200, stagnation_limit=30,
        max_time=5.0, seed=0, use_refined=True)
    assert not r.resolved and r.text is None
    assert "replace-shaped" in (r.skip_reason or "")
    # the decline keeps fitness 0.0 so the ordered-splice ambiguity band
    # (its verbatim chunk materialization could re-duplicate the pair)
    # stays cold
    assert r.fitness == 0.0


def test_ic17_the_refined_block_seat_declines_the_pair():
    # the per-block seat is where the degraded empty base made the two
    # versions ONE add/add block — HEAD returned the concatenation fill
    from capybase.sbcr import _refined_block_search
    assert _refined_block_search(
        _unit(_PHP0024_S0_CURRENT, _PHP0024_S0_REPLAYED),
        floor=0.55, max_iterations=200, stagnation_limit=30,
        max_time=5.0, seed=0) is None


def test_ic17_a_true_addition_still_combines():
    # the control: both sides added DIFFERENT functions — the corpus
    # sweep's 68 accepts all measured containment 0.00; this shape must
    # keep resolving through the guard (floor-clearing union)
    from capybase.sbcr import resolve_by_combination_search
    cur = "\n".join((
        "static int added_by_current(int a) {",
        "\treturn a + 1;",
        "}",
        "",
        "static int current_only(int a) {",
        "\treturn a * 2;",
        "}",
    ))
    rep = "\n".join((
        "static char *added_by_replayed(void) {",
        "\treturn \"replayed\";",
        "}",
        "",
        "static void replayed_only(int *out) {",
        "\t*out = 7;",
        "}",
    ))
    r = resolve_by_combination_search(
        _unit(cur, rep), floor=0.55, max_iterations=200,
        stagnation_limit=30, max_time=5.0, seed=0)
    assert r.resolved and r.text is not None
    # a genuine combination carries both sides' distinctive symbols
    assert "added_by_current" in r.text and "added_by_replayed" in r.text


def test_ic17_replace_shaped_discriminates():
    # the signal itself: content-line containment, whitespace-collapsed
    # (the split's sides carry the same code one indent deeper), pure
    # delimiters and tiny sides excluded
    from capybase.sbcr import _replace_shaped
    assert _replace_shaped(_PHP0024_S0_CURRENT, _PHP0024_S0_REPLAYED)
    # disjoint additions never trip
    assert not _replace_shaped(
        "int a(void) {\n\treturn 1;\n}\nint b(void) {\n\treturn 2;\n}",
        "char *c(void) {\n\treturn \"x\";\n}\nvoid d(int *p) {\n\t*p = 3;\n}")
    # shared delimiters alone are coincidence at any seam, not content
    assert not _replace_shaped(
        "alpha_first();\nbeta_second();\ngamma_third();\ndelta_fourth();\n}",
        "omega_one();\nsigma_two();\ntau_three();\n}")
    # a two-line stale prefix is below the minimum — no verdict
    assert not _replace_shaped(
        "stale_header();\nold_line();\n", "stale_header();\nnew_line();\n")


# ---------------------------------------------------------------------------
# IC18 — the wfregion window follows the brace depth to the opener
# ---------------------------------------------------------------------------

# the flight's nesting shape, reduced to the same synthetic C: the stale
# copy (below, the IC17 CURRENT side) never closes its openers
# in-fragment, the rewrite follows deeper-indented and IS closed, the
# seam sits where the closer belongs, and gcc's victim lands ~500 lines
# below
_NEST_HEAD = ["static void outer(void) {", "\tint x = 0;"]
_NEST_OLD = [
    "\t\t\twhile (cur != NULL) {",
    "\t\t\t\tcount++;",
    "\t\t\t\tsum += cur->weight;",
    "\t\t\t\tif (sum > limit) {",
    "\t\t\t\t\treturn;",
    "\t\t\t\t}",
    "\t\t\t\tif ((cur = pick_next(cur)) == NULL) {",
    "\t\t\t\t\tdiagnose(scan_report, 0,",
    '\t\t\t\t\t\t"Nothing left after %d", sum);',
]
_NEST_NEW = [
    "\t\t\t\twhile (cur != NULL) {",
    "\t\t\t\t\tcount++;",
    "\t\t\t\t\tsum += cur->weight;",
    "\t\t\t\t\tif (sum > limit) {",
    "\t\t\t\t\t\treturn;",
    "\t\t\t\t\t}",
    "\t\t\t\t\tif ((cur = pick_next(cur)) == NULL) {",
    "\t\t\t\t\t\treset_scan(cur);",
    "\t\t\t\t\t}",
    "\t\t\t\t}",
]
_NEST_SEAM = [
    "\t\t\tslot = next_slot(row);",
    "\t\t\tflat = flatten_row(row);",
]


def _nested_buffer(err_gap: int):
    lines = (_NEST_HEAD + _NEST_OLD + _NEST_NEW + _NEST_SEAM
             + [f"\t\t\t\tline_{i} = {i}; // nested content"
                for i in range(err_gap)]
             + ["\t\tstatic void cascade_victim(int *out) {",
                "\t\t\t*out = 1;", "\t\t}", "\t}"])
    return lines, len(lines) - 4


def test_ic18_far_opener_relocates_to_the_seam():
    # HEAD windowed the SYMPTOM (±12 at the victim's header) and the
    # model pasted already-misplaced content over it; the walk must
    # relocate to the seam where the missing closer belongs
    from capybase.verification import _wf_repair_window
    lines, err_idx = _nested_buffer(500)
    ws, we, focus, opener, mode = _wf_repair_window(lines, "c", err_idx)
    assert mode == "seam"
    assert opener is not None and lines[opener].count("{") >= 1
    assert "pick_next" in lines[opener]
    # the focus is the duplicated copy's start — the seam between the
    # stale copy's tail and the rewrite, where both missing closers go
    assert "while (cur" in lines[focus]
    assert focus < err_idx - 100  # nowhere near the symptom


def test_ic18_near_opener_extends_the_window():
    from capybase.verification import _wf_repair_window
    lines, err_idx = _nested_buffer(28)
    ws, we, focus, opener, mode = _wf_repair_window(lines, "c", err_idx)
    assert mode == "opener_extended"
    assert opener is not None and ws <= opener < we
    assert focus == err_idx


def test_ic18_balanced_region_keeps_todays_window():
    from capybase.verification import _wf_repair_window
    lines = ["void a(void) {", "\tb();", "}", "void c(void) {", "\td();", "}"]
    ws, we, focus, opener, mode = _wf_repair_window(lines, "c", 4)
    assert mode == "error" and opener is None
    assert (ws, we, focus) == (0, 6, 4)


def test_ic18_the_region_round_consults_the_walk():
    # the RR42-20 pattern: a dropped call never hides behind a comment
    # mention — _whole_file_region_round must CALL _wf_repair_window
    # before it slices the excerpt the prompt shows
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._whole_file_region_round)
    import textwrap
    calls = [n for n in ast.walk(ast.parse(textwrap.dedent(src)))
             if isinstance(n, ast.Call)
             and getattr(n.func, "id", "") == "_wf_repair_window"]
    assert calls, "the region round must compute its window through the walk"
    excerpt_at = src.index("excerpt = lines[win_start:win_end]")
    assert all(src.index("_wf_repair_window", 0, excerpt_at) >= 0
               for _ in calls)
    assert src.index("_wf_repair_window") < excerpt_at
