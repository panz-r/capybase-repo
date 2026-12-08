"""M8 / RP3 (S29-313b, M8-C): target-evolution adaptation — the
candidate application (word-boundary, all-or-nothing per
candidate), the promoted-registry source (the flywheel's proactive
consumer), and the gathering for the solver.
"""

from __future__ import annotations

from tests.candidate_transformation import CandidateTransformation
from capybase.mining import RegistryEntry
from capybase.plan_adapt import (
    adapt_operation,
    consult_registry,
    gather_adaptations,
)
from capybase.replay_plan import ReplayOperation

OP = ReplayOperation(
    obligation_id="O17", file="caller.py", span=(3, 3),
    content=("    total = compute(cfg, 11)",
             "    other = compute(ctx, 3)"),
    via="direct")

EV = ("'compute' is absent from the candidate",
      "'compute_fast' is defined in the candidate",
      "attributed edit renames 'compute' -> 'compute_fast'",
      "migrated call site calc.py:7 uses 'compute_fast'")


def _cand(old="compute", new="compute_fast", evidence=EV):
    return CandidateTransformation(
        obligation_id="O17", old_symbol=old, new_symbol=new,
        evidence=evidence)


def test_the_adaptation_rewrites_whole_words_with_attestation():
    adapted = adapt_operation(OP, [_cand()])
    assert len(adapted) == 1
    a = adapted[0]
    assert a.via == "transform:compute->compute_fast"
    assert a.content == ("    total = compute_fast(cfg, 11)",
                         "    other = compute_fast(ctx, 3)")
    # the candidate's FULL evidence ledger rides, plus the count
    assert a.evidence[:4] == EV
    assert "2 site(s) rewritten compute -> compute_fast" \
        in a.evidence[4]
    # never auto-authoritative: it is a candidate operation the
    # solver receives — the via names the mechanism, the evidence
    # names the attestation


def test_no_old_form_no_adaptation_and_the_boundary_doctrine():
    """The candidate whose old form is absent (word-boundary)
    adapts NOTHING — honest silence; and 'compute' inside
    'compute_fast' is not a use of the old form (S29-273)."""
    new_form = ReplayOperation(
        obligation_id="O18", file="caller.py", span=(3, 3),
        content=("    total = compute_fast(cfg)",),
        via="direct")
    assert adapt_operation(new_form, [_cand()]) == []
    # the boundary: a mixed content — one old use, one new-form
    # occurrence — rewrites ONLY the old use
    mixed = ReplayOperation(
        obligation_id="O19", file="caller.py", span=(3, 3),
        content=("    a = compute(cfg)",
                 "    b = compute_fast(ctx)"),
        via="direct")
    adapted = adapt_operation(mixed, [_cand()])
    assert adapted[0].content == ("    a = compute_fast(cfg)",
                                  "    b = compute_fast(ctx)")
    assert "1 site(s) rewritten" in adapted[0].evidence[4]


def test_the_ambiguity_flows_through_as_a_list():
    """Two candidates (the RP1-review ambiguity shape) adapt to TWO
    candidate operations — the solver's list, never collapsed."""
    adapted = adapt_operation(
        OP, [_cand(new="compute_fast"),
             _cand(new="compute_v2",
                   evidence=tuple(x.replace("compute_fast", "compute_v2")
                                  for x in EV))])
    assert [a.via for a in adapted] == [
        "transform:compute->compute_fast",
        "transform:compute->compute_v2"]
    assert adapted[0].content != adapted[1].content


def test_the_registry_source_the_flywheel_proactive():
    """A promoted rule matching the transport content adapts it —
    today's model-repaired shape becomes tomorrow's PLANNED
    adaptation, before the conflict exists."""
    entry = RegistryEntry(
        pattern_old="compute($v2, $v4)", pattern_new="compute($v2)",
        mechanism="model_operations", support=5, consistency=1.0)
    adapted = consult_registry(OP, [entry])
    assert len(adapted) == 1
    a = adapted[0]
    assert a.via == "registry:compute($v2, $v4)->compute($v2)"
    assert a.content == ("    total = compute(cfg)",
                         "    other = compute(ctx)")
    assert "promoted registry rule (support 5" in a.evidence[0]
    assert "2 site(s) adapted" in a.evidence[1]
    # a non-matching entry is honest silence
    other = RegistryEntry(
        pattern_old="unrelated($v2)", pattern_new="other($v2)",
        mechanism="m", support=3, consistency=1.0)
    assert consult_registry(OP, [other]) == []


def test_gather_deduplicates_and_orders():
    """Both sources gathered, deterministic order (the relation-
    attested walk candidates first, then the registry's), deduped
    by (via, content)."""
    entry = RegistryEntry(
        pattern_old="compute($v2, $v4)", pattern_new="compute($v2)",
        mechanism="model_operations", support=5, consistency=1.0)
    gathered = gather_adaptations(
        OP, walk_candidates=[_cand()], registry_entries=[entry])
    assert [g.via for g in gathered] == [
        "transform:compute->compute_fast",
        "registry:compute($v2, $v4)->compute($v2)"]
    # the same registry entry twice dedupes
    gathered2 = gather_adaptations(
        OP, walk_candidates=[], registry_entries=[entry, entry])
    assert len(gathered2) == 1


def test_the_bystander_rule_is_gated():
    """The review's catch — the M4 doctrine's plan-time analogue:
    a promoted rule matching a BYSTANDER occurrence in the
    transport content rewrites nothing when the obligation's symbol
    context says the problem is elsewhere; without a context the
    match stands alone (the caller's documented choice)."""
    from capybase.replay_plan import ReplayOperation as Op
    op = Op(
        obligation_id="O17", file="caller.py", span=(3, 3),
        content=("    total = compute(cfg, 11)",
                 "    log = format('x')"),
        via="direct")
    bystander = RegistryEntry(
        pattern_old="format($v2)", pattern_new="format2($v2)",
        mechanism="m", support=9, consistency=1.0)
    related = RegistryEntry(
        pattern_old="compute($v2, $v4)", pattern_new="compute($v2)",
        mechanism="m", support=5, consistency=1.0)
    symbols = ["compute"]        # the obligation's symbol context
    gated = consult_registry(op, [bystander, related],
                             symbols=symbols)
    assert [a.via for a in gated] == \
        ["registry:compute($v2, $v4)->compute($v2)"]
    # no context: both stand (the caller's choice, documented)
    ungated = consult_registry(op, [bystander, related])
    assert len(ungated) == 2


def test_rr16_29_punctuation_terminated_symbols_rewrite():
    """RR16-29: \\b demands a word character beyond the match — a C++
    operator overload (operator+, operator==) ends in punctuation and
    is followed by '(' or space, and a destructor (~MyClass) STARTS
    with punctuation after '::' — no boundary anywhere, so the
    adaptation silently counted 0 and the obligation kept the stale
    symbol via DIRECT_TRANSPORT. The RR14-33 lookaround law, second
    site: (?<!\\w)...(?!\\w)."""
    from capybase.plan_adapt import _rewrite_symbol
    # the victim: operator+ followed by '(' — pre-fix count 0
    assert _rewrite_symbol(
        "Complex operator+(Complex a, Complex b) {",
        "operator+", "operator+=") == ("Complex operator+=(Complex "
                                       "a, Complex b) {", 1)
    # the destructor: ~ after '::' and after whitespace
    assert _rewrite_symbol(
        "~MyClass::~MyClass() {}",
        "~MyClass", "~MyBase") == ("~MyBase::~MyBase() {}", 2)
    # identifier isolation is intact: foo never matches inside foobar
    assert _rewrite_symbol(
        "foo foobar barfoo", "foo", "qux") == ("qux foobar barfoo", 1)
    # end-to-end: the adaptation is EMITTED, not silently dropped
    cpp = ReplayOperation(
        obligation_id="O30", file="complex.cpp", span=(4, 4),
        content=("Complex operator+(Complex a) {",), via="direct")
    adapted = adapt_operation(
        cpp, [_cand(old="operator+", new="operator+=")])
    assert [a.via for a in adapted] == ["transform:operator+->operator+="]
    assert adapted[0].content == ("Complex operator+=(Complex a) {",)
    assert "1 site(s) rewritten" in adapted[0].evidence[4]


def test_rr16_29_review_operator_prefix_extensions_are_not_the_symbol():
    """ROUND-16 REVIEW CATCH: the lookaround boundary alone let
    'operator+' match inside the LONGER operators sharing its prefix
    — 'operator+=' rewrote to '<new>=' and 'operator++' to '<new>+'
    (probe pre-catch: count 1, the token mutilated; the pre-RR16-29
    \\b accidentally refused these). An operator-tailed old symbol
    now refuses the operator-continuation characters after the
    match; word-tailed symbols keep the plain boundary ('foo' still
    matches in 'foo=1' — assignment, not a symbol extension)."""
    from capybase.plan_adapt import _rewrite_symbol
    # the longer operators are NOT the symbol — untouched
    assert _rewrite_symbol(
        "auto x = a operator+= b;", "operator+", "OP") == (
        "auto x = a operator+= b;", 0)
    assert _rewrite_symbol(
        "auto y = a operator++ b;", "operator+", "OP") == (
        "auto y = a operator++ b;", 0)
    assert _rewrite_symbol(
        "auto z = a operator[]=(v);", "operator[]", "IDX") == (
        "auto z = a operator[]=(v);", 0)
    # the exact symbol still rewrites
    assert _rewrite_symbol(
        "Complex operator+(Complex a) {", "operator+", "operator+=") == (
        "Complex operator+=(Complex a) {", 1)
    # word-tailed symbols keep the plain boundary
    assert _rewrite_symbol(
        "foo=1 and foo = 2", "foo", "qux") == ("qux=1 and qux = 2", 2)


def test_rr21_09_replacement_symbols_are_literal_not_templates():
    """RR21-09 (fails pre-fix): _rewrite_symbol passed the new
    symbol as a STRING replacement — a re TEMPLATE — and the pattern
    has ZERO groups, so a replacement carrying a backslash crashed
    plan adaptation outright (live probe pre-fix:
    re.error 'invalid group reference 1' for a r'\\1_suffix'
    symbol) or silently rewrote to control characters (\\t/\\n in a
    Windows path). The callable replacement bypasses template
    parsing: every new symbol is LITERAL."""
    from capybase.plan_adapt import _rewrite_symbol
    # the crash victim: a group-reference-shaped symbol
    assert _rewrite_symbol(
        "call PATTERN_OLD now", "PATTERN_OLD", r"\1_suffix") == \
        ("call \\1_suffix now", 1)
    # the silent-corruption victim: backslash escapes stay literal
    assert _rewrite_symbol(
        "path here", "here", "C:\\test\\node") == \
        ("path C:\\test\\node", 1)
    assert _rewrite_symbol("use X;", "X", r"\g<1>\n\t") == \
        ("use \\g<1>\\n\\t;", 1)
    # control: the plain symbol rewrite is unchanged
    assert _rewrite_symbol("foo() + foobar", "foo", "bar") == \
        ("bar() + foobar", 1)


def test_rr24_48_pointer_to_member_and_star_continuations_refused():
    """RR24-48 (fails pre-fix): the operator-continuation refusal
    class missed * ^ ~ (series_lineage's _op_chars has them) —
    'operator->' matched inside the pointer-to-member
    'operator->*' and rewrote it to '<new>*' (probe pre-fix:
    'auto p = obj.get_ptr*(member);'), the same for 'operator*'
    inside 'operator**'. The full continuation set refuses."""
    from capybase.plan_adapt import _rewrite_symbol

    # victims: longer operators sharing the prefix are NOT rewritten
    assert _rewrite_symbol(
        "auto p = obj.operator->*(member);", "operator->",
        "get_ptr") == ("auto p = obj.operator->*(member);", 0)
    assert _rewrite_symbol(
        "x = a.operator**(b);", "operator*", "deref") == \
        ("x = a.operator**(b);", 0)

    # controls: the honest shorter operators still rewrite
    assert _rewrite_symbol(
        "auto q = obj.operator->();", "operator->", "get_ptr") == \
        ("auto q = obj.get_ptr();", 1)
    assert _rewrite_symbol(
        "x = a.operator*(b);", "operator*", "deref") == \
        ("x = a.deref(b);", 1)
    # the existing refusal legs stay refused
    assert _rewrite_symbol(
        "y = a.operator^=(2);", "operator^", "xor_op")[1] == 0
    assert _rewrite_symbol(
        "z = a.operator+=(1);", "operator+", "plus")[1] == 0
    # word-tailed symbols keep the plain boundary
    assert _rewrite_symbol("foo = 1;", "foo", "bar") == ("bar = 1;", 1)


def test_rf952_gather_threads_the_symbols_gate():
    """RF-952: consult_registry's relevance gate (the bystander
    filter) was unreachable from gather_adaptations — the aggregator
    never accepted or forwarded ``symbols``. Threaded now: a
    bystander entry is filtered out through the GATHER path exactly
    as through the direct path (the report's recipe)."""
    entry = RegistryEntry(
        pattern_old="compute($v2, $v4)", pattern_new="compute($v2)",
        mechanism="model_operations", support=5, consistency=1.0)
    # the bystander context: no symbol contains the rule's words
    gathered = gather_adaptations(
        OP, walk_candidates=[], registry_entries=[entry],
        symbols=("unrelated_sym",))
    assert gathered == [], gathered
    # the matching context retains the entry
    gathered2 = gather_adaptations(
        OP, walk_candidates=[], registry_entries=[entry],
        symbols=("total", "compute"))
    assert len(gathered2) == 1, gathered2
    assert gathered2[0].via == "registry:compute($v2, $v4)->compute($v2)"
