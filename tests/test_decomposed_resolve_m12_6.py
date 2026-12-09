"""M12-6 step 2 (S30-46): THE DECOMPOSED RESOLVE — the splitter and
the reassembly, pinned. THE LAWS: the def-use closure keeps callers
with callees (conservative — either side's body mentions bind);
entities whose sides are byte-identical are NEVER billed (the
untouched-bytes law); the reassembly splices merged bodies into the
CURRENT frame in reverse span order (deterministic — the same
components and merges reassemble to the same bytes); unresolved
components stay residual (a missing merge leaves the component's
bytes untouched, never guessed); glue rides the current frame (the
registered v1 boundary)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from capybase.oversized import (  # noqa: E402
    Component,
    EntityRegion,
    decompose_unit,
    reassemble,
)

CPP = "cpp"

CUR = (
    "int solo_one() { return 1; }\n"
    "int caller() { return callee_a() + 1; }\n"
    "int callee_a() { return 3; }\n"
    "int changed() { return 10; }\n")
REP = (
    "int solo_one() { return 1; }\n"
    "int caller() { return callee_a() + 2; }\n"
    "int callee_a() { return 33; }\n"
    "int changed() { return 20; }\n")


def test_the_splitter_closes_callers_and_flags_identical():
    comps = decompose_unit(CUR, REP, CPP)
    names = {tuple(c.entities) for c in comps}
    assert ("solo_one",) in names          # identical + independent
    assert ("changed",) in names           # differs — billable
    big = next(c for c in comps if "caller" in c.entities)
    assert set(big.entities) == {"caller", "callee_a"}
    solo = next(c for c in comps if c.entities == ["solo_one"])
    assert solo.identical is True
    changed = next(c for c in comps if c.entities == ["changed"])
    assert changed.identical is False
    # the regions carry exact spans in both sides
    # the parser's body excludes the trailing newline (the span ends
    # at the closing brace — the reassembly leaves the frame's
    # newlines in place)
    assert changed.current[0].body == "int changed() { return 10; }"
    assert changed.replayed[0].body == "int changed() { return 20; }"


def test_the_reassembly_is_deterministic_and_residual_safe():
    comps = decompose_unit(CUR, REP, CPP)
    key = ",".join(next(
        c for c in comps if c.entities == ["changed"]).entities)
    merged = {"changed": "int changed() { return 99; }\n"}
    out1 = reassemble(CUR, comps, merged)
    out2 = reassemble(CUR, comps, merged)
    assert out1 == out2                      # deterministic
    assert "return 99" in out1               # the merge landed
    assert "solo_one() { return 1; }" in out1   # identical untouched
    assert "callee_a() + 1" in out1          # residual: no merge given
    # no merges at all -> byte-identical to the current frame
    assert reassemble(CUR, comps, {}) == CUR


def test_a_single_entity_is_not_a_decomposition():
    cur = "int only() { return 1; }\n"
    assert decompose_unit(cur, cur + "x", CPP) == []
    assert decompose_unit("", REP, CPP) == []


def test_the_rung_gates_on_size_and_flag(tmp_path):
    """The orchestrator rung: flag off -> None; a small unit -> None
    (the ordinary path owns it); no engine needed for the declines."""
    import tempfile
    from types import SimpleNamespace

    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from tests.conftest import git

    repo = Path(tempfile.mkdtemp(prefix="dr-")) / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "k.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-qm", "b")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.journal.store_validations = False

    def _unit(cur, rep):
        return SimpleNamespace(
            path="m.cpp", language="cpp", unit_id="m.cpp:1:0",
            current=SimpleNamespace(text=cur),
            replayed=SimpleNamespace(text=rep))

    small = _unit(CUR, REP)
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    assert orch._try_decomposed_resolve(small, SimpleNamespace()) is None
    orch2 = Orchestrator(cfg, repo=str(repo), resolution_engine=None)

    big_cur = ("int f%d() { return %d; }\n" * 1).join(
        [f"int g{i}() {{ return {i}; }}\n" for i in range(60)])
    big = _unit(big_cur * 1, big_cur)
    # no engine configured -> the component asks raise -> residual
    # -> no merges -> None (the honest decline, no exception escapes)
    assert orch2._try_decomposed_resolve(big, SimpleNamespace()) is None


def test_a_foreign_entity_inside_the_range_makes_it_residual():
    """S30-46b: the spliceability law — A and B connected with the
    unrelated X defined BETWEEN them: the component's full range
    includes X's body, and splicing the merged body there would
    DELETE X. Such a component is residual — X survives byte-for-
    byte, the component's merge never lands."""
    cur = (
        "int caller() { return callee() + 1; }\n"
        "int foreign_x() { return 42; }\n"      # between, unrelated
        "int callee() { return 2; }\n"
        "int changed() { return 10; }\n")
    rep = cur.replace("+ 1", "+ 2").replace("return 2", "return 22") \
        .replace("return 10", "return 20")
    comps = decompose_unit(cur, rep, CPP)
    big = next(c for c in comps if "caller" in c.entities)
    assert set(big.entities) == {"caller", "callee"}
    assert big.spliceable is False          # foreign_x inside the range
    merged = {",".join(big.entities): "int caller() { return 999; }\n",
              "changed": "int changed() { return 99; }\n"}
    out = reassemble(cur, comps, merged)
    assert "foreign_x() { return 42; }" in out   # X survives
    assert "return 999" not in out                # the merge never landed
    assert "return 99" in out                     # others still land


def test_non_whitespace_glue_breaks_spliceability():
    """Load-bearing glue (a comment) between component members is
    REPLACED by the merged body — the merge ask never saw it — so
    the component is residual rather than lossy."""
    cur = (
        "int caller() { return callee() + 1; }\n"
        "// load-bearing comment between the members\n"
        "int callee() { return 2; }\n")
    rep = cur.replace("+ 1", "+ 2")
    comps = decompose_unit(cur, rep, CPP)
    big = next(c for c in comps if "caller" in c.entities)
    assert big.spliceable is False
    assert reassemble(cur, comps, {
        ",".join(big.entities): "int caller() { return 9; }\n"}) == cur


def test_one_sided_replayed_entities_are_measured():
    """Replay obligations the current frame cannot carry: entities the
    replayed side ADDED have no current counterpart — their bytes are
    the silent-loss risk the rung declines on."""
    from capybase.oversized import one_sided_replayed_bytes
    cur = "int keep() { return 1; }\n"
    rep = cur + "int added_by_replay() { return 2; }\n"
    n = one_sided_replayed_bytes(cur, rep, CPP)
    assert n >= len("int added_by_replay() { return 2; }")
    assert one_sided_replayed_bytes(cur, cur, CPP) == 0


def test_rr6_33_identical_bodies_get_distinct_spans():
    """RR6-33 leg 1 (fails pre-fix): _regions_of find-from-0 handed
    every duplicate body the FIRST occurrence's span — two entities
    shared one span and reassembly spliced both components into the
    same bytes. Each successive duplicate consumes the NEXT
    occurrence; a claimant beyond the occurrence count declines (no
    span rather than a wrong span)."""
    from types import SimpleNamespace as NS
    from capybase.oversized import _regions_of
    ents = [
        NS(name="alpha", kind="function", body="int stub(void) { return 0; }"),
        NS(name="beta", kind="function", body="int stub(void) { return 0; }"),
        NS(name="gamma", kind="function", body="int stub(void) { return 0; }"),
    ]
    side = ("int stub(void) { return 0; }\n"
            "int other(void) { return 1; }\n"
            "int stub(void) { return 0; }\n")
    regions = _regions_of(ents, side)
    spans = sorted(r.span for r in regions.values())
    assert spans == [(0, 28), (59, 87)], spans    # DISTINCT occurrences
    assert "gamma" not in regions                  # only two exist


def test_rr6_33_reassemble_declines_overlapping_edits():
    """RR6-33 leg 2 (fails pre-fix): reassembly applied edits at
    already-spliced coordinates — overlapping components corrupted the
    file. An edit overlapping an accepted one is declined and its
    component stays residual (the residual law)."""
    from capybase.oversized import reassemble, Component, EntityRegion

    def _r(span):
        return EntityRegion(name="x", kind="function",
                            body="b", span=span)

    # two components whose spans OVERLAP (the duplicate-body disease)
    comps = [
        Component(entities=["a"], identical=False, spliceable=True,
                  current=[_r((0, 28))], replayed=[_r((0, 28))]),
        Component(entities=["b"], identical=False, spliceable=True,
                  current=[_r((0, 28))], replayed=[_r((0, 28))]),
    ]
    cur = "int stub(void) { return 0; }\nint tail(void) { return 2; }\n"
    merged = {"a": "int a(void) { return 10; }",
              "b": "int b(void) { return 20; }"}
    out = reassemble(cur, comps, merged)
    assert out.count("int a(void)") + out.count("int b(void)") == 1, (
        f"exactly ONE component may claim the shared bytes; got {out!r}")
    assert "int tail(void) { return 2; }" in out   # the tail survives


def test_rr17_41_a_replayed_overload_edit_counts_one_sided():
    """RR17-41 (fails pre-fix): overload sets share a NAME while
    being distinct functions; the name-keyed one-sided guard read a
    sibling overload's name as 'present' and counted NOTHING while
    the decomposition's representative model (longest same-name
    body) dropped the edited sibling from every region — its
    replayed bytes would vanish into glue. The guard is now
    BODY-granular within the name: a replayed body that exists in
    no same-name current entity counts (the rung declines to the
    whole-unit fallback); an IDENTICAL sibling counts nothing
    (glue preserves it byte-for-byte — reassemble never touches
    glue, pinned below)."""
    from capybase.oversized import (one_sided_replayed_bytes,
                                    decompose_unit, reassemble)
    cur = ("void process(int code) { handle_int(code); }\n"
           "void process(double val) { handle_double(val); }\n"
           "void other() { return; }\n")
    rep_edit = cur.replace("handle_int(code)", "handle_int_NEW(code);")
    # the guard sees the dropped overload's replayed bytes
    n = one_sided_replayed_bytes(cur, rep_edit, CPP)
    assert n >= len("void process(int code) { handle_int_NEW(code); }")
    # identical sides and identical siblings: nothing one-sided
    assert one_sided_replayed_bytes(cur, cur, CPP) == 0
    # the byte-preservation law (the report's 'silent loss' claim is
    # the opposite of the truth): glue — including a dropped
    # overload's current bytes — survives reassembly untouched
    comps = decompose_unit(cur, cur, CPP)
    assert reassemble(cur, comps, {}) == cur


# ---------------------------------------------------------------------------
# The rung's terminal lines: every exit after the engaged event goes
# through the decline journal (an engaged mechanism with no terminal
# line reads as a hang in the record).
# ---------------------------------------------------------------------------

def _big_unit():
    from types import SimpleNamespace as NS

    fill = "".join(
        f"int filler_{i}() {{ return {i}; }}\n" for i in range(200))
    cur = CUR + fill
    rep = REP + fill
    unit = NS(path="m.cpp", language="cpp", unit_id="m.cpp:1:0",
              current=NS(text=cur), replayed=NS(text=rep))
    return unit, cur, rep


def _dr_orch(tmp_path, engine):
    import tempfile
    from pathlib import Path

    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from tests.conftest import git

    repo = Path(tempfile.mkdtemp(prefix="dr-")) / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "k.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-qm", "b")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.journal.store_validations = False
    return Orchestrator(cfg, repo=str(repo), resolution_engine=engine)


def _kinds(orch):
    return [(e.event_type, e.payload) for e in orch.journal.read_events()]


def test_engaged_with_no_merge_declines_by_name(tmp_path):
    """Every component ask fails (no endpoint) — the residual law keeps
    the pieces, the rung declines. The record must carry the terminal
    line: an engaged mechanism whose round ends in silence reads as a
    hang, and the funnel's decline counts miss the round entirely."""
    import types

    unit, _cur, _rep = _big_unit()
    orch = _dr_orch(tmp_path, engine=None)  # asks raise -> residual
    out = orch._try_decomposed_resolve(unit, types.SimpleNamespace())
    assert out is None
    kinds = _kinds(orch)
    assert any(k == "decomposed_resolve_engaged" for k, _p in kinds)
    declined = [p for k, p in kinds
                if k == "decomposed_resolve_declined"]
    assert any(p.get("reason") == "no_component_merged"
               for p in declined), kinds


def test_a_reassembly_no_op_declines_by_name(tmp_path):
    """A merged body that byte-equals the component's current range
    reassembles to the current frame — nothing changed, no candidate.
    The round still owes its terminal line (the same record law)."""
    import types

    from capybase.oversized import decompose_unit

    unit, cur, rep = _big_unit()
    orch = _dr_orch(tmp_path, engine=object())
    comps = decompose_unit(cur, rep, CPP)
    bodies = {}
    for c in comps:
        if c.identical or not c.spliceable or not c.current:
            continue
        start = min(r.span[0] for r in c.current)
        end = max(r.span[1] for r in c.current)
        bodies[",".join(c.entities)] = cur[start:end]
    assert bodies, "the fixture must leave at least one billable body"
    orch._component_merge_ask = (
        lambda u, key, cur_bodies, rep_bodies: bodies[key])
    out = orch._try_decomposed_resolve(unit, types.SimpleNamespace())
    assert out is None
    kinds = _kinds(orch)
    assert any(k == "decomposed_resolve_engaged" for k, _p in kinds)
    merged_events = [p for k, p in kinds
                     if k == "decomposed_component_merged"]
    assert merged_events, "the fixture must merge at least one component"
    declined = [p for k, p in kinds
                if k == "decomposed_resolve_declined"]
    assert any(p.get("reason") == "reassemble_no_op" for p in declined), (
        kinds)
