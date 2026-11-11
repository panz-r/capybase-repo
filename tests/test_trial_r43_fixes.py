"""TRIAL-R43 improvement-candidate pins (the trial's triage + forensics).

Every pin was driven red against the pre-fix code before its fix landed;
the trial's flight artifacts (/var/tmp/m15abc/flightsR43) are the
fixtures' provenance, reduced here to synthetic shapes:

- IC7: _try_balance_braces' candidate 0 attributed one missing ``}`` to
  the OUTERMOST pending opener — in a namespace-wrapped C++ file it
  closed the namespace at its first definition (duckdb-0127 shipped that
  file; duckdb-0052's gate errors moved out of the unit and its repair
  loop starved; 0052's buffer was ONE duplicated signature line away
  from compiling).
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


# ---------------------------------------------------------------------------
# IC7 — the brace repair never closes a container scope
# ---------------------------------------------------------------------------

def test_ic7_a_namespace_is_never_closed_at_its_head():
    # the forensics' 12-line reproduction: HEAD inserted `}` right after
    # `namespace demo {` and left the real unclosed `if` broken
    from capybase.verification import _brace_imbalance_line, _try_balance_braces
    text = ("namespace demo {\n\nint f(int x) {\n\tif (x) {\n\treturn 1;\n}\n"
            "\nint g() {\n\treturn 2;\n}\n\n} // namespace demo\n")
    out = _try_balance_braces(text, "cpp")
    assert out is not None and _brace_imbalance_line(out, "cpp") is None
    lines = out.split("\n")
    assert lines[:4] == ["namespace demo {", "", "int f(int x) {", "\tif (x) {"]
    # the closer lands at the abandoned `if`, inside f — never at the head
    assert lines[4:7] == ["\treturn 1;", "\t}", "}"], out


def test_ic7_a_duplicated_signature_is_deleted_not_nested():
    # duckdb-0052's shape: entity_disjoint emitted both sides' copies of
    # one header (indentation-only difference); the honest edit removes
    # the duplicate — a closer would nest one function in the other
    from capybase.verification import _try_balance_braces
    lines = ["namespace duckdb {", "",
             "void A::SetLocal(Ctx &c, const Value &v) {",
             "\tvoid A::SetLocal(Ctx &c, const Value &v) {",
             "\tif (!OnLocalSet(c, v)) {", "\t\treturn;", "\t}", "\tApply(c);",
             "}", "", "void B::Reset(Ctx &c) {", "\tClear(c);", "}", "",
             "} // namespace duckdb", ""]
    out = _try_balance_braces("\n".join(lines), "cpp")
    assert out == "\n".join(lines[:3] + lines[4:]), out


def test_ic7_an_unclosed_if_is_closed_before_its_sibling():
    # duckdb-0127's shape: the concatenation left one side's `if (...) {`
    # unclosed; the closer goes before the next sibling statement block
    from capybase.verification import _try_balance_braces
    text = ("namespace duckdb {\n\nvector<S> Suggest(const string &sql) {\n"
            "\tBehavior behavior(sql, state);\n"
            "\tif (!cache.Tokenize(behavior)) {\n"
            "\tTokenizer tokenizer(behavior, helper);\n"
            "\tif (!tokenizer.CanAutocomplete()) {\n\t\treturn {};\n\t}\n"
            "\treturn Collect(tokenizer);\n}\n\n} // namespace duckdb\n")
    out = _try_balance_braces(text, "cpp")
    lines = out.split("\n")
    assert lines[0] == "namespace duckdb {" and lines[2].startswith("vector<S>")
    i = lines.index("\tif (!tokenizer.CanAutocomplete()) {")
    assert lines[i - 1] == "\t}", out


def test_ic7_a_wrapped_condition_is_not_an_abandoned_block():
    # the opener of `if (a &&` / `    b) {` measures from the `if` line —
    # the body at the continuation's column is not an abandonment; the
    # real missing closer (after `return 1;`) is the one repaired
    from capybase.verification import _try_balance_braces
    text = ("namespace n {\n\nint f(int a, int b) {\n    if (a &&\n        b) {\n"
            "        g();\n    }\n    if (a) {\n        h();\n    return 1;\n}\n"
            "\n} // namespace n\n")
    out = _try_balance_braces(text, "cpp")
    lines = out.split("\n")
    assert lines[:7] == text.split("\n")[:7], out       # untouched
    i = lines.index("    return 1;")
    assert lines[i + 1] == "    }" and lines[i + 2] == "}", out


# ---------------------------------------------------------------------------
# IC1 — the fresh-gate relabel needs a build that PASSED, never an excused one
# ---------------------------------------------------------------------------

_LE = _load("_r43_live_eval", "scripts/live_eval_realworld.py")


def _escalated_row(**kw):
    r = _LE.CaseResult(id="x", language="cpp", dataset="d")
    r.escalated = True
    r.compiles, r.marker_free, r.matches_oracle = True, True, 0.97
    for k, v in kw.items():
        setattr(r, k, v)
    return r


def test_ic1_an_excused_build_never_relabels_an_escalation(monkeypatch):
    # duckdb-0052 (link-only: the side fallback's DELETED definitions)
    # and duckdb-0127/0130 (sibling-only: the build died in the parser
    # unity before the conflict TU) — three correct escalations of wrong
    # merges that the S28-253 door read as PASS
    monkeypatch.setattr(_LE, "_SHIP_GATE_READ", True)
    for excuse in ("link_only", "sibling_only"):
        r = _escalated_row(compiles_excused=excuse)
        assert _LE._verdict_chain(r) != "PASS", excuse
    # control: the fmt-0003 shape — a build that PASSED still relabels
    r = _escalated_row(compiles_excused=None)
    assert _LE._verdict_chain(r) == "PASS"


def test_ic1_c_builds_names_its_excuse(monkeypatch, tmp_path):
    import subprocess
    case = _LE.Case(id="dd-1", dataset="d", language="cpp",
                    path="src/a.cpp", base="", current="", replayed="",
                    expected_resolved="", marker_original="")
    monkeypatch.setitem(_LE._DETECTED_BUILD_CMD, case.id, "make")

    def _build(rc, out):
        monkeypatch.setattr(_LE, "_run_shell_tree", lambda *a, **k: (
            subprocess.CompletedProcess(a, rc, stdout="", stderr=out)))
        return _LE._c_builds(tmp_path, case)

    assert _build(1, "collect2: error: ld returned 1 exit status") is True
    assert _LE._C_BUILD_EXCUSE[case.id] == "link_only"
    assert _build(1, "src/b.cpp:3:1: error: 'x' was not declared") is True
    assert _LE._C_BUILD_EXCUSE[case.id] == "sibling_only"
    assert _build(0, "") is True
    assert case.id not in _LE._C_BUILD_EXCUSE          # a real pass
    assert _build(1, "src/a.cpp:9:2: error: 'y' was not declared") is False


# ---------------------------------------------------------------------------
# IC2 — only a C/C++ build becomes verify_file's whole-tree oracle
# ---------------------------------------------------------------------------

def test_ic2_a_python_check_never_becomes_the_c_build_oracle(repo):
    # cython-0008: the Python case's `py_compile <the .pyx>` was bridged
    # into cc_build_command, and the series step's C file was "built" by
    # compiling ANOTHER, still-unresolved file — a merge identical to the
    # human's escalated
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator

    def _bridged(pre):
        cfg = Config()
        cfg.model.model = "fake"
        cfg.tests.pre_continue = pre
        orch = Orchestrator(cfg, repo=str(repo))
        return orch.verification.config.cc_build_command

    assert _bridged("python3 -m py_compile tests/run/cyfunction.pyx") == ""
    assert _bridged("pytest -x tests") == ""
    assert _bridged("PYTHONPATH=src /usr/bin/python3 -m pytest") == ""
    assert _bridged("cargo check") == ""
    # controls: C/C++ builds still bridge (the live driver's commands)
    assert _bridged("make -j4") == "make -j4"
    assert _bridged("cmake --build build") == "cmake --build build"
    assert _bridged("./configure && make") == "./configure && make"


def test_ic2_no_py_compile_for_cython_sources(monkeypatch):
    # py_compile cannot parse Cython (cimport/cdef): the human's own
    # cyfunction.pyx fails it, so it judges nothing
    from types import SimpleNamespace as NS
    monkeypatch.setattr(_LE, "_require_provider", lambda: NS())
    monkeypatch.setattr(_LE, "apply_to_config", lambda c, p: (c, None, {}))

    def _pre(path):
        case = _LE.Case(id="x", path=path, language="python", base="",
                        current="", replayed="", expected_resolved="",
                        marker_original="a\n", dataset="cython-history")
        return _LE._config_for(case, has_crate=False).tests.pre_continue

    assert _pre("tests/run/cyfunction.pyx") == "true"
    assert _pre("Cython/Includes/libc/math.pxd") == "true"
    assert _pre("Cython/Compiler/Main.py") == \
        "python3 -m py_compile Cython/Compiler/Main.py"


# ---------------------------------------------------------------------------
# IC3 — a missing header is the merge's only when the error sits in the buffer
# ---------------------------------------------------------------------------

def test_ic3_a_missing_header_inside_an_include_chain_is_a_misrun(tmp_path):
    # protobuf-0020: the fatal error sat in src/google/protobuf/stubs/
    # logging.h:34 (absl/status/status.h, the Abseil submodule absent);
    # its name is naturally absent from the merged file, so the
    # location-blind RR39-04 read FAILED the human's own text on it
    import json
    import shutil

    import pytest
    from capybase.verification import _try_compile_commands
    if shutil.which("cc") is None:
        pytest.skip("drives the real cc")
    (tmp_path / "build").mkdir()
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "logging.h").write_text(
        "#pragma once\n#include \"absl/status/status.h\"\n")
    (tmp_path / "build" / "compile_commands.json").write_text(json.dumps([{
        "file": "src/main.c", "directory": str(tmp_path),
        "command": "cc -Isrc -fsyntax-only src/main.c"}]))
    merged = '#include "logging.h"\nint main(void) { return 0; }\n'
    assert _try_compile_commands(str(tmp_path), "src/main.c", merged, "c",
                                 original_text=merged) is None
    # the merge's OWN broken include (RR39-04's law) is still a verdict,
    # and the message now names the header
    typo = '#include "logign.h"\nint main(void) { return 0; }\n'
    v = _try_compile_commands(str(tmp_path), "src/main.c", typo, "c",
                              original_text=merged)
    assert v is not None and v[0] is False and "logign.h" in v[1], v


def test_ic3_the_message_keeps_the_missing_headers_name():
    # the normalizer masked every slashed path before a ':' — the gate
    # said `<file>:34:10: fatal error: <file>: No such file`
    from capybase.verification import _first_error_line
    line = ("/var/tmp/w/r/src/google/protobuf/stubs/logging.h:34:10: "
            "fatal error: absl/status/status.h: No such file or directory")
    assert _first_error_line(line) == (
        "<file>:34:10: fatal error: absl/status/status.h: "
        "No such file or directory")


# ---------------------------------------------------------------------------
# IC6a — a source compiled only through a unity file gets a real TU check
# ---------------------------------------------------------------------------

def test_ic6a_a_unity_compiled_source_borrows_its_hosts_flags(tmp_path):
    # duckdb-0127: autocomplete_core.cpp has no compile_commands entry of
    # its own — cmake compiles it inside build/src/parser/peg/
    # ub_duckdb_parser_peg.cpp — so no per-file check ever ran; the full
    # build's sibling excusal "passed" broken C++
    import json
    import shutil

    import pytest
    from capybase import verification as V
    if shutil.which("c++") is None:
        pytest.skip("drives the real compiler")
    (tmp_path / "src/parser/peg").mkdir(parents=True)
    (tmp_path / "build/src/parser/peg").mkdir(parents=True)
    (tmp_path / "src/parser/peg/a.cpp").write_text("int one();\n")
    (tmp_path / "src/parser/peg/b.cpp").write_text("int two();\n")
    host = tmp_path / "build/src/parser/peg/ub_peg.cpp"
    # both spellings duckdb uses: a bare name and cmake's ../ form
    host.write_text('#include "a.cpp"\n'
                    '#include "../../../../src/parser/peg/b.cpp"\n')
    (tmp_path / "build/compile_commands.json").write_text(json.dumps([{
        "file": "build/src/parser/peg/ub_peg.cpp",
        "directory": str(tmp_path),
        "command": "c++ -fsyntax-only build/src/parser/peg/ub_peg.cpp"}]))
    V._COMPILE_COMMANDS_CACHE.clear()
    V._UNITY_MAP_CACHE.clear()
    # no direct entry exists; the whole-file check falls back to the
    # unity host's flags and compiles the file ALONE (beside itself, so
    # its own quoted includes resolve)
    assert "src/parser/peg/a.cpp" not in (V._load_compile_commands(
        str(tmp_path)) or {})
    bad = V._try_compile_commands(str(tmp_path), "src/parser/peg/a.cpp",
                                  "int one() { return 0\n", "cpp")
    assert bad is not None and bad[0] is False, bad
    good = V._try_compile_commands(str(tmp_path), "src/parser/peg/a.cpp",
                                   "int one() { return 0; }\n", "cpp")
    assert good == (True, "compile_commands.json: syntax OK")
    # a file neither entry nor unity claims still reads None (no verdict)
    (tmp_path / "src/other.cpp").write_text("int z;\n")
    assert V._try_compile_commands(
        str(tmp_path), "src/other.cpp", "int z;\n", "cpp") is None


# ---------------------------------------------------------------------------
# IC12 — an excused build pass never overturns a compile_commands FAIL
# ---------------------------------------------------------------------------

def test_ic12_an_excused_build_never_flips_a_cc_fail(tmp_path, monkeypatch):
    # duckdb-0127's session gate: the whole-file compile_commands check
    # failed the shipped TU, the full build failed only in a SIBLING file,
    # and the sibling excusal turned the verdict into a pass
    import json
    import shutil

    import pytest
    from capybase import verification as V
    from capybase.verification import ValidationConfig, VerificationEngine
    if shutil.which("c++") is None:
        pytest.skip("drives the real compiler")
    (tmp_path / "src").mkdir()
    (tmp_path / "build").mkdir()
    (tmp_path / "src" / "main.cpp").write_text("int ok();\n")
    (tmp_path / "build" / "compile_commands.json").write_text(json.dumps([{
        "file": "src/main.cpp", "directory": str(tmp_path),
        "command": "c++ -fsyntax-only src/main.cpp"}]))
    eng = VerificationEngine.default(ValidationConfig(
        cc_build_command="make", require_syntax_if_supported=True))

    import subprocess
    _real_run = subprocess.run

    def _build(args, **kw):
        # fake ONLY the tree build; the compile_commands check still
        # runs the real compiler
        if args and "c++" in str(args[0]):
            return _real_run(args, **kw)
        return subprocess.CompletedProcess(
            args, 2, stdout="", stderr=(
                "src/other.cpp:1:1: error: unrelated sibling breakage\n"
                "make: *** [Makefile:10: src/other.o] Error 1\n"))
    monkeypatch.setattr(V.subprocess, "run", _build, raising=False)
    bad = "int ok() { return zzz_not_declared; }\n"   # semantic, unrepairable
    r = eng.verify_file("src/main.cpp", "cpp", "", [],
                        repo_root=str(tmp_path), whole_text=bad)
    assert not r.passed, r
    # the TU's own breakage is the hard failure — not the sibling's
    assert any("zzz_not_declared" in f.message
               for f in r.hard_failures), r.hard_failures
    assert all("sibling" not in f.message for f in r.hard_failures)


# ---------------------------------------------------------------------------
# IC9 — the compiler's candidate notes ride the retry feedback
# ---------------------------------------------------------------------------

def test_ic9_candidate_notes_ride_the_verdict_message():
    # duckdb-0130: gcc answered the model's 2-arg Codec call with
    # "candidate 1: Codec(const Sheet&) ... expects 1
    # argument, 2 provided" — the one-arg constructor the human used.
    # The feedback kept only the headline and the model retried blind.
    from capybase.verification import _cc_own_file_verdict
    tmp = "/tmp/tmpABC123.cpp"
    err = (
        f"{tmp}:6:52: error: no matching function for call to "
        "'Codec(ScanMode&, const Sheet&)'\n"
        f"{tmp}:7:9: note:   candidate 1: 'Codec(const Sheet&)'\n"
        f"{tmp}:8:9: note:   candidate 1: 'Codec(const Sheet&)' "
        "expects 1 argument, 2 provided\n"
        f"{tmp}:9:9: note:   candidate 2: 'constexpr Codec(const Codec&)'\n"
        f"{tmp}:10:2: error: another error in our file\n")
    failed, msg, line = _cc_own_file_verdict(1, err, tmp)
    assert failed and line == 6
    assert "no matching function" in msg, msg
    assert "expects 1 argument, 2 provided" in msg, msg
    assert "candidate 2" not in msg            # bounded at two notes


# ---------------------------------------------------------------------------
# IC10 — the era notes step aside when the compiler spoke about the API
# ---------------------------------------------------------------------------

def test_ic10_era_notes_withheld_on_an_api_mismatch_diagnostic():
    # duckdb-0130: both retry prompts carried "Resolve this unit in the
    # SAME era ... REPLAYED_COMMIT_SIDE" (3-0 call-site hits) while the
    # diagnostic named the CURRENT side's constructor signature — the
    # model reproduced the stale call twice more
    from capybase.resolution_engine import build_retry_prompt
    from capybase.verification import VerificationFailure
    from tests.test_near_miss_seeding import _ctx, _unit
    u = _unit()
    u.structural_metadata["era_file_note"] = (
        "FILE ERA: the regions git already auto-merged in this file use "
        "the REPLAYED_COMMIT_SIDE's API era (3 vs 0 distinctive-token "
        "hits). Resolve this unit in the SAME era.\n\n")
    api = [VerificationFailure(
        validator="ccs_syntax", severity="error",
        message="real-TU semantics (direct): no matching function for "
                "call to 'Tokenizer(HighlightTokenizerBehavior&, const "
                "DuckDBKeywordHelper&)'; candidates: 'Tokenizer(const "
                "PEGKeywordHelper&)' expects 1 argument, 2 provided")]
    assert "FILE ERA" not in build_retry_prompt(u, _ctx(), api)
    # control: a non-API failure keeps the advisory (fresh resolves have
    # no failures at all and always keep it)
    marker = [VerificationFailure(
        validator="markers", severity="error",
        message="conflict markers remain in the resolution")]
    assert "FILE ERA" in build_retry_prompt(u, _ctx(), marker)


# ---------------------------------------------------------------------------
# IC8 — an insertion both sides made (modulo whitespace) is emitted once
# ---------------------------------------------------------------------------

def test_ic8_an_agreed_insertion_is_emitted_once():
    # duckdb-0052's shape, reduced: both sides insert the SAME text at
    # different anchors/indentation, and current ALSO carries its own
    # distinct edit (so identical_sides does not own the unit) — the
    # token walk spliced BOTH copies (the duplicated header fed the
    # brace repair; see IC7)
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.structural_resolver import resolve_structurally
    S = lambda l, t: ConflictSide(label=l, text=t)
    base = "namespace duckdb {\nclass Cfg;\n} // namespace duckdb\n"
    fn_c = "void Active::SetLocal(Ctx &c, const Value &v) {\n\treturn;\n}\n"
    fn_r = "\tvoid Active::SetLocal(Ctx &c, const Value &v) {\n\t\treturn;\n\t}\n"
    cur = base.replace("class Cfg;", "class CfgTuned;", 1).replace(
        "} // namespace", fn_c + "} // namespace")
    rep = base.replace("} // namespace", fn_r + "} // namespace")
    u = ConflictUnit(session_id="s", step_index=0, path="src/a.cpp",
                     unit_id="src/a.cpp:1:0", language="cpp",
                     base=S("BASE", base), current=S("CURRENT_UPSTREAM_SIDE", cur),
                     replayed=S("REPLAYED_COMMIT_SIDE", rep),
                     original_worktree_text=base, structural_metadata={})
    r = resolve_structurally(u)
    t = r.text or ""
    assert r.resolved, r
    assert t.count("Active::SetLocal") == 1, t
    assert "CfgTuned" in t                   # current's own edit survived
    # control: DISTINCT insertions still both land
    cur2 = base.replace("} // namespace",
                        "void A::one() { return; }\n} // namespace")
    rep2 = base.replace("} // namespace",
                        "\tvoid B::two() { return; }\n} // namespace")
    u2 = ConflictUnit(session_id="s", step_index=0, path="src/a.cpp",
                      unit_id="src/a.cpp:1:1", language="cpp",
                      base=S("BASE", base), current=S("CURRENT_UPSTREAM_SIDE", cur2),
                      replayed=S("REPLAYED_COMMIT_SIDE", rep2),
                      original_worktree_text=base, structural_metadata={})
    r2 = resolve_structurally(u2)
    t2 = r2.text or ""
    assert r2.resolved and "A::one" in t2 and "B::two" in t2, t2


# ---------------------------------------------------------------------------
# IC5 — the harness refuses unknown CAPYBASE_* env names
# ---------------------------------------------------------------------------

def test_ic5_unknown_capybase_env_names_are_refused():
    # the R42 launch scripts' "CAPYBASE_INTENT_CONTRADICTION_CONSUST"
    # typo silently ran the consult OFF through two trials
    import os
    import subprocess

    env = {k: v for k, v in os.environ.items()
           if not k.startswith("CAPYBASE_")}
    env["PATH"] = os.environ.get("PATH", "")
    env["CAPYBASE_SEMANTIC_INVESTIGATION"] = "1"        # known
    # a known-only env passes the gate (the run then fails on the case
    # id — a DIFFERENT error, not ours)
    ok = subprocess.run(
        [sys.executable, "scripts/live_eval_realworld.py",
         "--case", "no-such-case"],
        cwd=str(REPO), env=env, capture_output=True, text=True, timeout=300)
    assert "unknown CAPYBASE_" not in ok.stderr, ok.stderr[-300:]
    bad = dict(env, CAPYBASE_INTENT_CONTRADICTION_CONSUST="1")
    refused = subprocess.run(
        [sys.executable, "scripts/live_eval_realworld.py",
         "--case", "no-such-case"],
        cwd=str(REPO), env=bad, capture_output=True, text=True, timeout=300)
    assert refused.returncode != 0
    assert ("unknown CAPYBASE_" in refused.stderr
            and "CONSUST" in refused.stderr), refused.stderr[-300:]


# ---------------------------------------------------------------------------
# IC4 — a succeeding prepare populates the pinned gitlinks its include
# flags reference
# ---------------------------------------------------------------------------

def test_ic4_a_successful_prepare_populates_referenced_gitlinks(
        tmp_path, monkeypatch):
    # protobuf-0020: cmake configure SUCCEEDS with third_party/
    # abseil-cpp empty (the failed-prepare hook never fires), and every
    # compile then dies on absl includes
    from types import SimpleNamespace as NS
    import subprocess as sp

    le = _load("_r43_le_ic4", "scripts/live_eval_realworld.py")
    repo = tmp_path / "r"
    repo.mkdir()
    sp.run(["git", "-C", str(repo), "init", "-q"], capture_output=True)
    (repo / ".gitmodules").write_text(
        '[submodule "abseil"]\n\tpath = third_party/abseil-cpp\n'
        '\turl = https://github.com/abseil/abseil-cpp.git\n')
    (repo / "third_party").mkdir()
    # an empty (unpopulated) gitlink target + a compile_commands entry
    # whose -I references it
    (repo / "third_party" / "abseil-cpp").mkdir()
    (repo / "build").mkdir()
    (repo / "build" / "compile_commands.json").write_text(
        '[{"file": "src/a.cc", "directory": "%s",\n'
        '  "command": "c++ -Ithird_party/abseil-cpp -fsyntax-only '
        'src/a.cc"}]' % repo)
    sp.run(["git", "-C", str(repo), "update-index", "--add",
            "--cacheinfo", "160000,1234567890123456789012345678901234567890,"
            "third_party/abseil-cpp"], capture_output=True)
    import capybase.submodule_content as sc
    populated = []

    def _spy(repo, links, **kw):
        populated.append([lk.path for lk in links])
        return NS(populated=[(lk.path, lk.sha) for lk in links],
                  declined=[], left_alone=[])
    monkeypatch.setattr(sc, "populate", _spy)
    monkeypatch.setattr(le, "_SUBMODULE_INIT", True)
    monkeypatch.setattr(le, "_run_shell_tree",
                        lambda *a, **k: sp.CompletedProcess(a, 0, "", ""))
    case = NS(id="pb-x", language="cpp")
    le._populate_referenced_submodules(case, repo, None, "cmake --build build")
    assert populated == [["third_party/abseil-cpp"]], populated
    assert le._SUBMODULE_DIAG["pb-x"]["trigger"] == "include_flags"
    # control: a NON-referenced empty gitlink is left alone
    le._SUBMODULE_DIAG.clear(); populated.clear()
    (repo / "build" / "compile_commands.json").write_text(
        '[{"file": "src/a.cc", "directory": "%s", '
        '"command": "c++ -fsyntax-only src/a.cc"}]' % repo)
    le._populate_referenced_submodules(case, repo, None, "cmake --build build")
    assert populated == [] and "pb-x" not in le._SUBMODULE_DIAG


# ---------------------------------------------------------------------------
# IC13 — the selection screen compiles the ORACLE at the stop
# ---------------------------------------------------------------------------

def test_ic13_oracle_builds_at_stop_classifies_honestly(tmp_path):
    # TRIAL-R43's duckdb-0127 class: the stop lacks the human merge's
    # own non-conflict fix-up, so EVERY candidate fails the gate the
    # oracle itself fails — the screen must flag it before a trial slot
    # is burned
    import json
    import shutil

    import pytest
    vs = _load("_r43_selval", "scripts/validate_selection.py")
    if shutil.which("c++") is None:
        pytest.skip("drives the real compiler")
    (tmp_path / "src").mkdir()
    (tmp_path / "build").mkdir()
    (tmp_path / "src" / "a.cpp").write_text("int one();\n")
    (tmp_path / "build" / "compile_commands.json").write_text(json.dumps([{
        "file": "src/a.cpp", "directory": str(tmp_path),
        "command": "c++ -fsyntax-only src/a.cpp"}]))
    from types import SimpleNamespace as NS
    case = NS(conflict_path="src/a.cpp", path="conflict_1.cpp",
              language="cpp", expected_resolved="int one() { return 0; }\n")
    assert vs.oracle_builds_at_stop(tmp_path, case) == ("ok", "")
    case.expected_resolved = "int one() { return absent_symbol; }\n"
    verdict, detail = vs.oracle_builds_at_stop(tmp_path, case)
    assert verdict == "fail" and "absent_symbol" in detail, (verdict, detail)
    (tmp_path / "build" / "compile_commands.json").unlink()
    verdict, detail = vs.oracle_builds_at_stop(tmp_path, case)
    assert verdict is None and "inconclusive" in detail
    # non-C cases are never burned on the cheap check
    py = NS(conflict_path="a.py", path="a.py", language="python",
            expected_resolved="x = 1\n")
    assert vs.oracle_builds_at_stop(tmp_path, py)[0] is None


# ---------------------------------------------------------------------------
# IC12b — a NEW diagnostic outside the session's written files is tree-owned
# ---------------------------------------------------------------------------

def test_ic12b_tree_owned_diagnostics_never_drive_the_repair_feed():
    # duckdb-0127: the marker-bearing baseline could not compile far
    # enough to reach parser.cpp:283, so the PICK's own GetTokenizer
    # breakage read NEW for every candidate — causal repair rounds
    # renamed a symbol in a file the merge never touched (rolled back)
    from capybase.causal_validation import (
        ValidationConclusion, ValidatorOutcome, ValidationEvidence,
        classify_delta, parse_build_output)

    def _ev(diags, outcome):
        return ValidationEvidence(
            validator="pre_continue", command="cmake --build build",
            outcome=outcome, diagnostics=tuple(diags), toolchain="gcc")

    ROOTS = ("/repo",)
    base = parse_build_output(
        "src/parser/peg/autocomplete_core.cpp:12:1: error: expected "
        "declaration\n", driver_tool="gcc", roots=ROOTS)
    cand = parse_build_output(
        "src/parser/peg/autocomplete_core.cpp:12:1: error: expected "
        "declaration\n"
        "src/parser/parser.cpp:283:40: error: 'struct X' has no member "
        "named 'GetTokenizer'\n"
        "src/parser/parser.cpp:290:1: error: expected ';' at end of "
        "input\n", driver_tool="gcc", roots=ROOTS)
    owned = ("src/parser/peg/autocomplete_core.cpp",)
    r = classify_delta(_ev(base, ValidatorOutcome.FAIL),
                       _ev(cand, ValidatorOutcome.FAIL), ROOTS,
                       owned_paths=owned)
    assert r.tree_owned == 2, r.tree_owned
    assert r.tree_owned_paths == ["src/parser/parser.cpp"]
    # RR44-05 (RF-909, the report-consistency law) SUPERSEDES the old
    # filtered-feed assertion above (this family was missed in RR44-05's
    # family run — named in the followup): tree-own is an AUDIT
    # annotation (asserted above), never a feed filter — the unowned
    # NEW diagnostics STAY in the feed (0127's repair-loop protection
    # now lives in R50-IC1's one-chance law at the plan gate; the p38
    # class needs the feed), and the conclusion agrees with the
    # evidence (RR43-02's un-suppression, unchanged).
    assert any(d.path == "src/parser/parser.cpp"
               for d in r.new_diagnostics), r.new_diagnostics
    assert r.conclusion is ValidationConclusion.CANDIDATE_REGRESSION
    # control: with no owned_paths the behavior is today's (both files'
    # deltas count; the parser errors are new)
    r2 = classify_delta(_ev(base, ValidatorOutcome.FAIL),
                        _ev(cand, ValidatorOutcome.FAIL), ROOTS)
    assert r2.tree_owned == 0
    assert any(d.path == "src/parser/parser.cpp"
               for d in r2.new_diagnostics)
    # and the session's OWN new diagnostic still brands the regression
    cand_own = parse_build_output(
        "src/parser/peg/autocomplete_core.cpp:12:1: error: expected "
        "declaration\n"
        "src/parser/peg/autocomplete_core.cpp:40:1: error: 'zzz' was "
        "not declared\n", driver_tool="gcc", roots=ROOTS)
    r3 = classify_delta(_ev(base, ValidatorOutcome.FAIL),
                        _ev(cand_own, ValidatorOutcome.FAIL), ROOTS,
                        owned_paths=owned)
    assert r3.conclusion is ValidationConclusion.CANDIDATE_REGRESSION
    assert r3.tree_owned == 0
    # a PASSING baseline saw every file — a caller-file regression is
    # genuinely the candidate's (the p38 class: the causal repair loop's
    # whole job; the filter must not starve it)
    r4 = classify_delta(_ev([], ValidatorOutcome.PASS),
                        _ev(cand, ValidatorOutcome.FAIL), ROOTS,
                        owned_paths=owned)
    assert r4.tree_owned == 0
    assert any(d.path == "src/parser/parser.cpp"
               for d in r4.new_diagnostics), r4.new_diagnostics
    # a baseline that failed in an UNOWNED file ran PAST it (p39a: the
    # compound gate's flag failure — the file before it was honestly
    # evaluated) — no blindness to correct
    base_unowned = parse_build_output(
        "flags/flag.txt:1:1: error: PRE-EXISTING flag gate is broken\n",
        driver_tool="gcc", roots=ROOTS)
    r5 = classify_delta(_ev(base_unowned, ValidatorOutcome.FAIL),
                        _ev(cand, ValidatorOutcome.FAIL), ROOTS,
                        owned_paths=owned)
    assert r5.tree_owned == 0


# ---------------------------------------------------------------------------
# IC6b — the composed buffer a side fallback supersedes is preserved
# ---------------------------------------------------------------------------

def test_ic6b_the_prefallback_composed_buffer_is_stashed(tmp_path):
    # duckdb-0052: the escalated session shipped the side fallback's
    # current-only buffer; the composed merge it superseded (ONE
    # duplicated line from a compiling merge) existed only as an
    # unlinked gate snapshot
    import ast
    import inspect

    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.orchestrator import (
        Orchestrator, _mark_parent_asymmetry, _stash_prefallback_snapshot)
    S = lambda l, t: ConflictSide(label=l, text=t)
    unit = ConflictUnit(
        session_id="s", step_index=0, path="src/a.cpp",
        unit_id="src/a.cpp:1:0", language="cpp",
        base=S("BASE", "int f() {\n    return 0;\n}\n"),
        current=S("CURRENT_UPSTREAM_SIDE", "int f() {\n    return 1;\n}\n"),
        replayed=S("REPLAYED_COMMIT_SIDE", "int f() {\n    return 2;\n}\n"),
        original_worktree_text="int f() {\n    return 0;\n}\n",
        marker_span=(1, 3), structural_metadata={})

    class _J:
        def __init__(self):
            self.stored = {}

        def store_snapshot(self, name, data):
            self.stored[name] = data
            return tmp_path / name

    from capybase.marker_sides import _resolved_buffer
    j = _J()
    cand = type("C", (), {"resolved_text": "int f() {\n    return 3;\n}\n"})()
    name = _stash_prefallback_snapshot(j, "src/a.cpp", unit.original_worktree_text,
                                       [(unit, cand)])
    assert name.startswith("pre-side-fallback-src__a.cpp.") and name.endswith(".txt")
    # the stashed payload is exactly the composed buffer the fallback
    # supersedes (the splice of the accepted candidates). RR43-05's
    # review fix hands write_artifact BYTES (surrogateescape
    # round-trips hostile text; the str path strict-encodes inside
    # write_artifact and died for exactly that class) — the pin decodes
    # back and compares.
    _payload = j.stored[name]
    assert isinstance(_payload, bytes)
    assert _payload.decode("utf-8", "surrogateescape") == _resolved_buffer(
        unit.original_worktree_text, [(unit, cand)])
    # and the fallback seat actually calls it before superseding: the
    # AST of the branch (the RR42-20 pattern — a dropped call stays
    # dropped in a comment mention)
    src = inspect.getsource(Orchestrator)
    tree = ast.parse(src)
    calls = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call)
             and getattr(n.func, "id", "") == "_stash_prefallback_snapshot"]
    assert calls, "the side-fallback seat must stash the composed buffer"
    emit = [n for n in ast.walk(tree)
            if isinstance(n, ast.Call)
            and getattr(n.func, "attr", "") == "emit"]
    # the stash call precedes the repair_side_fallback emit that carries it
    fb_emits = [e for e in emit
                if any(getattr(a, "value", None) == "repair_side_fallback"
                       for a in getattr(e, "args", []))]
    assert fb_emits and all(c.lineno < e.lineno
                            for c in calls for e in fb_emits)
