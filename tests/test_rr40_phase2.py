"""Round 40 (REVIEW-REPORT-28) Phase 2 pins — RR40-07..13.

Every victim was live-probed through the real production entries
before the fix (probe transcripts in the session); all pins were
stash-verified RED pre-fix with the controls green both sides (the
RR40-09 direct pin and the RR40-10 profile pin are red partly by the
new API — model_id / _cc_fallback_profile — their behavioral twins
are red by behavior).
RR40-13's claimed whole-buffer LF rewrite did NOT reproduce (the
split/join round-trip keeps each cell's \\r; the injector strips the
declaration and re-adds the buffer's convention) — its pin holds the
one real delta, the raw \\r in the journaled declaration text, with
the byte-exact splice as the both-sides control.
"""

from __future__ import annotations

import shutil
import time
from types import SimpleNamespace

import pytest


# ---------------------------------------------------------------------------
# RR40-07 — singledispatch @register and the throwaway '_'
# ---------------------------------------------------------------------------

def test_rr40_07_singledispatch_and_throwaway_names_are_legal():
    """The report's probe: two `@format_data.register def _(...)`
    handlers were recorded as ('function', '_') and hard-rejected the
    valid singledispatch module. Module-level `_ = ...` repeats are the
    same throwaway binding."""
    from capybase.verification import _py_duplicate_definitions
    code = (
        "import functools\n\n"
        "@functools.singledispatch\n"
        "def format_data(arg):\n    pass\n\n"
        "@format_data.register\n"
        "def _(arg: int):\n    return int(arg)\n\n"
        "@format_data.register\n"
        "def _(arg: str):\n    return str(arg)\n")
    assert _py_duplicate_definitions(code) == []
    assert _py_duplicate_definitions(
        "_ = setup_a()\n_ = setup_b()\n") == []
    # control: a genuine duplicate still fires, decorated neighbours
    # or not
    dup = _py_duplicate_definitions(
        "@format_data.register\ndef _(a: int):\n    pass\n\n"
        "def helper():\n    pass\n\ndef helper():\n    pass\n")
    assert dup == [("function", "helper", [5, 8])]
    assert _py_duplicate_definitions(
        "LIMIT = 1\nLIMIT = 2\n") == [("variable", "LIMIT", [1, 2])]


# ---------------------------------------------------------------------------
# RR40-08 — the half-open probe is single-flight, and a wedge is bounded
# ---------------------------------------------------------------------------

def test_rr40_08_half_open_probe_is_single_flight():
    """The report's probe: after the cooldown EVERY ask passed refusal()
    while the first probe was in flight (pre-fix: None, None, None)."""
    from capybase.decisions import Budget
    b = Budget(breaker_cooldown_seconds=30.0, breaker_failures=1)
    b._tick("u1", transport_failed=True, wall=0.1)
    assert b.breaker_open is True
    b.breaker_opened_at = time.monotonic() - 35.0
    assert b.refusal("u1") is None, "the one probe is admitted"
    assert b.refusal("u1") == "budget:circuit_open"
    assert b.refusal("u1") == "budget:circuit_open"
    # a success tick settles the flight and closes the breaker
    b._tick("u1", transport_failed=False, wall=0.1)
    assert b.breaker_open is False
    assert b.refusal("u1") is None


def test_rr40_08_locally_refused_probe_cannot_wedge_the_circuit():
    """A probe the inner client refused LOCALLY (attempts == 0) never
    reaches _tick — the flight must not hold the circuit forever: one
    cooldown after admission a fresh probe is admitted."""
    from capybase.decisions import Budget
    b = Budget(breaker_cooldown_seconds=30.0, breaker_failures=1)
    b._tick("u1", transport_failed=True, wall=0.1)
    b.breaker_opened_at = time.monotonic() - 35.0
    assert b.refusal("u1") is None  # admitted; the caller dies untick'd
    assert b.refusal("u1") == "budget:circuit_open"
    b.breaker_opened_at = time.monotonic() - 35.0
    b._probe_admitted_at = time.monotonic() - 35.0
    assert b.refusal("u1") is None, "the wedged flight is released"
    assert b.refusal("u1") == "budget:circuit_open", (
        "and the fresh probe is single-flight again")


# ---------------------------------------------------------------------------
# RR40-09 — the wholesale fallback never wipes model merges
# ---------------------------------------------------------------------------

def _mixed(accepted, model):
    """The R31 victim with its LAST structural unit re-stamped as a
    model merge (model_name == the configured model id)."""
    u, c = accepted[-1]
    return accepted[:-1] + [(u, c.model_copy(update={"model_name": model}))]


def _contain_r31_tempdirs(monkeypatch, tmp_path):
    """The R31 helpers mkdtemp under the GLOBAL temp dir (no dir
    argument) — redirect it into pytest's tmp_path so these pins never
    leak repos into /tmp."""
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))


def test_rr40_09_mixed_model_and_structural_file_is_exempt(
        monkeypatch, tmp_path):
    """Pre-fix the leg asked only that SOME unit be structural: a
    model merge beside structural units fired the both-sides-lossy
    fallback and the wholesale side replaced EVERY unit."""
    _contain_r31_tempdirs(monkeypatch, tmp_path)
    from capybase.composition_guard import composition_fallback
    from tests.test_composition_guard_r31 import (
        _compose, _era, _libuv_units, _victim_accepted)
    d, units = _libuv_units(tmp_path)
    accepted, texts = _victim_accepted(d, units)
    buffer = _compose(d, units, texts)
    assert composition_fallback(
        buffer, _mixed(accepted, "fake"), _era("current"),
        model_id="fake") is None
    # the exclusion is the model seat's, not "anything unstructural":
    # the R31 victim (a take + structural units) still fires with the
    # model id threaded — takes stay in the designed class
    fb = composition_fallback(
        buffer, accepted, _era("current"), model_id="fake")
    assert fb is not None and fb[1] == "composition_lossy_wholesale_fallback"


def test_rr40_09_write_and_stage_threads_the_configured_model(
        monkeypatch, tmp_path):
    """The wiring: _write_and_stage passes the configured model id —
    the mixed file lands as given, no wholesale event."""
    _contain_r31_tempdirs(monkeypatch, tmp_path)
    from pathlib import Path

    from capybase.orchestrator import StepResult
    from tests.test_composition_guard_r31 import (
        _compose, _era, _events, _libuv_units, _orch, _victim_accepted)
    d, units = _libuv_units(tmp_path)
    accepted, texts = _victim_accepted(d, units)
    buffer = _compose(d, units, texts)
    orch = _orch(tmp_path, "rr40-09")
    orch._step_file_era = {"src/unix/darwin-proctitle.c": _era("current")}
    orch._write_and_stage(
        "src/unix/darwin-proctitle.c", buffer, StepResult(step_index=1),
        accepted=_mixed(accepted, orch.config.model.model))
    assert _events(orch, "composition_lossy_wholesale_fallback") == []
    on_disk = (Path(orch.git.repo) / "src/unix/darwin-proctitle.c"
               ).read_text()
    assert on_disk == buffer, "the model's merge must land, not be wiped"


# ---------------------------------------------------------------------------
# RR40-10 — a C++ .h header compiles as C++ at the single-file syntax check
# ---------------------------------------------------------------------------

_LIBTOOL_DEATH = (
    "libtool: Version mismatch error.  This is libtool 2.5.4, but the\n"
    "definition of this LT_INIT comes from an older release of libtool.\n"
    "You should recreate aclocal.m4 with members from this release.\n"
    "make: *** [Makefile:512] ext/standard/url.lo] Error 1\n"
)


def _fallback_drive(monkeypatch, tmp_path, path, text):
    """verify_file down the infra-abstention arm (RR39-22's harness):
    the build dies on infrastructure, the single-file syntax check runs
    in its place — recording the profile the seat chose and running the
    REAL compiler with it."""
    import capybase.verification as V
    from capybase.verification import (
        BuildStateTracker, ValidationConfig, VerificationEngine)
    eng = VerificationEngine.default(ValidationConfig())
    eng.config.require_syntax_if_supported = True
    eng.config.cc_build_command = "make -j4"
    eng.build_state = BuildStateTracker(event_sink=lambda e, p: None)
    monkeypatch.setattr(V, "_run_shell_tree", lambda cmd, **kw: SimpleNamespace(
        returncode=1, stderr=_LIBTOOL_DEATH, stdout=""))
    seen: list[dict] = []
    real = V._compile_ccs

    def _record(whole, **kw):
        seen.append(kw)
        return real(whole, **kw)

    monkeypatch.setattr(V, "_compile_ccs", _record)
    r = eng.verify_file(
        path, "c", text, [], repo_root=str(tmp_path), whole_text=text)
    return r, seen


@pytest.mark.skipif(shutil.which("g++") is None or shutil.which("gcc") is None,
                    reason="the syntax check drives the real compilers")
def test_rr40_10_cpp_header_parses_as_cpp(monkeypatch, tmp_path):
    """Pre-fix every .h was "c": gcc -std=c11 on a .c temp rejected
    `template<...>` on sight and the PASSING C++ header failed the
    syntax gate. The check still chooses the C++ profile for such a
    header — and in this world (the build died) its clean parse is no
    verdict: nothing is stamped and the outcome is unknown."""
    hdr = ("#pragma once\nnamespace buf {\n"
           "template<typename T> class Buffer { T* data; };\n}\n")
    r, seen = _fallback_drive(monkeypatch, tmp_path, "include/buffer.h", hdr)
    assert seen, "fixture contract: the single-file syntax check ran"
    assert seen[-1]["std"] == "c++17" and seen[-1]["suffix"] == ".cpp"
    assert "syntax_passed" not in r.features
    assert r.features.get("syntax_outcome") == "unknown"


@pytest.mark.skipif(shutil.which("gcc") is None,
                    reason="the syntax check drives the real compiler")
def test_rr40_10_plain_c_header_stays_c(monkeypatch, tmp_path):
    """Control: a C header (C++ words only inside a comment) and a .c
    file keep the C profile — .c is C by contract."""
    hdr = "/* class Widget { }; std::vector */\nint widget_count(void);\n"
    _r, seen = _fallback_drive(monkeypatch, tmp_path, "include/w.h", hdr)
    assert seen and seen[-1]["std"] == "c11" and seen[-1]["suffix"] == ".c"


def test_rr40_10_profile_sniffs_only_headers():
    """The sniff's scope: .h only (a .c file is C by contract), C++
    words inside comments never count, a "cpp" language needs no
    sniff."""
    from capybase.verification import _cc_fallback_profile
    cfg = SimpleNamespace(cxx_path="g++", cc_path="gcc",
                          cpp_std="c++17", c_std="c11")
    cpp = "template<typename T> class Buffer { T* data; };\n"
    assert _cc_fallback_profile(
        "c", "include/buffer.h", cpp, cfg) == ("g++", "c++17", ".cpp")
    assert _cc_fallback_profile(
        "c", "src/m.c", cpp, cfg) == ("gcc", "c11", ".c")
    assert _cc_fallback_profile(
        "c", "w.h", "int x; /* namespace y */\n", cfg) == ("gcc", "c11", ".c")
    assert _cc_fallback_profile(
        "cpp", "a.cpp", "int x;\n", cfg) == ("g++", "c++17", ".cpp")


# ---------------------------------------------------------------------------
# RR40-11 — the misplaced-declaration finder never returns a CALL
# ---------------------------------------------------------------------------

def test_rr40_11_finder_returns_the_declaration_not_the_call():
    """The report's probe: pre-fix (1, 'cliSwitchProto(ctx);') — the
    caller pops the returned line, deleting the call from its body
    and injecting it at file scope."""
    from capybase.verification import find_misplaced_declaration
    buf = ("int main() {\n    cliSwitchProto(ctx);\n"
           "    int cliSwitchProto(int x);\n    return 0;\n}")
    err = ("test.c:3:9: error: invalid storage class for function "
           "\u2018cliSwitchProto\u2019")
    assert find_misplaced_declaration(buf, err) == (
        2, "int cliSwitchProto(int x);")
    # a call-only body (incl. `return f(x);`) has no declaration
    assert find_misplaced_declaration(
        "int f(void) {\n    gg(1);\n    return gg(2);\n}\n",
        "x.c:2:5: error: invalid storage class for function \u2018gg\u2019",
    ) is None
    # control: the RR8-39 shape (a storage-classed prototype in a body)
    assert find_misplaced_declaration(
        "int outer(void) {\n    static int helper(void);\n"
        "    return helper();\n}\n",
        "f.c:2:5: error: invalid storage class for function 'helper'",
    ) == (1, "static int helper(void);")


def test_rr40_11_the_diagnostic_line_wins_among_declarations():
    """Two in-body declarations of the symbol: the one gcc reported
    is relocated (pre-fix: the first textual match, whatever gcc
    named)."""
    from capybase.verification import find_misplaced_declaration
    buf = ("void a(void) {\n    int h(int);\n}\n"
           "void b(void) {\n    int h(int x);\n}\n")
    err = "f.c:5:5: error: invalid storage class for function 'h'"
    assert find_misplaced_declaration(buf, err) == (4, "int h(int x);")


# ---------------------------------------------------------------------------
# RR40-12 — import_union's added lines ride the destination's ending
# ---------------------------------------------------------------------------

def test_rr40_12_added_use_line_keeps_crlf():
    """The report's probe: pre-fix the added line carried a bare "\\n"
    into a CRLF file (mixed endings shipped)."""
    from capybase.import_union import _add_separate_use_line, parse_use_leaves
    out, added = _add_separate_use_line(
        "use std::io;\r\n",
        parse_use_leaves("use std::collections::HashMap;"),
        "use std::io;\r\nuse std::fmt;\r\n")
    assert out == ("use std::io;\r\nuse std::collections::HashMap;\r\n"
                   "use std::fmt;\r\n")
    assert added == ["use std::collections::HashMap;"]
    # control: an LF file stays LF
    out2, _ = _add_separate_use_line(
        "use std::io;\n", parse_use_leaves("use std::fmt;"),
        "use std::io;\nuse x;\n")
    assert out2 == "use std::io;\nuse std::fmt;\nuse x;\n"


# ---------------------------------------------------------------------------
# RR40-13 — the orchestrator relocation rung on a CRLF buffer
# ---------------------------------------------------------------------------

def test_rr40_13_crlf_relocation_is_byte_exact_and_journals_clean(
        tmp_path, monkeypatch):
    """The splice is byte-exact on CRLF both sides (the control — the
    report's whole-buffer LF rewrite did not reproduce); the journaled
    declaration and the explanation carried the popped cell's raw \\r
    pre-fix."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from tests.test_side_consistency_honesty_s30 import (
        _cand, _decline_earlier_rungs, _gate_orch)
    _decline_earlier_rungs(monkeypatch)
    orch, _calls = _gate_orch(tmp_path, gate_passed=True)
    buf = ("int outer(void) {\r\n    static int helper(void);\r\n"
           "    return helper();\r\n}\r\nint helper(void) { return 1; }\r\n")
    unit = ConflictUnit(
        session_id="s", step_index=0, path="src/f.c", language="c",
        conflict_type="UU", unit_id="u0", unit_kind="whole_file",
        base=ConflictSide(label="BASE", text=buf),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=buf),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=buf),
        original_worktree_text=buf, marker_span=None)
    fails = [SimpleNamespace(message=(
        "src/f.c:2:5: error: invalid storage class for function 'helper'"))]
    out = orch._whole_file_repair(
        "src/f.c", [(unit, _cand(buf))], buf, fails, deterministic_only=True)
    assert [c.provenance for _u, c in out] == [
        "deterministic_storage_class_relocation"]
    text = out[0][1].resolved_text
    assert text.count("\n") == text.count("\r\n"), "no bare LF (control)"
    assert "\r" not in text.replace("\r\n", ""), "no stray CR (control)"
    applied = [p for e, p in orch.journal.events
               if e == "symbol_inject_applied"
               and p.get("kind") == "storage_class_relocation"]
    assert applied and "\r" not in applied[-1]["declaration"]
    assert "\r" not in (out[0][1].explanation or "")


def test_rr40_13_starvation_row_names_the_parsed_symbol(tmp_path, monkeypatch):
    """The relocation rung writes the tree-absent starvation row too: the
    injection class and the deletion rung's trigger both matched the
    file. The row's ``injected_symbol`` is a symbol at every sibling
    call; this rung handed it the relocated declaration's first forty
    characters."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from tests.test_side_consistency_honesty_s30 import (
        _cand, _decline_earlier_rungs, _gate_orch)
    _decline_earlier_rungs(monkeypatch)
    orch, _calls = _gate_orch(tmp_path, gate_passed=True)
    buf = ("int outer(void) {\n    static int helper(void);\n"
           "    return helper();\n}\nint helper(void) { return 1; }\n")
    unit = ConflictUnit(
        session_id="s", step_index=0, path="src/f.c", language="c",
        conflict_type="UU", unit_id="u0", unit_kind="whole_file",
        base=ConflictSide(label="BASE", text=buf),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=buf),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=buf),
        original_worktree_text=buf, marker_span=None)
    fails = [SimpleNamespace(message=(
        "src/f.c:2:5: error: invalid storage class for function 'helper'")),
        SimpleNamespace(message=(
        "src/f.c:9:5: error: 'later_thing' was not declared in this scope"))]
    out = orch._whole_file_repair(
        "src/f.c", [(unit, _cand(buf))], buf, fails, deterministic_only=True)
    assert [c.provenance for _u, c in out] == [
        "deterministic_storage_class_relocation"]
    starved = [p for e, p in orch.journal.events
               if e == "tree_absent_starved_by_inject"]
    assert len(starved) == 1, orch.journal.events
    assert starved[0]["injected_symbol"] == "helper"
    assert starved[0]["absent_symbol"] == "later_thing"
