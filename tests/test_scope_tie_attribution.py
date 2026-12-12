"""A compiler diagnostic is located where the offending token is written: for
a macro that is the macro's definition, for a template its body — a header
the resolution never touched — while the code that failed is the resolved
file's own. The compiler says whose code it is compiling in the context lines
around the diagnostic: the scope line above it (``src/store.c: In function
'load':``) and the instantiation lines (``src/store.cc:4:19:   required from
here``). The build gate read the location alone and excused such an error as
a sibling's, so a buffer that did not compile passed the whole-file gate.

php-history-0028: an arity repair's first answer passed a pointer where a
macro dereferences a value. The error sat in a header's macro body under the
resolved file's own function, the gate recorded a pass, the repair landed on
it, and the tree's build failed on that line a second later.
"""
from __future__ import annotations

from types import SimpleNamespace as NS

PATH = "src/store.c"
HDR_ERR = "lib/defs.h:7:38: error: 'struct item' has no member named 'count'"


def _group(repo: str, err: str, scope: str = "src/store.c: In function 'load'",
           above: str = "", also: str = "") -> str:
    """One scope's compiler output as the gate reads it: the scope line, any
    earlier lines of the same scope, the error and its notes and caret lines,
    a further error of the same scope (``also``), make's driver line."""
    at = f"{repo}/" if repo else ""
    return (
        f"{above}"
        f"{at}{scope}:\n"
        f"{at}{err}\n"
        "    7 | #define COUNT_OF(p)   (p)->count\n"
        "      |                          ^~~~~~\n"
        f"{at}lib/defs.h:8:26: note: in expansion of macro 'COUNT_OF'\n"
        "    8 | #define TOTAL_OF(p)   COUNT_OF(p)\n"
        "      |                          ^~~~~~~~~\n"
        f"{at}src/store.c:12:21: note: in expansion of macro 'TOTAL_OF'\n"
        "   12 |     return TOTAL_OF(it);\n"
        "      |            ^~~~~~~~~~~~\n"
        f"{also}"
        "make: *** [Makefile:4: store.o] Error 1\n")


def test_the_scope_line_ties_a_header_diagnostic_to_the_conflict_file(tmp_path):
    """The location rule alone calls the error a sibling's (the header is a
    file the resolution never touched). Under the resolved file's scope it is
    the resolved file's own: the first error of the scope, and a later one
    printed after the notes of the first, in any spelling of the scope's file."""
    from capybase.verification import _cc_attribution
    err = f"{tmp_path}/{HDR_ERR}"
    assert _cc_attribution(err, PATH) == "sibling"
    assert _cc_attribution(
        err, PATH, build_output=_group(tmp_path, HDR_ERR)) == "conflict"
    assert _cc_attribution(
        HDR_ERR, PATH, build_output=_group("", HDR_ERR)) == "conflict"
    # a build run from a subdirectory prints the scope's file ../-relative;
    # a UTF-8 locale quotes the function name with smart quotes
    assert _cc_attribution(
        HDR_ERR, PATH, build_output=_group("", HDR_ERR,
                                           scope="../src/store.c: In function 'load'")
    ) == "conflict"
    assert _cc_attribution(
        HDR_ERR, PATH, build_output=_group(
            "", HDR_ERR, scope="store.c: In function 'load'")) == "conflict"
    assert _cc_attribution(
        HDR_ERR, PATH, build_output=_group(
            "", HDR_ERR, scope="src/store.c: In function \u2018load\u2019")
    ) == "conflict"

    # the scope printed once; the second error follows the first one's notes
    second = "lib/defs.h:4:19: error: 'struct item' has no member named 'size'"
    assert _cc_attribution(
        second, PATH, build_output=_group("", HDR_ERR, also=second + "\n")
    ) == "conflict"


def test_what_the_context_does_not_tie_stays_a_sibling(tmp_path):
    """The context is read, not assumed: a header's own code failing under
    its include chain, the same macro failing in a sibling's function, and a
    template an unrelated file asked for are not the resolved file's."""
    from capybase.verification import _cc_attribution
    own_code = (
        "In file included from lib/inner.h:2,\n"
        "                 from src/store.c:3:\n"
        "lib/inner.h:9:4: error: expected ';' before 'return'\n")
    assert _cc_attribution(
        "lib/inner.h:9:4: error: expected ';' before 'return'", PATH,
        build_output=own_code) == "sibling"
    # the chain may sit above the resolved file's scope: the scope is nearer
    assert _cc_attribution(
        HDR_ERR, PATH, build_output="In file included from src/store.c:1:\n"
        + _group("", HDR_ERR)) == "conflict"
    assert _cc_attribution(
        HDR_ERR, PATH, build_output=_group(
            "", HDR_ERR, scope="src/tool.c: In function 'main'")) == "sibling"
    assert _cc_attribution(
        HDR_ERR, PATH, build_output=_group(
            "", HDR_ERR, scope="lib/defs.h: In function 'wrap'")) == "sibling"

    # C++: the scope names the template's home; the instantiation is the
    # resolved file's ("required from" its line)
    def _tmpl(required_from: str) -> str:
        return (
            "In file included from src/store.cc:1:\n"
            "lib/box.h:4:36: In instantiation of 'int Box<T>::get() const "
            "[with T = int*]':\n"
            f"{required_from}\n"
            "    4 |     return box.get();\n"
            "      |                ~~~~^~~\n"
            "lib/box.h:4:44: error: invalid operands of types 'int* const' "
            "and 'int' to binary 'operator*'\n")
    tmpl_err = ("lib/box.h:4:44: error: invalid operands of types 'int* const' "
                "and 'int' to binary 'operator*'")
    assert _cc_attribution(
        tmpl_err, "src/store.cc",
        build_output=_tmpl("src/store.cc:4:21:   required from here")
    ) == "conflict"
    assert _cc_attribution(
        tmpl_err, "src/store.cc",
        build_output=_tmpl("src/tool.cc:8:10:   required from here")
    ) == "sibling"

    # a sibling translation unit's own top-level error is printed with no
    # context of its own, straight after the resolved file's scope: the
    # context tie is for diagnostics located in a header
    top_level = (
        "src/store.c: In function 'load':\n"
        "lib/defs.h:7:38: warning: unused variable 'it' [-Wunused-variable]\n"
        "src/tool.c:5:9: error: 'oops' undeclared here (not in a function)\n")
    assert _cc_attribution(
        "src/tool.c:5:9: error: 'oops' undeclared here (not in a function)",
        PATH, build_output=top_level) == "sibling"


def _engine(events) -> NS:
    from capybase.config import ValidationConfig
    from capybase.verification import BuildStateTracker, VerificationEngine
    eng = VerificationEngine.default(ValidationConfig())
    eng.config.cc_build_command = "make -j1"
    eng.config.require_syntax_if_supported = True
    eng.build_state = BuildStateTracker(
        event_sink=lambda e, p: events.append((e, p)))
    return eng


def test_the_whole_file_gate_fails_on_it(tmp_path, monkeypatch):
    """The gate judged the build a sibling's failure and passed the buffer
    (its probe read pass). The error is the resolved file's: a hard failure
    from the build, carrying the header's diagnostic."""
    import capybase.verification as V
    events: list = []
    eng = _engine(events)
    monkeypatch.setattr(V, "_run_shell_tree", lambda cmd, **kw: NS(
        returncode=1, stderr=_group("", HDR_ERR), stdout=""))
    monkeypatch.setattr(V, "_compile_ccs", lambda whole, **kw: (True, "ok"))

    r = eng.verify_file(
        "src/store.c", "c", "int load(void) { return 0; }\n", [],
        repo_root=tmp_path, whole_text="int load(void) { return 0; }\n")
    assert not r.passed
    builds = [f for f in r.hard_failures
              if (f.detail or {}).get("source") == "whole_file_build"]
    assert builds and builds[0].message == HDR_ERR, [
        f.message for f in r.hard_failures]
    probes = [p for e, p in events if e == "build_probe"]
    assert probes and probes[-1]["outcome"] == "fail"


def test_the_runner_keeps_the_line_for_the_merge(tmp_path):
    """The pre-continue gate classifies through the same rule: the line is
    merge-relevant, not environmental."""
    from capybase.test_execution import _classify_build_error_lines
    err = f"{tmp_path}/{HDR_ERR}"
    assert _classify_build_error_lines(
        [err], PATH, _group(tmp_path, HDR_ERR), repo_root=tmp_path
    ) == ([err], 0)


def test_the_arity_rung_re_asks_when_the_build_fails_in_a_macro_body(
        tmp_path, monkeypatch):
    """The course of the stop, in synthetic code. The first answer fails the
    build inside a header's macro, under the resolved file's own function:
    the gate declines it and the rung spends its compiler-feedback re-ask
    on a second answer, which compiles."""
    import capybase.verification as V
    from capybase.arity_repair import APPLIED, try_arity_repair
    from tests.test_arity_repair import (
        BUFFER, FAILURES, _Engine, _events, _orch, _reply, _unit)
    rung_path = "ext/f.c"
    first = _reply("const struct prop *p = resolve_prop(ref->prop, ref->name,\n"
                   "\t\t\tce, HANDLE_OF(object));")
    second = _reply("const struct prop *p = resolve_prop(ref->prop, ref->name,\n"
                    "\t\t\tce, Z_OBJ_P(object));")
    engine = _Engine([first, second])
    orch = _orch(tmp_path, engine)
    events: list = []
    orch.verification = _engine(events)
    macro_err = "inc/access.h:9:31: error: 'struct handle' has no member named 'ptr'"
    builds = iter([
        NS(returncode=1, stdout="", stderr=(
            f"{tmp_path}/{rung_path}: In function 'second':\n"
            f"{tmp_path}/{macro_err}\n"
            "    9 | #define HANDLE_OF(o)   (o)->ptr\n"
            "      |                         ^~~\n"
            f"{tmp_path}/{rung_path}:30:17: note: in expansion of macro 'HANDLE_OF'\n"
            f"make: *** [Makefile:4: f.o] Error 1\n")),
        NS(returncode=0, stdout="", stderr=""),
    ])
    monkeypatch.setattr(V, "_run_shell_tree", lambda cmd, **kw: next(builds))
    monkeypatch.setattr(V, "_compile_ccs", lambda whole, **kw: (True, "ok"))

    out = try_arity_repair(orch, rung_path, "c", "int x;\n", [_unit()], [],
                           BUFFER, NS(hard_failures=FAILURES), [])
    assert out is not None
    (landed, merged) = out
    assert "HANDLE_OF(object)" not in merged and "Z_OBJ_P(object)" in merged
    assert len(engine.asks) == 2
    assert "has no member named 'ptr'" in engine.asks[1]
    ev, = _events(orch, APPLIED)
    assert ev["asks"] == 2 and ev["retried"] is True
    # the caller writes and stages the landing
    assert (tmp_path / rung_path).read_text() == BUFFER
