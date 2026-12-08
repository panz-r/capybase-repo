"""P74 (S29-253's M6-F): pattern MINING + the promotion pipeline —
normalize successful plans, find repeated shapes, promote through the
pipeline. THE LAW: an LLM may PROPOSE generalized rules; it never
PROMOTES one."""

from __future__ import annotations

import json

from capybase.experience import (
    PROVENANCE_DETERMINISTIC_PROVEN,
    ExperienceStore,
    RepairExperience,
)
from capybase.mining import (
    CandidateRule,
    RuleRegistry,
    mine_patterns,
    normalize_group,
    promote,
    run_pipeline,
)


def rec(mech, old, new, keys=("D0:a.py:x",)):
    return RepairExperience(
        provenance=PROVENANCE_DETERMINISTIC_PROVEN,
        problem_keys=keys, problem_evidence=(), plan_id="p",
        plan_origin="deterministic", mechanisms=(mech,),
        files=("a.py",), rewrites=((old, new),), rounds=1)


def _connect_records(n=3):
    return [rec("typed_REPLACE_REGION", f"connect('{c}')",
                f"connect('{c}', 5432)") for c in "abc"]


# --- the normalizer ---------------------------------------------------------

def test_normalize_keeps_literals_and_marks_variables():
    pattern = normalize_group([
        ("connect('a')", "connect('a', 5432)"),
        ("connect('b')", "connect('b', 5432)"),
        ("connect('c')", "connect('c', 5432)"),
    ])
    assert pattern == ("connect('$v2')", "connect('$v2', 5432)")


def test_normalize_declines_shape_mismatches():
    """Different token counts are not one shape — v1 declines (the
    per-kind structural layer is P62's)."""
    assert normalize_group([("f(x)", "f(x, y)"),
                            ("f(x)", "f(x)")]) is None
    assert normalize_group([]) is None


def test_normalize_declines_the_all_variable_wash():
    """The ANCHOR rule: shapes that share only their token counts
    (connect vs f) wash to an all-variable pattern — meaningless,
    declined. Mining groups by the head tokens so this is the second
    line of defense."""
    pattern = normalize_group([("connect('a')", "connect('a', 5)"),
                               ("f(x)", "f(x, y)")])
    assert pattern is None


# --- the miner --------------------------------------------------------------

def test_mining_finds_the_repeated_shape():
    rules = mine_patterns(_connect_records(), min_support=3)
    assert len(rules) == 1
    rule = rules[0]
    assert rule.pattern_old == "connect('$v2')"
    assert rule.pattern_new == "connect('$v2', 5432)"
    assert rule.support == 3
    assert rule.consistency == 1.0        # the historical replay


def test_mining_head_grouping_separates_unrelated_shapes():
    """The draft's instinct: repairs of the same API share the callee
    name — unrelated shapes (f vs connect) never coalesce into a
    washed rule."""
    records = _connect_records() + [
        rec("typed_REPLACE_REGION", "f(x)", "f(x, ctx)")]
    rules = mine_patterns(records, min_support=3)
    assert len(rules) == 1
    assert rules[0].pattern_old == "connect('$v2')"


def test_mining_support_boundary():
    records = _connect_records()
    assert mine_patterns(records[:-1], min_support=3) == []
    assert len(mine_patterns(records, min_support=3)) == 1


def test_freeform_records_contribute_no_pairs():
    records = _connect_records() + [
        rec("typed_FREEFORM", "", "")]     # no rewrites by design
    rules = mine_patterns(records, min_support=3)
    assert len(rules) == 1
    assert rules[0].support == 3           # the FREEFORM census only


# --- the promotion gate -----------------------------------------------------

def test_promote_the_happy_path():
    rule = mine_patterns(_connect_records(), min_support=3)[0]
    entry, reason = promote(rule)
    assert entry is not None and reason == ""
    assert entry.pattern_new == "connect('$v2', 5432)"
    assert entry.promoted_by == "deterministic-pipeline"


def test_promote_carries_the_guard_and_a_legacy_entry_loads():
    """A refined rule's guard rides promote into the registry entry and
    survives the dict round trip; an entry written before the guard
    field existed loads with an EMPTY guard — the registry's history
    stays readable."""
    import dataclasses
    import json

    from capybase.mining import RegistryEntry

    rule = dataclasses.replace(
        mine_patterns(_connect_records(), min_support=3)[0],
        guard=({"probe_id": "p1", "counterexample_id": "cx1",
                "condition": "only when default=False"},))
    entry, reason = promote(rule)
    assert reason == ""
    assert entry.guard == rule.guard
    back = RegistryEntry.from_dict(json.loads(json.dumps(entry.to_dict())))
    assert back is not None and back.guard == entry.guard
    legacy = RegistryEntry.from_dict(
        {k: v for k, v in entry.to_dict().items() if k != "guard"})
    assert legacy is not None and legacy.guard == ()


def test_promote_the_law_an_llm_never_promotes():
    """THE LAW, verbatim in the refusal: an LLM-proposed candidate is
    refused regardless of its support or consistency."""
    rule = CandidateRule(
        pattern_old="old($v1)", pattern_new="new($v1, nullptr)",
        mechanism="m", support=99, consistency=1.0,
        llm_proposed=True)
    entry, reason = promote(rule)
    assert entry is None
    assert "never PROMOTES" in reason


def test_promote_below_consistency_declines():
    rule = CandidateRule(
        pattern_old="connect('$v2')",
        pattern_new="connect('$v2', 5432)",
        mechanism="m", support=5, consistency=0.4)
    entry, reason = promote(rule)
    assert entry is None
    assert "consistency" in reason


# --- the registry and the pipeline ------------------------------------------

def test_registry_round_trip_and_corruption_tolerance(tmp_path):
    reg = RuleRegistry(tmp_path / "sub" / "registry.jsonl")
    rule = mine_patterns(_connect_records(), min_support=3)[0]
    entry, _ = promote(rule)
    reg.append(entry)
    with reg.path.open("a") as fh:
        fh.write("corrupt line\n")
    loaded = reg.load()
    assert len(loaded) == 1
    assert loaded[0].pattern_new == "connect('$v2', 5432)"


def test_pipeline_end_to_end(tmp_path):
    """The draft's arc on real store records: successful repairs ->
    pattern mining -> candidate -> replay -> the registry. An
    LLM-proposed candidate in the mix is NEVER promoted."""
    store = ExperienceStore(tmp_path / "sessions" / "s1"
                            / "experience.jsonl")
    for r in _connect_records():
        store.append(r)
    records = store.load()
    assert len(records) == 3
    registry = RuleRegistry(tmp_path / "registry.jsonl")
    report = run_pipeline(records, registry, min_support=3)
    assert report["candidates"] == 1
    assert len(report["promoted"]) == 1
    assert report["promoted"][0]["pattern_new"] == \
        "connect('$v2', 5432)"
    assert report["remaining_stages"] == ["property_tests",
                                          "adversarial_tests",
                                          "shadow_execution"]
    loaded = registry.load()
    assert len(loaded) == 1
    assert loaded[0].promoted_by == "deterministic-pipeline"


def test_member_shapes_coalesce_by_the_callee_head():
    """The S29-299 review's grouping fix: the receiver VARIES per site
    while the callee is the migration's constant — m0.old -> m0.new
    and m1.old -> m1.new are ONE shape, mined with the receiver as
    the variable."""
    records = [rec("typed_REPLACE_REGION", f"m{i}.old(x)",
                   f"m{i}.new(x)") for i in range(3)]
    rules = mine_patterns(records, min_support=3)
    assert len(rules) == 1
    assert rules[0].pattern_old == "$v0.old(x)"
    assert rules[0].pattern_new == "$v0.new(x)"
    assert rules[0].consistency == 1.0


def test_rr12_54_value_alignment_not_positional():
    """RR12-54 (fails pre-fix): normalize_group named varying new-side
    columns by their POSITIONAL INDEX — a token inserted before a
    variable shifted the indices and $v4 bound whatever sat at old
    index 4 (silently misbinding, passing the matcher, and promoting a
    corrupt rule); an argument SWAP erased entirely (old and new
    patterns came out identical). Varying columns bind by VALUE
    ALIGNMENT now — the old-side column whose per-record captured
    values match — and a varying new-side column with NO old origin
    declines (the honest no-op-rule rejection)."""
    from capybase.mining import normalize_group as NG
    # VICTIM: the swap is PRESERVED, not erased
    assert NG([("f(x1, y1)", "f(y1, x1)"),
               ("f(x2, y2)", "f(y2, x2)")]) == (
        "f($v2, $v4)", "f($v4, $v2)")
    # VICTIM: the inserted-token shape binds the OLD variable's name
    assert NG([("connect(a)", "connect(0, a)"),
               ("connect(b)", "connect(0, b)")]) == (
        "connect($v2)", "connect(0, $v2)")
    # a varying new column with no old origin declines (no-op rule)
    assert NG([("g(a)", "g(b)"), ("g(c)", "g(d)")]) is None


def test_rr15_46_variable_bindings_must_agree_across_sides():
    """RR15-46: _side_regex compiled $vN into anonymous uncaptured
    wildcards and matches() evaluated the two sides INDEPENDENTLY — a
    rule validated by exemplars that scramble variable values
    (foo(alpha, beta) -> bar(gamma, delta)) matched at 1.0 consistency
    and was promoted to the permanent registry, where it would rewrite
    code with invented values (probe pre-fix: True on the scrambled
    pair). Variables are named groups now; shared variables must bind
    to identical text; same-side repeats are backreferences."""
    from capybase.mining import CandidateRule

    r = CandidateRule(pattern_old="foo($v0, $v1)",
                      pattern_new="bar($v0, $v1)",
                      mechanism="m", support=2)
    assert r.matches("foo(alpha, beta)", "bar(alpha, beta)") is True
    assert r.matches("foo(alpha, beta)", "bar(gamma, delta)") is False
    assert r.matches("foo(alpha, beta)", "bar(alpha, delta)") is False

    # cross-side swap: only a genuinely swapped pair matches
    swap = CandidateRule(pattern_old="swap($v0, $v1)",
                         pattern_new="swap($v1, $v0)",
                         mechanism="m", support=1)
    assert swap.matches("swap(a, b)", "swap(b, a)") is True
    assert swap.matches("swap(a, b)", "swap(a, b)") is False

    # same-side repeat is a backreference: pair(x, x) ok, pair(x, y) no
    rep = CandidateRule(pattern_old="pair($v0, $v0)",
                        pattern_new="dupe($v0)",
                        mechanism="m", support=1)
    assert rep.matches("pair(x, x)", "dupe(x)") is True
    assert rep.matches("pair(x, y)", "dupe(x)") is False

    # a variable on ONE side only stays free (dropped-argument shape)
    one = CandidateRule(pattern_old="drop($v0, $v1)",
                        pattern_new="drop($v0)",
                        mechanism="m", support=1)
    assert one.matches("drop(a, b)", "drop(a)") is True


def test_rr15_46_mining_path_scramble_freeze():
    """The promotion path is unreachable for the report's mining-level
    victim: normalize_group (RR12-54's VALUE ALIGNMENT) declines any
    group whose varying new-side column has no per-record-matching
    old-side column BEFORE the consistency loop ever runs — token-
    scrambled exemplars never produce a candidate rule. Frozen here so
    the matches() hardening (the seam contract) can never be mistaken
    for the only line of defense: two independent laws hold the
    promotion gate."""
    from capybase.mining import normalize_group

    ok = [("run(alpha)", "walk(alpha)"), ("run(beta)", "walk(beta)")]
    assert normalize_group(ok) == ("run($v2)", "walk($v2)")
    # the scrambled group declines at normalization — no rule, no
    # consistency score, no promotion
    assert normalize_group(
        [("run(alpha)", "walk(alpha)"),
         ("run(beta)", "walk(UNRELATED)")]) is None


def test_rr17_39_generic_calls_group_under_the_callee():
    """RR17-39 (fails pre-fix, the RR17-35 disease at the miner's
    own _head): the tokenizer broke only at '('-leading tokens, so
    for allocate<Buffer>(size) the head became the LAST ARGUMENT
    NAME — sites migrating the same generic API grouped under their
    argument names (size/capacity/n), never reached min_support,
    and the migration mined ZERO rules. The angle bracket opens the
    parameter list exactly as '(' opens the arguments: the head is
    the last word before the FIRST opener."""
    records = [
        rec("typed_REPLACE_REGION",
            f"allocate<Buffer>({a})",
            f"allocate_buffer<Buffer>({a})")
        for a in ("size", "capacity", "n")]
    rules = mine_patterns(records, min_support=3)
    assert len(rules) == 1                      # pre-fix: 0
    # the rule's callee is the generic HEAD, not an argument
    assert rules[0].pattern_old.startswith("allocate")
    assert rules[0].pattern_new.startswith("allocate_buffer")
    # the plain-call law rides unchanged (the connect corpus)
    assert len(mine_patterns(_connect_records(), min_support=3)) == 1


def test_rr22_23_sigil_literals_cannot_shadow_placeholders():
    """RR22-23 DISPOSITIONED OBSERVATION-FALSE (freeze pin, green
    both sides, live-probed): the claim was that the ANCHOR rule's
    bare startswith('$v') counts literal sigil tokens ($val,
    $version) as placeholders and declines valid rules. It cannot:
    _tokens SPLITS sigils from identifiers ('$val' -> ['$', 'val'],
    live-probed; the quoted forms too), so no literal token's text
    ever begins '$v' — the loose check only ever matches genuine
    $vN placeholders, which are exactly f'$v{i}'. The stricter
    digit check at _side_regex stays the load-bearing one. The
    blueprint's tightening is behaviorally identical churn."""
    from capybase.mining import _tokens, normalize_group
    assert _tokens("$val") == ["$", "val"]
    assert _tokens("$verbose=1") == ["$", "verbose", "=", "1"]
    assert " \"$" in _tokens("echo \"$version\"")  # sigil split here too
    # an invariant sigil literal is a real anchor: the rule passes
    # with the literal preserved in the pattern
    out = normalize_group([
        ("$val 1;", "log 1;"),
        ("$val 2;", "log 2;"),
    ])
    assert out is not None
    assert out[0].startswith("$val") and out[1].startswith("log")
    # control (green both sides): the genuine all-variable wash
    # (every column varies on both sides) still declines
    assert normalize_group([
        ("1 2;", "3 4;"),
        ("5 6;", "7 8;"),
    ]) is None


def test_rr25_10_registry_entry_rails_and_anchor_strip():
    """RR25-10 (probes verbatim: from_dict accepted support True
    -> 1, consistency 'nan', guard ['not_a_dict'] silently
    DROPPED to (); the whitespace-only-anchor entry
    '$v0 $v1' -> '$v0 ' COMPILED into an executable wildcard;
    from_dict(42) crashed AttributeError out of load's tolerant
    loop; variables sorted lexicographically v10 < v2). The
    registry's rails: a corrupt line is skipped never crashed, a
    corrupted guard item refuses the WHOLE entry (the guard is
    the rule's safety rail — filtering it away quietly would let
    a guarded rule execute without its guard), bool/negative/
    NaN/out-of-range scalars refuse, whitespace is not a literal
    anchor, and the rotation race on read_text returns the empty
    registry."""
    import json as _json

    from capybase.mining import RegistryEntry, RuleRegistry, entry_pattern

    def _d(**over):
        base = {"rule_id": "r1", "mechanism": "m",
                "pattern_old": "old($v0)", "pattern_new": "new($v0)",
                "support": 3, "consistency": 0.9, "guard": []}
        base.update(over)
        return base

    # non-dict JSON lines are data, not crashes
    assert RegistryEntry.from_dict(42) is None
    assert RegistryEntry.from_dict(["a"]) is None
    # the guard refuses whole-entry on a corrupted item
    assert RegistryEntry.from_dict(_d(guard=["not_a_dict"])) is None
    assert RegistryEntry.from_dict(
        _d(guard=[{"witness": "w"}])).guard == ({"witness": "w"},)
    # bool / negative / NaN / out-of-range scalars refuse
    assert RegistryEntry.from_dict(_d(support=True)) is None
    assert RegistryEntry.from_dict(_d(consistency=True)) is None
    assert RegistryEntry.from_dict(_d(support=0)) is None
    assert RegistryEntry.from_dict(_d(consistency="nan")) is None
    assert RegistryEntry.from_dict(_d(consistency=1.5)) is None
    assert RegistryEntry.from_dict(_d(consistency=-0.1)) is None
    good = RegistryEntry.from_dict(_d())
    assert good is not None and good.support == 3

    # whitespace-only separators are not literal anchors
    bad_entry = RegistryEntry.from_dict(_d(
        pattern_old="$v0 $v1", pattern_new="$v0 ",
        support=True, consistency="nan"))  # already refused above
    assert bad_entry is None
    hand = RegistryEntry.from_dict(_d(pattern_old="$v0 $v1",
                                      pattern_new="$v0 x"))
    pat, why = entry_pattern(hand)
    assert pat is None and "literal anchor" in why
    # a real anchor still compiles, variables in NUMERIC order
    ok = RegistryEntry.from_dict(_d(
        pattern_old="lit $v2 $v10 $v1",
        pattern_new="lit $v2 $v10 $v1 x"))
    pat2, why2 = entry_pattern(ok)
    assert pat2 is not None, why2
    assert pat2.variables == ("v1", "v2", "v10")

    # load(): non-dict line skipped, rotation race -> empty list
    import pathlib
    lines = [_json.dumps(_d()), "42", '"corrupt"',
             _json.dumps(_d(guard=["x"])), _json.dumps(_d(support=1))]
    p = tmp_path = __import__("pathlib").Path(
        __import__("tempfile").mkdtemp()) / "repair_rules.jsonl"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    reg = RuleRegistry(p)
    assert len(reg.load()) == 1
    def gone(*a, **k):
        raise FileNotFoundError("rotated")
    orig = pathlib.Path.read_text
    pathlib.Path.read_text = gone
    try:
        assert RuleRegistry(p).load() == []
    finally:
        pathlib.Path.read_text = orig
