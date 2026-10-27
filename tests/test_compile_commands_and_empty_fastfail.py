"""Compile-commands hardening + first-empty fast-fail telemetry.

Two reviewer-directed hardenings:

1. ``_try_compile_commands`` adaptation: the entry's ``directory`` (cmake's
   per-entry cwd) is honored, relative ``-I``/``-isystem`` paths are
   absolutized against it, multi-config build dirs are searched, and an
   include-resolution failure ("fatal error: x.h: No such file or
   directory") is check-unavailable (falls through), never a false syntax
   verdict — a mis-adapted database must not become a new poison source.

2. Empty-response fast-fail telemetry: ``LLMResponse`` carries
   finish_reason/usage/latency; candidates surface finish_reason +
   llm_latency_ms into ``candidate_generated`` events.
"""

from __future__ import annotations

import json

from capybase.adapters.llm_openai import LLMResponse, _from_non_stream
from capybase.verification import (
    _cc_include_resolution_failure,
    _load_compile_commands,
)


def _write_cc(tmp_path, entries, name="compile_commands.json"):
    p = tmp_path / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(entries), encoding="utf-8")
    return p


def test_load_keeps_directory_and_multiconfig(tmp_path, monkeypatch):
    from capybase import verification as V
    monkeypatch.setattr(V, "_COMPILE_COMMANDS_CACHE", {})
    (tmp_path / "build" / "Release").mkdir(parents=True)
    _write_cc(tmp_path, [
        {"file": "src/a.cc", "command": "g++ -I../src -c src/a.cc",
         "directory": str(tmp_path / "build")},
    ], name="build/Release/compile_commands.json")
    cc = _load_compile_commands(str(tmp_path))
    assert cc is not None
    cmd, directory = cc["src/a.cc"]
    assert cmd.startswith("g++")
    assert directory == str(tmp_path / "build")


def test_try_compile_commands_uses_entry_directory(tmp_path, monkeypatch):
    """A relative -I in the entry resolves against the entry's directory.

    Builds a real header layout: include/answer.h, entry compiling main.cc
    from a build/ dir with -I../include. With the entry directory honored,
    a source that includes answer.h compiles; with the old repo-root cwd it
    would fail include resolution.
    """
    from capybase import verification as V
    monkeypatch.setattr(V, "_COMPILE_COMMANDS_CACHE", {})
    (tmp_path / "include").mkdir()
    (tmp_path / "include" / "answer.h").write_text(
        "#pragma once\n#define ANSWER 42\n", encoding="utf-8")
    _write_cc(tmp_path, [
        {"file": "src/main.cc",
         "command": "g++ -std=c++17 -I../include -c src/main.cc",
         "directory": str(tmp_path / "build")},
    ], name="build/compile_commands.json")
    (tmp_path / "build").mkdir(exist_ok=True)
    ok_src = '#include "answer.h"\nint f() { return ANSWER; }\n'
    res = V._try_compile_commands(str(tmp_path), "src/main.cc", ok_src, "cpp")
    assert res is not None
    assert res[0] is True


def test_try_compile_commands_include_noise_is_unavailable(tmp_path, monkeypatch):
    """Include-resolution failure → None (fall through), not a syntax fail."""
    from capybase import verification as V
    monkeypatch.setattr(V, "_COMPILE_COMMANDS_CACHE", {})
    _write_cc(tmp_path, [
        {"file": "src/main.cc", "command": "g++ -I/nonexistent-include -c src/main.cc",
         "directory": str(tmp_path)},
    ])
    res = V._try_compile_commands(
        str(tmp_path), "src/main.cc", '#include "nope.h"\nint x;\n', "cpp")
    assert res is None


def test_try_compile_commands_real_error_is_a_verdict(tmp_path, monkeypatch):
    """A genuine syntax error in the TU stays a hard False."""
    from capybase import verification as V
    monkeypatch.setattr(V, "_COMPILE_COMMANDS_CACHE", {})
    _write_cc(tmp_path, [
        {"file": "src/main.cc", "command": "g++ -std=c++17 -c src/main.cc",
         "directory": str(tmp_path)},
    ])
    res = V._try_compile_commands(
        str(tmp_path), "src/main.cc", "int f() { return ; }\n", "cpp")
    assert res is not None
    assert res[0] is False


def test_include_resolution_failure_classifier():
    assert _cc_include_resolution_failure(
        "src/a.cc:1:10: fatal error: answer.h: No such file or directory")
    assert not _cc_include_resolution_failure(
        "src/a.cc:3:5: error: expected ';' after expression")
    assert not _cc_include_resolution_failure("")


# ---------------------------------------------------------------------------
# LLMResponse telemetry
# ---------------------------------------------------------------------------

def test_from_non_stream_parses_telemetry():
    raw = {
        "choices": [{"message": {"content": "hi"},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 51, "completion_tokens": 2},
        "_latency_ms": 1234.5,
    }
    r = _from_non_stream(raw)
    assert r.text == "hi"
    assert r.finish_reason == "stop"
    assert r.usage_prompt_tokens == 51
    assert r.usage_completion_tokens == 2
    assert r.latency_ms == 1234.5


def test_llmresponse_defaults_absent_telemetry():
    r = LLMResponse(text="")
    assert r.finish_reason is None
    assert r.usage_prompt_tokens is None
    assert r.latency_ms is None


def test_candidate_carries_telemetry():
    from capybase.conflict_model import CandidateResolution
    c = CandidateResolution(
        candidate_id="c", unit_id="u", model_name="t", prompt_version="t",
        resolved_text="x", finish_reason="length", llm_latency_ms=98.6)
    assert c.finish_reason == "length"
    assert c.llm_latency_ms == 98.6


# ---------------------------------------------------------------------------
# S30-174: the unity-TU map + the per-unit real-semantics routes
# ---------------------------------------------------------------------------


def _reset_cc_caches(monkeypatch):
    from capybase import verification as V
    monkeypatch.setattr(V, "_COMPILE_COMMANDS_CACHE", {})
    monkeypatch.setattr(V, "_UNITY_MAP_CACHE", {})
    monkeypatch.setattr(V, "_CC_REAL_CACHE", {})


def test_unity_map_resolves_sources_included_by_generated_tus(
        tmp_path, monkeypatch):
    """duckdb's shape: src files never appear as compile_commands entries —
    they compile inside build/**/ub_*.cpp TUs. The map resolves each TU's
    quoted source #includes (relative to the TU's dir) to repo-relative
    paths, keyed EXACTLY (no basename fuzziness — duckdb has two
    matcher.cpp)."""
    _reset_cc_caches(monkeypatch)
    (tmp_path / "build" / "parser").mkdir(parents=True)
    (tmp_path / "src" / "parser" / "peg").mkdir(parents=True)
    (tmp_path / "src" / "parser" / "peg" / "matcher.cpp").write_text("x\n")
    tu = tmp_path / "build" / "parser" / "ub_peg.cpp"
    tu.write_text(
        '#include "../../src/parser/peg/matcher.cpp"\n', encoding="utf-8")
    _write_cc(tmp_path, [
        {"file": "build/parser/ub_peg.cpp",
         "command": "g++ -std=c++17 -c build/parser/ub_peg.cpp",
         "directory": str(tmp_path)},
    ], name="build/compile_commands.json")
    from capybase import verification as V
    unity = V._load_unity_map(str(tmp_path))
    hit = unity.get("src/parser/peg/matcher.cpp")
    assert hit is not None
    assert hit[0].startswith("g++")
    assert hit[2] == '#include "../../src/parser/peg/matcher.cpp"'
    assert hit[3] == str(tu)
    # Non-TU entries (a source with its own entry) never join the map.
    assert "build/parser/ub_peg.cpp" not in unity


def test_unity_map_declines_sources_claimed_by_two_tus(tmp_path, monkeypatch):
    _reset_cc_caches(monkeypatch)
    (tmp_path / "build").mkdir()
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.cpp").write_text("x\n")
    for tu_name, inc in (("ub_one.cpp", '../src/a.cpp'), ("ub_two.cpp", '../src/a.cpp')):
        (tmp_path / "build" / tu_name).write_text(
            f'#include "{inc}"\n', encoding="utf-8")
    _write_cc(tmp_path, [
        {"file": f"build/{n}", "command": f"g++ -D{n} -c build/{n}",
         "directory": str(tmp_path)}
        for n in ("ub_one.cpp", "ub_two.cpp")
    ], name="build/compile_commands.json")
    from capybase import verification as V
    unity = V._load_unity_map(str(tmp_path))
    assert "src/a.cpp" not in unity  # ambiguous — declined, never guessed


def test_unity_tu_substitute_replaces_the_include_line():
    from capybase.verification import _unity_tu_substitute
    tu = "// clang-format off\n#include \"../src/a.cpp\"\n// clang-format on\n"
    out = _unity_tu_substitute(tu, '#include "../src/a.cpp"', "int x;")
    assert out == "// clang-format off\nint x;\n// clang-format on\n"
    assert _unity_tu_substitute(tu, '#include "nope.cpp"', "int x;") is None


def test_cc_own_file_verdict_attribution():
    from capybase.verification import _cc_own_file_verdict
    assert _cc_own_file_verdict(0, "") == (False, "", None)
    # Include-resolution death is unavailability, not a verdict.
    assert _cc_own_file_verdict(
        1, "foo.h: No such file or directory\nfatal error: ended here") is None
    own = "/tmp/tmpabc.cpp:23:65: error: no match for \u2018operator=\u2019"
    assert _cc_own_file_verdict(1, own) == (
        True, "no match for \u2018operator=\u2019", 23)
    # An error in another path only — not the candidate's fault.
    assert _cc_own_file_verdict(
        1, "/repo/include/answer.h:4:1: error: bad header") is None


def test_real_semantics_unity_route_catches_cross_line_type_error(
        tmp_path, monkeypatch):
    """The 0099 class end-to-end at the route level: the candidate passes
    stage-1's include-less parse (its #include defers) but fails the real
    TU with a type error only real semantics can see."""
    _reset_cc_caches(monkeypatch)
    (tmp_path / "include").mkdir()
    (tmp_path / "include" / "answer.h").write_text(
        "#pragma once\nstruct Answer { int v; };\n", encoding="utf-8")
    (tmp_path / "build").mkdir()
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "x.cpp").write_text("int anchor;\n")
    (tmp_path / "build" / "ub_x.cpp").write_text(
        '#include "../src/x.cpp"\n', encoding="utf-8")
    _write_cc(tmp_path, [
        {"file": "build/ub_x.cpp",
         "command": "g++ -std=c++17 -I../include -c build/ub_x.cpp",
         "directory": str(tmp_path / "build")},
    ], name="build/compile_commands.json")
    from capybase import verification as V
    bad = '#include "answer.h"\nint f() { Answer a; return a.nope; }\n'
    out = V._real_semantics_check(str(tmp_path), "src/x.cpp", bad, "cpp")
    assert out is not None
    route, failed, message, err_line = out
    assert route == "unity" and failed is True
    assert "nope" in message or "no member" in message
    assert err_line is not None  # the S30-188b line scoping has its input
    good = '#include "answer.h"\nint f() { Answer a; return a.v; }\n'
    route, failed, _, _ = V._real_semantics_check(
        str(tmp_path), "src/x.cpp", good, "cpp")
    assert route == "unity" and failed is False
    # No route for an unknown file → None (legacy verdict kept).
    assert V._real_semantics_check(
        str(tmp_path), "src/other.cpp", good, "cpp") is None


def test_real_semantics_direct_route_prefers_exact_path(
        tmp_path, monkeypatch):
    _reset_cc_caches(monkeypatch)
    (tmp_path / "src").mkdir()
    _write_cc(tmp_path, [
        {"file": "src/main.cc",
         "command": "g++ -std=c++17 -c src/main.cc",
         "directory": str(tmp_path)},
    ])
    from capybase import verification as V
    route, failed, message, _ = V._real_semantics_check(
        str(tmp_path), "src/main.cc", "int f() { return oops; }\n", "cpp")
    assert route == "direct" and failed is True
    assert "oops" in message or "declared" in message
    route, failed, _, _ = V._real_semantics_check(
        str(tmp_path), "src/main.cc", "int f() { return 1; }\n", "cpp")
    assert route == "direct" and failed is False


def test_try_compile_commands_drops_relative_o_pairs(tmp_path, monkeypatch):
    """S30-174 fix (found on duckdb's real db): cmake's relative
    ``-o CMakeFiles/.../x.cpp.o`` pairs must be dropped outright — the
    old pair-handling re-added the .o as a bare input and -fsyntax-only
    died with ``linker input file not found`` (a false fail on clean
    candidates)."""
    from capybase import verification as V
    _reset_cc_caches(monkeypatch)
    (tmp_path / "src").mkdir()
    (tmp_path / "build").mkdir()
    _write_cc(tmp_path, [
        {"file": "src/x.cpp",
         "command": "g++ -std=c++17 -o CMakeFiles/d.dir/x.cpp.o -c src/x.cpp",
         "directory": str(tmp_path)},
    ], name="build/compile_commands.json")
    res = V._try_compile_commands(
        str(tmp_path), "src/x.cpp", "int f() { return 1; }\n", "cpp")
    assert res is not None and res[0] is True


# ---------------------------------------------------------------------------
# RR-N-02: a compile_commands VERDICT fences the standalone-gcc fallback —
# the old bare `else` ran it after every cc verdict, erasing real cc
# failures (the excuse list) and overwriting real cc passes (flag-less
# spurious syntax failures).
# ---------------------------------------------------------------------------

import shutil as _shutil
import pytest as _pytest

from capybase.config import ValidationConfig as _VC
from capybase.verification import VerificationEngine as _VE

_GCC = _shutil.which("gcc")
_skip_no_gcc = _pytest.mark.skipif(_GCC is None, reason="gcc not installed")


def _macro_pass_repo(tmp_path):
    """Scenario A's tree: the entry's -D macro completes the syntax —
    the cc verdict PASSES; a flag-less standalone compile fails with
    an UNEXCUSED 'expected ;' (not in _CCS_SEMANTIC_PATTERNS)."""
    _write_cc(tmp_path, [
        {"file": "src/f.c",
         "command": "gcc -std=c11 -DSEMI=; -c src/f.c",
         "directory": str(tmp_path)},
    ])
    return "int f(void) { return 1 SEMI }\n"


@_skip_no_gcc
def test_rr_n02_cc_pass_not_overwritten_by_standalone(tmp_path, monkeypatch):
    from capybase import verification as V
    monkeypatch.setattr(V, "_COMPILE_COMMANDS_CACHE", {})
    src = _macro_pass_repo(tmp_path)
    eng = _VE.default(_VC(cc_build_command="make nonexistent-target"))
    res = eng.verify_file(
        "src/f.c", "c", src, [( (0, 0), src )],
        repo_root=str(tmp_path),
    )
    # the compile_commands PASS stands — the standalone never runs
    assert res.passed, [f.message for f in res.hard_failures]
    assert res.features["syntax_tool"] == "compile_commands"
    assert res.features["syntax_passed"] is True


@_skip_no_gcc
def test_rr_n02_cc_failure_not_erased_by_standalone(tmp_path, monkeypatch):
    """Scenario B: the entry-flags compile fails with a REAL error
    while the standalone's message falls in the excuse list — the old
    bare else flipped the verdict to a pass."""
    from capybase import verification as V
    monkeypatch.setattr(V, "_COMPILE_COMMANDS_CACHE", {})
    _write_cc(tmp_path, [
        {"file": "src/f.c",
         "command": "gcc -std=c11 -c src/f.c",
         "directory": str(tmp_path)},
    ])
    # undeclared identifier + missing semicolon: the cc compile fails
    # for real; the standalone's message carries "' undeclared" —
    # excused under _CCS_SEMANTIC_RE
    src = "int f(void) { undeclared_thing return 1 }\n"
    eng = _VE.default(_VC())      # NO build command
    res = eng.verify_file(
        "src/f.c", "c", src, [( (0, 0), src )],
        repo_root=str(tmp_path),
    )
    assert not res.passed
    hard = [f for f in res.hard_failures if f.validator == "syntax"]
    assert hard, res.hard_failures
    # the message is the REAL error line, not a standalone excusal
    assert "error" in hard[0].message
    assert "skipped in standalone mode" not in hard[0].message
    assert res.features["syntax_tool"] == "compile_commands"


@_skip_no_gcc
def test_rr_n02_first_error_line_not_stderr_line_zero(tmp_path, monkeypatch):
    """The truncation: the returned message is the first ERROR-carrying
    line — never gcc's 'In file included'/'In member function' context
    preamble (the repair rungs and prompts key on the error itself)."""
    from capybase import verification as V
    monkeypatch.setattr(V, "_COMPILE_COMMANDS_CACHE", {})
    _write_cc(tmp_path, [
        {"file": "src/m.cc",
         "command": "g++ -std=c++17 -c src/m.cc",
         "directory": str(tmp_path)},
    ])
    # a member function with a value-return on void: gcc opens stderr
    # with the 'In member function' context line
    src = "struct A { void m() { return 1; } };\n"
    res = V._try_compile_commands(str(tmp_path), "src/m.cc", src, "cpp")
    assert res is not None and res[0] is False
    assert "error" in res[1], res[1]
    assert not res[1].startswith("In file included")
    assert not res[1].startswith("In member function")


def test_rr_n02_s30_151a_guard_names_compile_commands():
    """The wiring pin (house convention): the repair-damage revert's
    exclusion tuple names compile_commands beside cargo and
    cc_build_command — its evidence carries the exact project flags
    and must not be reversed by standalone tolerances."""
    import inspect
    from capybase import verification as V
    src = inspect.getsource(V)
    needle = 'features.get("syntax_tool") not in ('
    i = src.index(needle)
    window = src[i:i + 200]
    assert '"compile_commands"' in window, window
