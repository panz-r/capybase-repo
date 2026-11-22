"""TRIAL-R49's ledgered fixes: IC1's triaged disposition (the note's
scope, the softening DECLINED), the sim-identity question's disposition
(by-design: the complementary metrics saw what token-Jaccard could
not), and IC2 (the header caller-context carrier)."""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _load_harness(name="lerw_r49"):
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        name, REPO / "scripts" / "live_eval_realworld.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop(name, None)
    return m


# ---------------------------------------------------------------------------
# R49-IC1 — the note names the excused scope; the softening is DECLINED
# ---------------------------------------------------------------------------

def test_r49_ic1_the_note_names_the_excused_scope():
    """duckdb-0110's audit trail: the divergent scoring pass was an
    EXCUSED build (sibling_only — a header's targeted build never
    compiles its blast radius). The old note read as two equal-strength
    builds disagreeing; the scope note names the asymmetry."""
    m = _load_harness()
    res = m.CaseResult(
        id="duckdb-history-0110", language="cpp", dataset="duckdb-history",
        escalated=True)
    res.compiles_scope = "c_build"
    res.compiles_excused = "sibling_only"
    note = m._content_blame_note(res, False, False)
    assert "CONTENT BLAME UNPROVEN" in note
    assert "scoring-pass scope: c_build" in note
    assert "excused: sibling_only" in note
    # a clean (unexcused) pass carries the scope but no excuse
    res2 = m.CaseResult(
        id="x", language="cpp", dataset="d", escalated=True)
    res2.compiles_scope = "c_build"
    res2.compiles_excused = None
    note2 = m._content_blame_note(res2, False, False)
    assert "scoring-pass scope: c_build" in note2
    assert "excused" not in note2
    # the vacuous legs ride when present
    res3 = m.CaseResult(
        id="y", language="cpp", dataset="d", escalated=True)
    res3.compiles_scope = "c_build"
    note3 = m._content_blame_note(res3, True, True)
    assert "vacuous (<150ms)" in note3


def test_r49_ic1_the_softening_is_declined():
    """The verdict stays ESCALATE on the divergence shape: the scoring
    pass is excused/sibling-scoped (weaker than the full-gate fail the
    oracle passes) — the R43-IC1 fresh-gate door already encodes this
    lesson (three correct escalations were relabelled PASS on excused
    builds). The source law: no GU/WORKING arm keyed on
    gate_divergence_suspect."""
    m = _load_harness()
    # a fully divergence-shaped escalated row reads ESCALATE, not GU
    r = m.CaseResult(
        id="duckdb-history-0110", language="cpp",
        dataset="duckdb-history", escalated=True,
        reason="compiler authority: pre-continue build failed")
    r.gate_divergence_suspect = True
    r.content_blame_unproven = True
    r.compiles = True
    r.compiles_scope = "c_build"
    r.compiles_excused = "sibling_only"   # the R43-IC1 door blocks PASS
    r.marker_free = True
    r.matches_oracle = 0.99
    r.oracle_builds = True
    assert m._verdict_chain(r) == "ESCALATE"


# ---------------------------------------------------------------------------
# R49 sim-identity — closed as by-design (the complement saw it)
# ---------------------------------------------------------------------------

def test_r49_sim_identity_the_complementary_metrics_saw_it():
    """php-0060's row: token-Jaccard read 1.0 (set-based: the woven
    else-branch DUPLICATES tokens already in the file — the union grew
    by ~nothing) while region_divergence read 1.0 and skeleton 0.9988.
    The metric system worked as designed — the row carries the truth;
    token-Jaccard's duplication-blindness is its known cost (the
    order-insensitivity it exists for). Disposition: no fix."""
    import json
    rows = json.load(open("/var/tmp/m15abc/resultsR49.json"))
    r = [x for x in rows if x["id"] == "php-history-0060"][0]
    assert r["matches_oracle"] == 1.0            # the blind metric
    assert r["region_divergence"] == 1.0         # the region metric SAW it
    assert r["skeleton_similarity"] < 1.0        # the skeleton saw it too


# ---------------------------------------------------------------------------
# R49-IC2 — the header caller-context carrier
# ---------------------------------------------------------------------------

def _mk_unit(m_orch, path="src/inc/physical_operator_type.hpp",
             region="PhysicalOperatorType GetEntry(Retriever &retriever);\n"):
    from capybase.conflict_model import ConflictSide, ConflictUnit
    S = lambda l, t: ConflictSide(label=l, text=t)
    return ConflictUnit(
        session_id="s", step_index=1, path=path, language="cpp",
        unit_id=f"{path}:1:0", unit_kind="text_marker_block",
        base=S("BASE", region), current=S("CURRENT_UPSTREAM_SIDE", region),
        replayed=S("REPLAYED_COMMIT_SIDE", region),
        original_worktree_text=region, marker_span=(0, 3),
        structural_metadata={})


class _GitStub:
    def __init__(self, hits):
        self.hits = hits
        self.calls = []

    def _run_ok(self, args, *, what=""):
        self.calls.append(args)
        return self.hits


def test_r49_ic2_header_units_get_the_caller_note(tmp_path):
    """duckdb-0110's lever: a HEADER unit's resolve prompt carries the
    tree's own call sites of the conflicted symbols — the API-shaping
    choice sees its callers at RESOLVE time (the session can never
    repair the unowned caller afterwards)."""
    from capybase.orchestrator import Orchestrator
    orch = Orchestrator.__new__(Orchestrator)
    orch.git = _GitStub(
        "src/catalog/catalog.cpp:1278: auto e = GetEntry(retriever, name);\n"
        "src/inc/x.hpp:1: inline void other(void) {}\n")
    unit = _mk_unit(orch)
    orch._stash_header_caller_note(unit.path, unit)
    note = unit.structural_metadata.get("header_caller_note")
    assert note, "the header unit must carry the caller note"
    assert "catalog.cpp:1278" in note
    assert "GetEntry" in note
    assert "HOW THE TREE USES THIS FILE" in note
    # the unit's OWN file never rides (self-references are not callers)
    assert "src/inc/physical_operator_type.hpp" not in note
    # idempotent (the first stash wins)
    orch.git.hits = "src/other.cpp:9: nothing\n"
    orch._stash_header_caller_note(unit.path, unit)
    assert "src/other.cpp" not in unit.structural_metadata[
        "header_caller_note"]


def test_r49_ic2_non_headers_and_empty_greps_decline(tmp_path):
    from capybase.orchestrator import Orchestrator
    orch = Orchestrator.__new__(Orchestrator)
    orch.git = _GitStub("src/a.cpp:1: GetEntry\n")
    # TRIAL-R98-a: an IMPLEMENTATION path now gets the note too (the
    # 0390 law — a .cpp composition can break an unowned sibling's
    # calls); the pre-R98-a "non-header: no note" premise is retired
    cu = _mk_unit(orch, path="src/catalog/catalog.cpp")
    orch._stash_header_caller_note(cu.path, cu)
    assert "header_caller_note" in cu.structural_metadata
    # a header whose symbols grep nothing: no note
    orch.git = _GitStub("")
    hu = _mk_unit(orch)
    orch._stash_header_caller_note(hu.path, hu)
    assert "header_caller_note" not in hu.structural_metadata
    # a raising git belt: no note, no raise
    class _Boom:
        def _run_ok(self, *a, **k):
            raise RuntimeError("git down")
    orch.git = _Boom()
    hu2 = _mk_unit(orch)
    orch._stash_header_caller_note(hu2.path, hu2)
    assert "header_caller_note" not in hu2.structural_metadata


def test_r49_ic2_the_note_rides_every_carrier():
    """The S28-237 doctrine: the note the loop needs must ride every
    carrier the loop uses — the resolve prompt, the retry prompt, and
    the repair prompt (the era-note precedent)."""
    import inspect
    from capybase import resolution_engine as re_mod
    src = inspect.getsource(re_mod)
    n_reads = src.count('"header_caller_note"')
    assert n_reads >= 3, f"three carriers must read it (found {n_reads})"
    for var in ("header_caller_ctx", "_header_caller_r",
                "_header_caller_t"):
        assert var in src, var
