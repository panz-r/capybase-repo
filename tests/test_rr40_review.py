"""Round 40 REVIEW-PASS pins (the six-reviewer pass over RR40-01..38).

Each pin is RED against the round's committed fixes (HEAD 31d66e08)
unless its docstring says otherwise, and green after the review pass.
One pin is AUDIT COVERAGE for a fix that already landed (red only
against the pre-round tree): it replaces a census-only pin with a
behavioral one.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from types import SimpleNamespace as NS

import pytest


# ---------------------------------------------------------------------------
# RR40-05 — nested templates keep both closers
# ---------------------------------------------------------------------------

def test_rr40_05_nested_templates_count_every_parameter():
    """The round's '>>' neutralization deleted BOTH closers of a nested
    template — depth never returned to 0 and the next top-level comma
    was swallowed (A<B<int>>, int read as ONE parameter): the report's
    own harm, re-created for the commonest C++ shape."""
    from capybase.search_expansion import _param_arity
    assert _param_arity("A<B<int>>, int") == 2
    assert _param_arity("std::map<int, std::vector<int>> m, int n") == 2
    assert _param_arity("std::vector<std::map<int,int>> v, double x") == 2
    # the round's own victims stay fixed
    assert _param_arity("int a, Flag f = 1 << 4, int c") == 3
    assert _param_arity('const char *s, const char *sep = ","') == 2
    assert _param_arity("int a = (x >> 2), int b") == 2


# ---------------------------------------------------------------------------
# RR40-03 — the declared name, not a type or qualifier
# ---------------------------------------------------------------------------

def test_rr40_03_pointer_returns_and_remaining_qualifiers():
    """Pointer returns yielded the TYPE (char *make() -> 'char'), and
    async fn / export / public / constexpr / function / func yielded the
    keyword — the enclosing-name exclusion stayed blind."""
    from capybase.adapters.structural import declaration_name as dn
    assert dn("char *make()") == "make"
    assert dn("const char *name()") == "name"
    assert dn("static char *escape(const char *s)") == "escape"
    assert dn("struct foo *make()") == "make"
    assert dn("std::string name()") == "name"
    assert dn("async fn go()") == "go"
    assert dn("pub async fn run()") == "run"
    assert dn("export default function bar()") == "bar"
    assert dn("public void run()") == "run"
    assert dn("constexpr int f()") == "f"
    assert dn("func (r *T) Name() string {") == "Name"
    # controls: every shape that worked keeps its name; a statement is
    # never read as a declaration of its callee
    assert dn("def save(self, v):") == "save"
    assert dn("class C(Base):") == "C"
    assert dn("struct foo {") == "foo"
    assert dn("static void cleanup()") == "cleanup"
    assert dn("return foo(x);") == "return"
    assert dn("void Foo::bar(int x)") == "Foo"


# ---------------------------------------------------------------------------
# RR40-01 — a colon-less warning line is still a warning
# ---------------------------------------------------------------------------

def test_rr40_01_colonless_warning_is_nonfatal():
    """_EXC_RE admits 'RuntimeWarning overflow ...' (whitespace after the
    class) but the round's check required a colon — fatal root-cause."""
    from capybase.causal_validation import parse_build_output
    d = parse_build_output("RuntimeWarning overflow encountered in exp\n")
    assert d and (d[0].severity, d[0].role) == ("warning", "derivative")
    e = parse_build_output("MyWarningError: boom\n")
    assert e and e[0].severity == "error"


# ---------------------------------------------------------------------------
# RR40-06 — every rendered byte is in a budget term
# ---------------------------------------------------------------------------

_FNS = "\n".join(
    f"int function_number_{i}(int a, int b) {{ return a + b + {i}; }}"
    for i in range(400))


def _big_c_unit():
    from capybase.conflict_model import ConflictSide, ConflictUnit
    return ConflictUnit(
        session_id="s", step_index=0, path="big.c", language="c",
        unit_id="u",
        base=ConflictSide(label="BASE", text="int x = 0;\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="int x = 1;\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="int x = 2;\n"),
        original_worktree_text=_FNS, marker_span=(0, 1))


def _fit(primary):
    from capybase.conflict_model import TokenBudget
    from capybase.resolution_engine import _fit_to_budget
    budget = TokenBudget(total=2600, reserved_for_completion=256)
    res = _fit_to_budget(
        budget=budget, intro="I" * 300, contract="C" * 600,
        rules="R" * 600, sides_text="S" * 900, structural_anchor="",
        siblings_block="", deps="", few_shot="", primary_text=primary,
        unit=_big_c_unit())
    return budget, res


def test_rr40_06_skeleton_deduction_holds_the_window():
    """AUDIT COVERAGE (red against the pre-round tree; the round's only
    RR40-06 pin was source-census): an oversized C file's skeleton rides
    the prompt, and the trimmed prompt now fits the window — pre-round
    2,696 tokens against 2,344 available."""
    from capybase.conflict_model import estimate_tokens
    budget, res = _fit("\n".join(
        "int ctx_line_%d = %d;" % (i, i) for i in range(300)))
    *aug, trims, skel = res
    assert skel, "fixture contract: the skeleton rendered"
    total = (estimate_tokens("I" * 300 + "C" * 600 + "R" * 600) + 12
             + estimate_tokens("S" * 900) + estimate_tokens(skel)
             + estimate_tokens("".join(aug)))
    assert total <= budget.available


def test_rr40_06_compaction_gate_shares_the_cascade_cap():
    """The compaction gate kept the skeleton-blind total: in the band the
    skeleton occupies, comment compaction (keep the code, drop the
    prose) was skipped and the cascade TRUNCATED the surrounding code
    instead."""
    _budget, res = _fit("\n".join(
        f"int v{i} = {i};\n// note {i}" for i in range(155)))
    trims = res[9]
    assert [t["section"] for t in trims] == ["compaction"]


def test_rr40_06_sibling_resolutions_and_glue_are_accounted():
    """The sub-unit sibling-resolutions block (and the data block's own
    render glue) rendered into the prompt but sat in no budget term —
    HEAD's prompt ran 455 tokens past the window."""
    from capybase.conflict_model import TokenBudget, estimate_tokens
    from capybase.resolution_engine import _resolve_prompt_parts
    from tests.test_context_fit import _ctx, _unit
    u = _unit()
    u.structural_metadata["sibling_resolutions"] = [
        "def sibling_%d():\n    return %d\n" % (i, i) * 3 for i in range(40)]
    budget = TokenBudget(total=3000, reserved_for_completion=256)
    parts = _resolve_prompt_parts(u, _ctx(primary="\n".join(
        "ctx_line_%d = %d" % (i, i) for i in range(600))), budget=budget)
    assert "sibling_" in parts["data"], "fixture contract: the block rode"
    total = estimate_tokens(parts["intro"] + parts["data"]
                            + parts["contract"] + parts["rules"]) + 12
    assert total <= budget.available


# ---------------------------------------------------------------------------
# RR40-10 — every standalone compile seat asks the same question
# ---------------------------------------------------------------------------

@pytest.mark.skipif(shutil.which("g++") is None or shutil.which("gcc") is None,
                    reason="drives the real compilers")
def test_rr40_10_the_syntax_pre_check_parses_a_cpp_header_as_cpp(tmp_path):
    """A C++ .h header that the conflict language calls "c" must be
    compiled as C++ wherever a single file is compiled. The seat that
    still compiles a file alone is the syntax pre-check ahead of a build:
    gcc -std=c11 rejected ``template<...>``, ``namespace`` and ``std::``
    on sight, failing PASSING C++ candidates at the syntax gate. (The
    old default path — no compile database, no build command — is a
    refusal now; nothing is compiled there to get wrong.)"""
    import capybase.verification as V
    from capybase.verification import ValidationConfig, VerificationEngine
    seen: list = []
    real = V._compile_ccs

    def _rec(whole, **kw):
        seen.append((kw.get("std"), kw.get("suffix")))
        return real(whole, **kw)

    V._compile_ccs = _rec
    try:
        eng = VerificationEngine.default(
            ValidationConfig(cc_build_command="true"))
        hdr = ("#pragma once\nnamespace buf {\n"
               "template<typename T> class Buffer { T* data; };\n}\n")
        r = eng.verify_file("include/buffer.h", "c", hdr, [],
                            repo_root=str(tmp_path), whole_text=hdr)
        assert seen == [("c++17", ".cpp")]
        assert r.passed and r.features.get("syntax_passed") is True
        seen.clear()
        c = "int widget_count(void);\n"
        eng.verify_file("include/w.h", "c", c, [],
                        repo_root=str(tmp_path), whole_text=c)
        assert seen == [("c11", ".c")], "control: a C header stays C"
    finally:
        V._compile_ccs = real


def test_rr40_10_unit_gate_and_uppercase_header():
    """The per-unit CcsSyntaxValidator stamped its C++-ness from the
    language alone, and the sniff was case-sensitive ('.H' C++ headers
    compiled as C)."""
    from capybase.verification import _speaks_cpp
    cpp = "template<typename T> class Buffer { T* data; };\n"
    assert _speaks_cpp("c", "include/Buffer.H", cpp) is True
    assert _speaks_cpp("c", "src/m.c", cpp) is False
    import capybase.verification as V
    v = V.CcsSyntaxValidator.__new__(V.CcsSyntaxValidator)
    ctx = NS(unit=NS(language="c", path="include/buffer.h",
                     original_worktree_text=cpp),
             candidate=NS(resolved_text=cpp, model_name="m"),
             repo_root="", config=NS(repo_root=""))
    try:
        v.verify(ctx)
    except Exception:  # noqa: BLE001 — only the stamp is under test
        pass
    assert v._lang_is_cpp is True


# ---------------------------------------------------------------------------
# RR40-11 / RR40-12 — fail-safe line pops; no fused EOF line
# ---------------------------------------------------------------------------

def test_rr40_11_multi_statement_line_declines():
    """The callers pop the WHOLE line: `int a; int helper(void);` would
    delete the legitimate `int a;` with the misplaced declaration."""
    from capybase.verification import find_misplaced_declaration
    assert find_misplaced_declaration(
        "int g(void) {\n    int a; int helper(void);\n    return a;\n}\n",
        "x.c:2:12: error: invalid storage class for function 'helper'",
    ) is None
    assert find_misplaced_declaration(
        "int g(void) {\n    static int helper(void);\n    return 1;\n}\n",
        "x.c:2:5: error: invalid storage class for function 'helper'",
    ) == (1, "static int helper(void);")


def test_rr40_12_unterminated_destination_never_fuses():
    """The destination was the file's last line without a newline: the
    added line was appended after it, fused ('use std::io;use ...')."""
    from capybase.import_union import _add_separate_use_line, parse_use_leaves
    out, _ = _add_separate_use_line(
        "use std::io;", parse_use_leaves("use std::fmt;"),
        "mod x;\r\nuse std::io;")
    assert out == "mod x;\r\nuse std::io;\r\nuse std::fmt;"


# ---------------------------------------------------------------------------
# RR40-09 — every model-made merge exempts the file
# ---------------------------------------------------------------------------

def test_rr40_09_llm_provenances_exempt_the_file(monkeypatch, tmp_path):
    """The round's exemption read only the configured model id and
    model_context_merge: model_decomposed, llm_whole_file_region and
    micro_patch_repair merges were still wiped by the wholesale side."""
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    from capybase.composition_guard import composition_fallback
    from tests.test_composition_guard_r31 import (
        _compose, _era, _libuv_units, _victim_accepted)
    d, units = _libuv_units(tmp_path)
    accepted, texts = _victim_accepted(d, units)
    buffer = _compose(d, units, texts)
    for mn, prov in (("decomposed_resolve", "model_decomposed"),
                     ("micro", "llm_whole_file_region"),
                     ("x", "micro_patch_repair"),
                     ("x", "plain_llm+intent_coverage")):
        u, c = accepted[-1]
        mixed = accepted[:-1] + [(u, c.model_copy(
            update={"model_name": mn, "provenance": prov}))]
        assert composition_fallback(
            buffer, mixed, _era("current"), model_id="fake") is None, prov
    fb = composition_fallback(buffer, accepted, _era("current"),
                              model_id="fake")
    assert fb is not None and fb[1] == "composition_lossy_wholesale_fallback"


# ---------------------------------------------------------------------------
# RR40-08 — a probe that never reached the wire releases the circuit
# ---------------------------------------------------------------------------

def _open_budget(**kw):
    from capybase.decisions import Budget
    b = Budget(breaker_cooldown_seconds=30.0, breaker_failures=1, **kw)
    b._tick("u1", transport_failed=True, wall=0.1)
    b.breaker_opened_at = time.monotonic() - 35.0
    return b


class _Inner:
    ready = True
    config = NS(model="m")

    def __init__(self, mode):
        self.mode = mode

    def ask(self, question):
        from capybase.decisions import DecisionOutcome
        if self.mode == "raise":
            raise RuntimeError("client crashed before the wire")
        return DecisionOutcome(ok=False, error="local:too_big",
                               question=question, attempts=0)


def test_rr40_08_locally_refused_probe_releases_at_once():
    """Pre-review a probe refused locally (attempts == 0) held the
    circuit shut for a full cooldown — it proved nothing about the
    endpoint."""
    from capybase.decisions import CachedClient, DecisionQuestion
    b = _open_budget()
    CachedClient(_Inner("local"), budget=b).ask(
        DecisionQuestion(text="q?", options=["a", "b"]))
    assert b._probe_in_flight is False
    assert b.refusal("u1") is None, "the next ask probes immediately"


def test_rr40_08_raising_probe_keeps_the_flight():
    """MOVED LAW (second review pass): the first pass released the
    flight on ANY exception — but a client may touch the wire before
    raising (a custom transport, a post-wire event hook), and release
    re-admitted a probe per ask (six raising asks, six probes: the
    flood). A raise keeps the flight; its admission deadline bounds it
    to one cooldown."""
    from capybase.decisions import CachedClient, DecisionQuestion
    b = _open_budget()
    cc = CachedClient(_Inner("raise"), budget=b)
    admitted = 0
    for k in range(6):
        try:
            cc.ask(DecisionQuestion(text=f"q{k}?", options=["a", "b"]))
        except RuntimeError:
            admitted += 1
    assert admitted == 1
    assert b.refusal("u1") == "budget:circuit_open"


def test_rr40_08_gate_refused_ask_never_holds_the_flight():
    """The round admitted the probe BEFORE the question/wall gates — an
    ask refused by an exhausted session budget still took the flight
    and re-armed the clock."""
    b = _open_budget(questions_per_session=1)
    assert b.refusal("u1") == "budget:session_questions_exhausted"
    assert b._probe_in_flight is False


# ---------------------------------------------------------------------------
# RR40-15 — the escaper at scale, and fake keys inside code
# ---------------------------------------------------------------------------

def test_rr40_15_long_changes_array_parses():
    """The round's search recursed once per code field: a 500-entry
    changes array with one bare-quote entry raised RecursionError
    through parse_resolution_json (the pre-round escaper parsed it)."""
    from capybase.adapters.parsers import parse_resolution_json
    items = [f'{{"search": "a{i}", "replace": "b{i}"}}' for i in range(500)]
    items[480] = '{"search": "f("x", 1)", "replace": "g("y", 2)"}'
    data, _ = parse_resolution_json(
        '{"changes": [' + ", ".join(items) + '], "explanation": "bulk"}')
    assert len(data["changes"]) == 500
    assert data["changes"][480] == {"search": 'f("x", 1)',
                                    "replace": 'g("y", 2)'}


def test_rr40_15_fake_code_field_key_inside_code_never_truncates():
    """Code holding a dict whose key is itself a code-field name
    ("reason", "explanation", ...) minted an extra decoded key, out-
    scored the correct parse, and shipped the truncation on the STRICT
    tier with no warning."""
    from capybase.adapters.parsers import parse_resolution_json
    for key in ("reason", "explanation", "code", "diff"):
        data, _ = parse_resolution_json(
            '{"code": "d = {"a": "x", "' + key + '": "y"}", "e": 1}')
        assert data == {"code": 'd = {"a": "x", "' + key + '": "y"}',
                        "e": 1}, key


# ---------------------------------------------------------------------------
# RR40-16 — container-scoped, masked body comparison
# ---------------------------------------------------------------------------

def test_rr40_16_same_method_name_in_different_classes_merges():
    """Two sides each adding a DIFFERENT class with its own __init__
    were compared as one function and declined — the member-union case
    the merge exists for (pre-round: merged)."""
    from capybase.structural_resolver import _try_convergent_addition_merge
    cur = ("import os\n\nclass Cache:\n    def __init__(self):\n"
           "        self.a = 1\n\n    def size(self):\n        return 0\n")
    rep = ("import os\n\nclass Store:\n    def __init__(self):\n"
           "        self.b = 2\n\n    def size(self):\n        return 0\n")
    assert _try_convergent_addition_merge("import os\n", cur, rep) is not None


def test_rr40_16_body_walk_is_masked_and_brace_heads_exact():
    """A brace in a char literal ended the body early (divergence after
    it went unseen), and a Python head with a dict default (`def f(x={}):`)
    took the brace branch and compared heads only — divergent bodies
    merged as one function."""
    from capybase.structural_resolver import (
        _function_bodies, _try_convergent_addition_merge)
    assert list(_function_bodies(
        ["void f(void) {", "    char c = '}';", "    a();", "}"]).values()
    ) == ["void f(void) {\nchar c = '}';\na();\n}"]
    assert _try_convergent_addition_merge(
        "import os\n", "import os\n\ndef f(x={}):\n    return 1\n",
        "import os\n\ndef f(x={}):\n    return 2\n") is None


# ---------------------------------------------------------------------------
# RR40-23 / RR40-24 / RR40-37 — loop-invariant sets; any failure shape
# ---------------------------------------------------------------------------

def test_rr40_23_side_sets_tokenized_once(monkeypatch):
    """The round re-tokenized all three side texts per identifier (a
    4000-line unit with 200 terminal identifiers: 0.006s -> 1.7s)."""
    import capybase.edit_patterns as E
    calls = []
    real = E._ident_set_of
    monkeypatch.setattr(E, "_ident_set_of",
                        lambda t: calls.append(1) or real(t))
    big = "\n".join(f"int v{i} = {i};" for i in range(400))
    cand = "\n".join(f"    return v{i};" for i in range(100))
    E._has_undeclared_side_local_identifier(cand, big, big, big)
    assert len(calls) == 3


def test_rr40_24_37_every_failure_shape_signs_without_crashing():
    """Tuple/dict failures and non-str messages still crashed the
    no-progress signature (_error_class's .lower()) and the micro-CEGIS
    signature injection (re on a tuple)."""
    from capybase.diagnostic_text import _hard_failure_signature
    from capybase.micro_ops import _try_signature_injection
    for f in (("syntax", "line 3: boom"), {"message": "x"},
              NS(validator="v", message=5)):
        assert _hard_failure_signature([f])
    assert _try_signature_injection(
        "int x;\n", [("a", "b")], [], target_path="x.c") == (None, [])


# ---------------------------------------------------------------------------
# RR40-25 — the closer rides the line it precedes
# ---------------------------------------------------------------------------

def test_rr40_25_mixed_file_closer_takes_its_neighbors_ending():
    """The file-wide CRLF test made the inserted closer a CRLF line in
    the LF region of a mixed file."""
    from capybase.diagnostic_text import _try_boundary_glue
    out = _try_boundary_glue(
        "def f():\n    '''Doc of f\r\n    body text\n"
        "    '''Second doc.'''\n    return 1\n")
    assert out == ("def f():\n    '''Doc of f\r\n    body text\n'''\n"
                   "    '''Second doc.'''\n    return 1\n")


# ---------------------------------------------------------------------------
# RR40-28 — normalization only where it is the resurrection's
# ---------------------------------------------------------------------------

def test_rr40_28_whitespace_normalization_keeps_tokens_apart():
    """The fused join equated `return foo bar` with `return foobar`
    (RR16-15 calibrated to a space-join for exactly this) — new
    resurrection findings, and SAFE_STOPs, on token-different lines."""
    from capybase.merge_intent import _coverage_against
    assert _coverage_against(
        ["return foo bar", "x = 1", "y = 2"],
        ["return foobar", "x=1", "y = 2"]) < 0.5


def test_rr40_28_one_equality_across_the_three_legs():
    """MOVED LAW (second review pass): the first pass normalized only the
    result-coverage leg and made the surviving-twin and stability legs
    exact — a deletion that HELD while a re-indented twin survives, and
    a re-indented MOVE kept by the merge, both read as resurrections
    (SAFE_STOPs on correct merges). One equality serves every leg; the
    resurrected re-indented block still flags. (A deleted copy
    resurrected while its re-indented twin survives is RR32-11's
    documented blind spot — the sum cannot tell the copies apart.)"""
    from capybase.merge_intent import detect_resurrection
    fn = "def compute():\n    a = 1\n    b = 2\n    return a + b\n"
    nested = ("class ns:\n    def compute():\n        a = 1\n"
              "        b = 2\n        return a + b\n")
    # the deletion held — the result carries only the surviving twin
    assert detect_resurrection(fn + nested, nested, nested) == []
    # the deleting side MOVED fn into a class; the merge kept the move
    base = "x = 1\n" + fn + "y = 2\n"
    moved = "x = 1\ny = 2\n" + nested
    assert detect_resurrection(base, moved, moved) == []
    # the finding's victim still flags
    res = "x = 1\ny = 2\n" + nested.replace("class ns:\n", "if True:\n")
    assert detect_resurrection(base, "x = 1\ny = 2\n", res) != []


# ---------------------------------------------------------------------------
# RR40-31 / RR40-33 / RR40-35 — receiver attrs, curly quotes, CRLF restore
# ---------------------------------------------------------------------------

def test_rr40_31_attributed_receiver_is_a_method():
    from capybase.cross_unit import _scan_fn_definitions
    assert _scan_fn_definitions(
        'impl Foo {\n    fn update(#[cfg(feature = "f")] self, x: i32) {}\n}'
    ) == []


def test_rr40_33_typographic_quotes_anchor_the_local_cut():
    """gcc in a UTF-8 locale quotes with U+2018/U+2019 — the local-line
    leg's name anchor was ASCII-only and declined."""
    from capybase.verification import _try_eradicate_duplicate_definitions
    t = "int f(void) {\n    int tokens = 1;\n    int tokens = 2;\n    return tokens;\n}\n"
    for msg in ("x.c:3:9: error: redefinition of \u2018tokens\u2019",
                "x.c:3:9: error: redeclaration of \u2018int tokens\u2019"):
        assert _try_eradicate_duplicate_definitions(t, msg, "c") == (
            "int f(void) {\n    int tokens = 1;\n    return tokens;\n}\n")


def test_rr40_35_crlf_restore_keeps_the_splice_convention():
    """The restore leg inserted an LF line into an all-CRLF splice (the
    round's \\r-blind sets stripped it; pre-round kept it)."""
    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit, VerificationFailure)
    from capybase.deterministic_rungs import _try_side_consistency_repair
    side = "int foo() {\r\n    int a = 1;\r\n    return a;\r\n}\r\n"
    u = ConflictUnit(
        session_id="s1", step_index=0, unit_id="u1", path="foo.c",
        language="c", original_worktree_text="foo",
        base=ConflictSide(label="BASE", text=side),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=side),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=side),
        marker_span=None)
    text = "int foo() {\r\n    return a;\r\n}\r\n"
    c = CandidateResolution(candidate_id="c", unit_id="u1", model_name="m",
                            prompt_version="p", resolved_text=text)
    out = _try_side_consistency_repair(
        [VerificationFailure(validator="compiler", severity="error",
                             message="foo.c:2:5: error: 'a' undeclared")],
        text, [(u, c)], 0)
    assert out is not None and out[0][1].resolved_text == side
