"""REVIEW-REPORT-17 / Round 29 Phase 9b — the MEDIUM/LOW sweep: the
session-scoped latches (46/54/59), cargo nearest-manifest + uncapped
timeout (47/56), merge-attributable linker failures (48), E0432/E0433
phase-scoped keying (49), the position-aware micro-patch strip (50),
member-split parent meta (53), the preflight oracle honesty (55), the
hoist scope guard (57), infra-death UNKNOWN (58), the floor's buffer
(60), scratch-repo teardown (61), the enrichment's rest-of-region
guard (62), the multiset prune (63), the split decider (64), the
inject-outcome stash (65), the interactive skip contract (66),
token_disjoint's raw splice (67), separator-projection honesty (68),
and the defer-ladder's named flag (69)."""

import re
from pathlib import Path
from types import SimpleNamespace as NS

REPO = Path(__file__).resolve().parent.parent
ORCH = REPO / "src/capybase/orchestrator.py"
VERI = REPO / "src/capybase/verification.py"


def test_rr29_46_54_59_latches_are_step_scoped():
    src = ORCH.read_text()
    # the per-step latch sweep in _resolve_step, read from the head of
    # that block: the signature-injection memo's clear
    i = src.index('if hasattr(self, "_sig_declined_gate"):')
    sweep = src[i:i + 3500]
    for latch in ("_coherence_model_used", "_coherence_checked",
                  "_side_choice_adjudicated",
                  "_ju_stamped", "_ra_refuted"):
        assert f"hasattr(self, \"{latch}\")" in sweep, latch
    # RR29-46's dead-read leg: the local now mirrors onto self
    assert s_count(src, "self._phase2_model_used = ") >= 2


def s_count(src, needle):
    return src.count(needle)


def test_rr29_47_56_manifest_check_resolves_and_runs_unbounded():
    src = VERI.read_text()
    i = src.index("def _run_cargo_manifest_check")
    seg = src[i:i + 4000]
    assert "nearest_cargo_manifest_dir(repo_root, path)" in seg
    assert "timeout=None" in seg


def test_rr29_48_linker_excuse_demands_side_defined_symbols():
    src = VERI.read_text()
    assert "merge-attributable" in src
    i = src.index("defined in a pristine side")
    assert "pristine_side_texts" in src[i - 1500:i + 200]


def test_rr29_49_e043_keying_is_phase_scoped():
    """RR29-49 (fails pre-fix): code-only keying suppressed a
    NEW-symbol E0432 into the baseline on repos already carrying
    E0432/E0433 — exactly what the cargo fire-site forbids."""
    from capybase.verification import compute_diagnostic_delta
    base = [NS(message="unresolved import `crate::old::Thing`",
               code="E0432", line=3)]
    after = [NS(message="unresolved import `crate::new::Widget`",
                code="E0432", line=7)]
    # full crate context (cargo): a new-symbol import error is NEW
    assert len(compute_diagnostic_delta(
        base, after, full_crate_context=True)) == 1
    # standalone (no crate context): the drift-tolerant code key stands
    assert compute_diagnostic_delta(base, after) == []


def test_rr29_50_micro_patch_strip_is_position_aware():
    from capybase.orchestrator import _strip_expected
    src = ORCH.read_text()
    assert '_re_mp.sub(r"^\\s*\\d+:\\s?", "", ln)' not in src
    # the per-line compare was lifted into the shared stripper; both
    # numbered-excerpt repair arms (the region round, the micro patch)
    # name it
    assert "ln.startswith(_exp)" not in src
    assert src.count("_strip_expected(ln, win_start + k + 1)") == 2
    # line k loses only ITS number: interior "N:" CONTENT lines stay
    assert _strip_expected("12: def f():", 12) == "def f():"
    assert _strip_expected("  12:\tdef f():", 12) == "  def f():"
    assert _strip_expected('13: "404: Not Found"', 13) == '"404: Not Found"'
    assert _strip_expected("404: Not Found", 13) == "404: Not Found"


def test_rr29_53_member_split_computes_parent_meta():
    src = (REPO / "src/capybase/conflict_extractor.py").read_text()
    i = src.index("def _try_member_split_decline")
    seg = src[i:src.index("\ndef ", i + 10)]
    assert "_compute_parent_deletion_meta(unit)" in seg


def test_rr29_55_preflight_stamps_the_deciding_oracle():
    vsrc = VERI.read_text()
    assert "preflight_standalone_gcc" in vsrc
    assert "file_stage_refused_markers" in ORCH.read_text() \
        or "file_stage_refused_markers" in vsrc
    csrc = (REPO / "src/capybase/config.py").read_text()
    assert "the pilot graduated" in csrc


def test_rr29_57_hoist_declines_sibling_scope_narrowing():
    """RR29-57 (fails pre-fix): the hoist moved the declaration into
    the FIRST using block — the later sibling block's use went
    undeclared (one compile error traded for another)."""
    from capybase.verification import hoist_local_declaration
    buf = (
        "void f() {\n"
        "    if (a) {\n"
        "        cache.flush();\n"
        "    }\n"
        "    auto& cache = GetCache();\n"
        "    if (b) {\n"
        "        cache.evict();\n"
        "    }\n"
        "}\n")
    assert hoist_local_declaration(buf, "cache") is None
    # control: a single use still hoists above it
    solo = ("void f() {\n"
            "    if (a) {\n"
            "        cache.flush();\n"
            "    }\n"
            "    auto& cache = GetCache();\n"
            "}\n")
    out = hoist_local_declaration(solo, "cache")
    assert out is not None and out.index("auto& cache") < out.index(
        "cache.flush")


def test_rr29_58_infra_death_records_unknown():
    src = VERI.read_text()
    assert "build branch infra failure" in src
    i = src.index("build branch infra failure")
    seg = src[i - 800:i]
    assert "syntax_checked = False" in seg


def test_rr29_60_exhaustion_floor_sees_the_composed_buffer():
    src = ORCH.read_text()
    i = src.index("Wholesale winner floor — repair-exhaustion rescue")
    assert "_wholesale_winner_floor(" in src[i:i + 1200] \
        and "buffer=buffer" in src[i:i + 1200]


def test_rr29_61_scratch_repos_are_reaped():
    src = ORCH.read_text()
    assert "_sa_scratch_dirs" in src
    assert "sa-capture-" in src
    # the run()-level finally bracket
    assert "def _run_inner(self) -> StepResult:" in src


def test_rr29_62_enrichment_cites_the_outside_definition():
    """RR29-62 (fails pre-fix): pass 1 grepped the full marker-laden
    file — a gcc-named function present in-region AND in rest bound
    the in-region copy, pointing the model at the text it was
    replacing instead of the thousands-of-lines-away real one."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.orchestrator import _enrich_duplicate_definition_failures
    orig = ("<<<<<<<\nvoid helper(void) {\n    return 0;\n}\n=======\n"
            ">>>>>>>\n\nvoid helper(void) {\n    return 1;\n}\n")
    unit = ConflictUnit(
        session_id="s", step_index=1, path="m.c", language="c",
        unit_id="m.c:1:0", marker_span=(0, 5),
        base=ConflictSide(label="BASE", text="void h(void) {}\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="void h(void) {}\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="void h(void) {}\n"),
        original_worktree_text=orig)
    cand = NS(resolved_text="int junk(void) {\n    return 2;\n}\n")
    fail = NS(message="m.c:9:5: error: redefinition of 'S::helper()'")
    _enrich_duplicate_definition_failures(
        unit, cand, NS(passed=False, hard_failures=[fail]))
    m = re.search(r"helper \(defined at line (\d+)\)", fail.message)
    assert m is not None, fail.message
    assert int(m.group(1)) == 8, m.group(1)   # the REST copy, not line 2


def test_the_aggregate_defined_more_than_once_failure_is_enriched():
    """The enricher matched a private three-phrase vocabulary while the
    eradicator acted on a five-phrase diagnostic table: three of the
    eradicator's phrases matched no marker, so a failure the eradicator
    fired on enriched nothing — the model retried a diagnosed duplicate
    with no existing-definition context while the gcc-phrased sibling
    failure got one. The shared table plus the overload phrase decides
    both."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.dup_definition_evidence import (
        _enrich_duplicate_definition_failures)
    orig = ("<<<<<<<\nvoid helper(void) {\n    return 0;\n}\n=======\n"
            ">>>>>>>\n\nvoid helper(void) {\n    return 1;\n}\n")
    unit = ConflictUnit(
        session_id="s", step_index=1, path="m.c", language="c",
        unit_id="m.c:1:0", marker_span=(0, 5),
        base=ConflictSide(label="BASE", text="void h(void) {}\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="void h(void) {}\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="void h(void) {}\n"),
        original_worktree_text=orig)
    cand = NS(resolved_text="void helper(void) {\n    return 2;\n}\n")
    fail = NS(message="m.c:9:5: error: 'helper' defined more than once")
    _enrich_duplicate_definition_failures(
        unit, cand, NS(passed=False, hard_failures=[fail]))
    assert "NOTE" in fail.message and "helper" in fail.message, fail.message


def test_rr29_63_prune_is_multiset():
    """MOVED LAW (TRIAL-R39): the multiset form ("each line once,
    wherever it occurs") was itself the clickhouse-0013 defect — it
    deleted generic braces at the file top. RR29-63's law is carried to
    the positional placement: a REORDERED block still prunes, and an
    unrelated earlier duplicate of a block line survives (pop(0)'s bug)."""
    from capybase.merge_intent import place_block_lines

    src = ORCH.read_text()
    assert "remaining.pop(0)" not in src
    block = "def dead_a():\n    return 1\ndef dead_b():\n    return 2"
    result = ("x = 1\n    return 2\nkeep()\n"          # unrelated duplicate
              "def dead_b():\n    return 2\n"           # block, REORDERED
              "def dead_a():\n    return 1\ntail()").splitlines()
    idx = place_block_lines(result, block)
    assert idx is not None
    kept = [l for i, l in enumerate(result) if i not in set(idx)]
    assert kept == ["x = 1", "    return 2", "keep()", "tail()"], kept


def test_rr29_64_decider_is_the_fragmented_side():
    src = (REPO / "src/capybase/conflict_extractor.py").read_text()
    assert '_frag_side = "rep"' in src
    assert "_decider = _frag_side if _broadcasted else" in src


def test_rr29_65_every_inject_exit_stashes():
    src = ORCH.read_text()
    n_stash = len(re.findall(r"_stash_inject_outcome\(path, unit\.unit_id",
                             src))
    n_emit = src.count('"symbol_inject_applied"')
    assert n_stash >= 6, n_stash
    assert n_emit <= n_stash + 2, (n_emit, n_stash)
    # the review pass: the None-symbol arm (S28-304(a)) must not
    # stash — the consumer reads "" as always-present
    assert "_stash_inject_outcome(path, unit.unit_id, None)" not in src
    assert "if symbol is None:" in src


def test_rr29_66_interactive_skip_contract():
    """RR29-66: unrecognized menu input re-prompts (a bare Enter is no
    longer a silent skip), and the stage side refuses marker-laden
    buffers."""
    from capybase.orchestrator import Orchestrator
    orch = Orchestrator.__new__(Orchestrator)
    seen = []
    orch.out = lambda msg: seen.append(msg)
    answers = iter(["", "9", "3"])
    orch.stdin_reader = lambda prompt="": next(answers)
    assert orch._interactive_menu(
        NS(unit_id="m.py:1:0")) == "skip"
    assert any("unrecognized" in s for s in seen)
    # the review pass: a CLOSED stdin (EOF -> "") must not hang the
    # session — bounded re-prompts fall through to the journaled skip
    emitted = []

    class _J:
        def emit(self, *a, **k):
            emitted.append(a)

    orch2 = Orchestrator.__new__(Orchestrator)
    orch2.out = lambda msg: None
    orch2.journal = _J()
    orch2.step = 1
    orch2.stdin_reader = lambda prompt="": ""   # EOF forever
    assert orch2._interactive_menu(NS(unit_id="m.py:1:0")) == "skip"
    assert any(a[0] == "interactive_menu_unanswered" for a in emitted)
    src = ORCH.read_text()
    # RF-811 moved-law carry: the interactive mixin module carries the
    # interactive event strings now (methods verbatim).
    src += (REPO / "src/capybase/interactive.py").read_text()
    assert "file_stage_refused_markers" in src
    assert "interactive_unit_skipped" in src


def test_rr29_67_token_disjoint_splices_raw_edits():
    """RR29-67 (fails pre-fix): the lint-class edit (NULL→nullptr) was
    diff-invisible through the normalized table and silently dropped
    from the merged file."""
    from capybase.structural_resolver import _try_token_disjoint
    base = "int x = compute(a, NULL);"
    cur = "int x = compute(alpha, nullptr);"
    rep = "int x = compute(a, NULL, 42);"
    out = _try_token_disjoint(base, cur, rep)
    assert out is not None, out
    assert "nullptr" in out and "alpha" in out and "42" in out, out


def test_rr29_68_projection_notice_and_refined_obligations():
    src = (REPO / "src/capybase/resolution_engine.py").read_text()
    assert "separator on its own line" in src
    # MOVED LAW (the RR38-32 review pass): this leg pinned the SPELLING
    # `unit.structural_metadata.get("diff3_refined")` — the very line
    # that indexed the refined DICT as a sequence (a swallowed KeyError:
    # every refined unit's prompt carried NO obligation block). The
    # block now derives through extract_obligations; RR29-68's actual
    # law — obligations from the refined/raw sides, NEVER the
    # separator-projected view — is pinned behaviorally instead.
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.resolution_engine import _side_intent_block
    u = ConflictUnit(
        session_id="s", step_index=1, path="a.rs", language="rust",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="f(a);\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="f(a);\ng(b);\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="f(a);\n"),
        original_worktree_text="f(a);\ng(b);\n", marker_span=(0, 1))
    u.structural_metadata["diff3_refined"] = {
        "current": "f(a);\ng(b);\n", "base": "f(a);\n",
        "replayed": "f(a);\n"}
    u.structural_metadata["diff3_projected"] = {
        "current": "f\n(\na\n)\n;\ng\n(\nb\n)\n;\n",
        "base": "f\n(\na\n)\n;\n", "replayed": "f\n(\na\n)\n;\n"}
    block = _side_intent_block(u)
    assert "added g(b);" in block            # the refined line, whole
    assert "added (" not in block            # no projection fragment


def test_rr29_69_defer_model_round_is_gated():
    src = ORCH.read_text()
    assert "enable_defer_model_resolve" in src
    assert 'getattr(getattr(self.config, "future", None),\n' \
           '                       "enable_defer_model_resolve", False)' \
        in src.replace("    ", "    ") or \
        '"enable_defer_model_resolve", False)' in src
    csrc = (REPO / "src/capybase/config.py").read_text()
    assert "enable_defer_model_resolve: bool = False" in csrc
