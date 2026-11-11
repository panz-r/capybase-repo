"""Per-unit syntax checks + targeted repair retries (CEGIS loop hardening).

PythonSyntaxValidator + RustSyntaxValidator catch code syntax errors on the
FIRST candidate (before Phase B), surfacing them as hard failures that seed
PROMPT_REPAIR — the model sees the broken candidate + the compile diagnostic and
gets up to max_retries_per_unit (default 2) targeted fix attempts.
"""

from __future__ import annotations

import pytest

from capybase.conflict_model import (
    ConflictSide,
    ConflictUnit,
    CandidateResolution,
)
from capybase.verification import (
    VerificationContext,
    PythonSyntaxValidator,
    RustSyntaxValidator,
    _braces_balanced,
    _is_rust_resolution_error,
)
from capybase.config import ValidationConfig


def _unit(*, base="", current="", replayed="", worktree=None, language="python",
          marker_span=(0, 0), path=None):
    wt = worktree if worktree is not None else base
    return ConflictUnit(
        session_id="s", step_index=0,
        path=path or ("a.py" if language == "python" else "a.rs"),
        language=language, conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=wt, marker_span=marker_span,
    )


def _candidate(resolved=""):
    return CandidateResolution(
        candidate_id="c", unit_id="u", model_name="m",
        prompt_version="v", resolved_text=resolved,
    )


def _verify(validator, unit, candidate, config=None, repo_root=""):
    ctx = VerificationContext(
        unit=unit, candidate=candidate,
        config=config or ValidationConfig(), repo_root=repo_root)
    return validator.verify(ctx)


# ---------------------------------------------------------------------------
# _braces_balanced
# ---------------------------------------------------------------------------


def test_braces_balanced_valid():
    assert _braces_balanced("pub fn f() {\n    let x = { 1 };\n}\n") is True


def test_braces_balanced_unbalanced():
    assert _braces_balanced("Config {\n    x: 1,\n") is False  # missing closing }


def test_braces_balanced_ignores_strings_and_comments():
    # Brace inside a string literal and a comment should not count. The language
    # arg selects the comment marker (Rust '//'); without it, the default '#'
    # marker is used and the '// } extra' comment wouldn't be stripped.
    text = 'let s = "{ unbalanced }"; // } extra\nfn f() {}\n'
    assert _braces_balanced(text, "rust") is True


def test_braces_balanced_empty():
    assert _braces_balanced("") is True


# ---------------------------------------------------------------------------
# _try_balance_braces (deterministic brace repair — Fix #2)
# ---------------------------------------------------------------------------

from capybase.verification import _try_balance_braces, _brace_imbalance_line


def test_balance_braces_passthrough_balanced():
    """Already-balanced text returns None (nothing to fix)."""
    assert _try_balance_braces("fn f() {\n    x\n}\n") is None


def test_balance_braces_extra_single():
    """One stray closing brace on a brace-only line is removed."""
    text = "fn f() {\n    x\n}\n}\n"
    fixed = _try_balance_braces(text)
    assert fixed is not None
    assert _brace_imbalance_line(fixed) is None
    assert fixed == "fn f() {\n    x\n}\n"


def test_balance_braces_extra_double():
    """Two stray closing braces (duplicate junction closers) are both removed."""
    text = "fn f() {\n    x\n}\n}\n}\n"
    fixed = _try_balance_braces(text)
    assert fixed is not None
    assert _brace_imbalance_line(fixed) is None


def test_balance_braces_unclosed_single():
    """One unclosed brace is closed at the end."""
    text = "fn f() {\n    x\n"
    fixed = _try_balance_braces(text)
    assert fixed is not None
    assert _brace_imbalance_line(fixed) is None


def test_balance_braces_unclosed_double():
    """Two unclosed braces are closed at the end."""
    text = "fn f() {\n  if y {\n    x\n"
    fixed = _try_balance_braces(text)
    assert fixed is not None
    assert _brace_imbalance_line(fixed) is None


def test_balance_braces_code_line_not_touched():
    """A stray } sharing a line with real code is NOT auto-removed."""
    # The extra } is on a line with `bar()` — removing it would corrupt structure.
    text = "fn f() {\n    foo()\n}\nbar() }\n"
    assert _try_balance_braces(text) is None


def test_balance_braces_string_brace_ignored():
    """Braces inside string literals are masked and don't trigger repair."""
    text = 'let s = "{ not counted }";\nfn f() {}\n'
    assert _try_balance_braces(text) is None


def test_balance_braces_empty():
    assert _try_balance_braces("") is None


def test_balance_braces_nested_extra():
    """A stray } in nested code (brace-only line) is removed."""
    text = "fn f() {\n    if x {\n        y\n    }\n}\n}\n"
    fixed = _try_balance_braces(text)
    assert fixed is not None
    assert _brace_imbalance_line(fixed) is None


def test_balance_braces_unclosed_before_trailing_closers():
    """When unclosed braces sit BEFORE trailing structural closers (class/namespace
    ``};`` / ``}`` lines), the closers must be inserted BEFORE those trailing
    closers — not after them. Inserting after puts the closers in the wrong scope
    (after the namespace closers instead of inside the function body).

    This is the nlohmann-0033 shape: a spliced function body with unclosed braces,
    followed by ``};`` (class close), ``}`` (namespace detail), ``}`` (namespace
    nlohmann). The repair must insert the missing closers before ``};``, not after."""
    text = (
        "namespace nlohmann {\n"
        "namespace detail {\n"
        "class binary_writer {\n"
        "  public:\n"
        "    void write_number() {\n"        # +1 unclosed (function body)
        "        if (x) {\n"                  # +1
        "            bar();\n"
        "        }\n"                         # -1 (closes if)
        "        oa->write_characters();\n"   # function body still open (+1 net)
        "};\n"                                # class close (has content ';')
        "}  // namespace detail\n"
        "}  // namespace nlohmann\n"
    )
    fixed = _try_balance_braces(text, "cpp")
    assert fixed is not None, "should repair unclosed braces before trailing closers"
    assert _brace_imbalance_line(fixed, "cpp") is None
    # The inserted closers must appear BEFORE the }; line (class closer),
    # not after the final namespace closer. We check by finding the };
    # line in the repaired output and verifying the inserted closer line
    # (a standalone "}") appears before it.
    fixed_lines = fixed.split("\n")
    # The }; is the class closer. Find its index.
    brace_class_idx = next(
        (i for i, l in enumerate(fixed_lines) if l.strip() == "};"),
        None,
    )
    assert brace_class_idx is not None, "}; class closer must be present"
    # The LAST standalone "}" in the original was the namespace nlohmann closer.
    # In the repaired output, the inserted closers must be BEFORE }; (the
    # class closer), not after it. Count standalone "}" lines before vs after.
    standalone_before = sum(
        1 for i, l in enumerate(fixed_lines)
        if l.strip() == "}" and i < brace_class_idx
    )
    standalone_after = sum(
        1 for i, l in enumerate(fixed_lines)
        if l.strip() == "}" and i > brace_class_idx
    )
    # RR44-27 (RF-887's discrimination law): the old counts were wrong
    # on both ends (the fixture's indented if-closer strips to "}"
    # giving standalone_before=1 from PRE-EXISTING text; the namespace
    # closers carry trailing comments so standalone_after=0) and the
    # computed standalone_after was NEVER asserted — the coordinator's
    # sabotage probe (the closer appended at EOF, AFTER the trailing
    # closers) reproduced the named regression and passed every
    # assertion: brace-balanced but semantically misnested. The
    # inserted closer's INDEX must sit strictly between the last
    # function-body line and the trailing closers, and the closer
    # count AFTER the class closer must be UNCHANGED from the original.
    orig_after = sum(
        1 for i, l in enumerate(text.splitlines())
        if l.strip() == "}" and i > brace_class_idx
    )
    assert standalone_after == orig_after, (
        f"the trailing closer set is UNCHANGED by the repair "
        f"(orig {orig_after}, repaired {standalone_after}); an "
        f"append-at-EOF placement (the nlohmann-0033 regression) adds "
        f"one. Repaired:\n{fixed}"
    )


# ---------------------------------------------------------------------------
# _is_rust_resolution_error (semantic filter)
# ---------------------------------------------------------------------------


def test_semantic_error_detected():
    assert _is_rust_resolution_error("error[E0433]: failed to resolve") is True
    assert _is_rust_resolution_error("error[E0063]: missing field") is True


def test_syntax_error_not_semantic():
    assert _is_rust_resolution_error("error: expected `;`, found `format`") is False
    assert _is_rust_resolution_error("error: unterminated string literal") is False


# ---------------------------------------------------------------------------
# PythonSyntaxValidator
# ---------------------------------------------------------------------------


def test_python_syntax_catches_unclosed_bracket():
    """A candidate with an unclosed bracket → hard failure."""
    v = PythonSyntaxValidator()
    unit = _unit(
        base="def f():\n    return 1\n",
        current="def f():\n    return 1\n",
        replayed="def f():\n    return 1\n",
        worktree="def f():\n<<<<<<<\n    return 1\n=======\n    return 2\n>>>>>>>\n",
        marker_span=(1, 5),
    )
    cand = _candidate(resolved="    return [1, 2,")  # unclosed bracket
    res = _verify(v, unit, cand)
    assert not res.passed
    assert res.features["python_syntax_checked"] is True
    assert res.features["syntax_passed"] is False


def test_python_syntax_passes_valid_code():
    v = PythonSyntaxValidator()
    unit = _unit(
        base="def f():\n    return 1\n",
        current="def f():\n    return 1\n",
        replayed="def f():\n    return 1\n",
        worktree="def f():\n<<<<<<<\n    return 1\n=======\n    return 2\n>>>>>>>\n",
        marker_span=(1, 5),
    )
    cand = _candidate(resolved="    return [1, 2]")
    res = _verify(v, unit, cand)
    assert res.passed
    assert res.features["syntax_passed"] is True


def test_python_syntax_skips_non_python():
    v = PythonSyntaxValidator()
    unit = _unit(language="rust", base="fn f() {}", marker_span=(0, 0))
    cand = _candidate(resolved="fn f() {}")
    res = _verify(v, unit, cand)
    assert res.passed
    assert res.features["python_syntax_checked"] is False


def test_python_syntax_skips_empty_resolved():
    v = PythonSyntaxValidator()
    unit = _unit(marker_span=(0, 0))
    cand = _candidate(resolved="")
    res = _verify(v, unit, cand)
    assert res.passed
    assert res.features["python_syntax_checked"] is False


def test_python_syntax_multi_unit_safe():
    """Sibling conflict markers are blanked so the parse isn't corrupted."""
    v = PythonSyntaxValidator()
    # A multi-hunk file: the candidate resolves hunk 1, hunk 2's raw markers remain.
    worktree = (
        "def f():\n<<<<<<<\n    return 1\n=======\n    return 2\n>>>>>>>\n\n"
        "def g():\n<<<<<<<\n    return 3\n=======\n    return 4\n>>>>>>>\n"
    )
    unit = _unit(
        base="def f():\n    return 1\n\ndef g():\n    return 3\n",
        worktree=worktree, marker_span=(1, 5),
    )
    cand = _candidate(resolved="    return 2")
    res = _verify(v, unit, cand)
    # The sibling markers are blanked to comments, so the candidate's valid code
    # parses fine (not false-failed by the raw markers).
    assert res.passed


def test_python_syntax_diff3_sibling_block_safe():
    """diff3 sibling blocks must not false-fail a valid candidate (EXTEND-90).

    The live harness materializes asymmetric cases (one side >30% larger than
    base) with ``git merge-file --diff3`` — the worktree conflict blocks carry
    a ``|||||||`` base section. ``_blank_markers`` only knew the three
    default-style markers, so the raw ``|||||||`` line leaked into every
    spliced validation buffer: on zenodo-hdiff-0012 every model candidate on
    units 1:1–1:5 failed python_syntax with bare ``invalid syntax`` and the
    case escalated on burned retries. The base marker line must blank like
    the others and the base body must be commented out.
    """
    v = PythonSyntaxValidator()
    worktree = (
        "def f():\n<<<<<<<\n    return 1\n=======\n    return 2\n>>>>>>>\n\n"
        "def g():\n<<<<<<<\n    return 3\n||||||| base\n    return 0\n"
        "=======\n    return 4\n>>>>>>>\n"
    )
    # Unit 1 (span 1-5) resolved; the diff3 sibling block 2 remains raw.
    unit = _unit(
        base="def f():\n    return 1\n\ndef g():\n    return 0\n",
        worktree=worktree, marker_span=(1, 5),
    )
    cand = _candidate(resolved="    return 2")
    res = _verify(v, unit, cand)
    assert res.passed
    assert res.features["syntax_passed"] is True


def test_blank_markers_diff3_base_section_commented():
    """_blank_markers on a diff3 block: marker lines become comments, the base
    body and second side are commented out, the first side stays live, and the
    line count is preserved 1:1 (line-number mapping is load-bearing for the
    AST-fingerprint and diagnostic-delta paths)."""
    from capybase.verification import _blank_markers
    marked = (
        "x = 1\n"
        "<<<<<<< HEAD\ncur()\n||||||| base\nbase()\n=======\nrep()\n"
        ">>>>>>> feat\ny = 2\n"
    )
    out = _blank_markers(marked, "python")
    lines = out.split("\n")
    assert len(lines) == len(marked.split("\n"))  # 1:1 line mapping
    assert lines[1] == "# conflict-marker"          # <<<<<<<
    assert lines[2] == "cur()"                      # first side live
    assert lines[3] == "# conflict-marker"          # ||||||| (was: leaked raw)
    assert lines[4] == "# base()"                   # base body commented
    assert lines[5] == "# conflict-marker"          # =======
    assert lines[6] == "# rep()"                    # second side commented
    assert lines[7] == "# conflict-marker"          # >>>>>>>
    assert lines[8] == "y = 2"
    compile(out, "<blanked>", "exec")  # the blanked baseline must parse


# ---------------------------------------------------------------------------
# RustSyntaxValidator
# ---------------------------------------------------------------------------


rustc = pytest.importorskip("shutil").which("rustc")
skip_no_rustc = pytest.mark.skipif(rustc is None, reason="rustc not installed")


@skip_no_rustc
def test_rust_syntax_catches_malformed_format():
    """A genuinely malformed candidate fails the gate.

    The original live-eval failure (a newline inside a ``format!`` string) no
    longer reproduces: rustc 1.92 lexes multi-line string literals without a
    parse error. The candidate here is malformed on every toolchain — an
    unclosed ``format!`` call. The worktree is a free fn (no ``&self``) so
    the file itself is pristine and no excuse can apply.
    """
    v = RustSyntaxValidator()
    worktree = (
        'pub fn label() -> String {\n'
        '<<<<<<<\n    format!("x")\n=======\n    format!("y")\n>>>>>>>\n'
        '}\n'
    )
    unit = _unit(
        language="rust",
        base='pub fn label() -> String {\n    format!("x")\n}\n',
        worktree=worktree, marker_span=(1, 5),
    )
    # Malformed: unclosed macro call.
    cand = _candidate(resolved='    format!("hi {}", name')
    res = _verify(v, unit, cand)
    assert not res.passed
    assert res.features["rust_syntax_checked"] is True


@skip_no_rustc
def test_rust_syntax_passes_valid_code():
    v = RustSyntaxValidator()
    # A free function (no &self) so standalone rustc accepts it without an impl.
    worktree = (
        'pub fn label() -> String {\n'
        '<<<<<<<\n    format!("x")\n=======\n    format!("y")\n>>>>>>>\n'
        '}\n'
    )
    unit = _unit(
        language="rust",
        base='pub fn label() -> String {\n    format!("x")\n}\n',
        worktree=worktree, marker_span=(1, 5),
    )
    cand = _candidate(resolved='    format!("[{}] (retries={})", "name", 5)')
    res = _verify(v, unit, cand)
    assert res.passed, res.message


@skip_no_rustc
def test_rust_syntax_brace_guard_skips_partial_context():
    """A candidate that produces unbalanced braces when spliced → skip (no false fail)."""
    v = RustSyntaxValidator()
    # The candidate is just struct-init lines; spliced without the surrounding
    # impl/fn, the braces are unbalanced → the guard skips the compile.
    worktree = (
        "impl Config {\n    pub fn new() -> Self {\n        Config {\n"
        "<<<<<<<\n            x: 1,\n=======\n            y: 2,\n>>>>>>>\n"
        "        }\n    }\n}\n"
    )
    unit = _unit(
        language="rust",
        base="impl Config {\n    pub fn new() -> Self {\n        Config {\n            x: 1,\n        }\n    }\n}\n",
        worktree=worktree, marker_span=(3, 7),
    )
    cand = _candidate(resolved="            x: 1,\n            y: 2,")
    res = _verify(v, unit, cand)
    # The brace guard should skip (the full-file splice IS balanced, but if the
    # marker span produces an unbalanced fragment, it defers). This test confirms
    # the guard doesn't false-fail a correct merge.
    assert res.passed  # either skipped or passed — never a false failure


@skip_no_rustc
def test_rust_syntax_semantic_filter_defers_resolution_errors():
    """An E0xxx (semantic) error is NOT a syntax defect → defer to Phase B."""
    v = RustSyntaxValidator()
    # A struct with a duplicate field (E0062) — semantic, not syntax.
    worktree = (
        "struct S {\n    a: i32,\n<<<<<<<\n    b: i32,\n=======\n    b: i32,\n>>>>>>>\n}\n"
    )
    unit = _unit(
        language="rust",
        base="struct S {\n    a: i32,\n    b: i32,\n}\n",
        worktree=worktree, marker_span=(2, 6),
    )
    cand = _candidate(resolved="    b: i32,\n    b: i32,")  # duplicate field
    res = _verify(v, unit, cand)
    # E0062 is semantic → filtered → passed (deferred to Phase B cargo check)
    assert res.passed


def test_rust_syntax_skips_non_rust():
    v = RustSyntaxValidator()
    unit = _unit(language="python", marker_span=(0, 0))
    cand = _candidate(resolved="x = 1")
    res = _verify(v, unit, cand)
    assert res.passed
    assert res.features["rust_syntax_checked"] is False


# --- s27-44: pre-existing-error excuse (the tikv trio shape) ---

# rust-2015 ``box`` syntax, removed by rustc 1.92 under EVERY edition: a
# pristine-region error no candidate can fix. The conflict block is a clean
# two-literal pick in a separate fn.
_BOX_WORKTREE = (
    "pub fn boxed() -> Box<u32> {\n"
    "    box 1\n"
    "}\n"
    "\n"
    "pub fn pick() -> u32 {\n"
    "<<<<<<<\n    1\n=======\n    2\n>>>>>>>\n"
    "}\n"
)


def _box_unit():
    return _unit(
        language="rust",
        base="pub fn boxed() -> Box<u32> {\n    box 1\n}\n\npub fn pick() -> u32 {\n    1\n}\n",
        worktree=_BOX_WORKTREE, marker_span=(5, 9),
    )


@skip_no_rustc
def test_rust_syntax_excuses_preexisting_era_error():
    """tikv-0004/5/6: era syntax in the pristine region fails every candidate
    identically — the gate excuses and defers to the whole-file check."""
    v = RustSyntaxValidator()
    cand = _candidate(resolved="    3")
    res = _verify(v, _box_unit(), cand)
    assert res.passed
    assert "pre-existing error excused" in res.message
    assert res.features["rust_syntax_checked"] is True


@skip_no_rustc
def test_rust_syntax_preexisting_error_does_not_mask_new_defect():
    """The set-form delta: a pre-existing first error must NOT excuse a NEW
    parse defect the candidate introduces (the single-line compare's hole)."""
    v = RustSyntaxValidator()
    # A brace-balanced candidate with a parse error the pristine file
    # doesn't have (an unclosed string would trip the brace guard instead).
    cand = _candidate(resolved="    let x = ;")
    res = _verify(v, _box_unit(), cand)
    assert not res.passed


@skip_no_rustc
def test_rust_syntax_second_identical_message_counts_as_new():
    """Multiset semantics: the pristine region has ONE box error; a
    candidate adding ANOTHER box line introduces a second occurrence of
    the identical message — that is a new error, and no excuse applies."""
    v = RustSyntaxValidator()
    cand = _candidate(resolved="    box 2")
    res = _verify(v, _box_unit(), cand)
    assert not res.passed


# --- s27-44: edition inference through ctx.repo_root ---


@skip_no_rustc
def test_rust_syntax_infers_edition_from_cargo_toml(tmp_path, monkeypatch):
    """``let async = 1`` is legal rust-2015 and a parse error under 2021; the
    gate must check under the crate's declared edition, anchoring the
    repo-relative unit path at ctx.repo_root (not the process CWD). The
    pristine first side is edition-clean so the compile outcome — not the
    pre-existing excuse — discriminates."""
    (tmp_path / "Cargo.toml").write_text('edition = "2015"\n')
    monkeypatch.chdir(tmp_path.parent)  # cwd ≠ the repo root
    v = RustSyntaxValidator()
    worktree = (
        "pub fn f() -> u32 {\n"
        "<<<<<<<\n    0\n=======\n    1\n>>>>>>>\n"
        "}\n"
    )
    unit = _unit(
        language="rust", path="src/lib.rs",
        base="pub fn f() -> u32 {\n    0\n}\n",
        worktree=worktree, marker_span=(1, 5),
    )
    cand = _candidate(resolved="    let async = 1;\n    async")
    res = _verify(v, unit, cand, repo_root=str(tmp_path))
    assert res.passed, res.message
    assert res.features["rust_syntax_checked"] is True
    assert res.features["rust_edition"] == "2015"


@skip_no_rustc
def test_rust_syntax_explicit_edition_override_beats_inference(tmp_path):
    """rust_edition override wins over Cargo.toml inference — the same era
    candidate that passes under the declared 2015 hard-fails under a forced
    2021 (with a clean baseline, nothing excuses it)."""
    (tmp_path / "Cargo.toml").write_text('edition = "2015"\n')
    v = RustSyntaxValidator()
    worktree = (
        "pub fn f() -> u32 {\n"
        "<<<<<<<\n    0\n=======\n    1\n>>>>>>>\n"
        "}\n"
    )
    unit = _unit(
        language="rust", path="src/lib.rs",
        base="pub fn f() -> u32 {\n    0\n}\n",
        worktree=worktree, marker_span=(1, 5),
    )
    cand = _candidate(resolved="    let async = 1;\n    async")
    res = _verify(v, unit, cand, config=ValidationConfig(rust_edition="2021"),
                  repo_root=str(tmp_path))
    assert not res.passed


@skip_no_rustc
def test_engine_verify_threads_repo_root_to_rust_gate(tmp_path, monkeypatch):
    """The engine populates ctx.repo_root from ValidationConfig.repo_root
    (set by the orchestrator from the repo) — the wiring the inference rides."""
    from capybase.verification import ValidationConfig as _ValCfg
    from capybase.verification import VerificationEngine

    (tmp_path / "Cargo.toml").write_text('edition = "2015"\n')
    monkeypatch.chdir(tmp_path.parent)
    cfg = _ValCfg()
    cfg.repo_root = str(tmp_path)
    eng = VerificationEngine.default(cfg)
    worktree = (
        "pub fn f() -> u32 {\n"
        "<<<<<<<\n    let async = 1;\n    async\n=======\n    0\n>>>>>>>\n"
        "}\n"
    )
    unit = _unit(
        language="rust", path="src/lib.rs",
        base="pub fn f() -> u32 {\n    0\n}\n",
        worktree=worktree, marker_span=(1, 5),
    )
    cand = _candidate(resolved="    let async = 1;\n    async")
    res = eng.verify(unit, cand)
    assert res.features.get("rust_edition") == "2015"


# --- sprint-20 S20.7: sibling-boundary insertion (the fmt-0003 shape) ---


def test_balance_braces_inserts_at_sibling_boundary():
    """A construct's closer lost MID-FILE with sibling constructs after it:
    the closer goes before the next sibling (same scope), not at EOF or
    before trailing structural closers — fmt-0003 (unterminated
    EXPECT_THROW inside a TEST block)."""
    text = (
        "TEST(A, B) {\n"
        "  int x = 1;\n"
        "  EXPECT_THROW(f(), E);\n"
        "\n"
        "TEST(C, D) {\n"
        "  int y = 2;\n"
        "}\n"
    )
    out = _try_balance_braces(text, "cpp")
    assert out is not None
    lines = out.split("\n")
    idx_close = next(i for i, ln in enumerate(lines) if ln.strip() == "}")
    idx_sibling = next(i for i, ln in enumerate(lines) if ln.startswith("TEST(C"))
    assert idx_close < idx_sibling, out
    assert lines[idx_sibling - 1].strip() == "}"  # immediately before


def test_balance_braces_sibling_guard_skips_nested_blocks():
    """A body-inner block (if/for) is NOT a sibling: it indents deeper than
    the opener — the closer must still land at the true sibling."""
    text = (
        "TEST(A, B) {\n"
        "  if (cond) {\n"
        "    do();\n"
        "  }\n"
        "TEST(C, D) {\n"
        "  int y = 2;\n"
        "}\n"
    )
    out = _try_balance_braces(text, "cpp")
    assert out is not None
    lines = out.split("\n")
    idx_sibling = next(i for i, ln in enumerate(lines) if ln.startswith("TEST(C"))
    # the inserted closer sits immediately before the sibling
    assert lines[idx_sibling - 1].strip() == "}", out


def test_blank_markers_rst_underline_is_content_outside_blocks():
    """s27-66 review: an exact-7 '=' line outside any conflict block is an
    RST underline — _blank_markers must not flip to second-side mode and
    comment out the rest of the file (the ghost-flip class; contains_
    markers' S27-33 context check covers detection, this covers blanking)."""
    from capybase.verification import _blank_markers
    marked = (
        "Install\n"
        "=======\n"          # RST underline, 7 '=', NOT a divider
        "x = 1\n"
        "<<<<<<< HEAD\ncur()\n=======\nrep()\n>>>>>>> feat\n"
        "y = 2\n"
    )
    out = _blank_markers(marked, "python")
    lines = out.split("\n")
    assert lines[1] == "======="            # content — untouched
    assert lines[2] == "x = 1"              # live code stays live
    assert lines[3] == "# conflict-marker"  # the real block opener
    assert lines[4] == "cur()"              # first side live
    assert lines[5] == "# conflict-marker"  # real divider
    assert lines[6] == "# rep()"            # second side commented
    assert lines[8] == "y = 2"              # live code stays live


def test_blank_markers_diff3_base_marker_in_code_state_is_content():
    """s27-67d (V5 companion): a stray diff3 base marker in code state is
    content — same guard class as the divider; only mid-block markers act."""
    from capybase.verification import _blank_markers
    out = _blank_markers("x = 1\n||||||| base\ny = 2\n", "python")
    lines = out.split("\n")
    assert lines[1] == "||||||| base"   # content — untouched
    assert lines[2] == "y = 2"          # stays live


def test_blank_markers_stray_closer_in_code_state_is_content():
    """s27-67d (V5): a stray >>>>>>> in code state is content (a changelog
    headline `>>>>>>> v1.0`); replacing it broke the 1:1 line contract."""
    from capybase.verification import _blank_markers
    out = _blank_markers(">>>>>>> v1.0 (2024-01-01)\nx = 1\n", "python")
    lines = out.split("\n")
    assert lines[0] == ">>>>>>> v1.0 (2024-01-01)"  # content — untouched
    assert lines[1] == "x = 1"
