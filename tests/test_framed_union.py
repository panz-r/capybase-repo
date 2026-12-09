"""The framed union: two halves that the lines after the conflict complete.

When both sides add a construct at one place and the constructs share
their last lines, a merge moves those lines out of the conflict. The two
sides are then halves — each opens a directive or a brace and leaves it
open — and the shared closer stands after the conflict. Every union of
the halves puts the second inside the first one's open construct.

The fixture is synthetic C in that shape: two option blocks added at one
place, each ending with the closer the file already had there.
"""
from __future__ import annotations

import inspect
import json
import typing
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from capybase import orchestrator
from capybase.adapters.parsers import splice_resolution
from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.orchestrator import Orchestrator
from capybase.policy_v0 import policy_v0_choose, routing_features
from capybase.sbcr import resolve_by_combination_search
from capybase.union_text import file_lines
from tests.conftest import git

PATH = "src/opts.c"

HALF_EXPORTS = ('#ifdef FEATURE_EXPORTS\n'
                '  opt("exports", "1");\n'
                '#else\n'
                '  opt("exports", "0");\n')
HALF_PLUGINS = ('#ifdef FEATURE_PLUGINS\n'
                '  opt("plugins", "1");\n'
                '#else\n'
                '  opt("plugins", "0");\n')
AFTER = ["#endif", "", "next();", "}"]
DECLINED = ("frame-completed sides (each side is "
            "completed by the lines after the conflict)")


def _whole(name: str) -> str:
    return (f"#ifdef FEATURE_{name}\n  opt(\"{name.lower()}\", \"1\");\n"
            f"#else\n  opt(\"{name.lower()}\", \"0\");\n#endif\n")


def _unit(cur=HALF_EXPORTS, rep=HALF_PLUGINS, after=AFTER, *, base="",
          path=PATH, language="c", metadata=None) -> ConflictUnit:
    """A marker unit in the file as a merge leaves it: ``after`` is what
    follows the conflict."""
    cur_lines, rep_lines = file_lines(cur), file_lines(rep)
    lines = (["void options(void) {", "<<<<<<< HEAD", *cur_lines, "=======",
              *rep_lines, ">>>>>>> feature", *after])
    return ConflictUnit(
        session_id="s", step_index=1, path=path, language=language,
        conflict_type="UU", unit_id="opts.c:2:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text="\n".join(lines) + "\n",
        marker_span=(1, 3 + len(cur_lines) + len(rep_lines)),
        structural_metadata=dict(metadata or {}),
    )


# ---------------------------------------------------------------------------
# the shape, as git makes it
# ---------------------------------------------------------------------------


def _merge_file(tmp_path: Path, *args: str) -> str:
    return git(tmp_path, "merge-file", "-p", *args, check=False).stdout


def test_gits_default_merge_leaves_two_halves_and_one_shared_closer(tmp_path):
    """The premise, with the tool that makes the shape. Two complete blocks
    added at one place, each ending with ``#endif`` and a blank line: the
    default merge style takes those last lines as common ground, moves
    them after the conflict, and leaves two halves inside it. The union of
    the halves then has one closer fewer than it has open directives."""
    head = ['#include <stdio.h>', "void options(void) {"]
    tail = ["}", ""]

    def block(name: str, last: bool = False) -> list[str]:
        lines = _whole(name).split("\n")[:-1]
        return lines if last else lines + [""]

    def file(*blocks: list[str]) -> str:
        return "\n".join(head + [ln for b in blocks for ln in b] + tail)

    telemetry, cache = block("TELEMETRY"), block("CACHE")
    for name, text in (("base", file(telemetry, cache)),
                       ("ours", file(telemetry, block("EXPORTS"), cache)),
                       ("theirs", file(telemetry, block("PLUGINS"), cache))):
        (tmp_path / name).write_text(text)
    lines = _merge_file(tmp_path, "ours", "base", "theirs").split("\n")
    s = lines.index("<<<<<<< ours")
    m = lines.index("=======")
    e = lines.index(">>>>>>> theirs")
    # halves: each opens one directive and does not close it
    assert [ln for ln in lines[s + 1:m] if ln.startswith("#")] == [
        "#ifdef FEATURE_EXPORTS", "#else"]
    assert [ln for ln in lines[m + 1:e] if ln.startswith("#")] == [
        "#ifdef FEATURE_PLUGINS", "#else"]
    assert lines[e + 1:e + 3] == ["#endif", ""]
    union = _merge_file(tmp_path, "--union", "ours", "base", "theirs")
    assert union.count("#ifdef FEATURE_") == 4
    assert union.count("#endif") == 3


# ---------------------------------------------------------------------------
# the shape walk
# ---------------------------------------------------------------------------


def test_two_directive_halves_are_completed_by_the_shared_closer():
    from capybase.framed_union import frame_completes_both
    frame = frame_completes_both(
        HALF_EXPORTS, HALF_PLUGINS, AFTER, path=PATH)
    assert frame.closers == ("#endif",)
    assert frame.open == {"directive": 1, "brace": 0}


def test_two_open_directives_take_two_closers():
    from capybase.framed_union import frame_completes_both
    cur = "#if defined(WITH_EXPORTS)\n#ifdef FEATURE_EXPORTS\n  a();\n"
    rep = "#if defined(WITH_PLUGINS)\n#ifdef FEATURE_PLUGINS\n  b();\n"
    frame = frame_completes_both(
        cur, rep, ["#endif", "#endif /* plugins */", "next();"], path=PATH)
    assert frame.closers == ("#endif", "#endif /* plugins */")
    assert frame.open == {"directive": 2, "brace": 0}


def test_a_closer_is_taken_as_it_stands_in_the_file():
    from capybase.framed_union import frame_completes_both
    cur = "#ifdef FEATURE_EXPORTS\n  if (ready) {\n    export_one();\n"
    rep = "#ifdef FEATURE_PLUGINS\n  if (ready) {\n    load_one();\n"
    frame = frame_completes_both(
        cur, rep, ["  } /* ready */", "#endif", "next();"], path=PATH)
    assert frame.closers == ("  } /* ready */", "#endif")
    assert frame.open == {"directive": 1, "brace": 1}


def test_brace_halves_are_completed_by_a_brace():
    from capybase.framed_union import frame_completes_both
    cur = "  if (mode == EXPORT) {\n    export_all();\n"
    rep = "  if (mode == LOAD) {\n    load_all();\n"
    frame = frame_completes_both(
        cur, rep, ["  }", "  return 0;", "}"], path=PATH)
    assert frame.closers == ("  }",)
    assert frame.open == {"directive": 0, "brace": 1}


def test_an_initializers_closer_carries_its_semicolon():
    from capybase.framed_union import frame_completes_both
    cur = "int exports[] = {\n  1,\n"
    rep = "int plugins[] = {\n  2,\n"
    frame = frame_completes_both(cur, rep, ["};", "next();"], path="a.cpp")
    assert frame.closers == ("};",)
    assert frame.open == {"directive": 0, "brace": 1}


def test_braces_are_read_where_no_directive_is():
    """A Rust file has braces and no preprocessor: a brace half is read
    there, a directive half is not."""
    from capybase.framed_union import frame_completes_both
    cur = "    if ready {\n        export_one();\n"
    rep = "    if loaded {\n        load_one();\n"
    assert frame_completes_both(
        cur, rep, ["    }", "    next();"], path="src/lib.rs") is not None
    assert frame_completes_both(
        HALF_EXPORTS, HALF_PLUGINS, AFTER, path="src/lib.rs") is None


def test_nothing_is_read_in_a_file_whose_blocks_are_not_walked():
    """Python's brace closes an expression, and prose has no blocks."""
    from capybase.framed_union import frame_completes_both
    for path in ("lib.py", "NOTES.md", "Makefile", ""):
        assert frame_completes_both(
            "if ready {\n  step();\n", "if loaded {\n  step();\n",
            ["}", "next();"], path=path) is None, path


TWO_OPEN = "#if defined(WITH_EXPORTS)\n#ifdef FEATURE_EXPORTS\n  a();\n"
BRACE_CUR = "  if (mode == EXPORT) {\n    export_all();\n"
BRACE_REP = "  if (mode == LOAD) {\n    load_all();\n"
NOT_CLOSED = "the lines after the conflict do not close what the sides left open"


@pytest.mark.parametrize("cur, rep, after, reason", [
    (HALF_EXPORTS, "", AFTER, "one side empty"),
    # a side complete on its own: nothing for the frame to close
    (HALF_EXPORTS + "#endif\n", HALF_PLUGINS, AFTER,
     "the current side opens nothing"),
    (HALF_EXPORTS, HALF_PLUGINS + "#endif\n", AFTER,
     "the replayed side opens nothing"),
    # an opener that is content: a brace inside a string literal. The
    # mask removes it, and the side is found to open nothing
    ('  log("{ not a block");\n  a();\n', HALF_PLUGINS, AFTER,
     "the current side opens nothing"),
    (HALF_EXPORTS, '  log("{ not a block");\n  a();\n', AFTER,
     "the replayed side opens nothing"),
    # neither side carries an opener
    ("  a();\n  b();\n", "  c();\n  d();\n", AFTER, "a side opens nothing"),
    # two directives open against one
    (TWO_OPEN, HALF_PLUGINS, AFTER, "the sides leave different amounts open"),
    # a side that closes what was open before the conflict
    ("#endif\n" + HALF_EXPORTS, HALF_PLUGINS, AFTER,
     "the current side closes what it did not open"),
    (HALF_EXPORTS, "#endif\n" + HALF_PLUGINS, AFTER,
     "the replayed side closes what it did not open"),
    # the lines after the conflict do not begin with a closer
    (HALF_EXPORTS, HALF_PLUGINS, ["next();", "#endif"], NOT_CLOSED),
    # a closing run with a statement of its own
    (BRACE_CUR, BRACE_REP, ["    break;", "  }", "next();"], NOT_CLOSED),
    # fewer closers than the sides left open
    (TWO_OPEN, TWO_OPEN.replace("EXPORTS", "PLUGINS"), ["#endif", "next();"],
     NOT_CLOSED),
    # a line that closes more than the sides opened
    (BRACE_CUR, BRACE_REP, ["}}", "next();"],
     "a line after the conflict closes more than the sides left open"),
    # a closer for a kind the sides left closed
    ("#ifdef FEATURE_EXPORTS\n  a();\n", "#ifdef FEATURE_PLUGINS\n  b();\n",
     ["}", "#endif", "next();"],
     "a line after the conflict closes more than the sides left open"),
])
def test_the_shape_is_declined_and_says_which_condition_failed(
        cur, rep, after, reason):
    from capybase.framed_union import framed_shape
    assert framed_shape(_unit(cur, rep, after)) == (None, reason)


def test_nothing_following_the_conflict_is_a_decline():
    from capybase.framed_union import framed_shape, unit_frame
    unit = _unit()
    lines = unit.original_worktree_text.split("\n")
    unit.original_worktree_text = "\n".join(lines[:unit.marker_span[1] + 1])
    assert unit_frame(unit) == []
    assert framed_shape(unit) == (None, "nothing follows the conflict")


def test_a_unit_with_no_marker_block_has_no_frame():
    from capybase.framed_union import framed_shape, unit_frame
    bare = _unit().model_copy(update={"marker_span": None})
    assert unit_frame(bare) == []
    assert framed_shape(bare) == (None, "nothing follows the conflict")


def test_strings_and_comments_are_not_counted():
    """A brace or a directive inside a string literal or a comment is
    content: an opener there does not open, a closer there does not
    close."""
    from capybase.framed_union import framed_shape
    cur = ('  log("if (x) { not code");\n'
           '  /* #ifdef NOT_A_DIRECTIVE */\n'
           '  if (mode == EXPORT) {\n    export_all();\n')
    rep = ('  log("} #endif");\n'
           '  // if (y) {\n'
           '  if (mode == LOAD) {\n    load_all();\n')
    frame, _ = framed_shape(_unit(cur, rep, ["  } // ready", "next();"]))
    assert frame is not None and frame.closers == ("  } // ready",)
    assert framed_shape(
        _unit(HALF_EXPORTS, HALF_PLUGINS, ["// #endif", "next();"]))[0] is None


def test_a_directive_is_one_with_no_language_on_the_unit():
    """The masker's own default is the other comment family and would
    read a directive as a ``#`` comment; the walk masks the C family's
    way whenever the unit names no language."""
    from capybase.framed_union import framed_shape
    for language in (None, "", "c", "cpp"):
        unit = _unit(language=language)
        assert framed_shape(unit)[0].closers == ("#endif",), language


def test_the_elif_arms_of_a_directive_neither_open_nor_close():
    from capybase.framed_union import frame_completes_both
    cur = "#ifdef FEATURE_EXPORTS\n  a();\n#elifdef FEATURE_PLUGINS\n  b();\n"
    rep = "#ifndef NO_PLUGINS\n  c();\n#elifndef NO_EXPORTS\n  d();\n"
    assert frame_completes_both(
        cur, rep, ["#endif", "next();"], path=PATH) is not None


def test_the_shape_is_read_once_and_kept_on_the_unit():
    from capybase.framed_union import framed_shape
    unit = _unit()
    assert framed_shape(unit)[0].closers == ("#endif",)
    assert unit.structural_metadata["_framed_union_shape"] == {
        "closers": ["#endif"], "open": {"directive": 1, "brace": 0}}
    # a different file behind the same unit does not change the answer:
    # the read is kept, not repeated
    unit.original_worktree_text = "x\n"
    assert framed_shape(unit)[0].closers == ("#endif",)
    declined = _unit(after=["next();", "#endif", "}"])
    assert framed_shape(declined) == (None, NOT_CLOSED)
    assert declined.structural_metadata["_framed_union_shape"] == {
        "declined": NOT_CLOSED}


# ---------------------------------------------------------------------------
# the derivation
# ---------------------------------------------------------------------------


def test_the_union_carries_the_closer_between_the_halves():
    from capybase.framed_union import propose_framed_union
    unit = _unit()
    result = propose_framed_union(unit)
    assert result.resolved and result.reason is None
    assert result.closers == ("#endif",)
    assert result.open == {"directive": 1, "brace": 0}
    assert result.text == HALF_EXPORTS + "#endif\n" + HALF_PLUGINS
    spliced = splice_resolution(
        unit.original_worktree_text, unit.marker_span, result.text)
    assert spliced == "\n".join([
        "void options(void) {",
        *file_lines(HALF_EXPORTS), "#endif",
        *file_lines(HALF_PLUGINS),
        *AFTER,
    ]) + "\n"


def test_the_current_half_leads():
    from capybase.framed_union import propose_framed_union
    unit = _unit(cur=HALF_PLUGINS, rep=HALF_EXPORTS)
    assert propose_framed_union(unit).text == (
        HALF_PLUGINS + "#endif\n" + HALF_EXPORTS)


def test_a_windows_line_ending_runs_through_the_whole_union():
    from capybase.framed_union import propose_framed_union
    crlf = "\r\n"
    unit = _unit(cur=HALF_EXPORTS.replace("\n", crlf),
                 rep=HALF_PLUGINS.replace("\n", crlf), after=["#endif", "next();"])
    unit.original_worktree_text = unit.original_worktree_text.replace("\n", crlf)
    result = propose_framed_union(unit)
    assert result.closers == ("#endif",)
    assert result.text.count(crlf) == 9
    assert "\n" not in result.text.replace(crlf, "")


def test_a_side_without_a_terminator_leaves_the_union_without_one():
    from capybase.framed_union import propose_framed_union
    unit = _unit(cur=HALF_EXPORTS.rstrip("\n"), rep=HALF_PLUGINS.rstrip("\n"))
    text = propose_framed_union(unit).text
    assert text.endswith('"0");') and text.count("\n") == 8


TWO_BLOCKS = _whole("EXPORTS") + "\n" + _whole("PLUGINS") + "\n"


@pytest.mark.parametrize("kwargs, reason", [
    (dict(base="#ifdef FEATURE_OLD\n  old();\n#endif\n"),
     "modification conflict (non-empty base)"),
    # two versions of one text: the union would repeat the shared blocks
    (dict(cur=TWO_BLOCKS + HALF_EXPORTS, rep=TWO_BLOCKS + HALF_PLUGINS),
     "replace-shaped sides (near-duplicate versions)"),
    # the base the conflict is read against decides, not the raw one
    (dict(base="#include <stdio.h>\nvoid options(void) {\n",
          metadata={"diff3_refined": {"base": "#ifdef FEATURE_OLD\n  old();\n"}}),
     "modification conflict (non-empty base)"),
])
def test_the_derivation_declines_what_is_not_an_addition_of_two_blocks(
        kwargs, reason):
    from capybase.framed_union import propose_framed_union
    result = propose_framed_union(_unit(**kwargs))
    assert not result.resolved and result.reason == reason


def test_an_addition_by_the_refined_base_is_an_addition():
    """A marker unit's raw base is the whole file; the diff3-refined base
    is the conflict's own."""
    from capybase.framed_union import propose_framed_union
    unit = _unit(base="#include <stdio.h>\nvoid options(void) {\n",
                 metadata={"diff3_refined": {"base": ""}})
    assert propose_framed_union(unit).resolved


def test_a_unit_with_no_marker_block_declines():
    from capybase.framed_union import propose_framed_union
    unit = _unit().model_copy(update={"marker_span": None})
    assert propose_framed_union(unit).reason == "not a marker unit"


# ---------------------------------------------------------------------------
# the seat
# ---------------------------------------------------------------------------


class _Journal:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def emit(self, name, payload, **kw):
        self.events.append((name, dict(payload)))


class _Orch:
    """The minimum the seats touch; the gate is scripted."""

    step = 1

    def __init__(self, *, passing=(), strict=False):
        self.journal = _Journal()
        self.records: list[dict] = []
        self.verifies: list[str] = []
        self.passing = frozenset(passing)
        self.strict = strict
        self._step_file_era = {}
        self.verification = NS(verify=self._verify)

    def _verify(self, unit, cand):
        self.verifies.append(cand.candidate_id)
        return NS(passed=cand.candidate_id in self.passing,
                  hard_failures=["opts.c:14: error: unterminated #else"])

    def _apply_deterministic_closure(self, unit, cand):
        return cand

    def _record_resolution_attempt(self, ou, mechanism="", decision="",
                                   reason="", **kw):
        self.records.append({"mechanism": mechanism, "decision": decision,
                             "reason": reason, "unit": ou.unit})

    def _strictness_blocks_pre_llm(self, unit, cand, validation, name):
        return self.strict


# a decline a seat journals goes through the real method, which writes
# through this stand-in's own record
_Orch._record_decline = Orchestrator._record_decline
# the seat's absence is each test's own to report
if hasattr(Orchestrator, "_try_framed_union"):
    _Orch._try_framed_union = Orchestrator._try_framed_union
_Orch._try_source_candidate_portfolio = (
    Orchestrator._try_source_candidate_portfolio)

FRAMED = "opts.c:2:0:framed_union"


def test_the_seat_hands_the_candidate_to_validation_and_records_the_accept():
    unit = _unit()
    orch = _Orch(passing={FRAMED})
    out = orch._try_framed_union(unit)
    assert out is not None and orch.verifies == [FRAMED]
    cand = out.accepted
    assert cand.provenance == "deterministic_framed_union"
    assert cand.resolved_text == HALF_EXPORTS + "#endif\n" + HALF_PLUGINS
    assert cand.explanation == (
        "framed union (cur 4 lines, 1 closing line(s) lent by the frame, "
        "rep 4 lines)")
    assert orch.records == [{"mechanism": "framed_union", "decision": "accept",
                             "reason": "two halves completed by the lines "
                                       "after the conflict",
                             "unit": unit}]
    assert [p for n, p in orch.journal.events
            if n == "framed_union_resolved"] == [{
                "candidate_id": FRAMED, "closers": ["#endif"],
                "open": {"directive": 1, "brace": 0},
                "cur_lines": 4, "rep_lines": 4, "passed": True}]
    assert [p for n, p in orch.journal.events if n == "candidate_accepted"] == [
        {"candidate_id": FRAMED, "via": "framed_union"}]


def test_a_candidate_the_validation_refuses_is_recorded_as_such():
    unit = _unit()
    orch = _Orch()
    assert orch._try_framed_union(unit) is None
    assert [(r["mechanism"], r["decision"], r["reason"], r["unit"])
            for r in orch.records] == [
        ("framed_union", "skip", "failed validation", unit)]
    assert [p["passed"] for n, p in orch.journal.events
            if n == "framed_union_resolved"] == [False]
    assert not [n for n, _ in orch.journal.events if n == "candidate_accepted"]


def test_a_strictness_decline_is_recorded_and_nothing_is_accepted():
    orch = _Orch(passing={FRAMED}, strict=True)
    assert orch._try_framed_union(_unit()) is None
    assert [(r["decision"], r["reason"]) for r in orch.records] == [
        ("skip", "strictness declined")]
    assert not [n for n, _ in orch.journal.events if n == "candidate_accepted"]


def test_a_decline_names_the_condition_that_failed():
    unit = _unit(after=["next();", "#endif", "}"])
    orch = _Orch(passing={FRAMED})
    assert orch._try_framed_union(unit) is None
    assert orch.verifies == []
    assert [(r["mechanism"], r["decision"], r["reason"]) for r in orch.records] == [
        ("framed_union", "skip", NOT_CLOSED)]


# ---------------------------------------------------------------------------
# the combination search stands its union down
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("use_refined", [True, False])
def test_the_combination_search_declines_two_halves_before_either_mode(use_refined):
    """The union of the halves — the search's proposal in either mode —
    puts the second half inside the first one's open construct."""
    result = resolve_by_combination_search(_unit(), use_refined=use_refined)
    assert not result.resolved and result.fitness == 0.0
    assert result.skip_reason == DECLINED


def test_two_whole_blocks_still_take_their_union():
    """The guard's scope: sides complete on their own borrow nothing."""
    result = resolve_by_combination_search(
        _unit(cur=_whole("EXPORTS"), rep=_whole("PLUGINS")), use_refined=False)
    assert result.resolved and result.text == (
        _whole("EXPORTS").rstrip("\n") + "\n" + _whole("PLUGINS").rstrip("\n"))


def test_a_brace_frame_is_declined_too():
    unit = _unit(cur=BRACE_CUR, rep=BRACE_REP, after=["  }", "  return 0;", "}"])
    assert resolve_by_combination_search(unit).skip_reason == DECLINED


def _refined(unit, monkeypatch, blocks, skeleton, labels=("L0", "L1", "L2")):
    from capybase.sbcr import _refined_block_search
    monkeypatch.setattr(
        "capybase.adapters.git_diff3.merge_file_diff3_with_skeleton",
        lambda *a, **k: (blocks, skeleton, labels))
    return _refined_block_search(
        unit, floor=0.6, max_iterations=2000, stagnation_limit=10,
        max_time=15.0, seed=None)


def _skeleton(ours: list[str], theirs: list[str], after: list[str], labels):
    return "\n".join([
        f"<<<<<<< {labels[0]}", *ours, f"||||||| {labels[1]}", "=======",
        *theirs, f">>>>>>> {labels[2]}", *after, ""]) + "\n"


def test_the_refined_search_declines_a_block_the_skeleton_completes(monkeypatch):
    """A marker block that over-includes shared context keeps the shape
    inside itself: the unit's sides are complete as wholes, and one of
    the diff3 blocks is two halves the skeleton's next lines close."""
    from capybase.adapters.git_diff3 import Diff3Block
    unit = _unit(cur=_whole("EXPORTS"), rep=_whole("PLUGINS"))
    skeleton = _skeleton(file_lines(HALF_EXPORTS), file_lines(HALF_PLUGINS),
                         ["#endif", "next();"], ("L0", "L1", "L2"))
    blocks = [Diff3Block(ours=HALF_EXPORTS, base="", theirs=HALF_PLUGINS)]
    assert _refined(unit, monkeypatch, blocks, skeleton) is None
    # a block the skeleton does not complete is searched as before
    blocks[:] = [Diff3Block(ours=_whole("EXPORTS"), base="",
                            theirs=_whole("PLUGINS"))]
    skeleton = _skeleton(file_lines(_whole("EXPORTS")),
                         file_lines(_whole("PLUGINS")), ["next();"],
                         ("L0", "L1", "L2"))
    filled, _worst = _refined(unit, monkeypatch, blocks, skeleton)
    assert "FEATURE_EXPORTS" in filled and "FEATURE_PLUGINS" in filled


def test_the_skeleton_frames_run_to_the_next_region_and_to_the_end():
    from capybase.sbcr import _skeleton_frames
    labels = ("A", "B", "C")
    skeleton = "\n".join([
        "<<<<<<< A", "x", "||||||| B", "=======", "y", ">>>>>>> C",
        "between", "<<<<<<< A", "z", ">>>>>>> C", "after", "last"]) + "\n"
    assert _skeleton_frames(skeleton, labels) == [
        ["between"], ["after", "last"]]
    assert _skeleton_frames("no region here\n", labels) == []


# ---------------------------------------------------------------------------
# the portfolio stands its compositions down
# ---------------------------------------------------------------------------


def test_the_portfolio_keeps_its_side_takes_and_drops_its_unions():
    """The side-takes are tried first; here both are refused, so the
    portfolio goes on — to the compositions, which the frame's shape
    takes out of its list."""
    orch = _Orch()
    assert orch._try_source_candidate_portfolio(_unit()) is None
    assert orch.verifies == ["opts.c:2:0:current_only", "opts.c:2:0:replayed_only"]
    assert [p for n, p in orch.journal.events
            if n == "source_portfolio_unions_skipped"] == [{
                "unit_id": "opts.c:2:0", "closers": 1,
                "open": {"directive": 1, "brace": 0},
                "reason": "each side is completed by the lines after "
                          "the conflict"}]


def test_two_whole_blocks_keep_the_compositions():
    unit = _unit(cur=_whole("EXPORTS"), rep=_whole("PLUGINS"))
    orch = _Orch()
    orch._try_source_candidate_portfolio(unit)
    assert orch.verifies[:4] == [
        "opts.c:2:0:current_only", "opts.c:2:0:replayed_only",
        "opts.c:2:0:current_then_replayed", "opts.c:2:0:replayed_then_current"]
    assert "opts.c:2:0:git_union" in orch.verifies
    assert not [n for n, _ in orch.journal.events
                if n == "source_portfolio_unions_skipped"]


def test_a_side_the_validation_accepts_is_still_taken():
    orch = _Orch(passing={"opts.c:2:0:current_only"})
    out = orch._try_source_candidate_portfolio(_unit())
    assert out is not None and out.accepted.resolved_text == HALF_EXPORTS
    assert orch.verifies == ["opts.c:2:0:current_only"]


# ---------------------------------------------------------------------------
# the router
# ---------------------------------------------------------------------------


def test_the_features_carry_the_shape():
    assert routing_features(_unit())["frame_completed"] is True
    assert routing_features(
        _unit(after=["next();", "#endif", "}"]))["frame_completed"] is False
    bare = NS(path="f.c", current=NS(text="a\n"), replayed=NS(text="b\n"),
              base=NS(text=""), refined_sides=None)
    assert routing_features(bare)["frame_completed"] is False


def test_the_rule_sends_the_shape_to_the_framed_union_before_the_addition_rule():
    choice, reason = policy_v0_choose(
        {"addition_only": True, "frame_completed": True})
    assert choice == "framed_union"
    assert reason == ("each side of the conflict is completed by the lines "
                      "after it — the union carries those lines between the "
                      "halves")
    assert policy_v0_choose(
        {"addition_only": True, "frame_completed": False})[0] == "combination_search"
    # the earlier rules keep their precedence
    assert policy_v0_choose(
        {"frame_completed": True, "empty_side": True})[0] == "empty_side_fragment"
    assert policy_v0_choose(
        {"frame_completed": True, "changelog_path": True})[0] == "docs_union"
    assert policy_v0_choose(
        {"frame_completed": True, "list_path": True})[0] == "list_union"


def test_the_dispatch_table_hands_out_the_seat_and_the_mechanism_has_no_flag():
    from capybase.config import Config
    orch = NS(config=Config())
    for seat in ("empty_side_fragment", "docs_union", "list_union",
                 "framed_union", "combination_search"):
        setattr(orch, f"_try_{seat}", lambda unit, seat=seat: seat)
    setattr(orch, "_try_source_candidate_portfolio", lambda unit: "portfolio")
    table = Orchestrator.__dict__["_v0_cascade_fn"]
    assert table(orch, "framed_union") is orch._try_framed_union
    # always on: there is nothing to switch off
    assert not hasattr(Config().future, "enable_framed_union")
    assert "enable_framed_union" not in inspect.getsource(orchestrator)
    # the rest of the table stands
    assert table(orch, "list_union") is orch._try_list_union
    assert table(orch, "source_portfolio") is orch._try_source_candidate_portfolio


def test_the_cascade_reaches_the_framed_union_before_the_combination_search():
    source = inspect.getsource(Orchestrator._resolve_unit_core_inner)
    seat = source.index('"framed_union", self._try_framed_union, unit')
    search = source.index(
        '"combination_search", self._try_combination_search, unit')
    fresh_only = source.index(
        '_phase_gate("framed_union", failures, unit)')
    assert fresh_only < seat < search
    # the gate is the fresh-resolve one alone (the cascade's phase
    # gate): no flag follows it
    assert source[fresh_only:].startswith(
        '_phase_gate("framed_union", failures, unit):\n'
        '            early = self._cascade_mechanism(')


# ---------------------------------------------------------------------------
# the registries
# ---------------------------------------------------------------------------


def test_the_provenance_is_registered_and_graded_as_a_policy():
    from capybase.langs import SafetyClass, safety_class_for
    from capybase.provenance import (
        PROVENANCE_LABELS,
        PROVENANCE_VALUES,
        ResolutionProvenance,
    )
    assert "deterministic_framed_union" in PROVENANCE_VALUES
    assert "deterministic_framed_union" in typing.get_args(ResolutionProvenance)
    assert PROVENANCE_LABELS["deterministic_framed_union"]
    assert safety_class_for("deterministic_framed_union") is SafetyClass.POLICY


# ---------------------------------------------------------------------------
# end to end
# ---------------------------------------------------------------------------

HEAD = ('#include <stdio.h>\n\n'
        'static void opt(const char *name, const char *value) {\n'
        '    printf("%s=%s\\n", name, value);\n'
        '}\n\n'
        'void options(void) {\n')
TAIL = '}\n\nint main(void) {\n    options();\n    return 0;\n}\n'


def _block(name: str) -> list[str]:
    return [f"#ifdef FEATURE_{name}", f'  opt("{name.lower()}", "1");', "#else",
            f'  opt("{name.lower()}", "0");', "#endif", ""]


def _program(*blocks: list[str]) -> str:
    return HEAD + "".join("\n".join(b) + "\n" for b in blocks) + TAIL


def _framed_repo(repo: Path) -> None:
    """Two branches each add an option block at one place; each block ends
    with the lines the file already had there."""
    telemetry, cache = _block("TELEMETRY"), _block("CACHE")
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "opts.c").write_text(_program(telemetry, cache))
    (repo / "Makefile").write_text("all: opts\nopts: opts.c\n\tcc -o opts opts.c\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "opts.c").write_text(_program(telemetry, _block("PLUGINS"), cache))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: the plugins option")
    git(repo, "checkout", "-q", "main")
    (repo / "opts.c").write_text(_program(telemetry, _block("EXPORTS"), cache))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: the exports option")
    git(repo, "checkout", "-q", "feat")


class _Model:
    """Stands in for the model: counted; its answer is no resolution."""

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        self.calls += 1
        from capybase.adapters.llm_openai import LLMResponse
        return LLMResponse(text=json.dumps(
            {"resolved_text": "/* the model */\n", "explanation": "m",
             "self_reported_confidence": 0.9}))


def _payloads(events: list, name: str) -> list[dict]:
    return [e["payload"] for e in events if e.get("event_type") == name]


def _drive(repo: Path, *, snapshot: Path | None = None):
    from capybase.candidate_ref import run_candidate_rebase
    from capybase.config import Config
    from capybase.resolution_engine import ResolutionEngine

    cfg = Config()
    if snapshot is not None:
        cfg.policy_v1_snapshot = str(snapshot)
    cfg.model.model = "fake"
    cfg.tests.enable_test_continuity = False
    cfg.tests.required = True
    cfg.tests.pre_continue = "make"
    cfg.tests.final = "make"
    cfg.tests.suite = ("./opts > out.txt && grep -q '^plugins=' out.txt && "
                       "grep -q '^exports=' out.txt && echo both-options-on")
    cfg.tests.suite_ok = "both-options-on"
    model = _Model()
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model, client=model))
    events = [json.loads(ln) for ln in
              (Path(report.state_path).parent / "session" / "journal.jsonl")
              .read_text().splitlines()]
    return model, report, events


def test_the_rebase_of_two_halves_completes_with_no_model_call(
        tmp_path, monkeypatch):
    """Both halves land, each closed: the suite finds both options. The
    union of the halves does not preprocess; a side alone leaves one
    option out. Before the mechanism the search proposed that union, the
    portfolio then took one side, the suite failed, and the rebase
    escalated after the model had been asked."""
    from capybase.candidate_ref import promote_candidate

    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    monkeypatch.delenv("CAPYBASE_REPLAY_PLANNER", raising=False)
    repo = tmp_path / "framed"
    _framed_repo(repo)
    model, report, events = _drive(repo)
    assert model.calls == 0
    assert report.would_succeed, report.summary()
    accepted = [e["payload"] for e in events
                if e.get("event_type") == "candidate_accepted"]
    assert {"candidate_id": "opts.c:1:0:framed_union",
            "via": "framed_union"} in accepted
    assert not [e for e in events
                if e.get("event_type") == "combination_resolved"
                and e["payload"]["passed"]]
    assert not [e for e in events
                if e.get("event_type") == "source_portfolio_accepted"]
    suites = [e["payload"] for e in events
              if e.get("event_type") == "suite_gate"]
    assert suites and suites[-1]["outcome"] == "pass"
    assert promote_candidate(repo, approve=True).promoted
    lines = git(repo, "show", "feat:opts.c").stdout.split("\n")
    # the target's block is the current side of a rebase: it leads, and
    # the shared closer stands between the blocks
    exports = _whole("EXPORTS").split("\n")[:-1]
    plugins = _whole("PLUGINS").split("\n")[:-1]
    at = lines.index(exports[0])
    assert lines[at:at + len(exports) + len(plugins) + 1] == exports + plugins + [""]


def test_the_guards_stand_however_the_mechanism_is_switched():
    """The search and the portfolio decline the shape whether or not
    anything derives the completed union: the union of two halves nests
    one inside the other all the same."""
    unit = _unit()
    assert resolve_by_combination_search(unit).skip_reason == DECLINED
    orch = _Orch()
    assert orch._try_source_candidate_portfolio(unit) is None
    assert "current_then_replayed" not in " ".join(orch.verifies)


def test_with_the_derivation_taken_away_the_model_is_asked_and_the_rebase_does_not_complete(
        tmp_path, monkeypatch):
    """The derivation is what makes the rebase complete. Taken away — the
    test stands the seat down — one side is taken, the suite misses the
    other's option, and the model is asked; the search and the portfolio
    still stand their unions down."""
    from capybase.framed_union import FramedUnionResult
    monkeypatch.setattr("capybase.framed_union.propose_framed_union",
                        lambda unit: FramedUnionResult(None, "taken away"))
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    monkeypatch.delenv("CAPYBASE_REPLAY_PLANNER", raising=False)
    repo = tmp_path / "framed-away"
    _framed_repo(repo)
    model, report, events = _drive(repo)
    assert model.calls > 0
    assert not report.would_succeed
    assert not [e for e in events
                if e.get("event_type") == "framed_union_resolved"]
    assert not [e for e in events
                if e.get("event_type") == "combination_resolved"
                and e["payload"]["passed"]]


def test_the_learned_router_dispatches_the_framed_union_when_it_ranks_first(
        tmp_path, monkeypatch):
    """The learned tier's eligible set carries the mechanism under its own
    name. A snapshot that measured it ranks it by that rate, and the
    tier's one pick resolves the unit — no cascade, no model call. Before,
    the tier could not choose it: it dispatched a specialist, that
    declined, and only the cascade's order reached the seat."""
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    monkeypatch.delenv("CAPYBASE_REPLAY_PLANNER", raising=False)
    repo = tmp_path / "framed-learned"
    _framed_repo(repo)
    snap = tmp_path / "snapshot.json"
    snap.write_text(json.dumps({
        "mechanisms": {
            "empty_side_fragment": {"solve_rate": 0.1, "p90_wall_ms": 1.0,
                                    "n": 5},
            "docs_union": {"solve_rate": 0.2, "p90_wall_ms": 1.0, "n": 5},
            "list_union": {"solve_rate": 0.2, "p90_wall_ms": 1.0, "n": 5},
            "source_candidate_portfolio": {"solve_rate": 0.8,
                                           "p90_wall_ms": 1.0, "n": 5},
            "framed_union": {"solve_rate": 1.0, "p90_wall_ms": 0.5, "n": 4,
                             "contexts": {"c": {"solve_rate": 1.0}}},
        },
        "global": {"solve_rate": 0.5, "p90_wall_ms": 1.0}}))
    model, report, events = _drive(repo, snapshot=snap)
    assert model.calls == 0
    assert report.would_succeed, report.summary()
    loaded = [e["payload"] for e in events
              if e.get("event_type") == "policy_v1_load"]
    assert loaded and loaded[0]["loaded"] is True, loaded
    dispatches = [e["payload"] for e in events
                  if e.get("event_type") == "routing_dispatch"]
    assert [(d["tier"], d["choice"]) for d in dispatches] == [
        ("learned", "framed_union")], dispatches
    assert dispatches[0]["order"][0] == "framed_union"
    assert dispatches[0]["reason"] == "solve_rate=1.000 n=4"
    shadows = [e["payload"]["eligible"] for e in events
               if e.get("event_type") == "routing_v1_shadow"]
    assert shadows and all("framed_union" in s for s in shadows), shadows[:2]
    # the seat's own record: accepted at its first attempt
    assert _payloads(events, "framed_union_resolved")[0]["passed"]
