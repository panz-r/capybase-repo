"""REVIEW-REPORT-17 / Round 29 Phase 7 — dup-def CEGIS, accept
symmetry, and the detail tier: word-boundary duplicate matching
(RR29-30), definition-evidence views for the header cap and the
side recommendation (31/32), the R3 accept seat's policy symmetry
(33), the rename join key (34), diff_symbol's high tier (35), one
coordinate space for the masked ride-through (36), multiset
containment in the arrangement leg (37), the NaN left operand (38),
the honest both-sides docstring (39), the throttle's counted reason
(40), and the deterministic seats' strictness consults (41)."""

import ast
from pathlib import Path
from types import SimpleNamespace as NS

REPO = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- 30/31/32

def test_rr29_30_word_boundary_duplicate_matching():
    """RR29-30 (fails pre-fix): target 'init' found inside
    reinit_cache( and gcc context-line captures excised unrelated
    functions on compile-pass alone."""
    from capybase.orchestrator import _remove_duplicate_function_blocks
    text = ("void load_cfg(void) {\n    int x = 1;\n}\n\n"
            "int reinit_cache(int n) {\n    return n + 1;\n}\n")
    # 'init' and 'parse' (a context-line capture) touch NOTHING
    assert _remove_duplicate_function_blocks(text, {"init", "parse"}) \
        is None
    # the real name removes exactly its own block (control)
    out = _remove_duplicate_function_blocks(text, {"reinit_cache"})
    assert out is not None and "reinit_cache" not in out
    assert "load_cfg" in out


def test_rr29_31_rest_evidence_is_definitions_only():
    """RR29-31 (fails pre-fix): the removal decision intersects on the
    broad extractor's map — declarations and other scopes' methods
    counted as duplicates."""
    from capybase.orchestrator import _rest_definition_evidence
    from capybase.structural_resolver import _extract_definition_names
    lines = ["class Baz {", "public:", "    void helper();", "};",
             "void Baz::helper() {", "    int q = 2;", "}",
             "void real_fn() {", "    int r = 3;", "}"]
    broad = _extract_definition_names(lines)
    assert "helper" in broad                       # the disease
    real = _rest_definition_evidence(broad)
    assert "helper" not in real                    # declaration + qualified
    assert "real_fn" in real                       # a true definition


def test_rr29_32_recommendation_demands_definition_evidence():
    """RR29-32 (fails pre-fix): one colliding addition read as 'ALL
    duplicates' and fed the deterministic empty-accept."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.orchestrator import _dup_def_side_recommendation
    from capybase.structural_resolver import _extract_definition_names
    unit = ConflictUnit(
        session_id="s", step_index=1, path="h.hpp", language="cpp",
        unit_id="h.hpp:1:0", marker_span=(0, 3),
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(
            label="CURRENT_UPSTREAM_SIDE",
            text="void to_json() {\n    int j = 1;\n}\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text="")
    decl_rest = _extract_definition_names(
        ["class Other {", "public:", "    void to_json();", "};"])
    assert _dup_def_side_recommendation(
        unit, {"to_json"}, decl_rest, _extract_definition_names) is None
    # a REAL unqualified definition still recommends (control)
    real_rest = _extract_definition_names(
        ["void to_json() {", "    int k = 0;", "}"])
    assert _dup_def_side_recommendation(
        unit, {"to_json"}, real_rest, _extract_definition_names) == (
        "CURRENT", "REPLAYED", True, ["to_json"])


# ---------------------------------------------------------------- 33/41

def test_rr29_33_r3_accept_consults_strictness_and_records():
    """RR29-33 (fails pre-fix): the R3 seat shipped with validation
    None, no attempt record, and no strictness consult."""
    from capybase.orchestrator import Orchestrator

    emitted = []

    class _Journal:
        def emit(self, *a, **k):
            emitted.append(a)

    recorded = []
    stub = NS(
        journal=_Journal(), step=1,
        config=NS(routing=NS(enabled=False)),
        strictness=NS(strict=True, mode="ci",
                      accept_pre_llm=lambda *a, **k: (False, "ci mode")),
        _record_resolution_attempt=lambda *a, **k: recorded.append((a, k)),
    )
    # bind the REAL gate so the decline journaling is exercised
    from capybase.orchestrator import Orchestrator as _Orch
    stub._strictness_blocks_pre_llm = \
        _Orch._strictness_blocks_pre_llm.__get__(stub)
    stub._classification_band = _Orch._classification_band.__get__(stub)
    unit = NS(unit_id="src/a.rs:1:0", path="src/a.rs")
    cand = NS(candidate_id="c1")
    val = NS(passed=True)
    # strict mode declines ⇒ the seat returns None (fall through to
    # the normal retry loop), never an accepted outcome
    assert Orchestrator._accept_r3(stub, unit, cand, val, None) is None
    assert any(a[0] == "strictness_declined" for a in emitted)
    # and the accept shape (strict=False) carries the REAL validation
    stub.strictness = NS(strict=False, mode="off")
    out = Orchestrator._accept_r3(stub, unit, cand, val, None)
    assert out.validation is val and out.mechanism == "r3_best_of_n"
    assert recorded


def test_rr29_41_deterministic_seats_consult_or_declare():
    """RR29-41 (source-census pin): every deterministic accept seat
    consults _strictness_blocks_pre_llm under its mechanism name, and
    the shatter seat (S28-248 telemetry-first by doctrine) journals
    an explicit strictness_skipped event instead of bypassing
    silently."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    for mech in ("dup_def_deletion_accept", "dup_def_block_removal",
                 "convergence_escape_hatch", "cap_boundary",
                 "zero_budget_escape", "p2_whole_side_fallback",
                 "r3_best_of_n"):
        assert f'"{mech}")' in src, mech
    assert "strictness_skipped" in src
    assert '"mechanism":' in src and "shattered_repair" in src


# ---------------------------------------------------------------- 34

def test_rr29_34_rename_join_keys_the_source_path():
    """RR29-34 (fails pre-fix): a rename's (fp.path, change_id) lookup
    missed every key — (0, 0) sentinels into the P18 ledger."""
    from capybase.patch_map.eligibility import EligibilityKind
    from capybase.patch_map.partial import obligations_from_plan
    span = NS(start=3, end=9)
    ch = NS(change_id="c0", source_path="old/a.rs",
            operation=NS(value="replace"),
            eligibility=NS(kind=EligibilityKind.APPLY, reason=None),
            target_span=NS(start=1, end=4),
            preimage=("x",), postimage=("y",))
    plan = NS(files=[NS(path="new/a.rs", changes=[ch])])
    mapped = {"old/a.rs": [NS(change_id="c0", source_span=span)]}
    obs = obligations_from_plan(plan, {}, mapped)
    assert obs and obs[0].source_span == (3, 9), obs and obs[0].source_span
    # the twin (residual.py) joins the same way
    res_src = (REPO / "src/capybase/patch_map/residual.py").read_text()
    assert 'getattr(ch, "source_path", None) or fp.path' in res_src


# ---------------------------------------------------------------- 35..40

def test_rr29_35_diff_symbol_scores_high():
    """RR29-35 (fails pre-fix): the tightest detector scored 'medium'
    region-key quality via the region-touches fall-through."""
    from capybase.history_confidence import history_confidence_for
    ctx = NS(source_commit_count=1, source_commit_index=0,
             current_replay_commit="abc",
             region_detection_method="diff_symbol",
             future_source_commits_touching_region=[NS()])
    out = history_confidence_for(ctx)
    assert out.region_key_quality == "high", out


def test_rr29_36_masked_ride_through_one_coordinate_space():
    """RR29-36 (fails pre-fix): splitlines() vs split("\\n") misaligned
    the masked walk past a wide-boundary byte — the header scan's
    depth check read the WRONG masked line (the brace-neutral item
    instead of the impl's opening brace), the container was missed,
    and the item lost its destination."""
    from capybase.keyed_item_union import _find_destination_container
    cand = "impl Foo {\n    fn m(&self) {}\n}\n"
    item = "    fn m(&self) {}"
    other_wide = "\u2028\nimpl Foo {\n    fn m(&self) {}\n}\n"
    dest = _find_destination_container(cand, item, other_wide)
    # the impl container destination: close-line 2, member indent
    assert dest == (2, "    "), dest
    # control: without the wide byte the walk is aligned either way
    assert _find_destination_container(
        cand, item, other_wide.replace("\u2028\n", "")) == (2, "    ")


def test_rr29_37_current_duplicate_shields_no_reorder():
    """RR29-37 (fails pre-fix): the Counter equality gate let a
    current-side duplicate make the whole arrangement leg count
    zero — the replayed reorder vanished."""
    from capybase.oversized import one_sided_replayed_bytes
    a = "def alpha():\n    return 1\n"
    b = "def beta():\n    return 2\n"
    cur = b + a + a          # [beta, alpha, alpha-dup]
    rep = a + b              # [alpha, beta] — the reorder
    assert one_sided_replayed_bytes(cur, rep, "python") > 0


def test_rr29_38_nan_left_operand_finds_the_comparison():
    """RR29-38 (fails pre-fix): only node.comparators was checked —
    np.nan == x (the docstring's own first example) passed clean."""
    from capybase.verification import _SmellDetector
    det = _SmellDetector()
    det.visit(ast.parse("y = np.nan == x\n"))
    assert any(f.name == "nan_comparison" for f in det.findings)


def test_rr29_39_docstring_states_token_granularity():
    src = (REPO / "src/capybase/verification.py").read_text()
    i = src.index("class BothSidesRepresentedValidator")
    ds = src[i:i + 1800]
    assert "distinctive TOKEN" in ds and "token-granular" in ds


def test_rr29_40_throttle_reason_counts_the_observed_run():
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    assert "failure repeated 3x" not in src
    assert "failure repeated {_thr_count}x" in src
