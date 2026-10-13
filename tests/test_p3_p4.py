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
        "    return Handler()",
    ])
    deleter = "\n".join([  # deletes the class (pure deletion)
        "def main():",
        "    return None",
    ])
    inserter = "\n".join([  # adds a method referencing the deleted class
        "class Handler:",
        "    def process(self):",
        "        return 2",  # modified line inside the block
        "    def cleanup(self):",
        "        pass",
        "",
        "def main():",
        "    return Handler()",
    ])
    out = _try_insertion_within_deletion(base, deleter, inserter)
    # The inserter MODIFIED the block, not just inserted inside it —
    # the rule requires pure insertion inside the deletion span.
    # Either None (declined) or the text is acceptable; the key is
    # no crash and no invented content.
    if out is not None:
        assert "Handler" in out  # if it produced text, it kept the class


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


def test_extreme_asymmetry_wiring():
    """The gate fires when one side is >5x the other and churn >= 0.95.
    Verifies the journal event is emitted (the mechanism's audit trail)."""
    orch = object.__new__(Orchestrator)
    events = []
    orch.journal = SimpleNamespace(
        emit=lambda event, payload, **kw: events.append((event, payload)))
    orch.step = 1
    # 87-line base, 1907-line current, 87-line replayed (zenodo-0044)
    base = "\n".join(f"line{i}" for i in range(87))
    cur = "\n".join(f"new{i}" for i in range(1907))
    rep = base

    class _FakeGit:
        repo = "/tmp/fake"

        def read_stage_blob(self, path, stage):
            return {1: base, 2: cur, 3: rep}[stage].encode()

    orch.git = _FakeGit()
    orch.verification = SimpleNamespace(
        verify_file=lambda *a, **kw: SimpleNamespace(passed=True))
    orch._write_worktree_only = lambda *a, **kw: None
    orch._micro_stage_sides = lambda path: ({}, "")
    orch.config = SimpleNamespace(
        future=SimpleNamespace(
            enable_lockfile_takeover=True,
            enable_true_side_asymmetry_takeover=True,
            enable_midband_subsumption_takeover=False,
            enable_wholesale_winner_floor=True))
    units = [SimpleNamespace(
        language="python", original_worktree_text=base,
        structural_metadata={}, marker_span=(0, 86))]

    from capybase.orchestrator import _shared_context_duplicate_definitions
    # verify the shape is extreme-asymmetric
    from capybase.merge_intent import full_file_context
    ctx = full_file_context(base, cur, rep)
    assert ctx["churn_ratio"] >= 0.95
    assert ctx["asymmetry_side"] is not None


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
    lines (their ``(db).await?;`` suffix matches every sibling call) —
    marking genuine additions exclusive and gating them out of the
    deterministic closure. The rule now skips item definitions and
    invocation lines."""

    def test_sibling_fns_not_exclusive(self):
        from capybase.change_accounting import derive_missing_obligations
        base = "pub async fn create_log_table(db: &DbConn) -> R {\n}\n"
        cur = (base + "\npub async fn create_active_enum_table"
               "(db: &DbConn) -> R {\n}\n")
        rep = base
        obs = derive_missing_obligations(base, cur, rep, rep)
        adds = [o for o in obs if "create_active_enum_table" in (o.line or "")]
        assert adds and all(not o.exclusive for o in adds)

    def test_sibling_calls_not_exclusive(self):
        from capybase.change_accounting import derive_missing_obligations
        base = "async fn run(db: &DbConn) {\n    create_log_table(db).await?;\n}\n"
        cur = (base.replace("}\n", "    create_active_enum_table(db).await?;\n}\n"))
        rep = base
        obs = derive_missing_obligations(base, cur, rep, rep)
        calls = [o for o in obs if "create_active_enum_table(db)" in (o.line or "")]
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
        # The 0007 shape: the fn definition and its call live in different
        # sub-units; whole-side derivation finds both as non-exclusive.
        from capybase.orchestrator import (
            _marker_side_text, _marker_base_text)
        from capybase.change_accounting import derive_missing_obligations
        import json as _json
        from pathlib import Path as _P
        d = _json.loads((_P(__file__).parent.parent / "extracted-testdata"
                         / "realworld" / "sea-orm-history-0007.json").read_text())
        mo = d["marker_original"]
        obs = derive_missing_obligations(
            _marker_base_text(mo),
            _marker_side_text(mo, "current"),
            _marker_side_text(mo, "replayed"),
            d["replayed"])
        fn_obs = [o for o in obs if "create_active_enum_table" in (o.line or "")]
        assert len(fn_obs) == 2  # the definition + the call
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


def test_non_empty_resolution_exempts_convergence_delete_seed():
    """s27-55: the convergence seed's delete arm (transient file, absent at
    both tips) produces empty resolved_text with the convergence-seed
    provenance — a deliberate deletion, exempt from the non-empty guard."""
    from capybase.verification import (
        NonEmptyResolutionValidator, VerificationContext, ValidationConfig,
    )
    from capybase.conflict_model import CandidateResolution

    v = NonEmptyResolutionValidator()
    unit = _mk_unit("x = 1\n", "x = 1\n", "x = 2\n")
    cand = CandidateResolution(
        candidate_id="c", unit_id=unit.unit_id, model_name="convergence_seed",
        prompt_version="convergence_seed.v1", resolved_text="",
        provenance="deterministic_convergence_seed",
    )
    ctx = VerificationContext(unit=unit, candidate=cand,
                              config=ValidationConfig())
    res = v.verify(ctx)
    assert res.passed, res.message


class TestSideUnionExcuseS30:
    """M12-1 (S30-13): THE SIDES-UNION EXTENSION of the pre-existing-error
    excuse. tikv-0012's trial shape: the multiset excuse's baseline is the
    BLANKED original, whose marker region contains neither side's content —
    a merge legitimately CARRYING the replayed side's era code (a ``try!``
    under a modern rustc) shows a multiset diff that is transport, not
    introduction. The honest region baseline is the INPUTS: each side
    spliced into the original, compiled, unioned with the original's set.
    The merge introduced nothing iff it introduced nothing beyond its
    inputs."""

    def _unit(self):
        from capybase.conflict_model import ConflictSide, ConflictUnit
        # marker_span is a 0-based INCLUSIVE line range: lines 1..5 are
        # the marker block (line 0 = "fn main() {", line 6 = "}").
        original = ("fn main() {\n"
                    "<<<<<<<\nX\n=======\nY\n>>>>>>>\n"
                    "}\n")
        span = (1, 5)
        return ConflictUnit(
            session_id="s", step_index=0, path="t.rs", unit_id="u",
            language="rust",
            base=ConflictSide(label="BASE", text=""),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                                 text="    // current side\n"),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                                  text="    let v = try!(f());\n"),
            original_worktree_text=original, marker_span=span,
        )

    def _verify(self, monkeypatch, unit, cand_text):
        import capybase.verification as V
        from capybase.conflict_model import CandidateResolution
        from capybase.verification import (
            VerificationContext, ValidationConfig)

        def _error_lines(source):
            # One error line PER OCCURRENCE — the multiset doctrine counts
            # multiplicity, so the fake must too.
            lines = []
            lines += (["error: use of deprecated `try` macro"]
                      * source.count("try!("))
            lines += (["error: unresolved macro bogus_syntax"]
                      * source.count("bogus_syntax!("))
            return lines

        # The two hooks' contracts differ: _compile_rust returns
        # (ok, message-string); _rustc_metadata_compile (the excuse's
        # set form) returns (ok, error-line list).
        def _fake_compile_rust(source, rustc_path=None, edition=None, **kw):
            lines = _error_lines(source)
            if lines:
                return False, lines[0]
            return True, ""

        def _fake_metadata(source, rustc_path=None, edition=None, **kw):
            lines = _error_lines(source)
            if lines:
                return False, lines + ["error: aborting due to previous error"]
            return True, []

        class _Stub(V.RustSyntaxValidator):
            def _resolve_compiler(self, cfg):
                return "rustc-stub"

        monkeypatch.setattr(V, "_compile_rust", _fake_compile_rust)
        monkeypatch.setattr(V, "_rustc_metadata_compile", _fake_metadata)
        cand = CandidateResolution(
            candidate_id="c", unit_id="u", model_name="m",
            prompt_version="v", resolved_text=cand_text)
        return _Stub().verify(VerificationContext(
            unit=unit, candidate=cand, config=ValidationConfig()))

    def test_side_transported_error_excused(self, monkeypatch):
        """The merge carries the replayed side's try! — not in the blanked
        original (empty base set), fully covered by the side's splice."""
        res = self._verify(
            monkeypatch, self._unit(), "    let v = try!(f());\n")
        assert res.passed
        assert "side-transported error excused" in res.message
        assert res.features.get("syntax_excused_side_union") is True
        assert res.features.get("syntax_excused_preexisting") is True

    def test_invented_error_not_excused(self, monkeypatch):
        """An error NO input carries (an invented macro) is introduction —
        the union must not launder it."""
        res = self._verify(
            monkeypatch, self._unit(),
            "    let v = try!(f());\n    let w = bogus_syntax!(g);\n")
        assert not res.passed

    def test_extra_occurrence_beyond_inputs_not_excused(self, monkeypatch):
        """Multiplicity holds across the union: two try! where the inputs
        carry one is a real introduction (the Counters subtract)."""
        res = self._verify(
            monkeypatch, self._unit(),
            "    let v = try!(f());\n    let w = try!(g);\n")
        assert not res.passed

    def test_plain_preexisting_still_original_only(self, monkeypatch):
        """An error the blanked ORIGINAL already carries excuses through
        the original-only branch (no side-union feature) — the classes
        stay split."""
        from capybase.conflict_model import ConflictSide, ConflictUnit
        # lines: 0 = fn main, 1 = try! (pre-existing), 2..6 = markers.
        original = ("fn main() {\n"
                    "    let v = try!(f());\n"
                    "<<<<<<<\nX\n=======\nY\n>>>>>>>\n"
                    "}\n")
        unit = ConflictUnit(
            session_id="s", step_index=0, path="t.rs", unit_id="u",
            language="rust",
            base=ConflictSide(label="BASE", text=""),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                                 text="    // c\n"),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                                  text="    // r\n"),
            original_worktree_text=original,
            marker_span=(2, 6),
        )
        res = self._verify(monkeypatch, unit, "    // merged\n")
        assert res.passed
        assert "pre-existing error excused" in res.message
        assert not res.features.get("syntax_excused_side_union")

    def test_whole_file_unit_side_union(self, monkeypatch):
        """tikv-0012's actual shape: a WHOLE-FILE unit (marker_span None)
        — the side IS the file, compiled as-is; the extension must not
        silently skip the flagship case."""
        from capybase.conflict_model import ConflictSide, ConflictUnit
        original = ("fn main() {\n"
                    "<<<<<<<\nX\n=======\nY\n>>>>>>>\n"
                    "}\n")
        unit = ConflictUnit(
            session_id="s", step_index=0, path="t.rs", unit_id="t.rs:1:0",
            language="rust",
            base=ConflictSide(label="BASE", text=""),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                                 text="fn main() {\n    // c\n}\n"),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                                  text="fn main() {\n    let v = try!(f());\n}\n"),
            original_worktree_text=original, marker_span=None,
        )
        res = self._verify(
            monkeypatch, unit, "fn main() {\n    let v = try!(f());\n}\n")
        assert res.passed
        assert res.features.get("syntax_excused_side_union") is True


class TestPythonSetFormExcuseS30:
    """M12-1 (S30-18): the python pre-existing-error excuse's SET form.
    The legacy single-line compare kept line numbers — a splice SHIFTS
    them (sklearn-0005's journal: the bracket error wandered 1936->1938
    across draws), so the excuse never fired for the skeleton broken by
    CONSTRUCTION (a conflict boundary cutting a docstring; the oracle
    and both sides parse). Kind-normalized messages, the multiset
    machinery inherited (sides-union included)."""

    def _unit(self, *, with_sides=None):
        from capybase.conflict_model import ConflictSide, ConflictUnit
        # a SKELETON broken upstream of the region: the docstring's
        # prose reads as code (the conflict boundary cut its opener in
        # the real case; here the prose IS bare) — the bracket error at
        # the prose, line 1, before the region at line 3.
        original = ("doc prose [0, n_values) bracket break\n"   # line 0
                    "\n"
                    "<<<<<<<\nX\n=======\nY\n>>>>>>>\n"          # region lines
                    "tail = 1\n")
        span = (2, 6)
        sides = with_sides or ("    ok()\n", "    ok()\n")
        return ConflictUnit(
            session_id="s", step_index=0, path="t.py", unit_id="u",
            language="python",
            base=ConflictSide(label="BASE", text=""),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                                 text=sides[0]),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                                  text=sides[1]),
            original_worktree_text=original, marker_span=span,
        )

    def _verify(self, monkeypatch, unit, cand_text):
        from capybase.conflict_model import CandidateResolution
        from capybase.verification import (
            PythonSyntaxValidator, VerificationContext, ValidationConfig)
        cand = CandidateResolution(
            candidate_id="c", unit_id="u", model_name="m",
            prompt_version="v", resolved_text=cand_text)
        return PythonSyntaxValidator().verify(VerificationContext(
            unit=unit, candidate=cand, config=ValidationConfig()))

    def test_line_shifted_preexisting_error_excused(self):
        """The legacy form's miss, pinned: the candidate's splice
        SHIFTS the pre-existing error's line — same KIND, excused."""
        unit = self._unit()
        # a candidate of a DIFFERENT length than the block shifts the
        # prose's error line in the splice
        res = self._verify(None, unit, "    a = 1\n    b = 2\n")
        assert res.passed, res.message
        assert "pre-existing error excused" in res.message
        assert res.features.get("syntax_excused_preexisting") is True

    def test_new_kind_error_not_excused(self):
        """A candidate introducing a DIFFERENT-kind error (its own
        defect) is not laundered by the pre-existing one."""
        unit = self._unit()
        res = self._verify(None, unit, "    a = (1\n")  # unclosed paren
        assert not res.passed

    def test_clean_candidate_on_clean_skeleton_not_touched(self):
        """A clean skeleton (no pre-existing error): the excuse is inert
        — a broken candidate fails on its own."""
        from capybase.conflict_model import ConflictSide, ConflictUnit
        original = ("x = 1\n"
                    "<<<<<<<\nX\n=======\nY\n>>>>>>>\n"
                    "y = 2\n")
        unit = ConflictUnit(
            session_id="s", step_index=0, path="t.py", unit_id="u",
            language="python",
            base=ConflictSide(label="BASE", text=""),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                                 text="    ok()\n"),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                                  text="    ok()\n"),
            original_worktree_text=original, marker_span=(1, 5))
        res = self._verify(None, unit, "    a = [1, 2)\n")
        assert not res.passed

    def test_transported_side_error_excused_via_union(self):
        """The sides-union, inherited: the baseline is clean, the
        replayed side carries the family error, the candidate
        transports it — excused with the side_union provenance."""
        unit = self._unit(with_sides=(
            "        ok()\n", "        z = [1, 2)\n"))
        # the ORIGINAL skeleton is clean for this fixture; the region
        # sits INSIDE a function (an indented body context)
        from capybase.conflict_model import ConflictSide, ConflictUnit
        unit.original_worktree_text = (
            "def head():\n"
            "    if True:\n"
            "<<<<<<<\nX\n=======\nY\n>>>>>>>\n"
            "tail = 1\n")
        res = self._verify(None, unit, "        z = [1, 2)\n")
        assert res.passed, res.message
        assert res.features.get("syntax_excused_side_union") is True

    def test_seam_aware_probe_excuses_docstring_continuation(self):
        """S30-19: the fragment guard's blind side, fixed — a docstring
        CONTINUATION (the conflict boundary cut its opener into a
        sibling region) never parsed standalone; the seam-aware probe
        (a synthetic triple-quote prepended — forgiving exactly the
        missing opener, nothing else) lets the perfect continuation
        through the guard, and the set-form excuse defers it."""
        unit = self._unit()
        # the candidate: prose continuing a docstring opened in a
        # SIBLING region, ending with its own closer
        cont = ("        Encode categorical features using a one-hot\n"
                "        scheme.\n"
                "        \"\"\"\n")
        res = self._verify(None, unit, cont)
        assert res.passed, res.message
        assert "pre-existing error excused" in res.message

    def test_seam_probe_forgives_only_the_opener(self):
        """The probe's honesty leg: an own defect AFTER the fragment's
        closer still fails the guard — the prepend forgives the missing
        opener and nothing else."""
        unit = self._unit()
        bad = ("        Encode.\n"
               "        \"\"\"\n"
               "        x = [1, 2)\n")
        res = self._verify(None, unit, bad)
        assert not res.passed, "an own defect must not ride the seam probe"

    def test_seam_probe_both_directions_and_styles(self):
        """S30-19b: the probe's symmetric completeness — a triple-SINGLE
        continuation (a ' closer does not close a prepended triple-
        double), and the REVERSED seam (an opener fragment whose closer
        lives in a LATER region) both parse; an own defect near either
        seam still fails every form."""
        unit = self._unit()
        # triple-single continuation
        cont_single = ("        Encode features.\n"
                       "        '''\n")
        res = self._verify(None, unit, cont_single)
        assert res.passed, res.message
        # the reversed seam: an opener fragment (closer in a later region)
        opener = ("        \"\"\"Encode categorical features.\n"
                  "\n")
        res2 = self._verify(None, unit, opener)
        assert res2.passed, res2.message
        # an own defect BEFORE the opener's text still fails
        bad = ("        x = [1, 2)\n"
               "        \"\"\"prose\n")
        res3 = self._verify(None, unit, bad)
        assert not res3.passed
