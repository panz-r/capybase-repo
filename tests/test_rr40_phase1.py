"""Round 40 (REVIEW-REPORT-28) Phase 1 pins — RR40-01..06.

Every victim was live-probed through the real production entries
before the fix (probe transcripts in the session); all pins were
stash-verified RED pre-fix with the controls green both sides.
"""

from __future__ import annotations

from types import SimpleNamespace as NS


def test_rr40_01_warnings_are_not_fatal_root_causes():
    """A runtime warning on stdout (third-party DeprecationWarning) is
    a derivative NONFATAL — pre-fix every _EXC_RE match was stamped
    severity="error"/root_cause and classify_delta read a passing
    candidate as CANDIDATE_REGRESSION."""
    from capybase.causal_validation import (
        effective_severity, parse_build_output)
    diags = parse_build_output(
        "UserWarning: pkg_resources is deprecated as an API.\n")
    assert diags, "the warning parses as a diagnostic"
    assert diags[0].severity == "warning"
    assert diags[0].role == "derivative"
    assert effective_severity(diags[0]) == "nonfatal"
    # control: a genuine runtime ERROR stays fatal root-cause
    errs = parse_build_output("ValueError: bad value\n")
    assert errs and errs[0].severity == "error"
    assert errs[0].role == "root_cause"
    assert effective_severity(errs[0]) == "fatal"


def test_rr40_02_fat_arrow_is_not_an_assignment():
    """Rust match arms: the '=' of '=>' was read as an assignment and
    the member access left of it was dropped as an LHS write
    (classify_line returned None)."""
    from capybase.investigation import classify_line
    arm = classify_line("val if val.is_valid => true,")
    assert arm is not None and arm.spelling == "is_valid", (
        "the match-guard member access seeds (pre-fix: dropped)")
    # controls (green both sides): a JS arrow whose member read sits
    # RIGHT of the arrow always seeded; a real assignment drops its
    # written LHS member and seeds only the RHS read
    js = classify_line("arr.filter(item => item.active)")
    assert js is not None and js.spelling == "active"
    rhs = classify_line("self.config = other.config;")
    assert rhs is not None and rhs.receiver == "other", (
        "the RHS read seeds, never the written self.config")
    assert classify_line("self.config = 5;") is None


def test_rr40_03_qualified_declarations_yield_the_name():
    """'pub fn ...' / 'static void ...' / 'unsafe fn ...' yielded the
    QUALIFIER as the name — the enclosing-name exclusion never fired
    and duplicate snippets re-sliced into the prompt budget."""
    from capybase.adapters.structural import declaration_name
    assert declaration_name("pub fn execute()") == "execute"
    assert declaration_name("static void cleanup()") == "cleanup"
    assert declaration_name("unsafe fn raw_read()") == "raw_read"
    assert declaration_name("pub(crate) fn helper()") == "helper"
    # controls: unqualified and python shapes unchanged
    assert declaration_name("def save(self, v):") == "save"
    assert declaration_name("class Config:") == "Config"


def test_rr40_04_top_level_structures_do_not_bind_to_functions():
    """A top-level multi-line dict after a def bound to that def —
    sibling container isolation corrupted. The walk stops at an
    indent-0 non-container statement (module top-level boundary)."""
    from capybase.change_accounting import _enclosing_container
    lines = ("def prior():\n"
             "    pass\n"
             "\n"
             "CONF = {\n"
             '    "a": 1,\n'
             "}\n").split("\n")
    idx = next(i for i, l in enumerate(lines) if '"a"' in l)
    assert _enclosing_container(lines, idx) is None, (
        "a line inside a top-level structure has no enclosing def "
        "(pre-fix: 'def prior():')")
    # control: a real nested structure still finds its def
    nested = ("def outer():\n"
              "    x = {\n"
              '        "k": 1,\n'
              "    }\n").split("\n")
    idx2 = next(i for i, l in enumerate(nested) if '"k"' in l)
    assert _enclosing_container(nested, idx2) == "def outer():"


def test_rr40_05_param_arity_masks_strings_and_shifts():
    """'1 << 4' opened bracket depth twice with no matching '>' —
    every later top-level comma was swallowed (arity undercount); a
    ',' inside a string literal counted (overcount). Both dropped
    valid near-name candidates from the arity intersection."""
    from capybase.search_expansion import _param_arity
    assert _param_arity("int a, Flag f = 1 << 4, int c") == 3
    assert _param_arity('const char *s, const char *sep = ","') == 2
    # controls: the template/tuple guard and void/empty laws stand
    assert _param_arity("A<T>, int") == 2
    assert _param_arity("void") == 0
    assert _param_arity("") == 0
    assert _param_arity("std::map<int, std::string> m, int n") == 2


def test_rr40_06_skeleton_deducted_and_trims_complete():
    """The skeleton block rides the prompt even in the drop-all branch
    but its tokens were never deducted — oversized files breached the
    window by ~400 tokens; and the drop flag ignored
    history/obligations/commit_intent/near-miss (silent trims).
    Census form (the seat is deep inside the prompt assembler)."""
    import inspect
    from capybase import resolution_engine as RE
    src = inspect.getsource(RE)
    i = src.index("available_for_augmentation = ")
    seg = src[i:i + 400]
    assert "_skeleton_tokens" in seg, (
        "the augmentation budget deducts the skeleton's tokens")
    i2 = src.index('if available_for_augmentation <= 0:')
    seg2 = src[i2:i2 + 700]
    for section in ("history", "obligations", "commit_intent",
                    "near_miss_block"):
        assert section in seg2, (
            f"the all-augmentations drop flag covers {section}")
