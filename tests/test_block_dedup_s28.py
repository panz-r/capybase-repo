"""S28-206 — the identical-block dedup rung (pilot-gated).

fmt-0003's splice echo (a cross-era fixed point): TEST(ChronoTest,
InvalidWidthId) at lines 299 AND 304, byte-identical, surviving every
machinery change — gtest's macro expansion reports "redefinition of
class ..._Test" on sim-1.00 content. The rung removes the later copy
of any non-adjacent byte-identical >=3-line block under a
redefinition-class failure; the whole-file gate revalidates.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.orchestrator import _try_identical_block_dedup


def _unit():
    import capybase.orchestrator as orch_mod
    from capybase.conflict_model import ConflictSide, ConflictUnit
    return ConflictUnit(
        session_id="s", step_index=0, path="t.cc", language="cpp",
        conflict_type="UU", unit_id="t.cc:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="x\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="x\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="x\n"),
        original_worktree_text="x\n", marker_span=(0, 0),
    )


def _fail(msg):
    return [SimpleNamespace(message=msg)]


def _accepted():
    return [(_unit(), SimpleNamespace(resolved_text="x",
                                      candidate_id="t.cc:1:0:llm"))]


_ECHO = (
    "int a() { return 1; }\n"
    "\n"
    "TEST(ChronoTest, InvalidWidthId) {\n"
    "  EXPECT_THROW(x);\n"
    "}\n"
    "\n"
    "TEST(ChronoTest, InvalidWidthId) {\n"
    "  EXPECT_THROW(x);\n"
    "}\n"
    "\n"
    "int z() { return 3; }\n"
)


def _patch_resolved(monkeypatch, fn):
    """RF-811 moved-law carry: the rungs' ``_resolved_buffer`` call
    sites moved to capybase.deterministic_rungs (they resolve through
    THAT module's globals now); the class-side callers still resolve
    through capybase.orchestrator. Both patched."""
    import capybase.orchestrator as orch_mod
    import capybase.deterministic_rungs as rungs_mod
    monkeypatch.setattr(orch_mod, "_resolved_buffer", fn)
    monkeypatch.setattr(rungs_mod, "_resolved_buffer", fn)

def test_dedup_fires_on_redefinition_with_echo(monkeypatch):
    import capybase.orchestrator as orch_mod
    _patch_resolved(monkeypatch,
                        lambda original, accepted: _ECHO)
    det, diag = _try_identical_block_dedup(
        _fail("t.cc:304:6: error: redefinition of 'class ChronoTest_InvalidWidthId_Test'"),
        "orig", _accepted())
    assert det is not None and diag == "deduped"
    text = det[0][1].resolved_text
    assert text.count("TEST(ChronoTest, InvalidWidthId)") == 1
    assert text.count("EXPECT_THROW(x);") == 1
    assert "int z() { return 3; }" in text  # the tail survives


def test_no_redefinition_class_declines(monkeypatch):
    import capybase.orchestrator as orch_mod
    _patch_resolved(monkeypatch,
                        lambda original, accepted: _ECHO)
    det, diag = _try_identical_block_dedup(
        _fail("t.cc:9:1: error: expected ';'"), "orig", _accepted())
    assert det is None and diag == "not_redefinition"


def test_no_duplicate_declines(monkeypatch):
    import capybase.orchestrator as orch_mod
    _patch_resolved(monkeypatch,
        lambda original, accepted: "int a(){return 1;}\nint b(){return 2;}\n")
    det, diag = _try_identical_block_dedup(
        _fail("t.cc:1:1: error: redefinition of 'widget_one'"),
        "orig", _accepted())
    assert det is None and diag == "no_duplicate_block"


def test_blank_run_not_deduped(monkeypatch):
    import capybase.orchestrator as orch_mod
    _patch_resolved(monkeypatch,
        lambda original, accepted: "int a(){return 1;}\n\n\n\n\nint b(){return 2;}\n")
    det, diag = _try_identical_block_dedup(
        _fail("t.cc:1:1: error: redefinition of 'widget_one'"),
        "orig", _accepted())
    assert det is None  # blank-only repeats are legitimate spacing


def test_short_named_symbol_declines_the_dedup(monkeypatch):
    """RR43-38 re-authored (the review caught this test INVERTED: its
    name claimed a decline while its body asserted the rung FIRING on
    a 1-char symbol — the short name disarmed the boilerplate token
    filter and ANY byte-identical balanced block was deleted from
    wherever it sat). S30-247's law now extends to too-short names:
    the token filter never disarms the rung — an empty token list
    declines (the dedup cannot tie a duplicate block to the named
    symbol, so it refuses to guess which copy is the echo)."""
    import capybase.orchestrator as orch_mod
    _patch_resolved(monkeypatch,
        lambda original, accepted: "a\nb\nc\na\nb\nc\n")
    # the short-name drive ('x', 1 char): decline, never the blind
    # deletion the old test pinned as correct
    det, diag = _try_identical_block_dedup(
        _fail("t.cc:1:1: error: redefinition of 'x'"), "orig", _accepted())
    assert det is None and diag == "no_named_symbol"
    # a long name whose tokens ride no block: boilerplate filtering
    det2, diag2 = _try_identical_block_dedup(
        _fail("t.cc:1:1: error: redefinition of 'widget_one'"),
        "orig", _accepted())
    assert det2 is None


# ---------------------------------------------------------------------------
# S28-206 redesign: the symbol-named requirement (the pilot's FAIL)
# ---------------------------------------------------------------------------

_HELPER_DENSE = (
    "Date make_day(int d) {\n"
    "  auto date = make_date();\n"
    "  date.day = d;\n"
    "  return date;\n"
    "}\n"
    "\n"
    "Date make_month(int m) {\n"
    "  auto date = make_date();\n"
    "  date.month = m;\n"
    "  return date;\n"
    "}\n"
)


def test_generic_helper_tail_not_deduped_when_symbol_named(monkeypatch):
    """The pilot's exact FAIL: a generic `return time; }` tail repeated
    across helpers must NOT be removed when the failure names a symbol
    the tail doesn't carry."""
    import capybase.orchestrator as orch_mod
    _patch_resolved(monkeypatch,
                        lambda original, accepted: _HELPER_DENSE)
    det, diag = _try_identical_block_dedup(
        _fail("t.cc:9:6: error: redefinition of 'class ChronoTest_InvalidWidthId_Test'"),
        "orig", _accepted())
    assert det is None  # the tail carries no named token


def test_named_symbol_block_still_deduped(monkeypatch):
    """The real echo (carrying the TEST name) still fires."""
    import capybase.orchestrator as orch_mod
    _patch_resolved(monkeypatch,
                        lambda original, accepted: _ECHO + _HELPER_DENSE)
    det, diag = _try_identical_block_dedup(
        _fail("t.cc:304:6: error: redefinition of 'class ChronoTest_InvalidWidthId_Test'"),
        "orig", _accepted())
    assert det is not None
    text = det[0][1].resolved_text
    assert text.count("TEST(ChronoTest, InvalidWidthId)") == 1
    assert "make_hour" in text and "make_minute" in text  # helpers intact


# ---------------------------------------------------------------------------
# S30-247: THE FMT-0003 LESSONS (the 45-case forensics)
# ---------------------------------------------------------------------------

# The real-case shape: two DIFFERENT gtest cases share the boilerplate
# closer (fmt::format_error); / } / blank — byte-identical across tests —
# while the InvalidWidthId TEST itself is echoed whole. The 45-case run's
# dedup removed InvalidColons's LEGITIMATE closer (an unbalanced fragment)
# and shipped an unterminated macro that the journal recorded as PASSED.
_FMT0003 = (
    "int a() { return 1; }\n"
    "\n"
    "TEST(ChronoTest, InvalidWidthId) {\n"
    "  EXPECT_THROW(fmt::format(\"{:{o}\", secs(0)),\n"
    "               fmt::format_error);\n"
    "}\n"
    "\n"
    "TEST(ChronoTest, InvalidWidthId) {\n"          # the echo
    "  EXPECT_THROW(fmt::format(\"{:{o}\", secs(0)),\n"
    "               fmt::format_error);\n"
    "}\n"
    "\n"
    "TEST(ChronoTest, InvalidColons) {\n"
    "  EXPECT_THROW(fmt::format(\"{0}=:{0::\", secs(0)),\n"
    "               fmt::format_error);\n"
    "}\n"
    "\n"
    "int z() { return 3; }\n"
)


def test_fmt0003_removes_the_echo_not_the_shared_closer(monkeypatch):
    """The token filter must never disarm, and only balanced blocks are
    removable: with the named symbol parseable, the echo (token-bearing,
    self-balanced) goes and the cross-test boilerplate closer (no token,
    unbalanced) survives in BOTH tests."""
    import capybase.orchestrator as orch_mod
    _patch_resolved(monkeypatch,
                        lambda original, accepted: _FMT0003)
    det, diag = _try_identical_block_dedup(
        _fail("t.cc:304:6: error: redefinition of "
              "'class ChronoTest_InvalidWidthId_Test'"),
        "orig", _accepted())
    assert det is not None and diag == "deduped"
    text = det[0][1].resolved_text
    # exactly ONE InvalidWidthId TEST — the echo removed
    assert text.count("TEST(ChronoTest, InvalidWidthId)") == 1
    # the InvalidColons test survives COMPLETE (closer intact)
    assert text.count("TEST(ChronoTest, InvalidColons)") == 1
    # both tests keep their fmt::format_error); closer
    assert text.count("fmt::format_error);") == 2


def test_no_named_symbol_declines_without_scanning(monkeypatch):
    """The disarm defect: a failure naming no 'redefinition of X' symbol
    used to turn the boilerplate filter OFF and let ANY byte-identical
    3-line block qualify. Now: no parseable name ⇒ no scan at all."""
    import capybase.orchestrator as orch_mod
    _patch_resolved(monkeypatch,
                        lambda original, accepted: _ECHO)
    det, diag = _try_identical_block_dedup(
        _fail("t.cc:9:1: error: duplicate symbol something"),
        "orig", _accepted())
    assert det is None and diag == "no_named_symbol"


def test_unbalanced_token_bearing_duplicate_is_never_removed(monkeypatch):
    """A fragment echo (carries the named token but is not
    self-balanced) is never a removable block — removing it would
    unbalance the file (the fmt-0003 corruption mode)."""
    import capybase.orchestrator as orch_mod
    buf = (
        "int a() { return 1; }\n"
        "\n"
        "void ChronoTest_InvalidWidthId_h() {\n"
        "  EXPECT_THROW(x);\n"
        "\n"
        "void ChronoTest_InvalidWidthId_h() {\n"    # fragment echo
        "  EXPECT_THROW(x);\n"
        "\n"
        "int z() { return 3; }\n"
    )
    _patch_resolved(monkeypatch,
                        lambda original, accepted: buf)
    det, diag = _try_identical_block_dedup(
        _fail("t.cc:6:6: error: redefinition of "
              "'ChronoTest_InvalidWidthId_h'"),
        "orig", _accepted())
    assert det is None and diag == "no_duplicate_block"


def test_revalidation_gate_declines_a_broken_dedup(tmp_path):
    """S30-247 wiring: the promised whole-file gate now actually runs on
    the rung's output. A dedup buffer that fails syntax is declined and
    journaled — never accepted on the docstring's word (the 45-case
    fmt-0003 run recorded candidate_validated passed=True for a buffer
    gcc rejects, and the build caught it a round later)."""
    from capybase.orchestrator import Orchestrator
    from tests.test_micro_cegis import _RecJournal

    class _Rec:
        def __init__(self, *, passed):
            self._v = SimpleNamespace(
                passed=passed,
                hard_failures=[] if passed else [
                    SimpleNamespace(
                        message="SyntaxError: closing parenthesis ')' "
                                "does not match opening parenthesis '['")],
            )

        def verify(self, unit, cand):
            return self._v

    import capybase.orchestrator as orch_mod
    import pytest
    monkeypatch = pytest.MonkeyPatch()
    _patch_resolved(monkeypatch,
                        lambda original, accepted: _ECHO)
    det, _ = _try_identical_block_dedup(
        _fail("t.cc:9:6: error: redefinition of "
              "'class ChronoTest_InvalidWidthId_Test'"),
        "orig", _accepted())
    assert det is not None

    def _orch(passed):
        orch = object.__new__(Orchestrator)
        orch.journal = _RecJournal()
        orch.step = 1
        orch.verification = _Rec(passed=passed)
        return orch

    bad = _orch(passed=False)
    assert bad._accept_wf_deterministic_repair(
        "t.cc", det, "blockdedup", "deterministic_block_dedup") is None
    kinds = [e[0] for e in bad.journal.events]
    assert "deterministic_block_dedup_failed_revalidation" in kinds
    assert "candidate_validated" not in kinds

    good = _orch(passed=True)
    got = good._accept_wf_deterministic_repair(
        "t.cc", det, "blockdedup", "deterministic_block_dedup")
    assert got is det
    val = [e for e in good.journal.events if e[0] == "candidate_validated"]
    assert val and val[0][1].get("revalidated") is True
    monkeypatch.undo()


# ---------------------------------------------------------------------------
# S30-157: THE INCLUDE-VS-LOCAL ADJUDICATION (duckdb-0143's cross-file twin)
# ---------------------------------------------------------------------------

def _inclocal_world(tmp_path, *, fwd_only=False):
    """A repo with a header declaring Foo/Bar and a buffer that ADDS the
    include while defining the same classes locally (the 0143 shape)."""
    (tmp_path / "dep").mkdir()
    (tmp_path / "dep" / "widgets.hpp").write_text(
        "#pragma once\n"
        "class Foo {\n  int f();\n};\n"
        "class Bar {\n  int b();\n};\n")
    base = "int main() { return 0; }\n"
    local = ("class Foo;  // fwd\n" if fwd_only else
             "class Foo {\n public:\n  int f();\n};\n")
    buffer = ("#include \"dep/widgets.hpp\"\n" + local +
              "int main() { return 0; }\n")
    return base, buffer


def test_s30_157_include_vs_local_drops_the_added_include(tmp_path,
                                                           monkeypatch):
    """The 0143 shape: the merge adds the include AND defines Foo
    locally; the header declares Foo too; redefinition failures name the
    collision. The LOCAL definition is the resolution's own content —
    the ADDED include is dropped, evidenced."""
    import capybase.orchestrator as orch_mod
    from capybase.orchestrator import _try_include_local_dedup
    base, buffer = _inclocal_world(tmp_path)
    _patch_resolved(monkeypatch,
        lambda original, accepted: buffer)
    det, diag = _try_include_local_dedup(
        _fail("t.cpp:3:1: error: redefinition of 'Foo'"),
        "orig", _accepted(), repo_root=str(tmp_path))
    assert det is not None and diag == "include_local"
    text = det[0][1].resolved_text
    assert '#include "dep/widgets.hpp"' not in text   # the include dropped
    assert "class Foo" in text                          # the LOCAL def stays
    assert "re-declares classes" in det[0][1].explanation


def test_s30_157_forward_decl_only_keeps_the_include(tmp_path,
                                                      monkeypatch):
    """The exception: the buffer's occurrence is a bare FORWARD
    DECLARATION while the header fully declares — the include is the
    richer form and STAYS."""
    import capybase.orchestrator as orch_mod
    from capybase.orchestrator import _try_include_local_dedup
    base, buffer = _inclocal_world(tmp_path, fwd_only=True)
    _patch_resolved(monkeypatch,
        lambda original, accepted: buffer)
    det, diag = _try_include_local_dedup(
        _fail("t.cpp:2:1: error: redefinition of 'Foo'"),
        "orig", _accepted(), repo_root=str(tmp_path))
    # declined at the EARLIEST honest gate: no full local definitions
    # exist to defend — nothing is removed
    assert det is None and diag == "no_local_definitions"


def test_s30_157_honest_declines(tmp_path, monkeypatch):
    """Not-redefinition failures, no repo root, and no local definitions
    each decline with their named reason."""
    import capybase.orchestrator as orch_mod
    from capybase.orchestrator import _try_include_local_dedup
    base, buffer = _inclocal_world(tmp_path)
    _patch_resolved(monkeypatch,
        lambda original, accepted: buffer)
    d1 = _try_include_local_dedup(
        _fail("t.cpp:1:1: error: something else"), "o", _accepted(),
        repo_root=str(tmp_path))
    assert d1 == (None, "not_redefinition")
    d2 = _try_include_local_dedup(
        _fail("t.cpp:1:1: error: redefinition of 'X'"), "o", _accepted(),
        repo_root=None)
    assert d2 == (None, "no_repo_root")
    _patch_resolved(monkeypatch,
        lambda original, accepted: "int x;\n")  # no local defs at all
    d3 = _try_include_local_dedup(
        _fail("t.cpp:1:1: error: redefinition of 'X'"), "o", _accepted(),
        repo_root=str(tmp_path))
    assert d3 == (None, "no_local_definitions")


def test_dedup_arms_on_the_clang_wording():
    """S31T4-IMPROVE α2a (libuv-0056's find): clang says "defined more
    than once" where gcc says "redefinition" — the old trigger missed
    the wording and the rung declined on failures it was built to
    repair. The quoted-name parse handles the name-BEFORE-phrase form."""
    trig = _try_identical_block_dedup(
        _fail("line 271: function 'uv__fsevents_init' defined more "
              "than once in the same scope (at lines 21, 271)"),
        "o", _accepted())
    assert trig != (None, "not_redefinition")   # the trigger now arms
    assert trig != (None, "no_named_symbol")    # and the name parses
