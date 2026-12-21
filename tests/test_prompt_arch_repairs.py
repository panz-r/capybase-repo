"""Regression tests for the audit-2 architecture repairs (sprint-27).

Locks in the intended prompt-building architecture:
- D1: ONE retry-prompt implementation, carrying the D5c declaration guard
  (formerly journal-mirror-only), composer-based (instruction_position
  applies), with no layout-hardcoded tail.
- D1b/D2: the engine owns the attempt-prompt dispatch; calling it twice per
  round (journal mirror + model path) is idempotent.
- V1/V2/V3: recovery, two-pass code, and shatter prompts follow the
  calibrated output layout.
- D3: the D1-seam rule is one constant embedded in both layout rule sets.
- D4: adjudication prompts share one decision footer.
- U1: the prompt profile's retry_schedule axis applies at provider-config
  time.
"""

from __future__ import annotations

import pytest

import capybase.prompt_profile as pp
from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
from capybase.context_builder import ResolveContextBuilder
from capybase.resolution_engine import (
    _RESOLVE_RULES_JSON_V6,
    _RESOLVE_RULES_MD,
    _RULE_SEAM_D1,
    build_code_prompt,
    build_recovery_prompt,
    build_resolve_prompt,
    build_shattered_repair_prompt,
    retry_prompt_with_trims,
)
from capybase.verification import VerificationFailure


def _unit():
    worktree = "def f():\n<<<<<<< H\n    return 0\n=======\n    return 9\n>>>>>>> b\n"
    return ConflictUnit(
        session_id="s", step_index=1, path="f.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="def f():\n    pass"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="    return 0"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="    return 9"),
        original_worktree_text=worktree, marker_span=(1, 5),
    )


def _ctx():
    return ResolveContextBuilder().build(_unit())


def _fail(msg: str) -> VerificationFailure:
    return VerificationFailure(validator="test", severity="error", message=msg)


def _candidate(text="    return [0, 9]"):
    return CandidateResolution(
        candidate_id="c1", unit_id="u", model_name="m",
        prompt_version="resolve_text_block.v6", resolved_text=text,
        provenance="plain_llm", self_reported_confidence=0.9,
    )


@pytest.fixture
def md_profile():
    pp.set_active_profile(pp.PromptProfile(output_layout=pp.OutputLayout.MARKDOWN_CODE))
    yield
    pp.set_active_profile(None)


@pytest.fixture
def default_profile():
    pp.set_active_profile(None)
    yield


# ---------------------------------------------------------------------------
# D1 — the single retry implementation
# ---------------------------------------------------------------------------


def test_retry_prompt_carries_d5c_guard(default_profile):
    """The declaration guard is in THE retry prompt (formerly the live inline
    copy in propose() lacked it — the guard was journal-mirror-only)."""
    failures = [_fail("'cache' was not declared in this scope")]
    prompt, _trims = retry_prompt_with_trims(_unit(), _ctx(), failures)
    assert "declaration guard" in prompt
    assert "'cache'" in prompt or "cache" in prompt


def test_retry_prompt_has_no_layout_hardcoded_tail(default_profile):
    """The former tail hardcoded "End with the ```json fenced answer" — a
    layout leak under markdown_code. The contract inside the prompt carries
    its own closing instruction."""
    prompt, _ = retry_prompt_with_trims(
        _unit(), _ctx(), [_fail("syntax error at line 2")])
    assert "End with the ```json" not in prompt


def test_retry_prompt_respects_instruction_position(default_profile):
    """The former inline retry concatenated intro+data+contract+rules directly,
    silently ignoring the profile's instruction_position axis."""
    profile = pp.PromptProfile(
        instruction_position=pp.InstructionPosition.TOP_HEAVY)
    pp.set_active_profile(profile)
    try:
        prompt, _ = retry_prompt_with_trims(
            _unit(), _ctx(), [_fail("syntax error at line 2")])
        # TOP_HEAVY puts the contract+rules BEFORE the data payload marker
        assert prompt.index("CRITICAL rules") < prompt.index("DATA PAYLOAD")
        assert prompt.index("CURRENT_UPSTREAM_SIDE") > prompt.index("DATA PAYLOAD")
    finally:
        pp.set_active_profile(None)


def test_retry_prompt_layout_follows_profile(md_profile):
    prompt, _ = retry_prompt_with_trims(
        _unit(), _ctx(), [_fail("syntax error at line 2")])
    assert "fenced code block" in prompt          # the MD contract
    assert "Escape newlines as" not in prompt      # not the v6 rules


# ---------------------------------------------------------------------------
# D1b/D2 — one dispatch, idempotent per round
# ---------------------------------------------------------------------------


def test_engine_dispatch_matches_public_builders(default_profile):
    from capybase.config import ModelConfig
    from capybase.resolution_engine import ResolutionEngine
    eng = ResolutionEngine(ModelConfig(), client=object())
    failures = [_fail("syntax error at line 2")]
    # Retry path: the dispatch output is exactly the public retry builder's
    prompt, _trims = retry_prompt_with_trims(_unit(), _ctx(), failures)
    p1, v1, _t = eng.build_attempt_prompt(
        _unit(), _ctx(), failures=failures)
    assert p1 == prompt
    assert v1.startswith("cegis_retry")
    # Recovery path routes to the recovery builder
    p2, v2, _t2 = eng.build_attempt_prompt(
        _unit(), _ctx(), failures=failures, pending_recovery=True)
    assert p2 == build_recovery_prompt(_unit(), _ctx(), failures)
    assert v2 == "cegis_recovery.v1"


def test_engine_dispatch_idempotent_per_round(default_profile):
    """The journal mirror and the model path both call the dispatch in one
    round — the second call must produce the SAME prompt (history dedup)."""
    from capybase.config import ModelConfig
    from capybase.resolution_engine import ResolutionEngine
    eng = ResolutionEngine(ModelConfig(), client=object())
    unit, ctx = _unit(), _ctx()
    cand = _candidate()
    failures = [_fail("syntax error at line 2")]
    first, _v, _t = eng.build_attempt_prompt(
        unit, ctx, failures=failures, prev_candidate=cand)
    second, _v2, _t2 = eng.build_attempt_prompt(
        unit, ctx, failures=failures, prev_candidate=cand)
    assert first == second


def test_repair_memory_is_per_unit(default_profile):
    """The former orchestrator copy was one list leaked across units; the
    engine keys history per unit_id."""
    from capybase.config import ModelConfig
    from capybase.resolution_engine import ResolutionEngine
    eng = ResolutionEngine(ModelConfig(), client=object())
    ctx = _ctx()
    unit_a = _unit()
    unit_b = _unit()
    unit_b.unit_id = "u2"
    cand = _candidate()
    failures = [_fail("syntax error at line 2")]
    eng.build_attempt_prompt(unit_a, ctx, failures=failures, prev_candidate=cand)
    eng.build_attempt_prompt(unit_a, ctx, failures=failures, prev_candidate=cand)
    assert len(eng._repair_failure_history.get("u", [])) == 1
    assert "u2" not in eng._repair_failure_history


# ---------------------------------------------------------------------------
# V1/V2/V3 — layout follows the calibration on every code-output path
# ---------------------------------------------------------------------------


def test_recovery_prompt_layout_branch(md_profile):
    p = build_recovery_prompt(_unit(), _ctx(), [_fail("needs human")])
    assert "fenced code block" in p
    assert "Escape newlines as" not in p
    assert '"needs_human"' not in p  # no output-key escape hatch


def test_recovery_prompt_default_layout(default_profile):
    p = build_recovery_prompt(_unit(), _ctx(), [_fail("needs human")])
    assert '"resolved_text"' in p
    assert '"needs_human"' not in p


def test_code_prompt_layout_branch(md_profile):
    p = build_code_prompt(_unit(), _ctx(), {"current_side_intent": ["x"]})
    assert "fenced code block" in p
    assert '"resolved_text"' not in p


def test_code_prompt_default_layout(default_profile):
    p = build_code_prompt(_unit(), _ctx(), {"current_side_intent": ["x"]})
    assert '"resolved_text"' in p


def test_shattered_prompt_layout_branch(md_profile):
    p = build_shattered_repair_prompt(_unit(), _candidate(), [_fail("a.py:3:1 error")])
    assert "fenced code block" in p


def test_shattered_prompt_default_layout(default_profile):
    p = build_shattered_repair_prompt(_unit(), _candidate(), [_fail("a.py:3:1 error")])
    assert '"resolved_text"' in p


# ---------------------------------------------------------------------------
# The sandwiched instruction position opens with the goals — what each side
# did — ahead of the data and the hard rules.
# ---------------------------------------------------------------------------

_SUMMARY = "both sides modified shared base content"
_GOALS_HEAD = "GOALS (what each side did vs BASE):"


def _directed_unit():
    """The unit with its merge direction, as the extractor stamps it."""
    return _unit().model_copy(update={
        "structural_metadata": {"merge_direction": {"summary": _SUMMARY}}})


def test_a_sandwiched_prompt_opens_with_what_each_side_did():
    """The composer had an arm for a goals preamble and no caller ever
    handed it one: a sandwiched run got the order swap alone. The preamble
    is the side-intent summary — the merge direction's own words — derived
    with the prompt's parts."""
    base = pp.active_profile()
    try:
        pp.set_active_profile(pp.PromptProfile(
            instruction_position=pp.InstructionPosition.SANDWICHED))
        p = build_resolve_prompt(_directed_unit(), ResolveContextBuilder().build(
            _directed_unit()))
    finally:
        pp.set_active_profile(base)
    assert p.startswith(_GOALS_HEAD + "\n" + _SUMMARY + "\n"), p[:200]


def test_no_direction_and_the_other_positions_carry_no_preamble():
    """A unit without a merge direction has no goals to state: nothing is
    invented to stand in. The bottom and top-heavy positions carry none —
    their prompts are as they were."""
    def _under(pos, unit):
        pp.set_active_profile(pp.PromptProfile(instruction_position=pos))
        return build_resolve_prompt(unit, ResolveContextBuilder().build(unit))

    for pos in (pp.InstructionPosition.BOTTOM, pp.InstructionPosition.TOP_HEAVY):
        assert _GOALS_HEAD not in _under(pos, _directed_unit()), pos
    assert not _under(pp.InstructionPosition.SANDWICHED, _unit()).startswith(
        _GOALS_HEAD)
    # the preamble is all the goals add: what follows it is the sandwiched
    # composition of the same parts without one
    from capybase.resolution_engine import (
        _compose_resolve_prompt, _resolve_prompt_parts)
    profile = pp.PromptProfile(
        instruction_position=pp.InstructionPosition.SANDWICHED)
    unit = _directed_unit()
    p = _resolve_prompt_parts(unit, ResolveContextBuilder().build(unit),
                              profile=profile)
    assert p["goals"] == _GOALS_HEAD + "\n" + _SUMMARY
    without = _compose_resolve_prompt(
        profile, intro=p["intro"], data=p["data"], contract=p["contract"],
        rules=p["rules"])
    assert _under(pp.InstructionPosition.SANDWICHED, unit) == (
        p["goals"] + "\n" + without)


# ---------------------------------------------------------------------------
# RR-N-09 — the shattered window's arithmetic: the compiler error line is
# SPLICED-FILE relative; python/coherence prose forms carry the line as
# 'line N'; and the window fence must not be preempted by fences embedded
# in the error text.
# ---------------------------------------------------------------------------


def _span_unit(span, n_lines=50):
    worktree = "\n".join(f"orig {i}" for i in range(n_lines + 10))
    return ConflictUnit(
        session_id="s", step_index=1, path="f.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="b"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="c"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="r"),
        original_worktree_text=worktree, marker_span=span,
    )


def _snippet_nums(prompt):
    import re as _re
    return [int(m.group(1)) for m in
            _re.finditer(r"^\s*(\d{1,6})\| ", prompt, _re.M)]


def test_rr_n09_window_shifted_by_marker_span():
    """THE shift shape: a marker-span unit (block at 0-based lines 9-48),
    a 50-line candidate, and a spliced-file error at line 40 — the
    window must center on the candidate's OWN line 31 (file 40 - block
    start 10... 0-based 39 - 9 = 30 → snippet number 31), not on the
    unit's tail (the old clamp-only arithmetic centered 40)."""
    cand = _candidate("\n".join(f"l{i}" for i in range(50)))
    p = build_shattered_repair_prompt(_span_unit((9, 48)), cand,
                                      [_fail("f.py:40:3: error: bad")])
    nums = _snippet_nums(p)
    assert nums, "no numbered window in prompt"
    # err 0-based 39 - span[0] 9 = 30 → window [22, 39) → numbers 23..39
    assert nums[0] == 23 and nums[-1] == 39, nums
    assert f"{31:5d}| l30" in p        # the error's own line is centered
    # the OLD clamp-only window (32..49) reached l44; the shifted one does not
    assert f"{45:5d}| l44" not in p


def test_rr_n09_python_prose_line_form_found():
    """Python's '"...", line N' carries no file:line:col — pass 2 finds
    it (the old code fell to the middle-of-text default)."""
    cand = _candidate("\n".join(f"l{i}" for i in range(40)))
    p = build_shattered_repair_prompt(_span_unit(None), cand,
                                      [_fail("SyntaxError: invalid syntax (f.py, line 6)")])
    nums = _snippet_nums(p)
    assert nums and nums[0] == 1 and nums[-1] == 14, nums   # centered at 6
    assert f"{6:5d}| l5" in p
    # the OLD middle-of-text default window (13..29) reached l19; not now
    assert f"{20:5d}| l19" not in p


def test_rr_n09_coherence_prose_line_form_found():
    """The whole-file coherence family ('unbalanced braces at line N')
    reaches the window too."""
    cand = _candidate("\n".join(f"l{i}" for i in range(40)))
    p = build_shattered_repair_prompt(
        _span_unit(None), cand,
        [_fail("splice coherence: unbalanced braces at line 11")])
    nums = _snippet_nums(p)
    assert nums and nums[0] == 3 and nums[-1] == 19, nums   # centered at 11
    assert f"{11:5d}| l10" in p


# ---------------------------------------------------------------------------
# A coordinate locates the window only in the unit's own file. A change to
# a header is read by the file that includes it, and that diagnostic's line
# is no line of the merged file.
# ---------------------------------------------------------------------------


def _header_unit(path="include/uv.h"):
    worktree = "\n".join(f"orig {i}" for i in range(200))
    return ConflictUnit(
        session_id="s", step_index=1, path=path, language="c",
        conflict_type="UU", unit_id="h", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="b"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="c"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="r"),
        original_worktree_text=worktree, marker_span=(59, 120),
    )


def _fifty_lines():
    return _candidate("\n".join(f"l{i}" for i in range(50)))


def test_a_coordinate_of_another_file_does_not_locate_the_window():
    """The diagnostic names a line of another file. The window is then the
    one of a failure that names no line of this file — the candidate's
    middle — and the error text is still the model's to read."""
    p = build_shattered_repair_prompt(
        _header_unit(), _fifty_lines(),
        [_fail("src/other.c:97:39: error: duplicate case value")])
    nums = _snippet_nums(p)
    assert nums and nums[0] == 18 and nums[-1] == 34, nums   # centred on l25
    assert "src/other.c:97:39: error: duplicate case value" in p


def test_a_later_coordinate_of_the_units_own_file_locates_the_window():
    """The first coordinate is another file's and a later one is this
    file's: the window and the error shown agree on the latter."""
    p = build_shattered_repair_prompt(
        _header_unit(), _fifty_lines(),
        [_fail("src/other.c:97:39: error: duplicate case value"),
         _fail("include/uv.h:80:35: error: stray '\\' in program")])
    nums = _snippet_nums(p)
    # file line 80, less the block's first line 59: the candidate's line 21
    assert nums and nums[0] == 13 and nums[-1] == 29, nums
    assert f"{21:5d}| l20" in p
    assert "include/uv.h:80:35: error: stray" in p
    assert "duplicate case value" not in p


def test_an_absolute_path_to_the_units_file_is_its_own_file():
    """The diagnostic's path is absolute under a slash's root: the window
    is the one located on its line. The line that window centres on lies
    in the candidate's middle too, so the window's first and last lines
    are what tell the two apart."""
    p = build_shattered_repair_prompt(
        _header_unit(), _fifty_lines(),
        [_fail("/var/tmp/wt/r/include/uv.h:80:35: error: stray")])
    nums = _snippet_nums(p)
    assert nums and nums[0] == 13 and nums[-1] == 29, nums
    assert f"{21:5d}| l20" in p


def test_a_name_that_only_ends_like_the_units_file_is_another_file():
    p = build_shattered_repair_prompt(
        _header_unit(path="uv.h"), _fifty_lines(),
        [_fail("src/my-uv.h:12:3: error: no such member")])
    nums = _snippet_nums(p)
    assert nums and nums[0] == 18 and nums[-1] == 34, nums   # the middle


def test_a_same_named_file_in_a_subdirectory_is_another_file():
    """The unit's file lies at the tree's root and a file of the same name
    lies in a subdirectory. The coordinate named the latter; its path
    merely ended like the unit's, and the window opened on a line of
    another file."""
    p = build_shattered_repair_prompt(
        _header_unit(path="uv.h"), _fifty_lines(),
        [_fail("src/uv.h:80:35: error: stray '\\' in program")])
    nums = _snippet_nums(p)
    assert nums and nums[0] == 18 and nums[-1] == 34, nums   # the middle


def test_the_units_path_from_the_tree_root_or_an_absolute_one_is_its_own_file():
    """A path the same from the tree's root, or absolute under a root — a
    slash's or a drive's — is the unit's own file. A drive's root is any
    drive letter, and a tree under one is named by more than the bare
    root: a drive-rooted tree's own diagnostic is its own file too."""
    for named in ("./uv.h", "/var/tmp/wt/r/uv.h",
                  "C:/wt/r/uv.h", "d:/a/b/c/uv.h"):
        p = build_shattered_repair_prompt(
            _header_unit(path="uv.h"), _fifty_lines(),
            [_fail(f"{named}:80:35: error: stray")])
        # the located window, not the candidate's middle (its first and
        # last lines tell them apart; the centred line lies in both)
        nums = _snippet_nums(p)
        assert nums and nums[0] == 13 and nums[-1] == 29, named
        assert f"{21:5d}| l20" in p, named


def test_an_inclusion_frame_s_line_is_not_the_failing_line():
    """The compiler names the unit's file first in its inclusion note,
    to say which of the file's lines pulls in the file the failure is
    really in. The reader took the first coordinate that named the
    unit's file, so the window opened on the include line and was
    called the failing region. The compiler's other spelling of the
    same note writes no column, and escaped by accident."""
    from capybase.resolution_engine import own_file_line

    clang = ("In file included from src/main.c:2:1:\n"
             "In file included from ./inc/a.h:3:9:\n"
             "src/main.c:80:5: error: use of undeclared identifier 'x'\n")
    gcc = ("In file included from src/main.c:2,\n"
           "                 from ./inc/a.h:3,\n"
           "src/main.c:80:5: error: 'x' undeclared\n")
    assert own_file_line(clang, "src/main.c") == 80
    assert own_file_line(gcc, "src/main.c") == 80
    p = build_shattered_repair_prompt(
        _header_unit(path="src/main.c"), _fifty_lines(), [_fail(clang)])
    nums = _snippet_nums(p)
    # file line 80, less the block's first line 59: the candidate's line 21
    assert nums and nums[0] == 13 and nums[-1] == 29, nums
    assert f"{21:5d}| l20" in p
    # a note whose frame is the unit's file and whose failure is not
    # locates nothing in the unit, as a coordinate of another file
    only = ("In file included from src/main.c:2:1:\n"
            "inc/a.h:7:1: error: expected a declarator\n")
    assert own_file_line(only, "src/main.c") is None


def test_a_failure_that_names_no_line_does_not_call_the_middle_the_failing_region():
    """libuv-history-0082: no line of this file was named, and the window
    — the candidate's middle — was presented to the model as "the failing
    region". A window taken on nothing is said to be that."""
    for failures in ([_fail("test failed: uv_run_cwd_invalid")],
                     [_fail("src/other.c:97:39: error: duplicate case value")]):
        p = build_shattered_repair_prompt(_header_unit(), _fifty_lines(), failures)
        assert ("No line of your previous output is named by the failure; its middle is shown"
                in p)
        assert "The failing region" not in p
        assert "(line numbers are from your previous output):" in p
        nums = _snippet_nums(p)
        assert nums and nums[0] == 18 and nums[-1] == 34, nums   # still the middle


def _whole_file_unit(current: str, replayed: str, path="include/uv.h"):
    """A unit whose candidate is a whole file and whose sides are the two
    parents' whole files."""
    return ConflictUnit(
        session_id="s", step_index=1, path=path, language="c",
        conflict_type="UU", unit_id="h", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="b"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text="", marker_span=None,
    )


# ---------------------------------------------------------------------------
# A conflict one line above its file's end, in a candidate that is the
# file. The lines the marked text has on either side of the markers are
# what find the conflict there, known in the candidate by a window of the
# marked text's lines running away from it — two lines at least, and at
# the file's last line there is one.
# ---------------------------------------------------------------------------

_LAST = "int last(void) { return 0; }"


def _edge_unit(head: list):
    """A marker unit in a file that ends, with no newline, one line after
    its conflict; ``head`` is what stands before it."""
    marked = "\n".join([*head, "<<<<<<< ours", "    x = 1;", "=======",
                        "    x = 2;", ">>>>>>> theirs", _LAST])
    return ConflictUnit(
        session_id="s", step_index=1, path="f.c", language="c",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="b"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="    x = 1;"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="    x = 2;"),
        original_worktree_text=marked, marker_span=(len(head), len(head) + 4))


def _edge_head():
    return [f"int before_{i}(void) {{ return {i}; }}" for i in range(20)]


def test_a_conflict_one_line_above_the_files_end_is_placed():
    """The after-context is the file's last line: a window of one line,
    found once in the candidate. The helper answered None at every
    width, and the candidate that was the file read as the unit's own
    text."""
    from capybase.resolution_engine import _block_place
    head = _edge_head()
    lines = [*head, "    x = 3;", _LAST]
    assert _block_place(lines, _edge_unit(head)) == (20, 21)


def test_a_conflict_at_the_files_first_line_one_line_above_its_end_is_placed():
    """Nothing stands before the conflict and one line after it: the
    resolution is the candidate's first line."""
    from capybase.resolution_engine import _block_place
    assert _block_place(["    x = 3;", _LAST], _edge_unit([])) == (0, 1)


def test_a_file_candidate_one_line_after_its_conflict_keeps_the_error_line(
        default_profile):
    """A whole-file repair hands the builder the file, and the
    compiler's line is the file's own. Unplaced, the file read as the
    unit's text and the line was shifted back by the conflict's offset:
    the window opened twenty lines above the error."""
    head = _edge_head()
    lines = [*head, "    x = 3;", _LAST]
    p = build_shattered_repair_prompt(
        _edge_unit(head), _candidate("\n".join(lines)),
        [_fail("f.c:22:18: error: expected ';' before '}'")])
    nums = _snippet_nums(p)
    assert nums and nums[0] == 14 and nums[-1] == 22, nums
    assert f"{22:5d}| {_LAST}" in p


def _errno_list(tail):
    """A header: sixty plain lines, fifty entries of one macro list, the
    given tail, sixty plain lines."""
    body = ["  XX(%2d, E%d, \"e%d\") \\" % (n, n, n) for n in range(50)]
    return "\n".join([f"line {i}" for i in range(60)] + body + tail
                     + [f"after {i}" for i in range(60)]) + "\n"


_KEEP = '  XX(50, E50, "e50") \\'
_CUR_TAIL = [_KEEP, '  XX(58, ECANCELED, "operation canceled")']
_REP_TAIL = [_KEEP, '  XX(58, ESPIPE, "invalid seek") \\']
_SPLICE_TAIL = [_KEEP, '  XX(58, ESPIPE, "invalid seek") \\              \\',
                '  XX(58, ECANCELED, "operation canceled")']


def test_a_failure_that_names_no_line_is_shown_the_lines_the_merge_decided():
    """libuv-history-0082: the fault named no line of the resolved header and
    the window was the file's middle — pipe declarations two hundred lines
    past the two entries numbered alike that the compiler was reading. The
    lines a merge wrote are the ones where its text stands against both
    parents; a failure the merge caused is in those or nowhere the merge put
    it, so those are the lines an unlocated failure is shown."""
    unit = _whole_file_unit(_errno_list(_CUR_TAIL), _errno_list(_REP_TAIL))
    p = build_shattered_repair_prompt(
        unit, _candidate(_errno_list(_SPLICE_TAIL)),
        [_fail("src/uv-common.c:97:39: error: duplicate case value")])
    assert ("No line of your previous output is named by the failure; "
            "the lines this merge decided are shown") in p
    assert "its middle is shown" not in p
    assert "The failing region" not in p
    assert "(line numbers are from your previous output):" in p
    assert "src/uv-common.c:97:39: error: duplicate case value" in p
    nums = _snippet_nums(p)
    assert nums and nums[0] == 104 and nums[-1] == 120, nums
    assert "XX(58, ESPIPE" in p and "XX(58, ECANCELED" in p
    assert "line 30" not in p                 # the file's middle is not shown


def _plain(n=60):
    return "\n".join(f"plain {i}" for i in range(n)) + "\n"


def test_among_the_merge_s_lines_the_names_the_compiler_quoted_pick_the_window():
    """The merge wrote in two places. The compiler quoted one name; the
    lines that carry it are the ones shown, not the first place."""
    text = _plain().split("\n")
    first, named = list(text), list(text)
    first[5] = named[5] = "a line the merge wrote"
    named[50] = "int UV_ECANCELED = 58;"
    for cand_text, shown, not_shown in (
            (first, "a line the merge wrote", "plain 40"),
            (named, "int UV_ECANCELED = 58;", "a line the merge wrote")):
        p = build_shattered_repair_prompt(
            _whole_file_unit(_plain(), _plain()),
            _candidate("\n".join(cand_text)),
            [_fail("src/unix/error.c:71:25: error: 'UV_ECANCELED' undeclared")])
        nums = _snippet_nums(p)
        if cand_text is first:
            # the sixth line: the window runs from the first line to the
            # eighth below it
            assert nums and nums[0] == 1 and nums[-1] == 14, nums
        else:
            assert nums and nums[0] == 43 and nums[-1] == 59, nums
        assert shown in p and not_shown not in p


def test_a_take_is_shown_the_lines_it_chose_against_the_other_side():
    """A candidate that is one parent's whole text wrote no line of its own;
    the lines the merge decided are the ones where the other parent differs."""
    cur = _plain().split("\n")
    rep = _plain().split("\n")
    for i in (40, 41, 42):
        cur[i], rep[i] = f"current {i}", f"replayed {i}"
    p = build_shattered_repair_prompt(
        _whole_file_unit("\n".join(cur), "\n".join(rep)),
        _candidate("\n".join(cur)),
        [_fail("test failed: uv_run_cwd_invalid")])
    assert "the lines this merge decided are shown" in p
    nums = _snippet_nums(p)
    assert nums and nums[0] == 34 and nums[-1] == 50, nums
    assert "current 41" in p and "plain 10" not in p


def _marked_file(resolution_tail):
    """A file with one conflict, a list of rows both sides extended: the
    marked text, the two sides' fragments, the file resolved with the given
    tail after the rows, and the conflict's span in the marked text."""
    head = [f"head {i}" for i in range(80)]
    tail = [f"tail {i}" for i in range(80)]
    rows = [f"  row({n});" for n in range(10)]
    cur = rows + ["  alpha;", "  beta;"]
    rep = rows + ["  gamma;"]
    marked = head + ["<<<<<<< A"] + cur + ["======="] + rep + [">>>>>>> B"] + tail
    resolved = head + rows + resolution_tail + tail
    span = (len(head), len(head) + 1 + len(cur) + 1 + len(rep))
    return ("\n".join(marked) + "\n", "\n".join(cur) + "\n", "\n".join(rep) + "\n",
            "\n".join(resolved) + "\n", span)


def _fragment_unit(marked, cur, rep, span):
    """A unit whose sides are its conflict's fragments."""
    return ConflictUnit(
        session_id="s", step_index=1, path="include/uv.h", language="c",
        conflict_type="UU", unit_id="include/uv.h:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=marked, marker_span=span,
    )


def test_a_whole_file_candidate_is_shown_its_conflict_not_the_file_s_head():
    """A marker unit's sides are its conflict's fragments, and a whole-file
    repair hands the builder the file. The first form of this window set the
    file against the fragments, called everything outside the conflict the
    lines the merge wrote, and showed the file's head: in a live run the
    model was shown the Windows export block of libuv-history-0082 and
    edited a line there. The conflict is found in the file by the lines
    around its markers — by its span, or where the marked text carries the
    unit's two fragments — and the lines the merge wrote are inside it."""
    marked, cur, rep, resolved, span = _marked_file(
        ["  alpha;", "  alpha and gamma;", "  gamma;"])
    for unit in (_fragment_unit(marked, cur, rep, span),
                 _fragment_unit(marked, cur, rep, None)):
        p = build_shattered_repair_prompt(
            unit, _candidate(resolved),
            [_fail("src/uv-common.c:97:39: error: duplicate case value")])
        assert "the lines this merge decided are shown" in p
        nums = _snippet_nums(p)
        assert nums and nums[0] == 84 and nums[-1] == 100, nums
        assert "alpha and gamma" in p
        assert "head 5" not in p and "head 78" not in p     # the file's head is far away


def test_a_located_line_is_not_shifted_when_the_candidate_is_the_file():
    """A located line is shifted by the conflict's offset because the
    candidate was the unit's own text. A candidate that is the file already
    carries the line where the compiler found it."""
    marked, cur, rep, resolved, span = _marked_file(["  alpha;", "  BOOM;", "  gamma;"])
    p = build_shattered_repair_prompt(
        _fragment_unit(marked, cur, rep, span), _candidate(resolved),
        [_fail("include/uv.h:91:1: error: BOOM undeclared")])
    assert "The failing region (line numbers are from your previous output):" in p
    nums = _snippet_nums(p)
    assert nums and nums[0] == 83 and nums[-1] == 99, nums     # the 91st line centred
    assert "BOOM" in p and "head 5" not in p


def test_a_conflict_the_candidate_does_not_carry_shows_the_middle():
    """The marked text carries the unit's conflict and the candidate has no
    line on either side of it: it is not the file. Nothing places the
    conflict's lines in it, and the sides' fragments say nothing about the
    rest. The window is the middle and the prompt says so; it does not name
    the candidate's head the lines the merge decided."""
    marked, cur, rep, _resolved, span = _marked_file(["  alpha;", "  gamma;"])
    elsewhere = ([f"other {i}" for i in range(40)] + cur.splitlines()
                 + [f"other {i}" for i in range(40, 80)])
    p = build_shattered_repair_prompt(
        _fragment_unit(marked, cur, rep, span), _candidate("\n".join(elsewhere)),
        [_fail("src/uv-common.c:97:39: error: duplicate case value")])
    assert "its middle is shown" in p
    assert "the lines this merge decided are shown" not in p
    nums = _snippet_nums(p)
    assert nums and nums[0] == 39 and nums[-1] == 55, nums     # the middle of 92 lines


def test_a_located_line_is_still_called_the_failing_region():
    p = build_shattered_repair_prompt(
        _header_unit(), _fifty_lines(),
        [_fail("include/uv.h:80:35: error: stray '\\' in program")])
    assert "The failing region (line numbers are from your previous output):" in p
    assert "names no line" not in p


def test_the_window_is_recovered_from_either_wording():
    """The answer splices back by the window the prompt carried; both
    wordings name it with the same line."""
    from capybase.resolution_engine import _shattered_window_from_prompt
    head = ("error: rustc suggests:\n```\n123 | let x = 1;\n```\n")
    for wording in ("The failing region ",
                    "No line of your previous output is named by the failure; its middle is shown\n",
                    "No line of your previous output is named by the failure; the lines this merge decided are shown\n"):
        prompt = (head + wording + "(line numbers are from your previous output):\n\n"
                  "```\n    5| a\n    6| b\n```\n")
        assert _shattered_window_from_prompt(prompt) == (4, 6), wording


def test_rr_n09_window_fence_anchored_past_error_fences():
    """The error text renders BEFORE the window fence and can embed its
    own ``` pair; the window parse must anchor past the marker line and
    recover the REAL window, not the decoy (or None)."""
    from capybase.resolution_engine import _shattered_window_from_prompt
    prompt = (
        "error: rustc suggests:\n"
        "```\n"
        "123 | let x = 1;\n"
        "  999| evil\n"
        "```\n"
        "The failing region (line numbers are from your previous output):\n"
        "\n"
        "```\n"
        "    5| a\n"
        "    6| b\n"
        "```\n"
    )
    assert _shattered_window_from_prompt(prompt) == (4, 6)


# ---------------------------------------------------------------------------
# D3 — one seam constant
# ---------------------------------------------------------------------------


def test_seam_rule_single_source():
    assert _RULE_SEAM_D1 in _RESOLVE_RULES_JSON_V6
    assert _RULE_SEAM_D1 in _RESOLVE_RULES_MD
    # exactly one occurrence per rule set (no drift back to duplication)
    assert _RESOLVE_RULES_JSON_V6.count(_RULE_SEAM_D1) == 1
    assert _RESOLVE_RULES_MD.count(_RULE_SEAM_D1) == 1


# ---------------------------------------------------------------------------
# D4 — one decision footer
# ---------------------------------------------------------------------------


def test_decision_footer_shared():
    from capybase.orchestrator import (
        _json_decision_footer,
        _whole_side_adjudication_prompt,
    )
    footer = _json_decision_footer('{"choice": "x"}')
    assert footer.startswith("Respond with ONLY a JSON object:")
    assert footer.endswith('{"choice": "x"}')
    p = _whole_side_adjudication_prompt(
        "f.py", "python", "base", {"current": "a", "replayed": "b"})
    assert p.rstrip().endswith('"}')


# ---------------------------------------------------------------------------
# U1 — retry_schedule applies at provider-config time
# ---------------------------------------------------------------------------


def _resolved_with_schedule(schedule) -> "object":
    from capybase.calibration_profile import ModelProfile
    from capybase.prompt_profile import PromptProfile
    from capybase.provider_config import ProviderConfig, ResolvedProvider
    mp = ModelProfile(model="test-model")
    mp.prompt.profile = PromptProfile(retry_schedule=schedule)
    return ResolvedProvider(
        provider=ProviderConfig(
            name="t", profile="synthetic", base_url="http://x",
            model="test-model", api_key="k"),
        profile=mp, profile_path="synthetic",
    )


def test_retry_schedule_light_applies():
    from capybase.config import Config
    from capybase.provider_config import apply_to_config
    from capybase.prompt_profile import RetrySchedule
    cfg = Config()
    cfg.policy.max_retries_per_unit = 5  # explicit config value
    cfg2, overridden, report = apply_to_config(
        cfg, _resolved_with_schedule(RetrySchedule.LIGHT))
    assert cfg2.policy.max_retries_per_unit == 1
    assert "prompt.retry_schedule" in overridden


def test_retry_schedule_aggressive_applies():
    from capybase.config import Config
    from capybase.provider_config import apply_to_config
    from capybase.prompt_profile import RetrySchedule
    cfg2, _, _ = apply_to_config(
        Config(), _resolved_with_schedule(RetrySchedule.AGGRESSIVE))
    assert cfg2.policy.max_retries_per_unit == 3


def test_retry_schedule_standard_leaves_policy():
    from capybase.config import Config
    from capybase.provider_config import apply_to_config
    from capybase.prompt_profile import RetrySchedule
    cfg = Config()
    cfg.policy.max_retries_per_unit = 5
    cfg2, overridden, _ = apply_to_config(
        cfg, _resolved_with_schedule(RetrySchedule.STANDARD))
    assert cfg2.policy.max_retries_per_unit == 5
    assert "prompt.retry_schedule" not in overridden


def test_declaration_guard_names_rust_symbols():
    """S30-118: the guard's rust extraction — the old string pattern
    never matched a real rendering (rust QUOTES the symbol; a bare
    match would have captured the KIND word, not the symbol), so
    the guard was silently empty for every rust failure and the
    model could guess the declaration the pipeline injects. The
    ONE shared shape source (RUST_NOT_FOUND_SYM) now feeds it: the
    live backticked renderings, the compound constructor form, the
    straight-quote era, and the C shapes unchanged."""
    from types import SimpleNamespace as NS
    from capybase.resolution_engine import _missing_symbol_decl_guard

    def _syms(msg):
        out = _missing_symbol_decl_guard([NS(message=msg)])
        assert out.startswith("\n### declaration guard"), out
        return out.split("for: ")[1].split(".")[0]

    assert _syms(
        "error[E0412]: cannot find type `Cfg` in this scope") == "Cfg"
    assert _syms(
        "error[E0425]: cannot find value `MISSING_VAL` in this "
        "scope") == "MISSING_VAL"
    assert _syms(
        "error[E0425]: cannot find function, tuple struct or tuple "
        "variant `UInt64` in this scope") == "UInt64"
    assert _syms(
        "error[E0412]: cannot find type 'OldEra' in this scope"
    ) == "OldEra"
    # the C shapes unchanged, and the dedup across shapes
    assert _syms("'rusage' undeclared (first use)") == "rusage"
    both = _missing_symbol_decl_guard([
        NS(message="error[E0412]: cannot find type `Cfg` in this scope"),
        NS(message="error[E0425]: cannot find value `Other` in this scope"),
    ])
    assert "Cfg" in both and "Other" in both
    # a non-symbol failure still guards nothing (no false names)
    assert _missing_symbol_decl_guard(
        [NS(message="error: expected `;`, found `}`")]) == ""
