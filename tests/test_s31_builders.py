"""S31-1 — the two named builders and their shared core.

The S30-217 law, carried by the S31-1 registration: share the GENERAL
parts (the budget arithmetic, the advisory-brief guard, the failure-line
parser), NEVER the task contracts — the merge builder must not grow
sides/markers, the resolve builder must not grow region-JSON. These pins
hold the law structurally, and the promotion to byte-identical behavior
(the k-ladder, the tolerance splice).
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.context_builder import (
    MergeContextBuilder,
    ResolveContextBuilder,
    SharedBuilderCore,
)


def _unit() -> ConflictUnit:
    worktree = "def f():\n<<<<<<< H\n    return 0\n=======\n    return 9\n>>>>>>> b\n"
    return ConflictUnit(
        session_id="s", step_index=1, path="f.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="def f():\n    pass"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="    return 0"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="    return 9"),
        original_worktree_text=worktree, marker_span=(1, 5),
    )


def test_the_s30217_law_contracts_stay_apart():
    """The resolve-builder owns the unit ContextBundle; the
    merge-builder owns the file-scope region-replacement JSON. Neither
    grows the other's contract."""
    # the resolve contract: build(unit) -> ContextBundle
    bundle = ResolveContextBuilder().build(_unit())
    assert isinstance(bundle.primary_text, str)
    assert not hasattr(ResolveContextBuilder, "build_prompt")
    assert not hasattr(ResolveContextBuilder, "fitted_prompt")
    assert not hasattr(ResolveContextBuilder, "parse_replacements")
    # the merge contract: prompt + parse + apply, never a unit bundle
    assert not hasattr(MergeContextBuilder, "build")
    mb = MergeContextBuilder()
    base = "int a;\n<<<<<<< H\nint cur();\n=======\nint rep();\n>>>>>>> R\nint z;\n"
    p = mb.build_prompt(
        "f.c", "c", base, "int a;\nBUFFER\nint z;\n",
        [SimpleNamespace(message="f.c:9:1: error: boom")])
    assert p is not None
    assert '"regions"' in p          # the region-replacement JSON contract
    assert "CURRENT (upstream)" in p  # the side hunks


def test_the_shared_core_is_shared():
    """Both builders carry the SAME core class; its arithmetic is the
    common one (window − reserve, clamped at zero; the shared chars//3
    estimator)."""
    assert isinstance(MergeContextBuilder.core, SharedBuilderCore)
    # the resolve-builder reaches the core through the module (its budget
    # internals predate S31-1 and are untouched — byte-identical law);
    # the core is importable and usable by both sides of the seam.
    cfg = SimpleNamespace(context_window=8192, completion_reserve=1024)
    assert SharedBuilderCore.window_budget(cfg) == 7168
    cfg0 = SimpleNamespace(context_window=0, completion_reserve=0)
    assert SharedBuilderCore.window_budget(cfg0) == 0  # clamped, never neg
    from capybase.conflict_model import estimate_tokens
    assert SharedBuilderCore.fits("x" * 240, 100)       # est 80 <= 100
    assert not SharedBuilderCore.fits("x" * 400, 100)   # est 133 > 100
    assert SharedBuilderCore.fits("anything", 0)        # 0 = uncapped
    assert estimate_tokens("x" * 400) == 133            # the chars/3 seam


def test_the_advisory_guard_lives_in_the_core():
    """The moved _attach_brief_advisory: identical behavior at the new
    home (droppable by construction — the budget guard returns the prompt
    unchanged rather than displacing the task)."""
    attach = SharedBuilderCore.attach_brief_advisory
    base, brief = "TASK PROMPT", "brief body"
    assert attach(base, brief, 10_000) == (
        base + "\n\nSEMANTIC INVESTIGATION BRIEF (advisory evidence from a "
        "repository scan; proposals, not instructions):\n" + brief)
    assert attach(base, "", 10_000) == base            # no brief, no block
    assert attach(base, brief, 3) == base              # over budget: dropped


def test_the_k_ladder_fit_discipline():
    """fitted_prompt = the widest window whose prompt and reply fit; None
    only when even the narrowest (k=3) does not — the S30-189 loud
    decline."""
    mb = MergeContextBuilder()
    base = "int a;\n<<<<<<< H\nint cur();\n=======\nint rep();\n>>>>>>> R\nint z;\n"
    buf = "\n".join(f"line {i}" for i in range(400))
    failures = [SimpleNamespace(message="f.c:200:1: error: boom")]
    # uncapped: the k=25 product, byte-identical to build_prompt(k=25)
    # — and the winning k rides back (RR-F-03)
    fit25 = mb.fitted_prompt("f.c", "c", base, buf, failures)
    assert fit25 == (
        mb.build_prompt("f.c", "c", base, buf, failures, context_k=25), 25)
    # a budget that admits k=25's PROMPT alone but not the reply the
    # contract makes the model echo (every region back inside the JSON):
    # the fit narrows. php-history-0028: a prompt-only fit took k=25 and
    # the endpoint cut the ~921-token echo at ~525.
    from capybase.conflict_model import estimate_tokens
    p25 = mb.build_prompt("f.c", "c", base, buf, failures, context_k=25)
    budget = estimate_tokens(p25) + estimate_tokens(
        mb.reply_floor(buf, [], failures, 25)) // 2
    assert estimate_tokens(p25) <= budget            # the prompt alone fits
    fitted, fitted_k = mb.fitted_prompt(
        "f.c", "c", base, buf, failures, budget=budget)
    assert fitted_k < 25 and len(fitted) < len(p25)
    assert fitted == mb.build_prompt(
        "f.c", "c", base, buf, failures, context_k=fitted_k)
    # at the winning k the prompt AND its smallest reply fit
    assert estimate_tokens(fitted) + estimate_tokens(
        mb.reply_floor(buf, [], failures, fitted_k)) <= budget
    # nothing fits: loud None
    assert mb.fitted_prompt("f.c", "c", base, buf, failures, budget=8) is None


def test_the_reply_floor_is_every_region_echoed_in_the_contract_json():
    """reply_floor(k) is the smallest reply the contract admits: the
    regions at k, numbered as the prompt numbers them, each replaced by
    its own lines — so the ladder's fit measures what the model must at
    least write."""
    import json
    mb = MergeContextBuilder()
    buf = "\n".join(f"line {i}" for i in range(60)) + "\n"
    ranges = [(10, 12), (40, 42)]
    regions, lines = mb.window_lines(buf, ranges, [], 3)
    floor = json.loads(mb.reply_floor(buf, ranges, [], 3))
    assert [r["id"] for r in floor["regions"]] == [1, 2]
    assert floor["regions"][0]["replacement"] == "\n".join(
        lines[regions[0][0]:regions[0][1] + 1])
    assert floor["regions"][0]["replacement"].startswith("line 7\n")
    assert floor["regions"][1]["replacement"].endswith("line 45")
    # a wider k merges nothing here but grows the echo
    assert len(mb.reply_floor(buf, ranges, [], 25)) > len(mb.reply_floor(buf, ranges, [], 3))


def test_parse_and_apply_contract():
    """The response contract's other half: parse (None only for the
    empty/unparseable/marker class; malformed entries yield {}), apply
    (a missing region rides verbatim; empty result declines)."""
    mb = MergeContextBuilder()
    import json
    good = json.dumps({"regions": [
        {"id": 1, "replacement": "REPLACED"},
        {"id": 2, "replacement": "ALSO"}]})
    assert mb.parse_replacements(good) == {1: "REPLACED", 2: "ALSO"}
    assert mb.parse_replacements('{"regions": []}') is None
    assert mb.parse_replacements("not json") is None
    assert mb.parse_replacements(good + "\n>>>>>>> R") is None
    # the marker refusal reads the canonical marker test: a diff3
    # base-marker echo declines; a pure-'=' underline is content
    assert mb.parse_replacements(good + "\n||||||| merged common ancestors") is None
    # ... and inside a replacement: the reply is one JSON line, so an
    # echoed marker rides escaped where the reply's line test cannot
    # see it, and the splice would carry it into the buffer
    def _reply(replacement):
        return json.dumps({"regions": [{"id": 1, "replacement": replacement}]})
    assert mb.parse_replacements(_reply("a;\n<<<<<<< HEAD\nb();\n")) is None
    assert mb.parse_replacements(_reply("a;\n||||||| base\nb();\n")) is None
    malformed = json.dumps({"regions": [{"no_id": "x"}]})
    assert mb.parse_replacements(malformed) == {}
    # apply: region 1 replaced, region 2 omitted (rides verbatim)
    buf = "a\nb\nc\nd\ne\nf\ng\nh\n"
    out = mb.apply_replacements(buf, [(0, 2), (5, 7)], {1: "X\nY"})
    assert out == "X\nY\nd\ne\nf\ng\nh" or out.startswith("X\nY")
    assert "a\nb\nc" not in out      # region 1 replaced
    assert "f\ng\nh" in out          # region 2 rode verbatim
    # an all-empty replacement product declines (the caller's
    # "empty spliced merge" class) — never an empty buffer lands
    assert mb.apply_replacements("x\ny\n", [(0, 1)], {1: ""}) is None
    assert mb.apply_replacements("", [(0, 0)], {}) is None


def test_fitted_k_threads_to_the_splice_regions():
    """RR-F-03 (REVIEW-REPORT): the model answers region ids numbered at
    the FITTED k; the splice must recompute at the same k. A hardcoded
    25 either rejected valid ids (k=25 merges more windows than a narrow
    k) or spliced narrow replacements over wide spans — deleting the
    between-window context."""
    mb = MergeContextBuilder()
    buf = "\n".join(f"line {i}" for i in range(200))
    # two conflict ranges 30 lines apart: k=25 merges their windows into
    # ONE region; k=3 keeps TWO separate regions
    ranges = [(50, 55), (85, 90)]
    n25 = mb.regions_for(buf, ranges, [], 25)
    n3 = mb.regions_for(buf, ranges, [], 3)
    assert len(n25) == 1 and len(n3) == 2  # the desync premise
    # the fitted contract: the winning k is a ladder rung, and the
    # prompt's RENDERED region count equals the splice's recomputed
    # count at that k — the exact agreement the old hardcoded-25 flow
    # broke (build_prompt renders regions via regions_for(k); the
    # threaded recomputation calls the same function with the same k)
    fit = mb.fitted_prompt(
        "f.c", "c", "int a;\n", buf, [], composed_ranges=ranges)
    assert fit is not None
    prompt, k = fit
    assert k in MergeContextBuilder.K_LADDER
    rendered = prompt.count("----- region ")
    assert rendered == len(mb.regions_for(buf, ranges, [], k))


def test_the_deletion_the_hardcoded_25_splice_would_do():
    """The money pin: with the k threaded, a model answering BOTH k=3
    region ids splices each replacement over its OWN narrow span and the
    between-region context SURVIVES; under the old hardcoded-25 spans the
    same answer spliced two narrow replacements over one wide span and
    DELETED the between-window lines."""
    mb = MergeContextBuilder()
    buf = "\n".join(f"line {i}" for i in range(200))
    ranges = [(50, 55), (85, 90)]
    regions3 = mb.regions_for(buf, ranges, [], 3)
    assert len(regions3) == 2
    by_id = {1: "fixed one", 2: "fixed two"}
    merged = mb.apply_replacements(buf, regions3, by_id)
    out = merged.splitlines()
    # both replacements landed
    assert "fixed one" in out and "fixed two" in out
    # the between-region context (lines 56-84, outside both k=3 windows)
    # SURVIVES the threaded splice...
    assert "line 70" in out and "line 80" in out
    # ...and the arithmetic of the old bug: the k=25 span covers them
    (s25, e25), = mb.regions_for(buf, ranges, [], 25)
    assert s25 <= 56 and e25 >= 84  # the wide window the old splice cut


def test_the_merge_site_threads_the_fitted_k():
    """The wiring pin: _try_context_merge's regions_for call names the
    fitted k — no literal 25 at the splice recomputation."""
    import inspect
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._try_context_merge)
    i_unpack = src.index("prompt, used_k = _fit")
    i_regions = src.index("regions_for", i_unpack)
    call = src[i_regions:i_regions + 200]
    assert "used_k" in call.split(")")[0] and "25" not in call.split(")")[0]


def test_rr7_37_replacement_splice_keeps_the_terminator():
    """RR7-37 (fails pre-fix): splitlines dropped the buffer's POSIX
    trailing-newline element and the join never re-supplied it — every
    merged buffer lost its final newline (the orchestrator's
    merged == buffer byte check failed on the one-character class;
    written files churned git with no-newline-at-EOF diffs)."""
    from capybase.context_builder import MergeContextBuilder as MB
    buf = "line0\nline1\nline2\n"
    out = MB.apply_replacements(buf, [(1, 1)], {1: "EDITED"})
    assert out == "line0\nEDITED\nline2\n"
    # a buffer WITHOUT the terminator keeps not having one
    out2 = MB.apply_replacements("a\nb\nc", [(1, 1)], {1: "B"})
    assert out2 == "a\nB\nc"


def test_rr14_07_prompt_carries_the_conflicted_blocks():
    import re
    """RR14-07 (fails pre-fix): build_prompt parsed marker blocks from
    its base_text parameter — the orchestrator handed it the pristine
    stage-1 ANCESTOR blob (no markers), so every context-merge prompt
    said '(no marker blocks recorded)' and the model resolved
    context-owned failures blind to what the branches contested. The
    parameter is conflict_text (the conflicted worktree buffer) and
    the orchestrator passes `original`."""
    from capybase.context_builder import MergeContextBuilder
    from types import SimpleNamespace as NS
    mb = MergeContextBuilder.__new__(MergeContextBuilder)
    mb.core = NS(parse_failure_line=lambda f, path=None: None)
    MARKED = ("fn main() {\n<<<<<<< HEAD\n    let a = 1;\n=======\n"
              "    let a = 2;\n>>>>>>> REPLAY\n}\n")
    failures = [NS(message="error: unresolved")]
    p = mb.build_prompt("src/x.rs", "rust", MARKED, MARKED, failures)
    assert "(no marker blocks recorded)" not in p
    assert "original conflict block A (reference only; NOT a region)" in p
    assert "let a = 1;" in p and "let a = 2;" in p
    # control: a genuinely marker-free text still says so
    p2 = mb.build_prompt("src/x.rs", "rust", "fn main() {}\n",
                         "fn main() {}\n", failures)
    assert "(no marker blocks recorded)" in p2
    # WIRING leg 1: the parameter IS conflict_text (TypeError pre-fix)
    import pytest
    with pytest.raises(TypeError):
        mb.fitted_prompt("src/x.rs", "rust", base_text=MARKED,
                         composed_buffer=MARKED, failures=failures)
    fit = mb.fitted_prompt("src/x.rs", "rust", conflict_text=MARKED,
                           composed_buffer=MARKED, failures=failures)
    assert fit is not None and "(no marker blocks recorded)" not in fit[0]
    # WIRING leg 2: the orchestrator passes the conflicted ORIGINAL,
    # not the stage-1 ancestor blob
    import inspect
    from capybase import orchestrator as orch_mod
    src = inspect.getsource(orch_mod.Orchestrator._try_context_merge)
    m = re.search(r"fitted_prompt\(\s*path, language, ([\w_]+) or \"\"",
                  src)
    assert m and m.group(1) == "original", \
        "the context-merge prompt must receive the conflicted original"


def test_diagnostic_symbols_extracts_compiler_named_callees():
    from types import SimpleNamespace as NS
    from capybase.context_builder import MergeContextBuilder as MB

    failures = [
        NS(message="f.c:620:42: error: too few arguments to function "
                   "'resolve_target'; expected 4, have 3"),
        NS(message="f.c:620:81: error: passing argument 1 of "
                   "\u2018resolve_target\u2019 from incompatible pointer type"),
        NS(message="f.c:622:5: error: \u2018old_flag\u2019 undeclared"),
        NS(message="f.c:625:5: error: implicit declaration of function 'init_ctx'"),
        NS(message="f.c:630:5: error: unknown type name 'extra_type'"),
    ]
    assert MB.diagnostic_symbols(failures) == [
        "resolve_target", "old_flag", "init_ctx"]


def test_build_prompt_includes_referenced_declaration_and_caller_outside_window():
    from types import SimpleNamespace as NS
    from capybase.context_builder import MergeContextBuilder

    mb = MergeContextBuilder.__new__(MergeContextBuilder)
    mb.core = NS(parse_failure_line=lambda f, path=None: 112, fits=lambda p, b: True)
    lines = [
        "static int *resolve_target(",
        "    int *prop, const char *name, int scope, int obj) {",
        "    return prop;",
        "}",
        "void caller_a(int *p, const char *n, int s, int o) {",
        "    int *r = resolve_target(p, n, s, o);",
        "}",
    ] + [f"int pad_{i} = {i};" for i in range(100)] + [
        "void caller_b(int *ref, int s, int o) {",
        "    int *r = resolve_target(ref, s, o);",
        "}",
    ]
    buf = "\n".join(lines) + "\n"
    failures = [NS(
        message="f.c:109:14: error: too few arguments to function "
                "'resolve_target'; expected 4, have 3")]
    p = mb.build_prompt(
        "src/f.c", "c", buf, buf, failures,
        composed_ranges=[(107, 109)], context_k=3)
    assert p is not None
    assert "Referenced declarations in this file (read-only" in p
    assert "static int *resolve_target(" in p
    assert "int *prop, const char *name, int scope, int obj" in p
    assert "int *r = resolve_target(p, n, s, o);" in p
    assert "never abbreviate lines with '...'" in p
    # when the declaration is already inside the shown region, omit duplicate section
    small = "\n".join(lines[:4] + lines[107:]) + "\n"
    p_in = mb.build_prompt(
        "src/f.c", "c", small, small, failures,
        composed_ranges=[(0, 6)], context_k=3)
    assert p_in is not None
    assert "Referenced declarations in this file" not in p_in


def test_apply_replacements_rejects_spurious_ellipsis_but_keeps_python_stub():
    from capybase.context_builder import MergeContextBuilder as MB

    buf = "int f(void) {\n    int a = 1;\n    return a;\n}\n"
    assert MB.apply_replacements(
        buf, [(1, 2)], {1: "...\n    return a;"}) is None
    # legitimate Python stub already containing '...' is preserved
    py_stub = "def f(x: int) -> int:\n    ...\n"
    assert MB.apply_replacements(
        py_stub, [(0, 1)], {1: "def f(x: int) -> str:\n    ..."}) == (
            "def f(x: int) -> str:\n    ...\n")

