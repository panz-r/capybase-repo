"""Pins: the infra-abstain path records what ACTUALLY ran. The
whole-file C build stamps ``syntax_tool`` before running; when the
build machinery dies and the single-file syntax check runs in its
place, that pre-build stamp would read in the journal as a build
verdict. The check is no oracle: its clean parse is no verdict, and
the gate records the outcome as unknown rather than a pass."""

from __future__ import annotations

import tempfile
from types import SimpleNamespace

from capybase.verification import (
    BuildStateTracker,
    ValidationConfig,
    VerificationEngine,
)

# NEVER a bare /tmp repo: git would create /tmp/.git on the host.
_ISOLATED_REPO = tempfile.mkdtemp(prefix="capybase-test-abstain-")

_CODE = "int main(void) { return 0; }\n"

# a synthetic machinery death (the autotools class: the build tooling
# itself is broken — no evidence about any source file)
_MACHINERY_DEATH = (
    "configure: error: cannot find ltmain.sh\n"
    "make: *** [Makefile:4: src/x.lo] Error 1\n")


def _engine(events) -> VerificationEngine:
    eng = VerificationEngine.default(ValidationConfig())
    eng.config.cc_build_command = "make -j4"
    eng.config.require_syntax_if_supported = True
    eng.build_state = BuildStateTracker(
        event_sink=lambda e, p: events.append((e, p)))
    return eng


def test_abstain_stamps_what_ran_and_withholds_a_verdict(monkeypatch):
    """On the abstain path only the single-file syntax check ran, so the
    tool stamp names it — not the build command. A machinery-death build
    whose parse is clean must not journal the build as its oracle, and
    must not stamp the parse's pass as the verdict either: nothing
    decided whether the file builds here."""
    import capybase.verification as V

    events: list = []
    eng = _engine(events)
    monkeypatch.setattr(
        V, "_run_shell_tree", lambda cmd, **kw: SimpleNamespace(
            returncode=1, stderr=_MACHINERY_DEATH, stdout=""))
    monkeypatch.setattr(
        V, "_compile_ccs", lambda whole, **kw: (True, "ok"))

    r = eng.verify_file(
        "main.c", "c", _CODE, [], repo_root=_ISOLATED_REPO,
        whole_text=_CODE)
    assert r.passed, "machinery death must never reject the merge"
    assert r.features.get("build_infra_abstain") == "ltmain_missing"
    assert r.features.get("syntax_tool") == "standalone_gcc"
    assert "syntax_passed" not in r.features
    assert r.features.get("syntax_outcome") == "unknown"


def test_the_abstained_record_names_what_did_not_run(monkeypatch):
    """The record of a failed parse under a build that abstained. It said
    "the check could not run" and then printed the check's own error: the
    single-file parse ran in the build's place and failed, and that
    failure is the file's. The record names the build as what did not
    run and the parse as what ran in its place. (The message is carried
    by a failure only: a parse that did not run fails nothing, so no
    record holds that world's words.)"""
    import capybase.verification as V

    marked = "<<<<<<< A\n=======\n>>>>>>> B\n"
    events: list = []
    eng = _engine(events)
    eng.config.enable_syntax_preflight = False
    monkeypatch.setattr(
        V, "_run_shell_tree", lambda cmd, **kw: SimpleNamespace(
            returncode=1, stderr=_MACHINERY_DEATH, stdout=""))
    monkeypatch.setattr(
        V, "_compile_ccs",
        lambda text, **kw: ((True, "ok") if text == marked
                            else (False, "main.c:1:20: error: expected "
                                  "declaration specifiers")))
    r = eng.verify_file(
        "main.c", "c", marked, [], repo_root=_ISOLATED_REPO, whole_text=_CODE)
    assert not r.passed
    assert r.features.get("build_infra_abstain") == "ltmain_missing"
    failure, = [f for f in r.hard_failures if f.validator == "syntax"]
    assert failure.detail["source"] == "whole_file_build"
    msg = failure.message
    assert msg.startswith(
        "build: infrastructure signature ltmain_missing — gate abstained "
        "(the build did not run")
    assert "ran in its place" in msg
    assert "the check could not run" not in msg
    # the parse's own failure still follows, as the file's
    assert "main.c:1:20: error: expected declaration specifiers" in msg
