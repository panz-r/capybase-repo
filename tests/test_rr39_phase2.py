"""Round 39 (REVIEW-REPORT-27) Phase 2 — the acceptance-integrity set
(RR39-04/05/22), per §6.3's roadmap phase 2.

RR39-04: the compile_commands "None" hole — an include-resolution
failure returned None ("check mis-ran"), which UNFENCED the standalone
gcc arm whose out-of-context tolerance list excuses the identical
"fatal error: ...: No such file" class wholesale: a candidate that
typoed local.h → lokal.h shipped passed: True / syntax_passed: True
while the pre-merge text carried the header the flags resolve fine.

RR39-05: the single-flight registry's owner published OUTSIDE any
finally — an owner death between acquire and publish (fd-pressure
OSError, the handled vanish) left the entry unpublished and every
waiter hung FOREVER on Event.wait(None) (wait_s=None: the anomaly
path is a hang, not the docstring's "fails open to ownership"); the
tracker is engine-scoped, so the poison persists session-long.

RR39-22: _syntax_only_fallback's compiler-vanish arm returned
(True, ...) — the abstain arm stamped syntax_passed=True for an
oracle that never ran (the resolve-failure twin returns False; s27-72
retrofitted the standalone's vanish leg only).
"""

from __future__ import annotations

import json
import shutil

import pytest
import threading
from types import SimpleNamespace

from capybase.verification import (
    BuildStateTracker,
    ValidationConfig,
    VerificationEngine,
    _match_build_infra_signature,
)

from tests.conftest import git  # noqa: F401 — repo fixture plumbing


# The founding infra class, verbatim (test_gate_honesty_s30's fixture):
# an owner death must still publish, and the abstention must still
# abstain — the vanish arm's UNKNOWN contract changes neither.
_LIBTOOL_DEATH = (
    "libtool: Version mismatch error.  This is libtool 2.5.4, but the\n"
    "definition of this LT_INIT comes from an older release of libtool.\n"
    "You should recreate aclocal.m4 with members from this release.\n"
    "make: *** [Makefile:512] ext/standard/url.lo] Error 1\n"
)


def _engine() -> VerificationEngine:
    eng = VerificationEngine.default(ValidationConfig())
    eng.config.require_syntax_if_supported = True
    return eng


# ---------------------------------------------------------------------------
# RR39-04 — the compile_commands None hole
# ---------------------------------------------------------------------------

@pytest.mark.skipif(shutil.which("cc") is None,
            reason="the candidate-introduced include leg drives the real cc")
def test_rr39_04_candidate_typo_include_does_not_launder(tmp_path):
    """A repo with build/compile_commands.json and no cc_build_command:
    the merge typoed local.h → lokal.h. The adapted-command failure
    must be a REAL verdict (the include's name is absent from the
    pre-merge text) — the None hole must not hand the failure to the
    standalone arm's wholesale missing-header tolerance. Pre-fix:
    passed: True, syntax_passed: True, zero hard failures."""
    eng = _engine()
    (tmp_path / "build").mkdir()
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "local.h").write_text("int helper(void);\n")
    (tmp_path / "src" / "main.c").write_text(
        '#include "local.h"\n'
        "int main(void) { return helper(); }\n")
    (tmp_path / "build" / "compile_commands.json").write_text(json.dumps([{
        "file": "src/main.c",
        "command": "cc -I. -fsyntax-only src/main.c",
        "directory": str(tmp_path),
    }]))
    original = (
        "<<<<<<< HEAD\n"
        '#include "local.h"\n'
        "=======\n"
        '#include "local.h"\n'
        ">>>>>>> side\n"
        "int main(void) { return helper(); }\n")
    whole = (
        '#include "lokal.h"\n'
        "int main(void) { return helper(); }\n")
    r = eng.verify_file("src/main.c", "c", original, [],
                        repo_root=str(tmp_path), whole_text=whole)
    assert not r.passed, (
        "the candidate-introduced broken include must fail the gate "
        "(pre-fix: laundered to passed: True via the None hole + the "
        "standalone arm's missing-header tolerance)")
    assert any("lokal.h" in f.message for f in r.hard_failures), (
        "the hard failure names the merge's own missing header")
    # The flag-mismatch contrast at the same seat: a missing header the
    # PRE-MERGE text carries is a genuine mis-run (None), never a
    # fabricated verdict.
    from capybase.verification import _try_compile_commands
    mismatch = '#include "generated_by_build.h"\nint main(void){return 0;}\n'
    assert _try_compile_commands(
        str(tmp_path), "src/main.c", mismatch, "c",
        original_text=mismatch) is None


def test_rr39_04_flag_mismatch_still_misrun_none(tmp_path):
    """Control (green both sides): when the missing header IS in the
    pre-merge text (the flag-mismatch class — either side's body
    carries the include line), the hole keeps today's behavior: None
    (check mis-ran), never a fabricated verdict."""
    from capybase.verification import _try_compile_commands
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "compile_commands.json").write_text(json.dumps([{
        "file": "src/main.c",
        "command": "cc -fsyntax-only src/main.c",
        "directory": str(tmp_path),
    }]))
    text = '#include "generated_by_build.h"\nint main(void) { return 0; }\n'
    assert _try_compile_commands(
        str(tmp_path), "src/main.c", text, "c") is None


# ---------------------------------------------------------------------------
# RR39-05 — the single-flight publish on every owner exit path
# ---------------------------------------------------------------------------

def test_rr39_05_owner_death_publishes_and_wakes_the_waiter(tmp_path):
    """Two threads, one share key: the owner dies between acquire and
    publish (fd-pressure OSError from the build) and its thread PARKS
    (still alive — thread idents are recycled after join, and a
    recycled ident slips the same-thread-reentry guard; the hang lives
    exactly while the owner's ident is live). The finally must publish
    a failed state and the waiter must wake; the registry must hold no
    leaked entry. Pre-fix: the waiter hangs forever on
    Event.wait(None) (the join times out) and the entry leaks."""
    eng = _engine()
    eng.config.cc_build_command = "make -j4"
    eng.build_state = BuildStateTracker(event_sink=lambda e, p: None)
    (tmp_path / "main.c").write_text("int main(void) { return 0; }\n")
    _code = "int main(void) { return 0; }\n"

    import capybase.verification as V

    raised = threading.Event()
    unpark = threading.Event()
    results: dict[str, object] = {}
    orig_run = V._run_shell_tree

    def _owner_dies(cmd, **kw):
        if threading.current_thread().name == "owner":
            raise OSError(24, "Too many open files (fd pressure)")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    V._run_shell_tree = _owner_dies
    try:
        def _run_owner():
            try:
                eng.verify_file(
                    "main.c", "c", _code, [],
                    repo_root=str(tmp_path), whole_text=_code)
            except BaseException as exc:  # the owner death escapes
                results["owner_exc"] = exc
                raised.set()
                unpark.wait(30)  # hold the thread (and its ident) live

        def _run_waiter():
            results["waiter"] = eng.verify_file(
                "main.c", "c", _code, [],
                repo_root=str(tmp_path), whole_text=_code)

        t_owner = threading.Thread(
            target=_run_owner, name="owner", daemon=True)
        t_owner.start()
        assert raised.wait(30), (
            "fixture contract: the owner died between acquire and publish")
        t_waiter = threading.Thread(
            target=_run_waiter, name="waiter", daemon=True)
        t_waiter.start()
        t_waiter.join(15)
        unpark.set()
        t_owner.join(30)
        assert isinstance(results.get("owner_exc"), OSError), (
            "fixture contract: the owner death escaped verify_file")
        assert not t_waiter.is_alive(), (
            "the waiter must wake (pre-fix: hung forever on "
            "Event.wait(None) — the poisoned entry never published)")
        assert results.get("waiter") is not None
        assert not eng.build_state._inflight, (
            "the registry entry must be released (pre-fix: leaked)")
    finally:
        V._run_shell_tree = orig_run
        raised.set()
        unpark.set()


# ---------------------------------------------------------------------------
# RR39-22 — the fallback vanish arm's UNKNOWN contract
# ---------------------------------------------------------------------------

def test_rr39_22_abstain_vanish_is_unknown_not_pass(monkeypatch, tmp_path):
    """The infra-abstention arm's fallback compiler VANISHED between
    resolve and run: the verdict is UNKNOWN — no syntax_passed stamp,
    syntax_outcome=unknown — never a pass for an oracle that never
    ran. Pre-fix: syntax_passed=True from the bare-True vanish arm."""
    import capybase.verification as V

    eng = _engine()
    eng.config.cc_build_command = "make -j4"
    events: list = []
    eng.build_state = BuildStateTracker(
        event_sink=lambda e, p: events.append((e, p)))
    monkeypatch.setattr(V, "_run_shell_tree", lambda cmd, **kw: SimpleNamespace(
        returncode=1, stderr=_LIBTOOL_DEATH, stdout=""))

    def _vanish(whole, **kw):
        raise FileNotFoundError("cc vanished between resolve and run")

    monkeypatch.setattr(V, "_compile_ccs", _vanish)
    _code = "int main(void) { return 0; }\n"
    r = eng.verify_file(
        "main.c", "c", _code, [], repo_root=str(tmp_path), whole_text=_code)
    assert r.passed, "machinery death must never reject the merge"
    assert "syntax_passed" not in r.features, (
        "UNKNOWN is not pass (pre-fix: syntax_passed=True for an "
        "oracle that never ran)")
    assert r.features.get("syntax_outcome") == "unknown"


def test_rr39_22_abstain_with_clean_parse_is_unknown_too(monkeypatch, tmp_path):
    """The control beside the vanish arm: when the compiler DOES run and
    the single-file parse is clean, the abstention still records no
    verdict. A clean parse says one file parses alone under no project
    flags; it is not the answer to whether the file builds here, and the
    build that would answer it died. (It used to be stamped as the
    honest pass.)"""
    import capybase.verification as V

    eng = _engine()
    eng.config.cc_build_command = "make -j4"
    eng.build_state = BuildStateTracker(event_sink=lambda e, p: None)
    monkeypatch.setattr(V, "_run_shell_tree", lambda cmd, **kw: SimpleNamespace(
        returncode=1, stderr=_LIBTOOL_DEATH, stdout=""))
    monkeypatch.setattr(V, "_compile_ccs", lambda whole, **kw: (True, "ok"))
    _code = "int main(void) { return 0; }\n"
    r = eng.verify_file(
        "main.c", "c", _code, [], repo_root=str(tmp_path), whole_text=_code)
    assert r.passed
    assert "syntax_passed" not in r.features
    assert r.features.get("syntax_outcome") == "unknown"
