"""TRIAL-R54 improvement-candidate pins.

R54's two non-PASS rows were both the environment's class (duckdb-0074
GATE_UNAVAILABLE via the S28-265 oracle-identity door; duckdb-0149
INFRA_LOST via the R50-EXPERIMENT IC-A arm) — the harness contributed
to zero failures and mislabeled zero rows. The one verified DEFECT was
upstream of the run entirely: the SELECTION SCREEN passed 0149 ("OK
7.4s ok — oracle compiles at the stop") while the runtime's three-text
toolchain probe read the tree unbuildable in 48.1s — both screen seats
ask only whether the ORACLE TEXT compiles (the cheap compile_commands
seat is decisive-ok on cmake datasets and never even reaches the full
seat; both are text-scoped), so an oracle-dead tree burns a trial slot
to mint INFRA_LOST. IC1 gives the screen the tree question by reusing
the run's own probe verbatim (the IC16 single-sourcing precedent).

The forensics also RETRACTED a first-pass register item: the "repair
churn after the answer was in hand" reading of 0074's journal was a
misread — the ca9be994/0ef692fd worktree shas are the STALL FORK's own
pristine side texts (each probe writes a side and re-gates through
_micro_re_gate(stage=False); the pre_continue_build rows with those
shas ARE the probes' gates), and the fork ran exactly once, as
designed. No efficiency IC; the pins below are the screen seat's laws.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    """RR48-17: the exec'd module is POPPED from sys.modules in
    finally — the six _r54_selval_* names and the CANONICAL
    live_eval_realworld (any later import binds this instance instead
    of the real one) never leak across the session."""
    import importlib.util
    _canonical = rel.rsplit("/", 1)[-1][:-3]
    _had = sys.modules.get(_canonical)
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    sys.modules[_canonical] = m   # the exec may import siblings
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop(name, None)
        if _had is None:
            sys.modules.pop(_canonical, None)
        else:
            sys.modules[_canonical] = _had
    return m


VS_REL = "scripts/validate_selection.py"


# ---------------------------------------------------------------------------
# IC1 — the tree-health seat (the 0149 class at selection time)
# ---------------------------------------------------------------------------

def test_ic1_the_seat_reuses_the_runs_probe_verbatim(monkeypatch, tmp_path):
    """Single-sourcing: the seat calls the RUN's _toolchain_era_probe
    with the screen's own materialized repo and a has_crate derived
    from the resolved crate source (never a reimplementation — the
    runtime's classification is the only law)."""
    vs = _load("_r54_selval_a", VS_REL)
    lerw = sys.modules.get("live_eval_realworld")
    if lerw is None:
        lerw = _load("live_eval_realworld", "scripts/live_eval_realworld.py")
    called = {}

    def _fake_probe(repo, case, *, has_crate):
        called["repo"] = repo
        called["id"] = case.id
        called["has_crate"] = has_crate
        return {"toolchain_dead": False, "tree_unbuildable": True,
                "unbuildable_keys": ["sib.cpp|error: no member"],
                "probes": {}}

    monkeypatch.setattr(lerw, "_toolchain_era_probe", _fake_probe)

    class _C:
        id = "duckdb-history-0149"
    out = vs.tree_builds_at_all(tmp_path, _C(), crate_source=Path("/x"))
    assert out[0] == "tree_unbuildable"
    assert "sib.cpp|error: no member" in out[1]
    assert called["repo"] == tmp_path and called["id"] == "duckdb-history-0149"
    assert called["has_crate"] is True


def test_ic1_the_honesty_contract_never_drops_undecidable(monkeypatch, tmp_path):
    """A None probe (no gate), a skipped probe (prepare loop), walled
    legs, or a crash each read INCONCLUSIVE (None) — the screen keeps
    the case; only the POSITIVE tree_unbuildable drops."""
    vs = _load("_r54_selval_b", VS_REL)
    lerw = sys.modules.get("live_eval_realworld")
    if lerw is None:
        lerw = _load("live_eval_realworld", "scripts/live_eval_realworld.py")

    class _C:
        id = "c1"

    monkeypatch.setattr(lerw, "_toolchain_era_probe", lambda *a, **k: None)
    assert vs.tree_builds_at_all(tmp_path, _C(), None) == (
        None, "no usable gate")

    monkeypatch.setattr(
        lerw, "_toolchain_era_probe",
        lambda *a, **k: {"skipped": "prepare_loop_killed"})
    out = vs.tree_builds_at_all(tmp_path, _C(), None)
    assert out[0] is None and "prepare_loop_killed" in out[1]

    # walled legs (rc=None) disarm the runtime arm by construction —
    # the seat keeps the case, naming the legs in its detail
    monkeypatch.setattr(
        lerw, "_toolchain_era_probe",
        lambda *a, **k: {
            "tree_unbuildable": False, "unbuildable_keys": [],
            "probes": {"current": {"rc": None}, "replayed": {"rc": 2},
                       "oracle": {"rc": 2}}})
    out = vs.tree_builds_at_all(tmp_path, _C(), None)
    assert out[0] == "ok"
    assert out[1].startswith("tree kept: probe declined the "
                             "unbuildable class (legs ")
    assert "current=None" in out[1] and "oracle=2" in out[1]

    monkeypatch.setattr(
        lerw, "_toolchain_era_probe",
        lambda *a, **k: 1 / 0)
    out = vs.tree_builds_at_all(tmp_path, _C(), None)
    assert out[0] is None and out[1] == "probe error: ZeroDivisionError"

    # the healthy tree names its evidence
    monkeypatch.setattr(
        lerw, "_toolchain_era_probe",
        lambda *a, **k: {
            "tree_unbuildable": False,
            "probes": {"current": {"rc": 0}, "replayed": {"rc": 0},
                       "oracle": {"rc": 0}}})
    assert vs.tree_builds_at_all(tmp_path, _C(), None) == (
        "ok", "all three texts build")


def test_ic1_probe_drops_the_class_and_keeps_the_rest(monkeypatch, tmp_path):
    """probe()'s routing: a C-family case the screen would otherwise
    KEEP (oracle seat ok) is dropped when the tree seat reads
    unbuildable; an oracle_unbuildable case never pays the tree probe
    (it already dropped); a non-C-family case never runs it (the
    runtime arm is C-family by law); without the flag the seat is
    dark."""
    vs = _load("_r54_selval_c", VS_REL)
    tree = {"n": 0}

    def _fake_tree(repo, case, crate):
        tree["n"] += 1
        return "tree_unbuildable", "sib.cpp|error: no member named 'SetAlias'"

    monkeypatch.setattr(vs, "tree_builds_at_all", _fake_tree)
    monkeypatch.setattr(vs, "oracle_builds_at_stop",
                        lambda repo, case: ("ok", ""))
    monkeypatch.setattr(vs, "_materialize_case", lambda *a, **k: None,
                        raising=False)
    monkeypatch.setattr(vs, "_crate_source_for", lambda c: None)

    class _C:
        id = "duckdb-history-0149"
        language = "cpp"

    v, d = vs.probe(_C(), series=False, oracle_build=True,
                    oracle_build_full=False, tree_build=True)
    assert v == "tree_unbuildable"
    assert "SetAlias" in d
    assert tree["n"] == 1

    # the ok path rides the tree seat's detail
    monkeypatch.setattr(vs, "tree_builds_at_all",
                        lambda repo, case, crate: ("ok", "all three texts build"))
    v, d = vs.probe(_C(), series=False, oracle_build=True, tree_build=True)
    assert v == "ok" and d == "oracle compiles at the stop; all three texts build"

    # an already-dropping oracle case never pays the tree probe
    tree["n"] = 0
    monkeypatch.setattr(vs, "oracle_builds_at_stop",
                        lambda repo, case: ("oracle_unbuildable", "boom"))
    v, d = vs.probe(_C(), series=False, oracle_build=True, tree_build=True)
    assert v == "oracle_unbuildable" and tree["n"] == 0

    # non-C-family: the seat is never run (the runtime arm's law)
    monkeypatch.setattr(vs, "oracle_builds_at_stop",
                        lambda repo, case: ("ok", ""))

    class _Py:
        id = "guzzle-history-0069"
        language = "python"
    v, d = vs.probe(_Py(), series=False, oracle_build=True, tree_build=True)
    assert v == "ok" and tree["n"] == 0

    # the skipped-oracle path (b None) still asks the tree question —
    # a skipped oracle check says nothing about tree health either
    monkeypatch.setattr(vs, "oracle_builds_at_stop",
                        lambda repo, case: (None, "inconclusive"))
    monkeypatch.setattr(vs, "tree_builds_at_all",
                        lambda repo, case, crate: ("tree_unbuildable", "sib|err"))
    v, d = vs.probe(_C(), series=False, oracle_build=True, tree_build=True)
    assert v == "tree_unbuildable"

    # and the flag off keeps the screen's pre-IC1 behavior byte-for-byte
    tree["n"] = 0
    monkeypatch.setattr(vs, "oracle_builds_at_stop",
                        lambda repo, case: ("ok", ""))
    v, d = vs.probe(_C(), series=False, oracle_build=True, tree_build=False)
    assert (v, d) == ("ok", "oracle compiles at the stop")
    assert tree["n"] == 0


def test_ic1_the_seat_carries_its_own_cold_tree_envelope(monkeypatch, tmp_path):
    """The envelope law (three live smokes): the runtime's 600s/900s
    walls disarm the arm on the screen's COLD tree — a walled leg
    reads rc=None and "undecidable is not dead" keeps a tree the seat
    could have convicted. The seat raises the probe's walls for ITS
    call only (screen knobs 1800/5400), restores them after (the
    runtime's law untouched in-process), and an explicit runtime env
    pin keeps absolute precedence."""
    import os
    vs = _load("_r54_selval_f", VS_REL)
    lerw = sys.modules.get("live_eval_realworld")
    if lerw is None:
        lerw = _load("live_eval_realworld", "scripts/live_eval_realworld.py")

    class _C:
        id = "c2"
    seen = {}

    def _fake_probe(repo, case, *, has_crate):
        seen["walls"] = (lerw._TOOLCHAIN_PROBE_RUN_WALL,
                         lerw._TOOLCHAIN_PROBE_PHASE_WALL)
        return {"tree_unbuildable": False, "probes": {}}

    monkeypatch.setattr(lerw, "_toolchain_era_probe", _fake_probe)
    _saved = (lerw._TOOLCHAIN_PROBE_RUN_WALL,
              lerw._TOOLCHAIN_PROBE_PHASE_WALL)
    monkeypatch.delenv("CAPYBASE_TOOLCHAIN_PROBE_RUN_WALL", raising=False)
    monkeypatch.delenv("CAPYBASE_TOOLCHAIN_PROBE_PHASE_WALL", raising=False)
    monkeypatch.delenv("CAPYBASE_SCREEN_TREE_RUN_WALL", raising=False)
    monkeypatch.delenv("CAPYBASE_SCREEN_TREE_PHASE_WALL", raising=False)

    # defaults: the screen's one-shot envelope (>= the runtime's)
    vs.tree_builds_at_all(tmp_path, _C(), None)
    assert seen["walls"] == (1800, 5400)
    # restored after the call — the runtime's law is untouched
    assert (lerw._TOOLCHAIN_PROBE_RUN_WALL,
            lerw._TOOLCHAIN_PROBE_PHASE_WALL) == _saved

    # screen knobs raise but never LOWER below the default floor
    monkeypatch.setenv("CAPYBASE_SCREEN_TREE_RUN_WALL", "3600")
    monkeypatch.setenv("CAPYBASE_SCREEN_TREE_PHASE_WALL", "7200")
    vs.tree_builds_at_all(tmp_path, _C(), None)
    assert seen["walls"] == (3600, 7200)

    # an explicit runtime pin wins over the screen envelope
    monkeypatch.setenv("CAPYBASE_TOOLCHAIN_PROBE_RUN_WALL", "300")
    monkeypatch.setenv("CAPYBASE_TOOLCHAIN_PROBE_PHASE_WALL", "450")
    vs.tree_builds_at_all(tmp_path, _C(), None)
    assert seen["walls"] == (300, 450)
    assert (lerw._TOOLCHAIN_PROBE_RUN_WALL,
            lerw._TOOLCHAIN_PROBE_PHASE_WALL) == _saved


def test_ic1_the_real_probe_classifies_a_dead_tree(tmp_path):
    """The behavioral law with a REAL gate (no monkeypatch): a make
    tree whose conflict TU compiles under all three texts while a
    SIBLING TU fails first-party — the exact 0149 shape — reads
    tree_unbuildable through the run's own probe, and the seat drops
    it. This is the pin that was RED at HEAD (the seat did not exist;
    the screen said ok on this shape and burned the slot)."""
    import os
    repo = tmp_path / "r"
    repo.mkdir()
    # a sibling TU referencing a member the tree's struct lacks —
    # first-party, non-vendored, non-conflict
    (repo / "types.hpp").write_text(
        "struct LogicalType { int GetAlias() const; };\n")
    (repo / "logical_types-c.cpp").write_text(
        "#include \"types.hpp\"\n"
        "int use(LogicalType &t) { return t.SetAlias(); }\n")
    # the conflict TU — compiles under every text
    (repo / "conflict_target.cpp").write_text(
        "#include \"types.hpp\"\n"
        "int target(LogicalType &t) { return t.GetAlias(); }\n")
    (repo / "Makefile").write_text(textwrap.dedent("""\
        all: logical_types-c.o conflict_target.o
        %.o: %.cpp
        \tg++ -c -o $@ $<
    """))

    vs = _load("_r54_selval_d", VS_REL)
    lerw = sys.modules.get("live_eval_realworld")
    if lerw is None:
        lerw = _load("live_eval_realworld", "scripts/live_eval_realworld.py")

    class _C:
        id = "r54-fixture-0149shape"
        dataset = "r54-fixture"
        language = "cpp"
        path = "conflict_target.cpp"
        current = "int current() { return 1; }\n"
        replayed = "int replayed() { return 2; }\n"
        expected_resolved = "int resolved() { return 3; }\n"

    # the screen's materialization would have populated the DETECTED
    # gate; the seat's reuse rides the same registry
    lerw._DETECTED_BUILD_CMD[_C.id] = "make"
    _original = (repo / "conflict_target.cpp").read_text()
    try:
        out = vs.tree_builds_at_all(repo, _C(), crate_source=None)
    finally:
        del lerw._DETECTED_BUILD_CMD[_C.id]
    assert out[0] == "tree_unbuildable", out
    assert "logical_types-c.cpp" in out[1]
    assert "SetAlias" in out[1]
    # the probe restored the conflicted content exactly (its own law)
    assert (repo / "conflict_target.cpp").read_text() == _original


def test_ic1_the_flag_wires_through_main(monkeypatch, tmp_path):
    """--tree-build reaches probe() and the tree class prints a DROP
    line (the operator sees the class, not a silent rewrite)."""
    import io
    import contextlib
    vs = _load("_r54_selval_e", VS_REL)
    seen = {}

    def _fake_probe(case, *, series, oracle_build, oracle_build_full,
                    tree_build):
        seen["tree_build"] = tree_build
        seen["id"] = case.id
        return "tree_unbuildable", "sib.cpp|error: no member"

    monkeypatch.setattr(vs, "probe", _fake_probe)

    class _C:
        id = "duckdb-history-0149"
    monkeypatch.setattr(
        vs, "load_cases", lambda case_ids=None: [_C()],
        raising=False)

    sel = tmp_path / "sel.txt"
    sel.write_text("duckdb-history-0149\n")
    out = tmp_path / "validated.txt"
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        # RR48-17: argv via monkeypatch (the direct assignment leaked
        # pytest's argv mutation across the session)
        monkeypatch.setattr(sys, "argv", [
            "validate_selection.py", str(sel),
            "--rewrite", str(out), "--oracle-build", "--tree-build"])
        rc = vs.main()
    assert rc == 0
    assert seen["tree_build"] is True
    assert "DROP" in buf.getvalue()
    assert "tree_unbuildable" in buf.getvalue()
    assert out.read_text().strip() == ""  # the drop rewrote it OUT
