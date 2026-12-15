"""TRIAL-R85's three commissioned fixes (the two non-passes' opposite
verdicts, both closed at the seam the forensics convicted).

1. THE WS-EQUIVALENT-SIDES RULE (nlohmann-0052 unit #s0): the sides
   carry the SAME token sequence in two layouts (a static lookup
   table's compact vs expanded style). identical_sides declines (its
   _normalize preserves newline boundaries — correctly, for Python);
   the model path then starves (sides alone = 4298t of the 8192t
   window; four draws truncated to <=248 bytes). The rule picks
   CURRENT — the same program, the target tree's layout, zero model
   calls.

2. THE STARVATION PRE-FLIGHT (same case, the harness's own
   contribution): the prompt budget telemetry already computes the
   fixed content (sides + contract + skeleton); over half the window
   means the completion cannot fit its own answer on a
   prefill-billing endpoint. The draw is skipped — a synthetic
   candidate carries the trims and rides the existing empty path.

3. THE FLAP LEDGER (duckdb-0483): the same command over the same
   content flipping verdicts (fail/pass pairs on identical
   enum_util.cpp within one second) is an environment flap, never a
   content signal — the ledger detects the contradiction and the
   failing build's message carries the stamp (the repair prompt and
   the blame classifiers read it; nobody chases the phantom).

Pins behavioral, parent-RED (rule/ledger/preflight absent).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from capybase.conflict_model import ConflictSide, ConflictUnit, ContextBundle
from capybase.structural_resolver import resolve_structurally

_B, _C, _R = "BASE", "CURRENT_UPSTREAM_SIDE", "REPLAYED_COMMIT_SIDE"

# The s0 shape in miniature: the SAME ramp table, compact vs expanded
# layout (brace placement + indent width + trailing spaces differ; the
# token sequence does not).
CUR_TABLE = (
    "    {\n"
    "        step_t cursor;\n"
    "        unsigned long ticks = 0;\n"
    "        static const unsigned short ramp[][3] = {\n"
    "            {   9,   9,   9 }, \n"
    "            { 113, 113,   9 }, \n"
    "            { 227,  19,   9 },\n"
    "            { 227, 227, 227 },\n"
    "        };\n"
    "    }\n"
)
REP_TABLE = (
    "\n"
    "            {\n"
    "                step_t cursor;\n"
    "                unsigned long ticks = 0;\n"
    "                static const unsigned short ramp[][3] =\n"
    "                {\n"
    "                    {   9,   9,   9 },\n"
    "                    { 113, 113,   9 },\n"
    "                    { 227,  19,   9 },\n"
    "                    { 227, 227, 227 },\n"
    "                };\n"
    "            }\n"
)


def _unit(base_t, cur_t, rep_t, lang="cpp", meta=None):
    return ConflictUnit(
        session_id="pin", step_index=1,
        path="src/json.hpp", language=lang, unit_id="s0",
        base=ConflictSide(label=_B, text=base_t),
        current=ConflictSide(label=_C, text=cur_t),
        replayed=ConflictSide(label=_R, text=rep_t),
        original_worktree_text="", marker_span=(0, 4),
        structural_metadata=meta if meta is not None else {},
    )


# ---------------------------------------------------------------- fix 1

def test_the_live_shape_fires_with_current():
    """THE REPORT'S PIN: the s0 table reformat (base EMPTY, compact vs
    expanded) resolves deterministically to CURRENT verbatim —
    parent-RED: no rule applied, the model starved."""
    u = _unit("", CUR_TABLE, REP_TABLE)
    res = resolve_structurally(u)
    assert res.resolved and res.rule == "ws_equivalent_sides"
    assert res.text == CUR_TABLE


def test_python_declines_the_same_tokens():
    """Newlines are semantic in Python (``return\\nfoo`` is another
    program) — the rule must not fire there, whatever the tokens."""
    u = _unit("", "value = compute(x)\n", "value =\n    compute(x)\n",
              lang="python")
    res = resolve_structurally(u)
    assert res.rule != "ws_equivalent_sides"


def test_markdown_declines_the_same_tokens():
    """A paragraph break IS content in prose — token equality must not
    collapse it (unknown/prose languages decline)."""
    u = _unit("", "first paragraph second\n", "first paragraph\n\nsecond\n",
              lang="markdown")
    res = resolve_structurally(u)
    assert res.rule != "ws_equivalent_sides"


def test_a_real_content_difference_declines():
    """One differing value in the table — token sequences differ, the
    rule declines (the conflict is real)."""
    rep = REP_TABLE.replace("227,  19,", "227,  20,")
    u = _unit("", CUR_TABLE, rep)
    res = resolve_structurally(u)
    assert res.rule != "ws_equivalent_sides"


def test_a_degenerate_splinter_declines():
    """Under the 8-token floor: a 2-token match is coincidence-prone,
    not a reformat table."""
    from capybase.structural_resolver import _try_ws_equivalent_sides
    assert _try_ws_equivalent_sides("{ x\n", "{\nx\n", lang="cpp") is None


def test_rust_and_go_are_in_scope():
    """The brace family beyond cpp: rust and go layouts collapse too. The
    rule tokenizes; it does not parse, so one text serves both."""
    from capybase.structural_resolver import _try_ws_equivalent_sides
    cur = "let x = foo(a, b);\nlet y = bar(c);\n"
    rep = "let  x  =  foo( a , b ) ;\n\nlet y=bar(c);\n"
    assert _try_ws_equivalent_sides(cur, rep, lang="rust") == cur
    assert _try_ws_equivalent_sides(cur, rep, lang="go") == cur


# ---------------------------------------------------------------- fix 2

def _engine_with_boom_client():
    """An engine whose client FAILS the test if called (the pre-flight
    must skip the draw entirely)."""
    from capybase.config import Config
    from capybase.resolution_engine import ResolutionEngine

    class _Boom:
        def complete(self, *a, **kw):  # pragma: no cover - the pin
            raise AssertionError("the draw must be skipped (starved)")

    cfg = Config()
    cfg.model.model = "fake"
    return ResolutionEngine(cfg.model, client=_Boom())


_STARVED_TRIMS = [{
    "section": "all_augmentations",
    "detail": "essential content (4298t) + overhead (624t) + skeleton "
              "(176t) already meets/exceeds window 8192t; dropped all "
              "augmentation sections (sides + skeleton protected)",
    "starved": True, "fixed_tokens": 5098, "window_tokens": 8192,
}]


def test_the_starved_prompt_skips_the_draw(monkeypatch):
    """THE REPORT'S PIN: telemetry says starved → NO model call; the
    synthetic candidate carries the trims and the finish marker —
    parent-RED: the engine drew (and truncated) four times."""
    eng = _engine_with_boom_client()
    monkeypatch.setattr(
        eng, "build_attempt_prompt",
        lambda unit, context, **kw: ("prompt", "resolve.v6", list(_STARVED_TRIMS)))
    u = _unit("", CUR_TABLE, REP_TABLE)
    out = eng.propose(u, ContextBundle(primary_text="ctx"))
    assert len(out) == 1
    c = out[0]
    assert c.provenance == "starvation_preflight"
    assert c.finish_reason == "starved"
    assert c.failure_kind == "empty"
    assert c.prompt_trims and c.prompt_trims[0]["starved"] is True


def test_the_kill_switch_restores_the_draw(monkeypatch):
    """CAPYBASE_STARVATION_PREFLIGHT=0 (the module flag) — the draw
    fires (the recording client proves it was reached; _one's
    best-effort handler swallows raises, so count, don't boom)."""
    from capybase import resolution_engine
    from capybase.adapters.llm_openai import LLMResponse

    class _Rec:
        calls = 0

        def complete(self, *a, **kw):
            _Rec.calls += 1
            return LLMResponse(text="{}", finish_reason="stop")

    from capybase.config import Config
    from capybase.resolution_engine import ResolutionEngine
    cfg = Config()
    cfg.model.model = "fake"
    eng = ResolutionEngine(cfg.model, client=_Rec())
    monkeypatch.setattr(
        eng, "build_attempt_prompt",
        lambda unit, context, **kw: ("prompt", "resolve.v6", list(_STARVED_TRIMS)))
    monkeypatch.setattr(resolution_engine, "_STARVATION_PREFLIGHT", False)
    u = _unit("", CUR_TABLE, REP_TABLE)
    eng.propose(u, ContextBundle(primary_text="ctx"))
    assert _Rec.calls >= 1, "kill switch off must reach the client"


def test_the_budget_stamps_the_starved_verdict():
    """_fit_to_budget's drop-all entry carries the machine-readable
    verdict: starved=True exactly when fixed content > window/2
    (0052: 5098 > 4096), with the numbers attached."""
    from capybase.conflict_model import TokenBudget
    from capybase.resolution_engine import _fit_to_budget
    u = _unit("", "side", "side")
    big_sides = "x" * 30_000  # ~fixed content >> window/2
    out = _fit_to_budget(
        budget=TokenBudget(total=8192, reserved_for_completion=2048),
        intro="i", contract="c", rules="r", sides_text=big_sides,
        structural_anchor="anchor", siblings_block="sib", deps="d",
        few_shot="fs", primary_text="ctx", history="h",
        obligations="o", commit_intent="ci", near_miss_block="nm",
        unit=u)
    trims = out[-2]
    drop = [t for t in trims if t.get("section") == "all_augmentations"]
    assert drop, "the drop-all entry must exist"
    assert drop[0]["starved"] is True
    assert drop[0]["fixed_tokens"] > drop[0]["window_tokens"] // 2


# ---------------------------------------------------------------- fix 3

def test_the_ledger_detects_the_contradiction():
    """fail → pass (or pass → fail) on the SAME key flips True; a
    repeat verdict does not — parent-RED: the ledger did not exist."""
    from capybase.verification import BuildStateTracker
    bs = BuildStateTracker()
    k = bs.flap_key("cmake --build build", "content")
    assert k is not None
    assert bs.note_build_outcome(k, False) is False  # first verdict
    assert bs.note_build_outcome(k, True) is True    # the 0483 flip
    assert bs.note_build_outcome(k, True) is False   # repeat: no flap
    assert bs.note_build_outcome(k, False) is True   # and back again


def test_the_flap_key_ignores_single_flight():
    """single_flight=False silences build_key (None) but MUST NOT
    silence flap detection — the ledger is unconditional."""
    from capybase.verification import BuildStateTracker
    bs = BuildStateTracker(single_flight=False)
    assert bs.build_key("cmd", "c") is None
    assert bs.flap_key("cmd", "c") is not None


def test_different_content_never_flaps():
    """The 0483 discipline: only IDENTICAL (cmd, content) pairs count —
    a neighboring edit is a new key with its own clean slate."""
    from capybase.verification import BuildStateTracker
    bs = BuildStateTracker()
    k1 = bs.flap_key("cmd", "content-a")
    k2 = bs.flap_key("cmd", "content-b")
    bs.note_build_outcome(k1, True)
    assert bs.note_build_outcome(k2, False) is False
