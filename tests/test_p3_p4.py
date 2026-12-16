"""Sprint-22 P3 + P4 — extreme-asymmetry fast path + insertion-within-deletion."""

from __future__ import annotations

from types import SimpleNamespace

from capybase.structural_resolver import (
    _try_insertion_within_deletion,
    resolve_structurally,
)
from capybase.orchestrator import Orchestrator


# ---------------------------------------------------------------------------
# P4: insertion-within-deletion (pure function)
# ---------------------------------------------------------------------------

BASE_IMPORTS = "\n".join([
    "import os",
    "import sys",
    "import typing",
    "import json",
    "import logging",
    "import functools",
    "import collections",
    "",
    "def app():",
    "    return 1",
])

# current: deletes the import block (pure deletion)
CUR_DELETION = "\n".join([
    "import json",
    "",
    "def app():",
    "    return 1",
])

# replayed: adds one import INSIDE the deleted block's span
REP_INSERTION = BASE_IMPORTS.replace(
    "import json\n", "import json\nimport urllib.parse\n")


def test_insertion_within_deletion_resolves():
    """The deleting side wins; the self-contained insertion survives."""
    out = _try_insertion_within_deletion(
        BASE_IMPORTS, CUR_DELETION, REP_INSERTION)
    assert out is not None
    assert "import urllib.parse" in out  # the insertion survived
    lines = out.splitlines()
    # the deletion was honored (most of the old imports are gone)
    assert "import os" not in out or "import os" == lines[0].strip()


def test_dependent_insertion_declines():
    """When the inserted line references a name defined in the deleted
    block, the shape is genuinely ambiguous — decline."""
    base = "\n".join([
        "class Handler:",
        "    def process(self):",
        "        return 1",
        "    def cleanup(self):",
        "        pass",
        "",
        "def main():",
        "    return None",
    ])
    deleter = "\n".join([  # deletes the class (pure deletion)
        "def main():",
        "    return None",
    ])
    # RR47-56 (RF-936): the old inserter MODIFIED a line (`return 1`
    # -> `return 2`), so the PURITY guard declined before the named
    # dependent-name gate was ever reached — the `if out is not None:`
    # body was dead (probed by the round; deleting the entire
    # dependent-name check would not have failed this test). The
    # fixture is a PURE insertion now: existing lines unchanged, one
    # added method whose body REFERENCES the deleted block's name.
    inserter = "\n".join([
        "class Handler:",
        "    def process(self):",
        "        return 1",  # UNCHANGED — the purity guard passes
        "    def cleanup(self):",
        "        pass",
        "    def close(self):",
        "        return Handler()",  # the insertion's dependency
        "",
        "def main():",
        "    return None",
    ])
    out = _try_insertion_within_deletion(base, deleter, inserter)
    assert out is None, (
        f"the dependent insertion must decline at the named gate — "
        f"the spliced result would reference the deleted block's "
        f"name;\n{out!r}")
    # the control: a pure insertion referencing NOTHING deleted
    # resolves (the gate is the only difference)
    independent = "\n".join([
        "class Handler:",
        "    def process(self):",
        "        return 1",
        "    def cleanup(self):",
        "        pass",
        "    def note(self):",
        "        return 42",
        "",
        "def main():",
        "    return None",
    ])
    ok = _try_insertion_within_deletion(base, deleter, independent)
    assert ok is not None and "def note" in ok, ok


def test_commented_out_deleted_binding_does_not_decline_cpp():
    """The rule blanked the deleted block and the insertion with NO
    language — Family B (`#` comments) by default — so on a C-family
    unit a declaration commented out inside a /* */ block stayed
    readable and minted a phantom binding; an insertion referencing the
    name declined as dependent on deleted content (over-decline only:
    the deflection is visible in the dispatch, where the token rule
    owns the shape instead). The blankers see the unit's language now;
    a REAL binding in the deleted block still declines."""
    from capybase.conflict_model import ConflictSide, ConflictUnit

    def _cpp_unit(base, cur, rep):
        return ConflictUnit(
            session_id="s", step_index=1, path="f.cpp", language="cpp",
            unit_id="f.cpp:1:0", unit_kind="text_marker_block",
            base=ConflictSide(label="BASE", text=base),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
            original_worktree_text=base,
            marker_span=(0, len(base.splitlines())))

    block = ["line_a();", "line_b();", "/*", "cfg = build_cfg();", "*/",
             "line_e();", "line_f();", "line_g();", "end_marker();"]
    base = "\n".join(block) + "\n"
    deleter = "end_marker();\n"          # deletes the block, comment included
    inserter = "\n".join(
        block[:-1] + ["use_cfg(cfg);", "end_marker();"]) + "\n"
    # end-to-end: the salvage (not a later rung) owns the shape
    unit = _cpp_unit(base, deleter, inserter)
    result = resolve_structurally(unit)
    assert result.rule == "insertion_within_deletion", result.rule
    assert "use_cfg(cfg);" in result.text
    assert "line_a();" not in result.text   # the deletion is honored
    # the rule itself resolves the same shape with the unit's language
    out = _try_insertion_within_deletion(base, deleter, inserter, lang="cpp")
    assert out is not None and "use_cfg(cfg);" in out
    # control: a REAL binding in the deleted block still declines
    block2 = ["line_a();", "line_b();", "cfg = build_cfg();", "line_d();",
              "line_e();", "line_f();", "line_g();", "line_h();",
              "end_marker();"]
    base2 = "\n".join(block2) + "\n"
    deleter2 = "end_marker();\n"
    inserter2 = "\n".join(
        block2[:-1] + ["use_cfg(cfg);", "end_marker();"]) + "\n"
    assert _try_insertion_within_deletion(
        base2, deleter2, inserter2, lang="cpp") is None


def test_commented_out_declaration_keyword_does_not_decline_cpp():
    """The name union's second leg — the fallback declaration-keyword
    regex — rides the SAME blanked deleted block the extractor gets.
    The regex on the RAW block minted ``Widget`` from a declaration
    commented out in a ``/* */`` block (the blankers only ever covered
    the extractor leg), and an insertion referencing the name declined
    as dependent on deleted content — over-decline only: the salvage
    is self-contained, and the deflection is visible in the dispatch,
    where the token rule owns the shape."""
    base = "\n".join([
        "render_frame();",
        "/* class Widget {}; */",
        "/* spare one */",
        "/* spare two */",
        "/* spare three */",
        "/* spare four */",
        "show_frame();",
    ])
    deleter = "render_frame();\nshow_frame();\n"
    # a PURE insertion: every base line kept, the reference added
    # strictly inside the deleted span (before the first survivor)
    inserter = "\n".join([
        "render_frame();",
        "/* class Widget {}; */",
        "/* spare one */",
        "/* spare two */",
        "/* spare three */",
        "/* spare four */",
        "Widget view;",
        "show_frame();",
    ]) + "\n"
    out = _try_insertion_within_deletion(
        base, deleter, inserter, lang="cpp")
    assert out is not None, (
        "a declaration inside a comment is not a binding — the insertion "
        f"must not decline as dependent on deleted content: {out!r}")
    assert "Widget view;" in out


def test_no_deletion_declines():
    """No pure-deletion block on either side — decline."""
    base = "a\nb\nc\nd\ne\n"
    cur = "a\nB\nc\nd\ne\n"
    rep = "a\nb\nC\nd\ne\n"
    assert _try_insertion_within_deletion(base, cur, rep) is None


def test_rule_wired_in_ladder():
    """resolve_structurally returns insertion_within_deletion for the
    flask-0006 shape."""
    unit = _mk_unit(BASE_IMPORTS, CUR_DELETION, REP_INSERTION)
    result = resolve_structurally(unit)
    assert result is not None and result.text is not None
    assert result.rule == "insertion_within_deletion"
    assert "urllib.parse" in result.text


# RR-N-24 — the per-block law. Two deletion blocks around a TWO-line
# surviving gap (json/json2); the old min/max zone spanned the gap
# and spliced every capture at the ZONE's start.
BASE_TWO_BLOCK = "\n".join([
    "import os",           # 0 ┐ block 1 (0,3)
    "import sys",          # 1 │
    "import typing",       # 2 ┘
    "import json",         # 3 ┐ survivors (the gap)
    "import json2",        # 4 ┘
    "import logging",      # 5 ┐ block 2 (5,8)
    "import functools",    # 6 │
    "import collections",  # 7 ┘
    "def app():",          # 8
    "    return 1",        # 9
])
CUR_TWO_BLOCK = "\n".join([   # keeps the gap + tail; deletes 6 lines
    "import json",
    "import json2",
    "def app():",
    "    return 1",
])


def test_rr_n24_insertion_in_second_block_not_hoisted():
    """The anti-hoisting discriminator: an insertion strictly inside
    the SECOND block splices at THAT block's site (after the
    surviving gap lines) — the old zone splice hoisted it to the
    zone's start, above the survivors it never touched."""
    inserter = BASE_TWO_BLOCK.replace(
        "import functools\n", "import functools\nimport urllib.parse\n")
    out = _try_insertion_within_deletion(
        BASE_TWO_BLOCK, CUR_TWO_BLOCK, inserter)
    assert out is not None
    assert out.index("import urllib.parse") > out.index("import json2")
    assert "import os" not in out and "import logging" not in out


def test_rr_n24_gap_anchored_insertion_declines():
    """An insertion anchored BETWEEN two surviving lines belongs to
    the gap, not to any deletion block — the old zone captured and
    hoisted it; the honest per-block rule declines the whole shape
    (neither misplaced nor silently dropped — the LLM handles it)."""
    inserter = BASE_TWO_BLOCK.replace(
        "import json\n", "import json\nimport urllib.parse\n")
    # anchor sits between json (survivor) and json2 (survivor)
    out = _try_insertion_within_deletion(
        BASE_TWO_BLOCK, CUR_TWO_BLOCK, inserter)
    assert out is None


def test_rr_n24_first_block_insertion_lands_at_block_start():
    """The canonical placement preserved: an insertion inside block 1
    splices at block 1's site (the top) — first line of the result."""
    inserter = BASE_TWO_BLOCK.replace(
        "import os\n", "import os\nimport urllib.parse\n")
    out = _try_insertion_within_deletion(
        BASE_TWO_BLOCK, CUR_TWO_BLOCK, inserter)
    assert out is not None
    assert out.splitlines()[0] == "import urllib.parse"


def test_rr_n24_out_of_zone_insertion_declines_no_silent_drop():
    """One insertion inside a block + one anchored outside the
    deletions altogether: the old code FIRED and silently dropped
    the outside one (only zone-captured lines were spliced); the
    per-block rule declines — nothing is applied half-way."""
    inserter = BASE_TWO_BLOCK.replace(
        "import functools\n",
        "import functools\nimport urllib.parse\n")
    inserter = inserter + "import zlib\n"   # appended at EOF
    out = _try_insertion_within_deletion(
        BASE_TWO_BLOCK, CUR_TWO_BLOCK, inserter)
    assert out is None


def test_insertion_within_deletion_declines_impure_deleter():
    """A deleter that also inserts lines before the deleted block shifts
    _deleter_pos's delete-only arithmetic and would splice the rescued
    insertion before surviving neighbors. Decline unless the deleter's
    opcodes are equal/delete only."""
    base = "\n".join(["a", "b", "c", "d", "e", "f", "g", "h", "i", "j"]) + "\n"
    deleter = "\n".join(["a", "X", "b", "i", "j"]) + "\n"
    inserter = (
        "\n".join(["a", "b", "c", "d", "new1", "e", "f", "g", "h", "i", "j"])
        + "\n"
    )
    assert _try_insertion_within_deletion(base, deleter, inserter) is None
    assert _try_insertion_within_deletion(base, inserter, deleter) is None


def _mk_unit(base: str, cur: str, rep: str):
    from capybase.conflict_model import ConflictSide, ConflictUnit
    return ConflictUnit(
        session_id="s", step_index=1, path="f.py", language="python",
        unit_id="f.py:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=base, marker_span=(0, len(base.splitlines())),
    )


# ---------------------------------------------------------------------------
# P3: extreme-asymmetry fast path (orchestrator wiring)
# ---------------------------------------------------------------------------



class TestMacroArmOverloadNotDuplicate:
    """The rust dup detector must not fire on macro_rules! arm overloads.

    sea-orm-0017: the detector counted the identical signature lines of
    ONE macro's arms ($kind / Option<$kind> / Option<Option<$kind>>) as
    duplicate top-level definitions — firing on the pristine CURRENT
    side AND the human oracle, which summoned the dup-pathology takeover
    on a healthy merge and forced a one-sided swap.
    """

    def test_macro_arms_are_not_duplicates(self):
        from capybase.orchestrator import _shared_context_duplicate_definitions
        macro = """macro_rules! impl_conv {
    ($kind: ty, $wrap: ident) => {
        impl Conv<$kind> for $kind {
            fn convert(self) -> Value<$kind> {
                $wrap(self)
            }
        }

        impl Conv<Option<$kind>> for Option<$kind> {
            fn convert(self) -> Value<$kind> {
                match self {
                    Some(v) => $wrap(v),
                    None => unreachable!(),
                }
            }
        }
    };
}
impl_conv!(u32, set);
"""
        assert _shared_context_duplicate_definitions(macro, "rust") == []

    def test_real_top_level_duplicate_still_fires(self):
        from capybase.orchestrator import _shared_context_duplicate_definitions
        real = "fn dup_fn() -> u32 {\n    1\n}\n\nfn other() {\n}\n\nfn dup_fn() -> u32 {\n    9\n}\n"
        assert _shared_context_duplicate_definitions(real, "rust") == [
            "fn dup_fn() -> u32 {"]

    def test_0017_oracle_shape_clean(self):
        import json
        from pathlib import Path
        from capybase.orchestrator import _shared_context_duplicate_definitions
        case = json.loads((Path(__file__).parent.parent / "extracted-testdata"
                           / "realworld" / "sea-orm-history-0017.json").read_text())
        for name in ("current", "expected_resolved"):
            assert _shared_context_duplicate_definitions(
                case[name], "rust") == []


class TestDuplicateDetectorScopedRepeats:
    """The detector's three legal-repeat classes (each found via a corpus
    oracle it wrongly fired on): scoped signatures, preprocessor
    alternatives, and python entirely (redefinition is legal shadowing).
    Plus the balance guard for depth-fooling text."""

    def test_rust_impl_scoped_repeats(self):
        from capybase.orchestrator import _shared_context_duplicate_definitions
        impls = ("impl Debug for A {\n    fn fmt(&self) {}\n}\n\n"
                 "impl Debug for B {\n    fn fmt(&self) {}\n}\n")
        assert _shared_context_duplicate_definitions(impls, "rust") == []

    def test_c_preprocessor_alternatives(self):
        from capybase.orchestrator import _shared_context_duplicate_definitions
        alt = ("#ifdef HAVE_BACKTRACE\nvoid setup(void) {\n}\n"
               "#else\nvoid setup(void) {\n}\n#endif\n")
        assert _shared_context_duplicate_definitions(alt, "c") == []

    def test_c23_preprocessor_alternatives(self):
        """C23's ``#elifdef``/``#elifndef`` are else arms too: two
        definitions in legal alternative arms are not co-active."""
        from capybase.orchestrator import _shared_context_duplicate_definitions
        arm = ("#if defined(HAVE_A)\nvoid setup(void) {\n}\n"
               "%s\nvoid setup(void) {\n}\n#endif\n")
        for directive in ("#elifdef HAVE_B", "#elifndef HAVE_B"):
            assert _shared_context_duplicate_definitions(
                arm % directive, "c") == [], directive

    def test_python_never_fires(self):
        from capybase.orchestrator import _shared_context_duplicate_definitions
        shadow = ("def index():\n    pass\n\n\ndef index():\n    pass\n")
        assert _shared_context_duplicate_definitions(shadow, "python") == []

    def test_unbalanced_text_declines(self):
        # serde-0001's class: raw strings fool the depth count; an
        # unbalanced file means the counts are unreliable — decline.
        from capybase.orchestrator import _shared_context_duplicate_definitions
        # A MULTI-LINE raw string: the single-line literal stripping
        # cannot see across the newline, its interior brace shifts the
        # count, and the EOF balance is non-zero — decline.
        unbalanced = ('static Q: &str = r#"\n'
                      "}\n"
                      '"#;\n'
                      "fn dup() -> u32 {\n}\n\nfn dup() -> u32 {\n}\n")
        assert _shared_context_duplicate_definitions(unbalanced, "rust") == []

    def test_corpus_oracles_all_clean(self):
        import json as _json
        from pathlib import Path as _P
        from capybase.orchestrator import _shared_context_duplicate_definitions
        from capybase.conflict_extractor import detect_language
        root = _P(__file__).parent.parent / "extracted-testdata" / "realworld"
        fired = 0
        for f in sorted(root.glob("*.json")):
            d = _json.loads(f.read_text())
            lang = detect_language(d.get("conflict_path") or "")
            for k in ("current", "replayed", "expected_resolved"):
                if _shared_context_duplicate_definitions(d[k], lang):
                    fired += 1
        assert fired == 0, f"{fired} corpus oracle/side fires remain"


class TestPreexistingParseErrorExcuse:
    """sqlite-0039 (EXTEND-80): tool/lempar.c is a LEMON TEMPLATE — not
    valid C by construction; the pristine sides and the human oracle all
    fail gcc -fsyntax-only at the same '%' token. The per-unit gate
    hard-failed parse errors with no baseline delta, killing
    oracle-perfect merges. The C validator now excuses a parse error a
    pristine side reproduces identically."""

    def _unit_with_sides(self, current: str, replayed: str):
        from capybase.conflict_model import ConflictSide, ConflictUnit
        return ConflictUnit(
            session_id="s", step_index=0, path="t.c", unit_id="u",
            language="c",
            base=ConflictSide(label="BASE", text=""),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
            original_worktree_text=current,
        )

    def _verify(self, unit, cand):
        from capybase.verification import (
            CcsSyntaxValidator, VerificationContext, ValidationConfig)
        return CcsSyntaxValidator().verify(VerificationContext(
            unit=unit, candidate=cand, config=ValidationConfig()))

    def test_lemon_template_class_excused(self):
        from capybase.verification import CcsSyntaxValidator
        from capybase.conflict_model import CandidateResolution
        template = "%directive syntax\nint ok(void) {\n  return 1;\n}\n%end\n"
        unit = self._unit_with_sides(template, template)
        cand = CandidateResolution(
            candidate_id="c", unit_id="u", model_name="m",
            prompt_version="v", resolved_text=template)
        res = self._verify(unit, cand)
        assert res.passed
        # s27-44: the wording generalized from "parse error" to "error" when
        # the excuse moved to the shared base — the era-syntax class (tikv's
        # box) isn't a parse error, just pre-existing.
        assert "pre-existing error excused" in res.message

    def test_new_parse_error_still_fails(self):
        from capybase.verification import CcsSyntaxValidator
        from capybase.conflict_model import CandidateResolution
        good = "int ok(void) {\n  return 1;\n}\n"
        broken = "int ok(void) {\n  return 1;\n}\nint bad = %%%;\n"
        unit = self._unit_with_sides(good, good)
        cand = CandidateResolution(
            candidate_id="c", unit_id="u", model_name="m",
            prompt_version="v", resolved_text=broken)
        res = self._verify(unit, cand)
        assert not res.passed

    def test_last_error_line_normalizes_paths(self):
        from capybase.verification import _last_error_line
        msg = "syntax check failed:\n/tmp/tmpabc123.c:27:1: error: expected identifier"
        out = _last_error_line(msg)
        assert out == "<file>:27:1: error: expected identifier"

    def _unit_with_span(self, worktree: str, span):
        """A marker-block unit (the excuse tests above use whole-file units;
        the set-form tests need the splice)."""
        from capybase.conflict_model import ConflictSide, ConflictUnit
        return ConflictUnit(
            session_id="s", step_index=0, path="t.c", unit_id="u",
            language="c",
            base=ConflictSide(label="BASE", text=""),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
            original_worktree_text=worktree, marker_span=span,
        )

    def test_set_form_new_error_below_preexisting_not_excused(self):
        """A pre-existing template error ABOVE the block must not excuse a
        NEW parse error the candidate introduces below it. (The directive is
        semicolon-terminated so gcc's error recovery completes before the
        block — with a bare ``%directive`` the recovery swallows the whole
        function and the new error is unobservable behind the old one.)"""
        from capybase.verification import CcsSyntaxValidator
        from capybase.conflict_model import CandidateResolution
        worktree = (
            "%directive;\n"
            "int ok(void) {\n"
            "<<<<<<<\n"
            "  return 1;\n"
            "=======\n"
            "  return 2;\n"
            ">>>>>>>\n"
            "}\n"
            "%end;\n"
        )
        unit = self._unit_with_span(worktree, (2, 6))
        # New parse error inside the resolved block.
        cand = CandidateResolution(
            candidate_id="c", unit_id="u", model_name="m",
            prompt_version="v", resolved_text="  int x = ;")
        res = self._verify(unit, cand)
        assert not res.passed

    def test_set_form_shifted_preexisting_error_excused(self):
        """A pre-existing error BELOW the block still excuses a clean
        candidate even when the splice SHIFTS its line — the multiset keys
        on the message, not the position."""
        from capybase.verification import CcsSyntaxValidator
        from capybase.conflict_model import CandidateResolution
        worktree = (
            "int ok(void) {\n"
            "<<<<<<<\n"
            "  return 1;\n"
            "=======\n"
            "  return 2;\n"
            ">>>>>>>\n"
            "}\n"
            "%directive;\n"
        )
        unit = self._unit_with_span(worktree, (1, 5))
        # Two resolved lines vs the 1-line block bodies — the % error shifts
        # lines, but the message multiset is identical to the baseline's.
        cand = CandidateResolution(
            candidate_id="c", unit_id="u", model_name="m",
            prompt_version="v", resolved_text="  return 3;\n  int y = 0;")
        res = self._verify(unit, cand)
        assert res.passed
        assert "pre-existing error excused" in res.message


class TestRenameExclusiveScoping:
    """EXTEND-85: the rename-type exclusive rule fired on sibling
    DEFINITIONS sharing a signature (schema.rs's table fns) and on CALL
    lines (their ``(store).await?;`` suffix matches every sibling call) —
    marking genuine additions exclusive and gating them out of the
    deterministic closure. The rule now skips item definitions and
    invocation lines."""

    def test_sibling_fns_not_exclusive(self):
        from capybase.change_accounting import derive_missing_obligations
        base = "pub async fn ensure_audit_table(store: &Store) -> R {\n}\n"
        cur = (base + "\npub async fn ensure_tag_table"
               "(store: &Store) -> R {\n}\n")
        rep = base
        obs = derive_missing_obligations(base, cur, rep, rep)
        adds = [o for o in obs if "ensure_tag_table" in (o.line or "")]
        assert adds and all(not o.exclusive for o in adds)

    def test_sibling_calls_not_exclusive(self):
        from capybase.change_accounting import derive_missing_obligations
        base = "async fn run(store: &Store) {\n    ensure_audit_table(store).await?;\n}\n"
        cur = (base.replace("}\n", "    ensure_tag_table(store).await?;\n}\n"))
        rep = base
        obs = derive_missing_obligations(base, cur, rep, rep)
        calls = [o for o in obs if "ensure_tag_table(store)" in (o.line or "")]
        assert calls and all(not o.exclusive for o in calls)

    def test_genuine_rename_still_exclusive(self):
        from capybase.change_accounting import derive_missing_obligations
        base = "fn build(self) -> Self { stream }\n"
        cur = "fn build(self) -> Self { Sse { stream } }\n"
        rep = "fn build(self) -> Self { Self { stream } }\n"
        obs = derive_missing_obligations(base, cur, rep, rep)
        adds = [o for o in obs if o.operation == "added" and "stream" in o.line]
        assert adds and all(o.exclusive for o in adds)


class TestSplitFileClosureDerivation:
    """EXTEND-86: split files' cross-boundary additions are invisible to
    per-unit derivation — the closure falls back to the file-level
    three-way (marker-side extraction + whole-side derivation)."""

    def test_marker_side_extraction(self):
        from capybase.orchestrator import (
            _marker_side_text, _marker_base_text)
        mo = ("shared()\n"
              "<<<<<<< A\n"
              "current_line()\n"
              "||||||| base\n"
              "base_line()\n"
              "=======\n"
              "replayed_line()\n"
              ">>>>>>> B\n"
              "tail()\n")
        cur = _marker_side_text(mo, "current")
        rep = _marker_side_text(mo, "replayed")
        base = _marker_base_text(mo)
        assert "current_line()" in cur and "replayed_line()" not in cur
        assert "replayed_line()" in rep and "current_line()" not in rep
        assert "base_line()" in base and "current_line()" not in base
        assert "shared()" in cur and "tail()" in cur

    def test_file_level_derivation_sees_cross_boundary_additions(self):
        # The sea-orm-history-0007 shape, in synthetic code: the fn definition
        # and its call live in two conflict regions of one file, with
        # untouched code between; whole-side derivation finds both as
        # non-exclusive.
        from capybase.orchestrator import (
            _marker_side_text, _marker_base_text)
        from capybase.change_accounting import derive_missing_obligations
        from tests.synthetic_cases import cross_boundary_addition
        d = cross_boundary_addition()
        mo = d["marker"]
        obs = derive_missing_obligations(
            _marker_base_text(mo),
            _marker_side_text(mo, "current"),
            _marker_side_text(mo, "replayed"),
            d["replayed"])
        fn_obs = [o for o in obs if "make_enum_table" in (o.line or "")]
        assert [o.line.strip() for o in fn_obs] == [
            "make_enum_table(db).await?;",  # the call
            "pub async fn make_enum_table(db: &DbConn) -> Result<ExecResult, "
            "DbErr> {"]  # the definition
        assert all(not o.exclusive for o in fn_obs)


class TestMarkerSideExtractionStyles:
    """EXTEND-93: _marker_side_text handled ONLY diff3 blocks — on
    default-style (no |||||||) blocks the `=======` guard (`state == "base"`)
    never fired, so the "current" side swallowed the replayed body and the
    "replayed" side starved to shared-context-only. Symmetric cases' live
    worktrees are default-style (diff3 reconstruction is asymmetric-only),
    so every symmetric case hitting the closure/portfolio fallbacks got
    garbage sides."""

    def test_default_style_sides(self):
        from capybase.orchestrator import _marker_side_text
        mo = ("shared()\n"
              "<<<<<<< A\n"
              "current_line()\n"
              "=======\n"
              "replayed_line()\n"
              ">>>>>>> B\n"
              "tail()\n")
        cur = _marker_side_text(mo, "current")
        rep = _marker_side_text(mo, "replayed")
        assert "current_line()" in cur and "replayed_line()" not in cur
        assert "replayed_line()" in rep and "current_line()" not in rep
        assert "shared()" in cur and "tail()" in rep

    def test_stray_divider_in_shared_context_stays_content(self):
        """A `=======` line OUTSIDE any block (e.g. a Markdown setext heading
        underline in a conflicted CHANGELOG) must NOT switch sections — the
        old `state == "base"` guard's one virtue, kept by the new machine."""
        from capybase.orchestrator import _marker_side_text
        mo = ("Heading\n"
              "=======\n"
              "body()\n"
              "<<<<<<< A\n"
              "cur()\n"
              "=======\n"
              "rep()\n"
              ">>>>>>> B\n")
        cur = _marker_side_text(mo, "current")
        rep = _marker_side_text(mo, "replayed")
        assert "Heading" in cur and "body()" in cur
        assert "Heading" in rep and "body()" in rep
        assert "cur()" in cur and "rep()" not in cur


class TestDuplicateTypeBlockRemoval:
    """S27-54 (prusaslicer-0008): a header candidate re-declaring enums the
    rest of the file already defines failed the Ccs gate with 'multiple
    definition of enum class X'; the function-only removal saw nothing in
    a types-only candidate and the header CEGIS cap (1 retry) escalated
    the scenario. The type-level analog removes the duplicate blocks."""

    def test_extracts_type_names(self):
        from capybase.orchestrator import _extract_type_definition_names
        lines = [
            "enum class BufferAccess { ReadOnly };",
            "enum TextureFmt { RGB };",
            "struct Point { float x; };",
            "class Widget;",
            "using Handler = void (*)(int);",
            "int not_a_type(int x);",
        ]
        names = _extract_type_definition_names(lines)
        assert {"BufferAccess", "TextureFmt", "Point", "Handler"} <= names
        assert "not_a_type" not in names

    def test_removes_duplicate_enum_blocks(self):
        from capybase.orchestrator import _remove_duplicate_type_blocks
        cand = (
            "enum class BufferAccess\n{\n    ReadOnly\n};\n"
            "\n"
            "enum class TextureMinFilter\n{\n    Nearest,\n    Linear\n};\n"
            "\n"
            "enum class TextureMagFilter\n{\n    Nearest\n};\n"
        )
        out = _remove_duplicate_type_blocks(
            cand, {"TextureMinFilter", "TextureMagFilter"})
        assert out is not None
        assert "BufferAccess" in out
        assert "TextureMinFilter" not in out and "TextureMagFilter" not in out

    def test_removes_using_alias_and_none_case(self):
        from capybase.orchestrator import _remove_duplicate_type_blocks
        out = _remove_duplicate_type_blocks(
            "using Flags = int;\nint keep_me;\n", {"Flags"})
        assert out is not None and "keep_me" in out and "Flags" not in out
        # no match -> None (caller falls through)
        assert _remove_duplicate_type_blocks("int x;\n", {"Missing"}) is None
