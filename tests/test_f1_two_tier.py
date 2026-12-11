"""F1 two-tier takeover tests (sprint-23 batch C).

Tier-1: deterministic near-one-sided (min churn <= 15 lines → take the
high-churn side). Tier-2: LLM subsumption adjudication (parse only —
the model call is validated via paired A/B in the specimen runs).
"""
from capybase.f1_adjudication import parse_f1_tier2_response
from capybase.orchestrator import _near_one_sided_takeover

# ---------------------------------------------------------------------------
# Tier-1: deterministic near-one-sided
# ---------------------------------------------------------------------------

BASE = "\n".join(f"line_{i}" for i in range(100)) + "\n"


def _side_with_churn(n: int) -> str:
    """A side that changes n lines of the 100-line base."""
    lines = BASE.splitlines()
    for i in range(min(n, len(lines))):
        lines[i] = f"changed_{i}"
    return "\n".join(lines) + "\n"


def test_tier1_low_churn_takes_high_side():
    sides = {"current": _side_with_churn(80), "replayed": _side_with_churn(5)}
    assert _near_one_sided_takeover(BASE, sides) == "current"


def test_tier1_low_churn_on_current_takes_replayed():
    sides = {"current": _side_with_churn(3), "replayed": _side_with_churn(50)}
    assert _near_one_sided_takeover(BASE, sides) == "replayed"


def test_tier1_both_changed_significantly_declines():
    sides = {"current": _side_with_churn(40), "replayed": _side_with_churn(60)}
    assert _near_one_sided_takeover(BASE, sides) is None


def test_tier1_threshold_boundary():
    # min churn exactly 15 → fires (<=)
    sides = {"current": _side_with_churn(50), "replayed": _side_with_churn(15)}
    assert _near_one_sided_takeover(BASE, sides) == "current"
    # min churn 16 → declines
    sides = {"current": _side_with_churn(50), "replayed": _side_with_churn(16)}
    assert _near_one_sided_takeover(BASE, sides) is None


def test_tier1_both_unchanged_declines():
    assert _near_one_sided_takeover(BASE, {"current": BASE, "replayed": BASE}) is None


def test_tier1_zero_churn_on_one_side():
    sides = {"current": _side_with_churn(0), "replayed": _side_with_churn(30)}
    # min = 0 <= 15 → fires, take the side with churn
    assert _near_one_sided_takeover(BASE, sides) == "replayed"


# ---------------------------------------------------------------------------
# Tier-2: LLM response parsing
# ---------------------------------------------------------------------------

def test_parse_current():
    r = parse_f1_tier2_response('{"decision": "current", "confidence": 0.9, "reason": "replayed is cosmetic"}')
    assert r == ("current", 0.9, "replayed is cosmetic")


def test_parse_weave():
    r = parse_f1_tier2_response('{"decision": "weave", "confidence": 0.8}')
    assert r is not None and r[0] == "weave"


def test_parse_invalid_json():
    assert parse_f1_tier2_response("not json") is None


def test_parse_empty():
    assert parse_f1_tier2_response("") is None


def test_parse_unknown_choice():
    assert parse_f1_tier2_response('{"decision": "maybe", "confidence": 0.5}') is None


def test_parse_confidence_string():
    # D2 lesson: model-typed confidence can be ""
    r = parse_f1_tier2_response('{"decision": "current", "confidence": ""}')
    assert r is not None and r[0] == "current" and r[1] == 0.0


def test_rr7_35_nested_brace_reasons_parse():
    """RR7-35 (fails pre-fix): the response regex could not nest — a
    reason explaining itself with code (matches fn setup() {}) truncated
    the match to the inner brace pair, parsed {}, and the VALID
    adjudication declined as unparseable. raw_decode carries the JSON
    grammar (string- and nesting-aware); the first decoded dict with a
    decision wins; invalid decisions still decline."""
    from capybase.f1_adjudication import parse_f1_tier2_response as f
    nested = ('{"decision": "current", "confidence": 0.95, '
              '"reason": "matches fn setup() {} exactly"}')
    assert f(nested) == ("current", 0.95, "matches fn setup() {} exactly")
    # prose-wrapped with nested braces reaches the object
    assert f(f"Here you go:\\n{nested}\\nThanks")[0] == "current"
    # controls: no braces, and an off-vocabulary decision, still None
    assert f("no braces at all") is None
    assert f('{"decision": "maybe", "confidence": 1, "reason": "x"}') is None
    assert f('{"decision": "weave", "confidence": 0.5, "reason": "b"}') == (
        "weave", 0.5, "b")


def test_rr14_13_qualitative_confidence_does_not_discard_the_adjudication():
    """RR14-13 (fails pre-fix with ValueError): float(confidence)
    crashed on qualitative labels ("high"), whitespace, and localized
    numerals ("0,95") — the orchestrator's catch turned the crash
    into f1_tier2_adjudication_failed and DISCARDED the model's valid
    decision+reason entirely (fallback to destructive weaving or
    escalation). An unmeasurable confidence reads as neutral 0.0;
    the adjudication survives."""
    from capybase.f1_adjudication import parse_f1_tier2_response
    import json
    for conf in ("high", " ", "0,95", [0.5]):
        raw = json.dumps({"decision": "replayed", "confidence": conf,
                          "reason": "upstream rewrote the module"})
        assert parse_f1_tier2_response(raw) == \
            ("replayed", 0.0, "upstream rewrote the module"), conf
    # controls: numeric and absent confidences unchanged
    raw = json.dumps({"decision": "weave", "confidence": "0.9", "reason": "r"})
    assert parse_f1_tier2_response(raw) == ("weave", 0.9, "r")
    raw2 = json.dumps({"decision": "current", "confidence": None,
                       "reason": "r"})
    assert parse_f1_tier2_response(raw2) == ("current", 0.0, "r")


def test_rr17_07_oversized_first_hunk_keeps_its_prefix():
    """RR17-07: the hunk admission was all-or-nothing — a first hunk
    ALONE over max_chars left the 'DIFF BETWEEN CURRENT AND REPLAYED'
    block as a bare '... (1 more hunks)' marker with ZERO diff
    content (probe pre-fix), and the adjudicator judged a conflict
    it could not see. A first oversized hunk yields its bounded
    PREFIX with a truncation marker (the _changed_regions policy,
    applied to the main diff)."""
    import re
    from capybase.f1_adjudication import f1_tier2_prompt

    cur = ["line"] * 50
    rep = (["line"] * 3
           + [f"+big{i} " + "y" * 90 for i in range(60)]
           + ["line"] * 3)
    p = f1_tier2_prompt("f.rs", "b", "\n".join(cur), "\n".join(rep),
                        max_chars=500)
    body = re.search(
        r"DIFF BETWEEN CURRENT AND REPLAYED.*?:\n```\n(.*?)```", p,
        re.S).group(1)
    assert "@@" in body and "+big" in body      # real content
    assert "[hunk truncated]" in body           # honestly marked
    assert len(body) <= 500 + 80                # bounded
    # the multi-hunk law is unchanged: a small first hunk rides
    # whole, an oversized SECOND marks the remainder (regions
    # separated by unchanged lines -> two hunks)
    cur2 = ["line"] * 40
    rep2 = (["changed"] * 2 + ["line"] * 20
            + [f"+z{i} " + "y" * 90 for i in range(60)])
    p2 = f1_tier2_prompt("f.rs", "b", "\n".join(cur2), "\n".join(rep2),
                         max_chars=300)
    body2 = re.search(
        r"DIFF BETWEEN CURRENT AND REPLAYED.*?:\n```\n(.*?)```", p2,
        re.S).group(1)
    assert "@@" in body2 and "+changed" in body2   # hunk one whole
    assert "more hunks" in body2                   # the tail marked


def test_rr19_59_equal_churn_differing_sides_is_two_sided():
    """RR19-59 (fails pre-fix on both twins): equal NONZERO churn with
    DIFFERING sides hit the tie-break 'current if c > r else replayed'
    → replayed unconditionally — a symmetric conflict (both branches
    changed the same amount, differently) resolved by ARBITRARY side
    favoritism, silently erasing current's changes with no tier-2
    adjudication. The doctrine's own premise ('that side barely changed
    — the correct merge is the OTHER side wholesale') requires
    ASYMMETRY. Identical sides keep the takeover (either side is the
    same text — nothing erased). Both twins fixed: the inline
    _near_one_sided_takeover and mechanisms.F1Tier1Takeover.engage
    ('match the inline semantics exactly')."""
    from capybase.orchestrator import _near_one_sided_takeover
    # the victim: 4-churn vs 4-churn, DIFFERENT texts (pre-fix: takes
    # 'replayed', erasing current)
    a = _side_with_churn(4) + "current marker\n"
    b = _side_with_churn(4) + "replayed marker\n"
    assert _near_one_sided_takeover(BASE, {"current": a, "replayed": b}) is None
    # identical sides keep the takeover (same text either way)
    same = _side_with_churn(4)
    out = _near_one_sided_takeover(BASE, {"current": same, "replayed": same})
    assert out in ("current", "replayed"), out
    # the asymmetric shapes are unchanged (pinned above; controls here)
    assert _near_one_sided_takeover(
        BASE, {"current": _side_with_churn(80),
               "replayed": _side_with_churn(5)}) == "current"

    # the mechanism twin
    from types import SimpleNamespace as NS
    from capybase.mechanisms import F1Tier1Takeover
    m = F1Tier1Takeover()
    from capybase.pipeline import RepairExhaustedContext
    ctx2 = RepairExhaustedContext(
        path="f.py", language="python", step_index=0,
        sides={"current": a, "replayed": b}, base_text=BASE)
    assert m.engage(ctx2) is None
    ctx3 = RepairExhaustedContext(
        path="f.py", language="python", step_index=0,
        sides={"current": same, "replayed": same}, base_text=BASE)
    assert m.engage(ctx3) is not None  # identical sides still take over


def test_rr22_08_decorated_decisions_parse_negations_abstain():
    """RR22-08 (victims fail pre-fix): the exact-match vocabulary check
    discarded valid adjudications whose decision field carried natural
    decoration ("choice: current", "current side", "merge both"). The
    FIRST vocabulary keyword now carries the decision ('both' rides
    weave) — and a keyword negated before it ABSTAINS: "not current"
    must never authorize the side the model rejected (the RR21-63
    confidence law's parser cousin)."""
    import json

    def d(s):
        return json.dumps(
            {"decision": s, "confidence": 0.9, "reason": "r"})

    for phrase, want in [
            ("choice: current", "current"),
            ("current side", "current"),
            ("Current branch", "current"),
            ("keep current", "current"),
            ("replayed branch", "replayed"),
            ("accept replayed", "replayed"),
            ("merge both", "weave"),
            ("both", "weave"),
            ("weave both current and replayed", "weave"),
            ("current over replayed", "current"),
            ("replayed over current", "replayed"),
    ]:
        r = parse_f1_tier2_response(d(phrase))
        assert r is not None, phrase
        assert r[0] == want, f"{phrase!r}: {r[0]!r} != {want!r}"
    # negated keywords abstain — never the negated side
    assert parse_f1_tier2_response(d("not current")) is None
    assert parse_f1_tier2_response(
        d("neither current nor replayed")) is None
    # the exact vocabulary and garbage behavior unchanged (controls)
    assert parse_f1_tier2_response(
        d("current"))[0] == "current"
    assert parse_f1_tier2_response(
        d("weave"))[0] == "weave"
    assert parse_f1_tier2_response(d("garbage")) is None
    assert parse_f1_tier2_response("not json") is None


def test_f1_pipeline_locals_initialized_and_guarded_before_tier2_and_churn():
    """An exception swallowed inside Phase A/B of the F1 block must not
    leave _sides_f1, _pipe, or _pipe_ctx unbound when the tier-2 or
    churn-fallback legs execute. The window runs from the trigger-check
    event to the gate itself: a fixed character count went stale the
    first time a comment and one more local (the churn fallback's
    verdict, reset with the ladder's state) stood between the two."""
    from pathlib import Path

    src = (
        Path(__file__).resolve().parent.parent
        / "src/capybase/orchestrator.py"
    ).read_text(encoding="utf-8")
    i = src.index('"f1_tier1_trigger_check"')
    head = src[i:src.index("if _f1_eligible:", i)]
    assert "_sides_f1 = None" in head
    assert "_pipe = None" in head
    assert "_pipe_ctx = None" in head
    assert "_compiling = None" in head

    j = src.index("_f2_side = None", i)
    t2 = src[j:j + 300]
    assert "_pipe is not None" in t2 and "_pipe_ctx is not None" in t2

    k = src.index("_hf_side_from_pipe = None", j)
    churn = src[k:k + 300]
    assert "_pipe is not None" in churn and "_pipe_ctx is not None" in churn

