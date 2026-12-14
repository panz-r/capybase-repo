"""TRIAL-R39's forensic fixes — the clickhouse-history-0013 chain.

The trial's one non-PASS row (NEAR 0.854) was a pipeline failure: the
deletion-respect prune — built for this very case — found the exact
resurrected blocks, cut them position-blind (25 braces deleted at the file
top), the brace gate rejected the result SILENTLY, and the resurrection
guard's downgrade then waived the true positive on "compile-validated"
evidence that was a 12 ms include-less syntax check.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from capybase.config import Config
from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.orchestrator import Orchestrator

REPO = Path(__file__).resolve().parent.parent
CASE = REPO / "extracted-testdata/realworld/clickhouse-history-0013.json"
PATH = "src/Parsers/ASTColumnsTransformers.cpp"


def _take_replayed(marker_text: str) -> str:
    out, st = [], "c"
    for ln in marker_text.split("\n"):
        if ln.startswith("<<<<<<<"):
            st = "A"
            continue
        if ln.startswith("=======") and st == "A":
            st = "B"
            continue
        if ln.startswith(">>>>>>>") and st == "B":
            st = "c"
            continue
        if st in ("c", "B"):
            out.append(ln)
    return "\n".join(out)


def _nonblank(text: str) -> list[str]:
    return [ln for ln in text.split("\n") if ln.strip()]


def _oracle_region(unit: ConflictUnit, oracle: str, ctx: int = 8) -> list[str]:
    """The human oracle's non-blank lines for one conflict block.

    The oracle carries no markers, so the block is located by the context
    bracketing it in the marker file: the last ``ctx`` non-blank lines above
    the block and the first ``ctx`` non-blank lines below it (up to the next
    marker). Context is not the resolution's to change, so both appear
    verbatim in the oracle; the region is what lies between them.
    """
    ml = (unit.original_worktree_text or "").split("\n")
    ol = _nonblank(oracle)
    s, e = unit.marker_span

    def _roll(lines: list[str]) -> list[str]:
        out: list[str] = []
        for ln in lines:
            if ln.startswith("<<<<<<<"):
                break
            if ln.strip():
                out.append(ln)
                if len(out) == ctx:
                    break
        return out

    above = _nonblank("\n".join(ml[:s]))[-ctx:]
    below = _roll(ml[e + 1:])

    def _find(seq: list[str], probe: list[str], start: int) -> int:
        for i in range(start, len(seq) - len(probe) + 1):
            if seq[i:i + len(probe)] == probe:
                return i
        return -1

    a = _find(ol, above, 0)
    assert a >= 0, "the context above the block is not in the oracle"
    a += len(above)
    b = _find(ol, below, a)
    assert b >= 0, "the context below the block is not in the oracle"
    return ol[a:b]


def _orch(repo: Path, *, build: str = "true") -> Orchestrator:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = build
    cfg.tests.final = "true"
    return Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)


def _repo_with(tmp_path: Path, rel: str, text: str) -> Path:
    repo = tmp_path / "r"
    (repo / rel).parent.mkdir(parents=True)
    (repo / rel).write_text(text)
    for cmd in (["init", "-q", "-b", "main"], ["add", "-A"],
                ["-c", "user.name=t", "-c", "user.email=t@e",
                 "commit", "-q", "-m", "seed"]):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True)
    return repo


def _unit(rel: str, lang: str, base: str, cur: str, rep: str,
          worktree: str) -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path=rel, language=lang,
        conflict_type="UU", unit_id=f"{rel}:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=worktree, marker_span=(2, 4),
    )


def _events(orch: Orchestrator, kind: str) -> list[dict]:
    return [e.payload for e in orch.journal.read_events()
            if e.event_type == kind]


@pytest.mark.skipif(not CASE.exists(), reason="corpus case not present")
def test_prune_reproduces_the_clickhouse_0013_oracle(tmp_path):
    """The victim, end to end through the real arm: the replayed take
    (both regions' B sides — the shipped buffer) carries the 63-line
    replaceChildren+transform block and the 3 dead error codes. Pre-fix
    the multiset fallback deleted generic braces at the file top, the
    brace gate returned None, and the un-pruned take shipped (0.854).
    Post-fix the positional cut lands EXACTLY on the human oracle."""
    from capybase.merge_intent import detect_resurrection

    case = json.loads(CASE.read_text())
    buffer = _take_replayed(case["marker_original"])
    findings = detect_resurrection(case["base"], case["current"], buffer)
    assert [f.block_line_count for f in findings] == [63, 4]
    repo = _repo_with(tmp_path, PATH, case["marker_original"])
    # The pruned buffer goes through the whole-file gate, which judges a
    # C++ file only by a compile command (it used to improvise a lone
    # compile and excuse this file's missing includes). A build that
    # always passes stands for the project's: the pin is about where the
    # cut lands, not about compiling one clickhouse source alone.
    orch = _orch(repo, build="sh -c true")
    unit = _unit(PATH, "cpp", case["base"], case["current"],
                 case["replayed"], case["marker_original"])
    out = orch._try_deletion_respect_prune(
        PATH, "cpp", [unit], buffer, findings,
        {"base": case["base"], "current": case["current"],
         "replayed": case["replayed"]}, case["base"])
    assert out is not None, _events(orch, "deletion_respect_prune")
    assert _nonblank(out[0][1].resolved_text) == _nonblank(
        case["expected_resolved"])


def test_prune_declines_are_journaled_never_silent(tmp_path):
    """Every rejection after the success-shaped count emit names itself.
    A buffer that is unbalanced on its own (the prune cannot fix what it
    did not break) used to return None with only the counts on record —
    the trial's misleading 'pruned 67 lines' journal. Now: declined."""
    live = "\n".join(f"int live_{i}() {{ return {i}; }}" for i in range(40))
    dead = "int dead_a()\n{\n    return 1;\n}\nint dead_b()\n{\n    return 2;\n}"
    base = f"{live}\n\n{dead}\n\nint tail() {{ return 0; }}\n"
    cur = f"{live}\n\nint tail() {{ return 0; }}\n"
    rep = f"{live}\n\n{dead}\n\nint tail() {{ return 1; }}\n}}\n"  # stray }
    from capybase.merge_intent import detect_resurrection

    findings = detect_resurrection(base, cur, rep)
    assert findings
    repo = _repo_with(tmp_path, "m.cpp", rep)
    orch = _orch(repo)
    unit = _unit("m.cpp", "cpp", base, cur, rep, rep)
    out = orch._try_deletion_respect_prune(
        "m.cpp", "cpp", [unit], rep, findings,
        {"base": base, "current": cur, "replayed": rep}, base)
    assert out is None
    declined = [p.get("declined") for p in _events(orch, "deletion_respect_prune")
                if p.get("declined")]
    assert declined == ["unbalanced"], declined
    # ...and recorded for the resurrection guard (no waiver over it)
    assert orch._dr_declined == {"m.cpp": "unbalanced"}


def test_prune_declines_an_unplaceable_generic_line(tmp_path):
    """A block line present in the buffer but not adjacent to its own
    code (here the block's closing `}` was separated from its body by the
    rewrite) has no honest position: the arm declines BY NAME rather than
    cutting the first `}` it finds."""
    from capybase.merge_intent import detect_resurrection

    live = "\n".join(f"int live_{i}()\n{{\n    return {i};\n}}"
                     for i in range(40))   # `}` is generic: 40 copies
    dead = "void dead_fn()\n{\n    cleanup_alpha();\n    cleanup_beta();\n}"
    base = f"{live}\n\n{dead}\n\nint tail() {{ return 0; }}\n"
    cur = f"{live}\n\nint tail() {{ return 0; }}\n"
    woven = ("void dead_fn()\n{\n    cleanup_alpha();\n    cleanup_beta();\n"
             "    new_step();\n}")
    rep = f"{live}\n\n{woven}\n\nint tail() {{ return 1; }}\n"
    findings = detect_resurrection(base, cur, rep)
    assert findings
    repo = _repo_with(tmp_path, "w.cpp", rep)
    orch = _orch(repo)
    unit = _unit("w.cpp", "cpp", base, cur, rep, rep)
    out = orch._try_deletion_respect_prune(
        "w.cpp", "cpp", [unit], rep, findings,
        {"base": base, "current": cur, "replayed": rep}, base)
    assert out is None
    declined = [p.get("declined") for p in _events(orch, "deletion_respect_prune")
                if p.get("declined")]
    assert declined == ["ambiguous_block_placement"], declined


def test_downgrade_never_waives_the_sessions_own_prune_decline():
    """clickhouse-0013's waiver: the end-of-rebase scan flagged exactly
    the 67 lines the session's deletion-respect prune had named, and the
    resolved-file provenance arm downgraded the stop on 'compile-validated'
    evidence. A path whose prune DECLINED its cut is a known unrepaired
    resurrection — the scan is the backstop the arm's docstring promises.
    Control: the same resolved path with no prune decline still downgrades
    (P5 v2's law), and a woven_merge decline (not the arm's shape — it
    claims nothing) does not block the waiver."""
    import tempfile

    from tests.test_resurrection_orchestrator import (
        _emits, _make_resurrection_repo, _orch as _rorch)
    from tests.conftest import git

    for declined, expect_stop in ((None, False), ("woven_merge", False),
                                  ("unbalanced", True)):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            git(repo, "init", "-q", "-b", "main")
            ctx = _make_resurrection_repo(repo)
            orch = _rorch(repo, policy="stop")
            orch._resolved_validated_paths = {"app.py"}
            if declined == "woven_merge":
                # through the REAL arm: a buffer outside the replayed shape
                u = _unit("app.py", "python", "a\n", "", "a\nb\n", "a\n")
                assert orch._try_deletion_respect_prune(
                    "app.py", "python", [u], "x\ny\nz\n", [],
                    {"replayed": "a\nb\n"}, "a\n") is None
                assert not getattr(orch, "_dr_declined", None)
            elif declined:
                orch._dr_declined = {"app.py": declined}
            findings = orch._resurrection_scan(
                start_oid=ctx["start_oid"], onto_oid=ctx["onto_oid"],
                result_oid=ctx["result_oid"])
            assert findings
            events = _emits(orch)
            result = orch._handle_resurrections(
                findings, start_oid=ctx["start_oid"],
                backup_ref="capybase/backup/x")
            kinds = [e[0] for e in events]
            assert result.escalated is expect_stop, (declined, kinds)
            assert ("resurrection_downgrade_refused" in kinds) is expect_stop
            assert ("resurrection_downgrade" in kinds) is (not expect_stop)


def test_cpp_out_of_class_definitions_are_entities():
    """C: guard 3 of the keyword-less method heuristic rejected every
    `::` name, so `void A::f() {...}` — the body of nearly every .cpp —
    parsed to ZERO units (confidence 1.0). The qualified name is the
    identity (A::f vs B::f must not collide); destructors, operators,
    template-qualified owners, and namespace-nested definitions all
    resolve. Control: free functions and control flow are unchanged."""
    from capybase.adapters import abstract_parser as ap

    def names(src):
        ir = ap.parse_file(src, language="cpp")
        return [(u.kind, u.name) for u in ap.all_units_flat(ir)]

    assert names("void A::f()\n{\n    k();\n}\n") == [("function", "A::f")]
    assert names("A::~A()\n{\n    x();\n}\n") == [("function", "A::~A")]
    assert names("bool A::operator==(const A & o) const\n{\n    return 1;\n}\n"
                 ) == [("function", "A::operator==")]
    assert names("template <typename T>\nvoid ns::A<T>::f()\n{\n    k();\n}\n"
                 ) == [("function", "ns::A::f")]
    nested = names("namespace N\n{\nvoid A::f()\n{\n    k();\n}\n"
                   "void B::f()\n{\n    k();\n}\n}\n")
    assert ("method", "A::f") in nested and ("method", "B::f") in nested
    ir = ap.parse_file("void A::f()\n{\n}\nvoid B::f()\n{\n}\n", language="cpp")
    assert not ap.has_duplicate_identities(ap.all_units_flat(ir))
    # controls
    assert names("void f() const\n{\n    k();\n}\n") == [("function", "f")]
    assert names("void g()\n{\n    std::sort(a, b);\n    if (x) {\n        y();\n"
                 "    }\n}\n") == [("function", "g")]


@pytest.mark.skipif(not CASE.exists(), reason="corpus case not present")
def test_clickhouse_0013_region_splits_at_function_boundaries():
    """The victim's region 2 (replayed side: 13 out-of-class definitions)
    had NO entity points, so FU-RR-F05's statement fallback cut it into
    eight mid-function fragments. Every entity point now lands on a
    definition header."""
    import capybase.conflict_extractor as ce

    case = json.loads(CASE.read_text())
    lines = case["marker_original"].split("\n")
    rep = "\n".join(lines[241:483]) + "\n"
    pts = ce._side_entity_split_points(rep, "cpp")
    assert len(pts) >= 10, pts
    rl = rep.split("\n")
    assert all("::" in rl[p] and "(" in rl[p] for p in pts), [
        rl[p] for p in pts]


def _region2_unit(case: dict):
    lines = case["marker_original"].split("\n")
    s, e = 239, 483
    assert lines[s].startswith("<<<<<<<") and lines[e].startswith(">>>>>>>")
    return ConflictUnit(
        session_id="s", step_index=1, path=PATH, language="cpp",
        conflict_type="UU", unit_id=f"{PATH}:1:1",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=case["base"]),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="\n".join(lines[241:483]) + "\n"),
        original_worktree_text=case["marker_original"], marker_span=(s, e))


@pytest.mark.skipif(not CASE.exists(), reason="corpus case not present")
def test_lopsided_fragments_carry_their_same_named_base():
    """D: the empty-side lopsided split keyed every fragment add/add (empty
    base), so the dead transform read as NEW code — to the model, and to
    the free one_sided_change rule that would take it verbatim. Same-named
    base entities now frame those fragments: the transform fragment's
    base IS transform, and delete_side honors current's deletion with zero
    model calls; the JSON fragments (absent from base) stay additions."""
    from capybase.conflict_extractor import _split_unit_at_entities
    from capybase.structural_resolver import resolve_structurally

    case = json.loads(CASE.read_text())
    subs = _split_unit_at_entities(_region2_unit(case))
    assert len(subs) >= 3
    by_head = {}
    for su in subs:
        head = next(ln for ln in su.replayed.text.split("\n") if ln.strip())
        by_head[head.split("(")[0].split()[-1]] = su
    tr = by_head["ASTColumnsReplaceTransformer::transform"]
    assert "replace_map" in tr.base.text           # its true base
    res = resolve_structurally(tr)
    assert res.rule == "delete_side" and not res.text.strip()
    added = [su for su in subs if not su.base.text.strip()]
    assert added and all("JSON" in su.replayed.text for su in added)
    # the merge floor never glues a deletion candidate to an addition (the
    # live verification run: the 13-line dead replaceChildren absorbed the
    # tiny new writeJSON methods, and the model's whole-block keep/drop
    # could only resurrect it or lose them)
    rc = by_head["ASTColumnsReplaceTransformer::replaceChildren"]
    assert "JSON" not in rc.replayed.text
    res = resolve_structurally(rc)
    assert res.rule == "delete_side" and not res.text.strip()


def test_name_aligned_base_never_slices_a_broadcast_side():
    """The gate: a NON-empty unstructured side is broadcast into fragment
    0 — slicing the base there would mint a false DELETION in every later
    fragment when that side still CARRIES the entities in a form the
    splitter could not cut. MOVED LAW (TRIAL-R41 fix 8): the license is
    "defines none of the fragments' names", not "empty". Here the side
    replaced the four functions with one variable and the other side left
    them untouched — a TRUE deletion (each fragment now reads CLEANLY
    deleted; the empty base read them as replayed ADDITIONS, resurrecting
    deleted code). The side that still defines them keeps the empty base
    (below)."""
    from capybase.conflict_extractor import _split_unit_at_entities

    funcs = "\n\n".join(
        f"void A::f{i}()\n{{\n" + "\n".join(f"    step_{i}_{k}();" for k in range(9))
        + "\n}" for i in range(4))
    small = "int touched = 1;\n"
    worktree = "\n".join(["// head", "<<<<<<< A", small.rstrip("\n"), "=======",
                          funcs, ">>>>>>> B", "// tail"])
    wl = worktree.split("\n")
    u = ConflictUnit(
        session_id="s", step_index=1, path="m.cpp", language="cpp",
        conflict_type="UU", unit_id="m.cpp:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=funcs),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=small),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=funcs + "\n"),
        original_worktree_text=worktree, marker_span=(1, len(wl) - 2))
    subs = _split_unit_at_entities(u, min_region_lines=10, min_sub_lines=4)
    assert len(subs) > 1 and subs[0].current.text.strip()   # broadcast
    assert all(su.base.text.strip() for su in subs), [
        su.base.text[:30] for su in subs]
    # the side that still DEFINES the entities (inside a preprocessor block
    # the splitter will not cut at) keeps the empty base — no false deletion
    carried = "#if KEEP\n" + funcs + "\n#endif\n"
    worktree = "\n".join(["// head", "<<<<<<< A", carried.rstrip("\n"),
                          "=======", funcs, ">>>>>>> B", "// tail"])
    u2 = u.model_copy(update={
        "current": ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=carried),
        "original_worktree_text": worktree,
        "marker_span": (1, len(worktree.split("\n")) - 2)})
    subs2 = _split_unit_at_entities(u2, min_region_lines=10, min_sub_lines=4)
    assert all(not su.base.text.strip() for su in subs2), [
        su.base.text[:30] for su in subs2]


@pytest.mark.skipif(not CASE.exists(), reason="corpus case not present")
def test_structure_match_separates_the_false_pass(monkeypatch):
    """E: the token-SET sim scored clickhouse-0013's September output PASS
    0.991 while it closed a function one `}` early (every later definition
    nested inside it) and dropped the ErrorCodes declarations; a duplicated
    class header costs the set-based sim nothing at all. The recorded
    co-metric — definition identities with their container path — reads
    the oracle 1.0, a true near-miss (the trial's resurrected functions)
    high, and the misnested 'pass' grossly low; the suspect list names
    only no-build PASS rows under the bar (never a verdict)."""
    from types import SimpleNamespace as NS

    from tests.test_live_eval import _load_harness

    h = _load_harness()
    case = json.loads(CASE.read_text())
    orc = case["expected_resolved"]
    assert h._structure_match(orc, orc, "cpp") == 1.0
    # Misnested: the oracle minus the brace that closes its first definition
    # ending in an indented block — every later definition nests inside it.
    misnested = orc.replace("    }\n}\n", "    }\n", 1)
    assert misnested != orc
    low = h._structure_match(misnested, orc, "cpp")
    near = h._structure_match(
        orc.replace("void ASTColumnsTransformerList::writeJSON",
                    "void ASTColumnsReplaceTransformer::transform(ASTs & n) "
                    "const\n{\n}\n\nvoid ASTColumnsTransformerList::writeJSON",
                    1), orc, "cpp")
    assert low is not None and low < 0.5 < near < 1.0, (low, near)
    assert h._token_jaccard(misnested, orc) >= 0.99  # the sim stays blind
    rows = [NS(id="a", verdict="PASS", compiles_scope="c_build_degraded",
               structure_match=low),
            NS(id="b", verdict="PASS", compiles_scope="c_build",
               structure_match=low),        # a real build outranks it
            NS(id="c", verdict="NEAR_MATCH", compiles_scope="brace",
               structure_match=low),
            NS(id="d", verdict="PASS", compiles_scope="brace",
               structure_match=None)]
    assert h._structure_suspects(rows) == ["a"]


def _case_repo(tmp_path: Path, case: dict):
    from tests.conftest import git
    from tests.multistep_builder import CommitEdit, build_multistep_rebase

    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    build_multistep_rebase(
        repo, base_files={PATH: case["base"]},
        feat_commits=[CommitEdit("feat", {PATH: case["replayed"]})],
        main_commits=[CommitEdit("main", {PATH: case["current"]})],
        stop_early=True)
    orch = _orch(repo)
    from tests.conftest import gather_units_via_policy
    units = gather_units_via_policy(orch, 1, "s")
    return orch, units[PATH]


@pytest.mark.skipif(not CASE.exists(), reason="corpus case not present")
def test_empty_side_honor_keeps_the_keepers_additions(tmp_path):
    """G: the empty-side rule honored current's deletion of `namespace
    ErrorCodes { 3 dead codes }` WHOLESALE and lost the replayed side's
    new BAD_ARGUMENTS declaration the kept code uses (_accept_deletion's
    own law: never drop what the keeper added). Through the real
    extractor + the real seat on the case as a stopped rebase, region 1
    resolves to exactly the human oracle's region."""
    from capybase.merge_intent import deletion_respecting_union as dru

    case = json.loads(CASE.read_text())
    orch, units = _case_repo(tmp_path, case)
    u0 = units[0]
    assert not (u0.current.text or "").strip()
    out = orch._try_empty_side_fragment(u0)
    assert out is not None
    got = _nonblank(out.accepted.resolved_text)
    # Four lines, each the oracle's own for this block: the kept namespace
    # header, its braces, and the one declaration the kept code needs.
    assert len(got) == 4
    assert got == _oracle_region(u0, case["expected_resolved"])
    # the law's edges: an EDIT of deleted content stays contingent (the
    # deletion wins — zenodo-0027's shape); an addition inside a FUNCTION
    # body is a modify/delete the model judges; non-brace files unchanged
    assert dru("x = old_style(a)\ny = 1", "x = new_style(a)\ny = 1", "cpp") is None
    assert dru("void f()\n{\n    a();\n}", "void f()\n{\n    a();\n    b();\n}",
               "cpp") is False
    assert dru("a = 1", "a = 1\nb = 2", None) is None


@pytest.mark.skipif(not CASE.exists(), reason="corpus case not present")
def test_side_collapse_never_fires_on_an_honored_pure_deletion():
    """F: the collapse detector measured the dropped side by the share of
    its NEW lines kept — a pure-deletion side has none (0/0 read 0.0), so
    it fired on clickhouse-0013's ORACLE itself and the adjudicator
    escalated the right merge twice (verification runs). A deletion
    side's work is its deletions: honored -> no collapse. Control: the
    replayed side verbatim (deletions resurrected) still collapses."""
    from capybase.orchestrator import _detect_side_collapse

    case = json.loads(CASE.read_text())
    b, cur, rep = case["base"], case["current"], case["replayed"]
    assert _detect_side_collapse(b, cur, rep, case["expected_resolved"]) is None
    det = _detect_side_collapse(b, cur, rep, rep)
    assert det is not None and det["collapsed_to"] == "replayed"


@pytest.mark.skipif(not CASE.exists(), reason="corpus case not present")
def test_name_aligned_sub_units_skip_the_asymmetry_union_ban(tmp_path):
    """I: parent_has_asymmetry bans the union rules for split sub-units
    because a fragment can LOOK like a pure insertion while the parent
    deleted lots (nlohmann-0020). A name-aligned sub-unit's base is
    truthful (D), so the ban's premise is gone — but it still routed the
    victim's genuine JSON additions to the model, which re-emitted the
    dead replaceChildren from its raw-worktree context (live). The
    extractor stamps base_named; the orchestrator's ban skips it."""
    case = json.loads(CASE.read_text())
    _orch_, units = _case_repo(tmp_path, case)
    subs = [u for u in units if "#s" in u.unit_id]
    assert subs and all(u.structural_metadata.get("base_named") for u in subs)
    assert all(u.structural_metadata.get("parent_has_deletions") for u in subs)
    # MOVED-LAW CARRY (the RR42 review): this read the ban's SOURCE TEXT
    # (the `base_named` exemption within 300 chars of the flag write);
    # the law is now orchestrator._mark_parent_asymmetry, so it is driven:
    # the victim's real sub-units carry parent_has_deletions yet never flag
    from capybase.orchestrator import _mark_parent_asymmetry
    assert not any(_mark_parent_asymmetry(u) for u in subs)
    assert not any(u.structural_metadata.get("parent_has_asymmetry")
                   for u in subs)
