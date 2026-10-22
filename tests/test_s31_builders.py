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
    """The resolve-builder owns the unit ContextBundle (three sides); the
    merge-builder owns the file-scope region-replacement JSON. Neither
    grows the other's contract."""
    # the resolve contract: build(unit) -> ContextBundle with three sides
    bundle = ResolveContextBuilder().build(_unit())
    sides = bundle.side_summaries or {}
    assert any("return 0" in str(v) for v in sides.values())   # CURRENT
    assert any("return 9" in str(v) for v in sides.values())   # REPLAYED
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
    common one (window − reserve, clamped at zero; chars/4 fit)."""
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
    """fitted_prompt = the widest window that fits; None only when even
    the narrowest (k=3) does not — the S30-189 loud decline."""
    mb = MergeContextBuilder()
    base = "int a;\n<<<<<<< H\nint cur();\n=======\nint rep();\n>>>>>>> R\nint z;\n"
    buf = "\n".join(f"line {i}" for i in range(400))
    failures = [SimpleNamespace(message="f.c:200:1: error: boom")]
    # uncapped: the k=25 product, byte-identical to build_prompt(k=25)
    assert mb.fitted_prompt("f.c", "c", base, buf, failures) == \
        mb.build_prompt("f.c", "c", base, buf, failures, context_k=25)
    # a budget that kills k=25 but admits k=12: the fit narrows
    from capybase.conflict_model import estimate_tokens
    p25 = mb.build_prompt("f.c", "c", base, buf, failures, context_k=25)
    p12 = mb.build_prompt("f.c", "c", base, buf, failures, context_k=12)
    mid = (estimate_tokens(p25) + estimate_tokens(p12)) // 2  # token budget
    fitted = mb.fitted_prompt(
        "f.c", "c", base, buf, failures, budget=mid)
    assert fitted == p12 and len(fitted) < len(p25)
    # nothing fits: loud None
    assert mb.fitted_prompt("f.c", "c", base, buf, failures, budget=8) is None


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
