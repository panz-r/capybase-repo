"""A build command is judged by its exit code.

A tree whose build system is not there is a misconfigured project: its
build command fails, no resolution passes, and the build's own words are
the verdict. The whole-file gate used to recognise that shape in the
output and record the build as unavailable while stamping a pass; the
orchestrator's raw build excused the same shape, and a missing make rule,
the same way. Nothing detects it now.

What stays is not a detection: a per-file target is a narrowing of the
configured build command, and when the tree has no rule for that target
the narrowing does not reach the file — the configured command decides,
by its exit code.
"""

from __future__ import annotations

import shlex

from capybase.config import Config
from capybase.orchestrator import Orchestrator
from capybase.verification import ValidationConfig, VerificationEngine


def _failing_build(words: str) -> str:
    """A build command that prints ``words`` on stderr and exits 2."""
    return "sh -c " + shlex.quote(f"printf %s {shlex.quote(words)} >&2; exit 2")


_NO_BUILD_SYSTEM = (
    "make: *** No targets specified and no makefile found.  Stop.",
    "CMake Error: Could not find CMAKE_ROOT !!!",
    "Error: not a CMake build directory (missing CMakeCache.txt)",
)

_SRC = "int main(void) { return 0; }\n"


def test_a_build_with_no_build_system_fails_the_file(tmp_path):
    """The whole-file gate: the build command failed, so the file fails
    with the build's own line — not an unavailable check, not a pass."""
    for words in _NO_BUILD_SYSTEM:
        eng = VerificationEngine.default(ValidationConfig(
            cc_build_command=_failing_build(words),
            enable_syntax_preflight=False))
        r = eng.verify_file(
            "src/main.c", "c", _SRC, [], repo_root=str(tmp_path), whole_text=_SRC)
        assert not r.passed, (words, r.features)
        assert "build_unavailable" not in r.features, (words, r.features)
        failures = [f for f in r.hard_failures if f.validator == "syntax"]
        assert len(failures) == 1, (words, [f.message for f in r.hard_failures])
        assert words in failures[0].message, failures[0].message
        assert failures[0].detail["source"] == "whole_file_build"
        assert r.features["syntax_passed"] is False


def _orch(repo, *, pre_continue: str = "true", template: str = "") -> Orchestrator:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.pre_continue = pre_continue
    cfg.validation.cc_build_target_template = template
    return Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)


def test_a_raw_build_is_read_by_its_exit_code(repo):
    """The orchestrator's raw build: a non-zero exit is a failure. The
    output used to be excused when it looked like a missing build system
    or a missing make rule."""
    orch = _orch(repo)
    for words in _NO_BUILD_SYSTEM + (
            "make: *** No rule to make target 'other.lo'.  Stop.",):
        ok, output = orch._run_raw_test(_failing_build(words))
        assert ok is False, words
        assert words in output


#: A per-file target that always reports no rule for its target.
_NO_RULE = "sh -c " + shlex.quote(
    "printf 'make: *** No rule to make target {stem}.lo' >&2; exit 2")


def test_a_per_file_target_with_no_rule_takes_the_full_builds_verdict(repo):
    """When the tree has no rule for the per-file target, the configured
    build command runs in its place and its exit code is the verdict. The
    narrowed failure used to be read as an unavailable check — a pass."""
    narrowed = _orch(repo, template=_NO_RULE)._resolve_per_file_build("src/main.c")
    assert "main.lo" in narrowed
    # the full build passes
    orch = _orch(repo, pre_continue="sh -c 'echo FULL RAN'", template=_NO_RULE)
    assert orch._run_raw_test(narrowed) == (True, "FULL RAN\n")
    # the full build fails: its failure is the verdict, with its own words
    orch = _orch(
        repo, pre_continue=_failing_build("sibling.c:9:1: error: boom"),
        template=_NO_RULE)
    ok, output = orch._run_raw_test(narrowed)
    assert ok is False and output == "sibling.c:9:1: error: boom"


def test_a_per_file_target_with_no_rule_and_no_full_build_fails(repo):
    """No build command stands behind the narrowing: the narrowed
    failure is the verdict."""
    orch = _orch(repo, pre_continue="true", template=_NO_RULE)
    ok, output = orch._run_raw_test(orch._resolve_per_file_build("src/main.c"))
    assert ok is False and "No rule to make target" in output


def test_a_real_failure_of_the_narrowed_build_is_the_verdict(repo):
    """A per-file build that fails on the file itself is that file's
    failure; the full build does not run in its place."""
    narrowing = "sh -c " + shlex.quote(
        "printf 'main.c:4:1: error: boom\\n' >&2; exit 2")
    orch = _orch(repo, pre_continue="sh -c 'echo FULL RAN'", template=narrowing)
    ok, output = orch._run_raw_test(orch._resolve_per_file_build("src/main.c"))
    assert ok is False and output == "main.c:4:1: error: boom\n"


def test_a_header_is_never_narrowed_to_a_build_target(repo):
    """A header is not compiled to an object, so the per-file target does
    not reach it — the whole-file gate's own rule, now at every seat."""
    orch = _orch(repo, template="sh -c 'echo {stem}'")
    assert orch._resolve_per_file_build("src/main.c") == "sh -c 'echo main'"
    assert orch._resolve_per_file_build("include/api.h") == ""
    assert orch._resolve_per_file_build("include/api.hpp") == ""


def test_a_template_that_does_not_format_narrows_no_file(repo, monkeypatch):
    """The per-file build template is filled with the file's stem. A
    template that cannot be — a placeholder the stem never fills, a
    positional one, a brace left open — gave three answers at three
    seats: the whole-file gate fell back to the full command on two of
    the shapes and raised on the third, the rebase preflight counted any
    non-empty template as coverage, and the per-file resolver raised on
    all three. One derivation answers for all: no template stands for
    the file, the full command decides, and nothing raises."""
    from types import SimpleNamespace

    import capybase.verification as V

    for template in ("make {target}.o", "make {}.o", "make {stem"):
        orch = _orch(repo, template=template)
        assert orch._resolve_per_file_build("src/main.c") == "", template
        run: list = []

        def _record(cmd, **kw):
            run.append(cmd)
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        monkeypatch.setattr(V, "_run_shell_tree", _record)
        vcfg = ValidationConfig(cc_build_command="make all",
                                enable_syntax_preflight=False)
        # the bridge sets the template on the validation config
        vcfg.cc_build_target_template = template
        eng = VerificationEngine.default(vcfg)
        eng.verify_file("src/main.c", "c", _SRC, [], repo_root=str(repo),
                        whole_text=_SRC)
        assert run and run[0] == "make all", (template, run)
    # the stem template still narrows a source and never a header
    orch = _orch(repo, template="make {stem}.o")
    assert orch._resolve_per_file_build("src/main.c") == "make main.o"
    assert orch._resolve_per_file_build("include/api.h") == ""
