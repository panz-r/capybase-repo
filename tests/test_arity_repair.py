"""A call whose argument count a compiler diagnostic names, repaired surgically
(arity_repair.py).

php-history-0028: a merge left one auto-merged call carrying the rebased
branch's three arguments while upstream had changed the function to four.
The build named the function and both counts exactly; the context merge
would have had the model re-type the whole 99-line window to change one
line, and it kept the broken call. The rung asks for ONLY the broken
statement, splices it by line range, and lets the whole-file gate judge.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

from capybase.adapters.llm_openai import LLMResponse
from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
from capybase.arity_repair import (
    APPLIED,
    DECLINED,
    PROVENANCE,
    arity_diagnostic,
    broken_call,
    parse_replacement,
    surgical_prompt,
    try_arity_repair,
)

PATH = "ext/f.c"
DEF = (
    "static struct prop *resolve_prop(\n"
    "\t\tstruct prop *p, const char *name, int scope, const obj *o) {\n"
    "\treturn p;\n"
    "}\n")
GOOD_CALLER = (
    "void first(void) {\n"
    "\tconst struct prop *p = resolve_prop(ref->prop,\n"
    "\t\t\tref->name, ce, Z_OBJ_P(object));\n"
    "}\n")
PAD = "".join(f"int pad_{i} = {i};\n" for i in range(20))
BROKEN = (
    "void second(void) {\n"
    "\tconst struct prop *p = resolve_prop(ref,\n"
    "\t\t\tce, object);\n"
    "\tif (!p) return;\n"
    "}\n")
BUFFER = DEF + GOOD_CALLER + PAD + BROKEN
MSG = ("ext/f.c:30:14: error: too few arguments to function "
       "'resolve_prop'; expected 4, have 3")
FAILURES = [NS(message=MSG)]


class _Journal:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def emit(self, name, payload, **kw):
        self.events.append((name, dict(payload)))


class _Engine:
    def __init__(self, replies: list[str], finishes: list[str] | None = None,
                 window: int = 8192) -> None:
        self.config = NS(context_window=window, max_tokens=2048)
        self.replies = list(replies)
        self.finishes = list(finishes or ["stop"] * len(replies))
        self.asks: list[str] = []

    def raw_complete(self, prompt, *, json_mode=False, max_tokens=None):
        self.asks.append(prompt)
        return LLMResponse(text=self.replies.pop(0) if self.replies else "",
                           finish_reason=self.finishes.pop(0) if self.finishes else "stop")


def _orch(tmp_path: Path, engine, *, verify=(), on_disk: str = ""):
    orch = NS(step=1, journal=_Journal(), git=NS(repo=str(tmp_path)),
              resolution_engine=engine,
              verification=NS(verify_file=lambda *a, **k: NS(
                  passed=(verify or [True]).pop(0) if verify else True,
                  hard_failures=[])))
    (tmp_path / PATH).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / PATH).write_text(on_disk or BUFFER)
    return orch


def _unit() -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path=PATH, language="c",
        conflict_type="UU", unit_id="ext/f.c:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="int x;\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="int y;\n"),
        original_worktree_text="int x;\n", marker_span=(0, 0), structural_metadata={})


def _events(orch, name):
    return [p for n, p in orch.journal.events if n == name]


def _reply(statement: str) -> str:
    return json.dumps({"replacement": statement})


# ---------------------------------------------------------------------------
# the pure derivations
# ---------------------------------------------------------------------------


def test_the_diagnostic_names_function_and_both_counts_in_each_wording():
    gcc = arity_diagnostic([NS(message=MSG)])
    assert gcc[:3] == ("resolve_prop", 4, 3)
    # rustc's wording: the headline has no function name; the snippet's
    # last line quotes it, and that is where the rung reads it
    assert arity_diagnostic([NS(
        message="error[E0061]: this function takes 2 arguments but 3 "
                "arguments were supplied")]) is None
    rust = arity_diagnostic([NS(
        message="error[E0061]: this function takes 2 arguments but 3 "
                "arguments were supplied\n--> f.rs:9:5\n   |\n9 |     'lookup' "
                "takes 2 arguments but 3 arguments were supplied")])
    assert rust[:3] == ("lookup", 2, 3)
    # a non-arity failure, or equal counts, derive nothing
    assert arity_diagnostic([NS(message="f.c:1:1: error: 'x' undeclared")]) is None
    assert arity_diagnostic([NS(message=MSG.replace("have 3", "have 4"))]) is None
    assert arity_diagnostic([]) is None
    # php-history-0028 after c3300c158: gcc emits incompatible-pointer-types
    # as real_errors[0] and 'too few arguments' as real_errors[1] inside
    # detail["all_real_errors"] — arity_diagnostic finds it there.
    first_err = ("ext/f.c:30:55: error: passing argument 1 of 'resolve_prop' "
                 "from incompatible pointer type [-Wincompatible-pointer-types]")
    got = arity_diagnostic([NS(
        message=first_err,
        detail={"source": "whole_file_build",
                "all_real_errors": [first_err, MSG]})])
    assert got[:3] == ("resolve_prop", 4, 3) and got[3] == MSG


def test_diag_line_reads_the_arrow_line_the_arity_wording_travels_with():
    """rustc carries the location after an arrow (``--> path:line:col``),
    not gcc's ``file:line:col: error:`` prefix. The arity wording the rung
    parses is rustc's too, so on exactly that wording the derived line
    must come from the arrow form — or the composed-range ownership
    decline and the near-line call filter run blind while the rung is
    live."""
    from capybase.arity_repair import _diag_line
    rust = ("error[E0061]: this function takes 2 arguments but 3 arguments "
            "were supplied\n--> src/main.rs:42:15\n")
    assert _diag_line(rust) == 42
    # gcc's shape still reads; a message with no position stays None
    assert _diag_line(MSG) == 30
    assert _diag_line("error: cc failed with no position") is None


def test_the_broken_call_is_the_one_with_the_diagnostic_count():
    call = broken_call(BUFFER, "resolve_prop", 4, 3, 30)
    assert call["first"] == 29 and call["last"] == 30
    assert call["statement"] == (
        "\tconst struct prop *p = resolve_prop(ref,\n\t\t\tce, object);")
    # nothing in the buffer carries the supplied count: nothing derived
    assert broken_call(BUFFER, "resolve_prop", 4, 9, 30) is None


def test_several_candidates_need_the_diagnostic_line():
    two = BUFFER + BROKEN.replace("second", "third")
    # the diagnostic line disambiguates
    call = broken_call(two, "resolve_prop", 4, 3, 30)
    assert call["first"] == 29 and "ref,\n" in call["statement"]
    # without a line, two different statements: the rung never guesses
    assert broken_call(two, "resolve_prop", 4, 3, None) is None


def test_the_prompt_shows_definition_sibling_and_only_the_statement():
    lines = BUFFER.split("\n")
    call = broken_call(BUFFER, "resolve_prop", 4, 3, 30)
    from capybase.arity_repair import _definition_block, _sibling_call
    d = _definition_block(lines, "resolve_prop")
    s = _sibling_call(lines, "resolve_prop", 4, (call["first"], call["last"]))
    # the sibling is the 4-argument CALLER, never the definition's own head
    assert d[1] == 0 and s[1] == 5
    assert "Z_OBJ_P(object)" in s[0] and "static" not in s[0]
    p = surgical_prompt(PATH, "c", lines, call, d[0], d[1], s[0], s[1], MSG)
    assert MSG in p and "static struct prop *resolve_prop(" in p
    assert "expected 4, have 3" in p
    assert "An existing call with the right number of arguments (line 6)" in p
    assert 'Respond with ONLY a JSON object: {"replacement":' in p
    assert "int pad_" in p            # bounded context, not the whole file
    assert "void second(void) {" in p


def test_parse_replacement_declines_the_unusable():
    ok = _reply("x = f(a, b, c, d);")
    assert parse_replacement(ok) == "x = f(a, b, c, d);"
    assert parse_replacement("not json") is None
    assert parse_replacement(json.dumps({"replacement": "   "})) is None
    assert parse_replacement(json.dumps({"other": "x = 1;"})) is None
    assert parse_replacement(json.dumps({"replacement": "x = f(a,\n<<<<<<< A\n)"})) is None
    # the model summarising instead of writing
    assert parse_replacement(json.dumps({"replacement": "...\n"})) is None


def test_parse_replacement_declines_the_diff3_base_marker():
    """The marker refusal reads the canonical marker test: a diff3
    base-marker line (|||||||) echoed into the replacement is conflict
    scaffolding and declines, like the other three prefixes do."""
    assert parse_replacement(json.dumps(
        {"replacement": "a();\n||||||| merged common ancestors\nb();"}
    )) is None
    # a pure-'=' underline is content, not scaffolding — it survives
    assert parse_replacement(json.dumps(
        {"replacement": "title\n========\nbody;"}
    )) == "title\n========\nbody;"


def test_repair_lines_keeps_indentation_and_terminator():
    from capybase.arity_repair import _repair_lines
    lines = BUFFER.split("\n")
    call = broken_call(BUFFER, "resolve_prop", 4, 3, 30)
    out = _repair_lines(call, "const struct prop *p = resolve_prop(ref->prop, ref->name,\n\t\t\tce, object)", lines)
    assert out[0].startswith("\tconst struct prop *p =")
    assert out[-1].endswith(";") and out[-1] == "\t\t\tce, object);"


# ---------------------------------------------------------------------------
# the rung (every gate scripted)
# ---------------------------------------------------------------------------


def test_nothing_fires_without_an_arity_diagnostic(tmp_path):
    orch = _orch(tmp_path, _Engine([]))
    out = try_arity_repair(orch, PATH, "c", "int x;\n", [_unit()], [],
                           BUFFER, NS(hard_failures=[NS(message="boom")]), [])
    assert out is None and orch.resolution_engine.asks == []
    ev, = _events(orch, DECLINED)
    assert ev["stage"] == "entry" and ev["reason"] == "no_arity_diagnostic"


def test_a_failure_inside_a_unit_is_left_to_that_unit(tmp_path):
    orch = _orch(tmp_path, _Engine([]))
    # the diagnostic's line (30) sits inside a unit's composed range
    out = try_arity_repair(orch, PATH, "c", "int x;\n", [_unit()], [],
                           BUFFER, NS(hard_failures=FAILURES), [(28, 32)])
    assert out is None
    ev, = _events(orch, DECLINED)
    assert ev["reason"] == "failure_inside_unit" and ev["line"] == 30


def test_the_corrected_call_lands_as_a_whole_file_unit(tmp_path):
    fixed = _reply("const struct prop *p = resolve_prop(ref->prop, ref->name,\n\t\t\tce, object);")
    orch = _orch(tmp_path, _Engine([fixed]))
    seen: list[str] = []
    def _gate(*a, **k):
        seen.append(k.get("whole_text", ""))
        return NS(passed=True, hard_failures=[])
    orch.verification = NS(verify_file=_gate)
    out = try_arity_repair(orch, PATH, "c", "int x;\n", [_unit()], [],
                           BUFFER, NS(hard_failures=FAILURES), [])
    assert out is not None
    landed, merged = out
    ((unit, cand),) = landed
    assert unit.unit_kind == "whole_file" and unit.marker_span is None
    assert cand.provenance == PROVENANCE and cand.prompt_version == "arity_repair_v1"
    assert "resolve_prop(ref->prop, ref->name," in merged
    assert "resolve_prop(ref,\n" not in merged
    # everything but the statement is byte-identical
    assert merged.startswith(BUFFER[:BUFFER.index("\tconst struct prop *p = resolve_prop(ref,")])
    assert merged.endswith("\tif (!p) return;\n}\n")
    (gate_text,) = seen
    assert gate_text == merged
    # the worktree was restored: the caller writes and stages the landing
    assert (tmp_path / PATH).read_text() == BUFFER
    ev, = _events(orch, APPLIED)
    assert ev["function"] == "resolve_prop" and ev["line"] == 30 and ev["asks"] == 1


def test_an_empty_draw_is_reasked_once_then_lands(tmp_path):
    fixed = _reply("const struct prop *p = resolve_prop(ref->prop, ref->name,\n\t\t\tce, object);")
    engine = _Engine(["", fixed], finishes=["length", "stop"])
    orch = _orch(tmp_path, engine)
    out = try_arity_repair(orch, PATH, "c", "int x;\n", [_unit()], [],
                           BUFFER, NS(hard_failures=FAILURES), [])
    assert out is not None and len(engine.asks) == 2
    assert _events(orch, APPLIED)[0]["asks"] == 2


def test_two_empty_draws_decline_by_name(tmp_path):
    engine = _Engine(["", ""], finishes=["length", "length"])
    orch = _orch(tmp_path, engine)
    out = try_arity_repair(orch, PATH, "c", "int x;\n", [_unit()], [],
                           BUFFER, NS(hard_failures=FAILURES), [])
    assert out is None and len(engine.asks) == 2
    ev, = _events(orch, DECLINED)
    assert ev["stage"] == "reply" and ev["reason"] == "reply_truncated"
    assert ev["asks"] == 2


def test_a_failed_gate_restores_the_bytes_and_declines_with_the_replacement(tmp_path):
    fixed = _reply("const struct prop *p = resolve_prop(ref->prop, ref->name,\n\t\t\tce, bogus);")
    orch = _orch(tmp_path, _Engine([fixed]), verify=[False])
    orch.verification = NS(verify_file=lambda *a, **k: NS(
        passed=False, hard_failures=["f.c:30: error: 'bogus' undeclared"]))
    out = try_arity_repair(orch, PATH, "c", "int x;\n", [_unit()], [],
                           BUFFER, NS(hard_failures=FAILURES), [])
    assert out is None
    assert (tmp_path / PATH).read_text() == BUFFER
    ev, = _events(orch, DECLINED)
    assert ev["stage"] == "verify" and "bogus" in ev["replacement"]
    assert _events(orch, APPLIED) == []


def test_a_decline_removes_the_candidate_when_the_file_was_absent(tmp_path):
    """An absent worktree file is one snapshot case: the gate's candidate
    is written for the gate and leaves with the decline. It used to stay
    on disk against the rung's own restore."""
    fixed = _reply("const struct prop *p = resolve_prop(ref->prop, ref->name,\n\t\t\tce, bogus);")
    orch = _orch(tmp_path, _Engine([fixed]), verify=[False])
    orch.verification = NS(verify_file=lambda *a, **k: NS(
        passed=False, hard_failures=["f.c:30: error: 'bogus' undeclared"]))
    (tmp_path / PATH).unlink()
    out = try_arity_repair(orch, PATH, "c", "int x;\n", [_unit()], [],
                           BUFFER, NS(hard_failures=FAILURES), [])
    assert out is None
    assert not (tmp_path / PATH).exists()
    ev, = _events(orch, DECLINED)
    assert ev["stage"] == "verify"


def test_an_unreadable_file_declines_the_rung_before_any_candidate(tmp_path):
    """Only an absent file is a case the rung can restore from. Any other
    read error declines it: a candidate would go through the gate on a
    file nothing could put back."""
    fixed = _reply("const struct prop *p = resolve_prop(ref->prop, ref->name,\n\t\t\tce, bogus);")
    engine = _Engine([fixed])
    orch = _orch(tmp_path, engine)
    (tmp_path / PATH).unlink()
    (tmp_path / PATH).mkdir()                    # a directory cannot be read
    out = try_arity_repair(orch, PATH, "c", "int x;\n", [_unit()], [],
                           BUFFER, NS(hard_failures=FAILURES), [])
    assert out is None
    ev, = _events(orch, DECLINED)
    assert ev["stage"] == "error"
    assert ev["reason"].startswith("IsADirectoryError")
    assert (tmp_path / PATH).is_dir()


def test_a_no_op_reply_is_never_a_landing(tmp_path):
    same = _reply("const struct prop *p = resolve_prop(ref,\n\t\t\tce, object);")
    orch = _orch(tmp_path, _Engine([same]))
    out = try_arity_repair(orch, PATH, "c", "int x;\n", [_unit()], [],
                           BUFFER, NS(hard_failures=FAILURES), [])
    assert out is None
    ev, = _events(orch, DECLINED)
    assert ev["stage"] == "splice" and ev["reason"] == "no_op_replacement"


def test_a_prompt_that_cannot_fit_declines_before_any_call(tmp_path):
    fixed = _reply("x = resolve_prop(a, b, c, d);")
    engine = _Engine([fixed], window=700)
    orch = _orch(tmp_path, engine)
    out = try_arity_repair(orch, PATH, "c", "int x;\n", [_unit()], [],
                           BUFFER, NS(hard_failures=FAILURES), [])
    assert out is None and engine.asks == []
    ev, = _events(orch, DECLINED)
    assert ev["stage"] == "prompt" and ev["reason"] == "prompt_over_window"


def test_verify_failure_retries_once_with_compiler_feedback_and_lands(tmp_path):
    """When attempt 1 gets 3/4 args right and fails verify_file (e.g.
    php-history-0028 passing intern instead of intern->ce), arity_repair
    gives the model one bounded compiler-feedback turn and lands if it
    passes."""
    attempt1 = _reply(
        "const struct prop *p = resolve_prop(ref->prop, ref->name,\n\t\t\tintern, Z_OBJ_P(object));")
    attempt2 = _reply(
        "const struct prop *p = resolve_prop(ref->prop, ref->name,\n\t\t\tintern->ce, Z_OBJ_P(object));")
    engine = _Engine([attempt1, attempt2])
    orch = _orch(tmp_path, engine)
    checks = iter([
        NS(passed=False, resolved_text=None, hard_failures=[
            NS(message="ext/f.c:31: error: arg 3 incompatible type",
               detail={"all_real_errors": [
                   "ext/f.c:31: error: arg 3 incompatible type",
                   "ext/f.c:31: error: expected int, got ptr",
               ]})
        ]),
        NS(passed=True, resolved_text=None, hard_failures=[]),
    ])
    orch.verification = NS(verify_file=lambda *a, **k: next(checks))
    out = try_arity_repair(orch, PATH, "c", "int x;\n", [_unit()], [],
                           BUFFER, NS(hard_failures=FAILURES), [])
    assert out is not None
    (_units, merged) = out
    assert "intern->ce" in merged
    assert len(engine.asks) == 2
    assert "arg 3 incompatible type" in engine.asks[1]
    assert "expected int, got ptr" in engine.asks[1]
    ev, = _events(orch, APPLIED)
    assert ev["asks"] == 2 and ev["retried"] is True


def test_verify_retry_declines_cleanly_when_second_attempt_also_fails(tmp_path):
    attempt1 = _reply(
        "const struct prop *p = resolve_prop(ref->prop, ref->name,\n\t\t\tbad1, Z_OBJ_P(object));")
    attempt2 = _reply(
        "const struct prop *p = resolve_prop(ref->prop, ref->name,\n\t\t\tbad2, Z_OBJ_P(object));")
    engine = _Engine([attempt1, attempt2])
    orch = _orch(tmp_path, engine)
    orch.verification = NS(verify_file=lambda *a, **k: NS(
        passed=False, resolved_text=None,
        hard_failures=[NS(message="ext/f.c:31: error: still bad")]))
    out = try_arity_repair(orch, PATH, "c", "int x;\n", [_unit()], [],
                           BUFFER, NS(hard_failures=FAILURES), [])
    assert out is None
    assert (tmp_path / PATH).read_text() == BUFFER
    assert len(engine.asks) == 2
    ev, = _events(orch, DECLINED)
    assert ev["stage"] == "verify" and ev["retried"] is True and "bad2" in ev["replacement"]


def test_arity_repair_uses_model_max_tokens_and_logs_retry_finish(tmp_path):
    """Both attempt 1 and the compiler-feedback retry pass the configured
    model max_tokens (clamped by window - prompt_tok) rather than a
    hardcoded 1024 cap, and a truncated retry records retry_finish."""
    attempt1 = _reply(
        "const struct prop *p = resolve_prop(ref->prop, ref->name,\n\t\t\tbad1, Z_OBJ_P(object));")
    seen_max: list[int | None] = []
    engine = _Engine([attempt1, ""], finishes=["stop", "length"], window=8192)
    engine.config.max_tokens = 4096
    orig_complete = engine.raw_complete

    def _recording_complete(prompt, *, json_mode=False, max_tokens=None):
        seen_max.append(max_tokens)
        return orig_complete(prompt, json_mode=json_mode, max_tokens=max_tokens)

    engine.raw_complete = _recording_complete
    orch = _orch(tmp_path, engine)
    orch.verification = NS(verify_file=lambda *a, **k: NS(
        passed=False, resolved_text=None,
        hard_failures=[NS(message="ext/f.c:31: error: still bad")]))
    out = try_arity_repair(orch, PATH, "c", "int x;\n", [_unit()], [],
                           BUFFER, NS(hard_failures=FAILURES), [])
    assert out is None
    assert seen_max == [4096, 4096]
    ev, = _events(orch, DECLINED)
    assert ev["retried"] is False and ev["retry_finish"] == "length"


def test_definition_block_ignores_bare_calls_and_handles_multiline_head():
    from capybase.arity_repair import _definition_block, _sibling_call

    only_calls = [
        "void f(void) {",
        "    helper(1, 2);",
        "    helper(1, 2, 3);",
        "}",
    ]
    assert _definition_block(only_calls, "helper") is None
    sib = _sibling_call(only_calls, "helper", 3, (1, 1))
    assert sib is not None and "helper(1, 2, 3)" in sib[0]

    multiline_def = [
        "static int",
        "helper(int a, int b, int c) {",
        "    return a + b + c;",
        "}",
    ]
    got = _definition_block(multiline_def, "helper")
    assert got is not None and got[1] == 1 and "static int" in got[0]


def test_statement_extent_stops_at_block_open_and_preserves_non_semicolon_end():
    from capybase.arity_repair import _repair_lines, _statement_extent

    lines = [
        "void f(void) {",
        "    if (foo(1) == 2) {",
        "        bar();",
        "    }",
        "}",
    ]
    assert _statement_extent(lines, 1) == (1, 1)
    call = {"first": 1, "last": 1}
    assert _repair_lines(call, "if (foo(1, 0) == 2) {", lines) == [
        "    if (foo(1, 0) == 2) {"
    ]


# ---------------------------------------------------------------------------
# the orchestrator door: the carried wall deadline gates the model legs
# ---------------------------------------------------------------------------


def test_the_door_declines_past_the_wall_deadline_before_the_rung(monkeypatch):
    """The exhaustion-tail door refuses to open past the carried wall
    deadline: the rung (whose prompt/reply legs call the model) is never
    entered, and the decline is journaled under the rung's own event."""
    import capybase.orchestrator as om
    import capybase.arity_repair as ar

    asked: list = []
    monkeypatch.setattr(ar, "try_arity_repair",
                        lambda *a, **k: asked.append(1) or None)
    orch = NS(step=1, journal=_Journal(), _wall_active_now=lambda: 100.0)
    om.Orchestrator._try_arity_repair(
        orch, PATH, "c", BUFFER, [_unit()], [], BUFFER, None, None,
        wall_deadline=50.0)
    assert asked == []
    ev = _events(orch, DECLINED)
    assert ev and ev[0]["reason"] == "wall_deadline_exhausted"
    assert ev[0]["stage"] == "entry"


def test_the_door_still_opens_when_the_wall_is_live(monkeypatch):
    """A live deadline never blocks the door: the rung is entered (the
    deadline must gate, not disable)."""
    import capybase.orchestrator as om
    import capybase.arity_repair as ar

    asked: list = []
    monkeypatch.setattr(ar, "try_arity_repair",
                        lambda *a, **k: asked.append(1) or None)
    orch = NS(step=1, journal=_Journal(), _wall_active_now=lambda: 10.0)
    om.Orchestrator._try_arity_repair(
        orch, PATH, "c", BUFFER, [_unit()], [], BUFFER, None, None,
        wall_deadline=50.0)
    assert asked == [1]
    assert _events(orch, DECLINED) == []


def test_statement_extent_counts_parens_on_masked_lines():
    """A comment's stray ``)`` inside the call's span must not cut the
    statement's extent short (the splice would land in the wrong range):
    the scan counts on the masked lines, never on the raw ones."""
    from capybase.arity_repair import _statement_extent
    py = [
        "def f():",
        "    g(a,",
        "    # a stray ); in a comment",
        "       b)",
    ]
    assert _statement_extent(py, 1) == (1, 3)
    cpp = [
        "void f(void) {",
        "    g(a,",
        "    // a stray ); in a comment",
        "       b);",
        "}",
    ]
    assert _statement_extent(cpp, 1, "cpp") == (1, 3)


def test_definition_and_sibling_scans_count_on_masked_lines():
    """The definition-head and sibling-call scans count the same way: a
    comment's ``)`` must not close a parameter list that is still open,
    and a comment's ``{`` must not stop the statement's extension before
    its terminator."""
    from capybase.arity_repair import _definition_block, _sibling_call
    defn = [
        "static int",
        "helper(int a,",
        "       // the ) closes here, they said",
        "       int b) {",
        "    return a + b;",
        "}",
    ]
    got = _definition_block(defn, "helper", "cpp")
    assert got is not None and "int b) {" in got[0]
    calls = [
        "void f(void) {",
        "    helper(1,",
        "        2, 3)",
        "    // a brace opens here {",
        "    int x = 4;",
        "}",
    ]
    sib = _sibling_call(calls, "helper", 3, (-1, -1), "cpp")
    assert sib is not None and "int x = 4;" in sib[0]
