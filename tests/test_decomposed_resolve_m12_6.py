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
    cfg.future.enable_decomposed_resolve = False
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    assert orch._try_decomposed_resolve(small, SimpleNamespace()) is None

    cfg.future.enable_decomposed_resolve = True
    orch2 = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    assert orch2._try_decomposed_resolve(small, SimpleNamespace()) is None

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
