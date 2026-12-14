"""S30-4 — the gate-honesty fixes.

S30-4a (infra-signature abstention at the whole-file gate): a build
whose failure is the MACHINERY — php-src's six s29 ESCALATEs were an
era-pinned in-tree libtool (build/ltmain.sh 1.5.26) under a 2026 host
autotools stack — carries no evidence about the merge. The gate
abstains (falls to the standalone parse), journals gate-infra with the
VERBATIM reason, and never manufactures a merge-attributed escalation.
A real compile error in the conflict file still attributes normally,
and a parse failure under an abstention still hard-fails (a genuine
parse error is merge-attributable whatever the machinery did).

S30-4b (the pre-continue build becomes a recorded site): the
orchestrator journals ``pre_continue_build`` (outcome / duration /
attributed files) for build-shaped gates, the harness lifts it into the
harness_builds census alongside the gate-infra abstention signatures,
and the autotools prepare string surfaces its per-part rcs
(autoreconf_rc=/configure_rc=) onto stderr where the prepare
diagnostics can finally see them — with exit semantics preserved for
both consumers (standalone harness run: rc IS configure's rc;
``&& make`` composition in corpus/checks.py: make stays gated on
configure exactly as before).
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from capybase.config import Config
from capybase.orchestrator import Orchestrator, StepResult
from capybase.verification import (
    BuildStateTracker,
    ValidationConfig,
    VerificationEngine,
    _match_build_infra_signature,
)

from tests.conftest import git


# ---------------------------------------------------------------------------
# S30-4a — the signature matcher
# ---------------------------------------------------------------------------

#: The founding class, verbatim from the s29 post-mortem: an era-pinned
#: in-tree libtool (1.5.26) meeting a modern host libtool (2.5.4).
_LIBTOOL_DEATH = (
    "libtool: Version mismatch error.  This is libtool 2.5.4, but the\n"
    "definition of this LT_INIT comes from an older release of libtool.\n"
    "You should recreate aclocal.m4 with members from just this release.\n"
    "make: *** [Makefile:512: ext/standard/url.lo] Error 1\n"
)


def test_libtool_version_mismatch_matches_with_verbatim_evidence():
    sig = _match_build_infra_signature(_LIBTOOL_DEATH, "ext/standard/url.c")
    assert sig is not None
    name, evidence = sig
    assert name == "libtool_version_mismatch"
    # The reason rides VERBATIM — never laundered into a summary.
    assert evidence.startswith(
        "libtool: Version mismatch error.  This is libtool 2.5.4")


def test_machinery_file_conflict_declines_the_abstention():
    """A conflict IN the autotools machinery can itself break the
    machinery — the abstention must decline so attribution runs."""
    for path in ("configure.ac", "Makefile.am", "ltmain.sh",
                 "aclocal.m4", "build/libtool.m4"):
        assert _match_build_infra_signature(_LIBTOOL_DEATH, path) is None


def test_real_compile_failures_do_not_match():
    assert _match_build_infra_signature(
        "main.c:12:5: error: use of undeclared identifier 'x'\n"
        "make: *** [Makefile:8: main.o] Error 1", "main.c") is None
    assert _match_build_infra_signature(
        "collect2: ld returned 1 exit status", "main.c") is None
    assert _match_build_infra_signature("", "main.c") is None


def test_autotools_sibling_signatures():
    cases = {
        "autotools_tool_missing":
            "WARNING: 'aclocal-1.16' is missing on your system.\n",
        "autoreconf_failure":
            "autoreconf: failed with exit status: 1\n",
        "aclocal_failure":
            "aclocal: error: couldn't open directory 'm4': No such file\n",
        "automake_failure":
            "automake: error: no 'Makefile.am' found for 'Makefile.in'\n",
        "ltmain_missing":
            "configure: error: cannot find ltmain.sh\n",
    }
    for expected, out in cases.items():
        got = _match_build_infra_signature(out, "src/main.c")
        assert got is not None and got[0] == expected, (expected, got)


# ---------------------------------------------------------------------------
# S30-4a — the verify_file abstention (fake build, real engine)
# ---------------------------------------------------------------------------

def _engine(events) -> VerificationEngine:
    # these pins exercise the BUILD oracle's honesty (abstention, libtool
    # death, the parse-failure hard fail) — the sequenced preflight would
    # retire the build before it runs on a parse-failed buffer, so the
    # pin says the preflight is off
    eng = VerificationEngine.default(
        ValidationConfig(enable_syntax_preflight=False))
    eng.config.cc_build_command = "make -j4"
    eng.config.require_syntax_if_supported = True
    eng.build_state = BuildStateTracker(
        event_sink=lambda e, p: events.append((e, p)))
    return eng


_CODE = "int main(void) { return 0; }\n"


def test_libtool_death_abstains_and_no_verdict_is_stamped(monkeypatch):
    """The complete-when leg 1: a build dying on the libtool signature
    yields the environmental class — no hard failure, the gate-infra
    event journaled with the verbatim reason, the abstention recorded in
    features, the census probe outcome infra_abstain. The single-file
    parse that runs in the build's place is a syntax check: a clean one
    leaves the outcome unknown."""
    import capybase.verification as V

    events: list = []
    eng = _engine(events)
    monkeypatch.setattr(V, "_run_shell_tree", lambda cmd, **kw: SimpleNamespace(
        returncode=1, stderr=_LIBTOOL_DEATH, stdout=""))
    monkeypatch.setattr(V, "_compile_ccs", lambda whole, **kw: (True, "ok"))

    r = eng.verify_file(
        "main.c", "c", _CODE, [], repo_root=_ISOLATED_REPO, whole_text=_CODE)
    assert r.passed, "machinery death must never reject the merge"
    assert r.features.get("build_infra_abstain") == "libtool_version_mismatch"
    assert "Version mismatch error" in r.features.get(
        "build_infra_evidence", "")
    # The single-file parse ran and was clean — and that is no verdict. It
    # saw one file under no project flags; the build that says whether the
    # file builds here never read a source line. No syntax_passed is
    # stamped (the clean parse used to be recorded as the pass) and the
    # outcome is unknown: the candidate is held for review, not accepted.
    assert "syntax_passed" not in r.features
    assert r.features.get("syntax_outcome") == "unknown"
    infra = [p for e, p in events if e == "gate_infra_abstain"]
    assert infra and infra[0]["signature"] == "libtool_version_mismatch"
    assert infra[0]["site"] == "whole_file_build"
    assert infra[0]["path"] == "main.c"
    assert "Version mismatch error" in infra[0]["evidence"]
    probes = [p for e, p in events if e == "build_probe"]
    assert any(p["outcome"] == "infra_abstain"
               and p.get("kind") == "libtool_version_mismatch"
               for p in probes)
    # S30-240: the timeout degrade no longer exists at all —
    # machinery death is infrastructure evidence, never a cap claim
    assert not hasattr(eng.build_state, "full_build_available")


def test_abstention_with_parse_failure_still_hard_fails(monkeypatch):
    """The abstention is not an amnesty: when the fallback parse ALSO
    fails (and the ORIGINAL does not fail identically — this is a fresh
    merge defect, not the sqlite-0039 pre-existing class), the parse
    error is merge-attributable whatever the machinery did — a hard
    failure citing the parse error, with the abstention still journaled
    alongside."""
    import capybase.verification as V

    events: list = []
    eng = _engine(events)
    monkeypatch.setattr(V, "_run_shell_tree", lambda cmd, **kw: SimpleNamespace(
        returncode=1, stderr=_LIBTOOL_DEATH, stdout=""))
    _broken = "int main(void) { int x = ; }\n"

    def _ccs(whole, **kw):
        # The resolved buffer is parse-broken; the original conflicted
        # text parses clean — the merge introduced the defect.
        if whole.strip() == _broken.strip():
            return False, "main.c:2:1: error: expected '=' before 'x'"
        return True, "ok"

    monkeypatch.setattr(V, "_compile_ccs", _ccs)

    r = eng.verify_file(
        "main.c", "c", _CODE, [], repo_root=_ISOLATED_REPO, whole_text=_broken)
    assert not r.passed
    builds = [f for f in r.hard_failures
              if (f.detail or {}).get("source") == "whole_file_build"]
    assert builds and "expected '='" in builds[0].message
    assert r.features.get("build_infra_abstain") == "libtool_version_mismatch"
    assert any(e == "gate_infra_abstain" for e, _ in events)


def test_real_compile_failure_still_attributes_normally(monkeypatch):
    """The complete-when leg 2: an error IN the conflict file is a real
    defect — hard failure with whole_file_build attribution, no
    abstention event, the probe census reads fail."""
    import capybase.verification as V

    events: list = []
    eng = _engine(events)
    monkeypatch.setattr(V, "_run_shell_tree", lambda cmd, **kw: SimpleNamespace(
        returncode=1,
        stderr=("main.c:3:5: error: use of undeclared identifier 'zzz'\n"
                "make: *** [Makefile:4: main.o] Error 1\n"),
        stdout=""))

    r = eng.verify_file(
        "main.c", "c", _CODE, [], repo_root=_ISOLATED_REPO, whole_text=_CODE)
    assert not r.passed
    builds = [f for f in r.hard_failures
              if (f.detail or {}).get("source") == "whole_file_build"]
    assert builds and "undeclared identifier" in builds[0].message
    assert "build_infra_abstain" not in r.features
    assert not any(e == "gate_infra_abstain" for e, _ in events)
    probes = [p for e, p in events if e == "build_probe"]
    assert any(p["outcome"] == "fail" for p in probes)


# ---------------------------------------------------------------------------
# S30-4b — the pre-continue build as a recorded site (orchestrator)
# ---------------------------------------------------------------------------

def _repo_one_commit(tmp_path: Path, name: str) -> Path:
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "cfg.py").write_text("value = 0\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    return repo


def _build_run(passed: bool, stdout: str = "") -> SimpleNamespace:
    return SimpleNamespace(
        passed=passed, returncode=0 if passed else 2, timed_out=False,
        stdout=stdout, stderr="",
        verdict=SimpleNamespace(
            kind="passed" if passed else "failed",
            summary="ok" if passed else "compile error",
            diagnostics=[], is_transient=False))


def test_pre_continue_build_event_journaled_for_build_gates(tmp_path):
    repo = _repo_one_commit(tmp_path, "s30-4b-build")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "make -j2"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    orch.tests = SimpleNamespace(
        run=lambda cmd, cwd=None: _build_run(
            False, stdout="src/foo.c:12:5: error: use of undeclared "
                          "identifier 'x'\n"))

    result = StepResult(step_index=1)
    result.units_by_path = {"src/foo.c": SimpleNamespace(unit_id="u1")}
    orch._run_tests("pre_continue", result)

    events = orch.journal.read_events()
    pcs = [e.payload for e in events if e.event_type == "pre_continue_build"]
    assert len(pcs) == 1
    assert pcs[0]["label"] == "pre_continue"
    assert pcs[0]["outcome"] == "fail"
    assert pcs[0]["duration_s"] >= 0
    # The attributed FILES (what the next paired comparison joins on)
    assert pcs[0]["attributed_files"] == ["src/foo.c"]
    finished = [e.payload for e in events
                if e.event_type == "tests_finished"]
    assert finished and "duration_s" in finished[0]


def test_non_build_gates_emit_no_pre_continue_census(tmp_path):
    repo = _repo_one_commit(tmp_path, "s30-4b-nonbuild")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "python -m py_compile cfg.py"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    orch.tests = SimpleNamespace(
        run=lambda cmd, cwd=None: _build_run(True))

    result = StepResult(step_index=1)
    orch._run_tests("pre_continue", result)
    kinds = [e.event_type for e in orch.journal.read_events()]
    assert "pre_continue_build" not in kinds


# ---------------------------------------------------------------------------
# S30-4a review — the raw-build classification paths (S30-10b)
# ---------------------------------------------------------------------------

def test_infra_error_line_helper_honors_the_guard():
    from capybase.verification import _is_build_infra_error_line
    line = ("libtool: Version mismatch error.  This is libtool 2.5.4, "
            "but the definition of this LT_INIT comes from libtool 1.5.26")
    assert _is_build_infra_error_line(line, "ext/standard/url.c")
    assert _is_build_infra_error_line(line)  # pathless classifier use
    # The machinery-file guard: a machinery conflict keeps its own
    # failures merge-relevant.
    assert not _is_build_infra_error_line(line, "configure.ac")
    assert not _is_build_infra_error_line(
        "main.c:12:5: error: use of undeclared identifier 'x'", "main.c")


def test_classifier_marks_infra_lines_environmental():
    """The S30-10b fix: _classify_build_error_lines used to drop the
    unparseable libtool line into the CONSERVATIVE MERGE bucket — raw
    build callers then synthesized merge-relevant repair feedback from
    machinery death. It is environmental now."""
    from capybase.orchestrator import _classify_build_error_lines
    lines = [
        "libtool: Version mismatch error.  This is libtool 2.5.4, but the",
        "main.c:12:5: error: use of undeclared identifier 'x'",
    ]
    merge, env = _classify_build_error_lines(lines, "main.c")
    assert merge == ["main.c:12:5: error: use of undeclared identifier 'x'"]
    assert env == 1
    # All-infra output: nothing merge-relevant, all environmental. (A
    # WRAPPED continuation line — libtool's "definition of this LT_INIT
    # comes from…" without its first line — carries no pattern of its
    # own and correctly stays conservative at LINE level; the
    # whole-output matcher catches the signature at the gate, and the
    # raw-build callers' "error"-substring filter drops the continuation
    # before classification anyway.)
    merge2, env2 = _classify_build_error_lines(
        [_LIBTOOL_DEATH.splitlines()[0],
         "autoreconf: failed with exit status: 1"],
        "main.c")
    assert merge2 == [] and env2 == 2
    # The guard still routes a machinery-file conflict's lines to the
    # conservative bucket (attribution must run normally there).
    merge3, env3 = _classify_build_error_lines(
        [_LIBTOOL_DEATH.splitlines()[0]], "configure.ac")
    assert merge3 and env3 == 0


def test_classifier_keeps_a_plain_tag_hard_error_in_the_conflict_file():
    """php-history-0037: the conflict file's own wrong-pointer-type error
    carried gcc's plain ``[-Wincompatible-pointer-types]`` tag. The phase-2
    seat classified it environmental (a "-Werror promotion"), broke with
    accept, and committed a tree the build rejects. The promotion is read
    from the build's own compile line: with no -Werror there, the line is
    merge-relevant; with one, it is environmental."""
    from capybase.orchestrator import _classify_build_error_lines
    ln = ("ext/standard/user_filters.c:191:51: error: passing argument 3 of "
          "'userfilter_assign_stream' from incompatible pointer type "
          "[-Wincompatible-pointer-types]")
    build = ("cc -DZEND_SIGNALS -c ext/standard/user_filters.c -o "
             "ext/standard/user_filters.lo\n" + ln + "\n"
             "make: *** [Makefile:1982: ext/standard/user_filters.lo] Error 1\n")
    merge, env = _classify_build_error_lines([ln], "ext/standard/user_filters.c", build)
    assert merge == [ln] and env == 0
    strict = build.replace("-DZEND_SIGNALS", "-DZEND_SIGNALS -Werror")
    merge2, env2 = _classify_build_error_lines([ln], "ext/standard/user_filters.c", strict)
    assert merge2 == [] and env2 == 1
    # no output handed over: nothing assumed — the line stays merge-relevant
    merge3, env3 = _classify_build_error_lines([ln], "ext/standard/user_filters.c")
    assert merge3 == [ln] and env3 == 0


def test_phase2_error_line_filter_admits_infra_lines():
    """The S30-10b companion fix: phase-2's error-line pre-filter keyed
    on '.c' substrings, which DROPPED the pathless libtool line — the
    classifier never saw it and the block synthesized a file-level
    failure for the repair loop. The filter now admits infra lines so
    they reach the classifier (and the existing environmental-accept
    disposition fires). RR51-05: the pin drives the PRODUCTION
    helper (verification's _phase2_error_lines — the named form of
    the orchestrator seat's admission comprehension), not a local
    byte-identical copy: drift in the seat now trips this pin."""
    from capybase.verification import _phase2_error_lines

    picked = _phase2_error_lines(_LIBTOOL_DEATH, "ext/standard/url.c")
    assert picked == [_LIBTOOL_DEATH.splitlines()[0]]
    # A real compile failure still picks its gcc line (unchanged).
    picked2 = _phase2_error_lines(
        "main.c:12:5: error: use of undeclared identifier 'x'\n"
        "make: *** [Makefile:8: main.o] Error 1\n", "main.c")
    assert picked2 == [
        "main.c:12:5: error: use of undeclared identifier 'x'"]
    # The [:5] cap is part of the admission law (the classifier's
    # input stays bounded).
    picked3 = _phase2_error_lines(
        "\n".join(f"main.c:{i}:5: error: x" for i in range(20)),
        "main.c")
    assert picked3 == [f"main.c:{i}:5: error: x" for i in range(5)]


def test_summary_only_and_oom_build_failures_classify_as_environmental():
    """Summary-only driver lines (make/CMake/ninja Error 1/2) and compiler
    OOM-kill lines carry 'error' with no .c path; _phase2_error_lines must
    admit them when no primary compiler lines exist so
    _classify_build_error_lines marks them environmental instead of
    synthesizing a bare 'build failed' repair loop."""
    from capybase.orchestrator import _classify_build_error_lines
    from capybase.verification import _phase2_error_lines

    for output in (
        "make: *** [Makefile:42: all] Error 2\n",
        "CMake Error at CMakeLists.txt:10: could not find package\n",
        "g++: fatal error: Killed signal terminated program cc1plus\n",
    ):
        picked = _phase2_error_lines(output, "src/foo.c")
        assert picked, f"summary/OOM line must be admitted: {output!r}"
        merge_lines, env_ct = _classify_build_error_lines(picked, "src/foo.c")
        assert merge_lines == []
        assert env_ct == len(picked)



# ---------------------------------------------------------------------------
# S30-4c — the causal gate's infra consult (the S30-10b note)
# ---------------------------------------------------------------------------

def _causal_orch(tmp_path: Path, name: str) -> Orchestrator:
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "cfg.py").write_text("value = 0\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    cfg = Config()
    cfg.model.model = "fake"
    return Orchestrator(cfg, repo=str(repo), resolution_engine=None)


def _gate_run(output: str) -> SimpleNamespace:
    return SimpleNamespace(
        passed=False, returncode=2, timed_out=False,
        stdout=output, stderr="",
        verdict=SimpleNamespace(kind="unknown", summary="rc=2",
                                diagnostics=[], is_transient=False))


def test_causal_outcome_infra_signature_reads_unknown(tmp_path):
    """The S30-10b note, landed: a gate whose output carries an infra
    signature could not run meaningfully — (UNKNOWN, infra), never FAIL
    — and the abstention journals through the SAME gate_infra_abstain
    vocabulary the whole-file gate uses (the census sees both)."""
    orch = _causal_orch(tmp_path, "s30-4c-infra")
    outcome, infra = orch._causal_outcome(
        _gate_run(_LIBTOOL_DEATH), "make -j4",
        merged_paths=["src/main.c"])
    from capybase.causal_validation import ValidatorOutcome
    assert outcome is ValidatorOutcome.UNKNOWN and infra is True
    evs = [e for e in orch.journal.read_events()
           if e.event_type == "gate_infra_abstain"]
    assert evs and evs[0].payload["site"] == "causal_gate"
    assert evs[0].payload["signature"] == "libtool_version_mismatch"
    # A real compile error is still a FAIL with signal.
    outcome2, infra2 = orch._causal_outcome(
        _gate_run("main.c:3:5: error: use of undeclared identifier 'x'\n"),
        "make -j4", merged_paths=["src/main.c"])
    assert outcome2 is ValidatorOutcome.FAIL and infra2 is False


def test_causal_outcome_machinery_merge_keeps_fail(tmp_path):
    """The guard is load-bearing: a MERGED machinery file (configure.ac)
    can itself break the machinery — the consult must DECLINE so the
    differential classifier sees FAIL and the regression stays
    attributable (candidate UNKNOWN-infra vs baseline PASS would
    otherwise read VALIDATION_UNKNOWN and the authority path would
    never arm)."""
    from capybase.causal_validation import ValidatorOutcome
    orch = _causal_orch(tmp_path, "s30-4c-guard")
    outcome, infra = orch._causal_outcome(
        _gate_run(_LIBTOOL_DEATH), "make -j4",
        merged_paths=["configure.ac", "src/main.c"])
    assert outcome is ValidatorOutcome.FAIL and infra is False
    assert not [e for e in orch.journal.read_events()
                if e.event_type == "gate_infra_abstain"]
    # The pristine-baseline call (merged_paths=None) consults ungarded:
    # nothing is merged there, an infra signature is definitionally
    # environment.
    outcome2, infra2 = orch._causal_outcome(
        _gate_run(_LIBTOOL_DEATH), "make -j4")
    assert outcome2 is ValidatorOutcome.UNKNOWN and infra2 is True


def test_causal_outcome_dominance_located_errors_beat_infra(tmp_path):
    """The S30-11b hardening: MIXED output — a located file:line gcc
    error alongside machinery noise — means the gate DID evaluate
    source. The consult must DECLINE so the regression stays FAIL and
    attributable; a pure-signature output (no located diagnostics)
    still abstains. (The parser turns the libtool and make-driver lines
    into PATH-LESS message diagnostics, so "no diagnostics at all"
    would never fire — located-ness is the dominance test.)"""
    from capybase.causal_validation import ValidatorOutcome
    orch = _causal_orch(tmp_path, "s30-11b-dominance")
    mixed = _LIBTOOL_DEATH + \
        "main.c:3:5: error: use of undeclared identifier 'zzz'\n"
    outcome, infra = orch._causal_outcome(
        _gate_run(mixed), "make -j4", merged_paths=["src/main.c"])
    assert outcome is ValidatorOutcome.FAIL and infra is False
    assert not [e for e in orch.journal.read_events()
                if e.event_type == "gate_infra_abstain"]
    # pure machinery death (message-only diagnostics) still abstains
    outcome2, infra2 = orch._causal_outcome(
        _gate_run(_LIBTOOL_DEATH), "make -j4", merged_paths=["src/main.c"])
    assert outcome2 is ValidatorOutcome.UNKNOWN and infra2 is True


# ---------------------------------------------------------------------------
# S30-4b — the harness lift + the autoreconf rc surfacing
# ---------------------------------------------------------------------------

def _load_harness():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_s30",
        Path(__file__).resolve().parent.parent
        / "scripts" / "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_s30"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    return mod


def test_harness_promotion_rule_is_verifications():
    """The live-eval harness asked "is this a -Werror promotion?" with its
    own copy of verification's rule. The two drifted: verification stopped
    excusing a plain ``[-W…]`` tag without a promoting compile line, the
    harness kept a private list — and when that list was renamed the
    harness failed to import at the era probe, and the trial's first case
    died as SETUP_FAILED (php-history-0028, similarity 0.0). The rule is
    delegated now; this pins the harness to verification's answer on the
    shape that separated them."""
    from capybase.verification import _is_cc_werror_warning
    mod = _load_harness()
    hard = ("ext/standard/user_filters.c:191:51: error: passing argument 3 "
            "of 'userfilter_assign_stream' from incompatible pointer type "
            "[-Wincompatible-pointer-types]")
    build = "cc -DZEND_SIGNALS -c ext/standard/user_filters.c\n" + hard
    strict = "cc -Werror -c ext/standard/user_filters.c\n" + hard
    for ln, out in ((hard, build), (hard, strict), (hard, None),
                    ("f.c:1:1: error: x [-Werror=unused-value]", None),
                    ("a.cc:4:1: error: expected } [-Wtemplate-body]", strict)):
        assert mod._is_promotion_tag(ln, out) == _is_cc_werror_warning(ln, out), (ln, out)
    # the 0037 shape itself: a hard error, not a promotion
    assert mod._is_promotion_tag(hard, build) is False
    assert mod._cc_error_keys(build) == [
        "user_filters.c|error: passing argument 3 of 'userfilter_assign_stream' "
        "from incompatible pointer type [-Wincompatible-pointer-types]"]


def test_werror_promotion_reads_only_the_failing_files_own_compile_line():
    """A verbose build echoes every target's compile command, and each
    line's switches are that target's. A -Werror on ANOTHER target's line
    must not promote a category for a file compiled without one (the
    php-history-0037 wrong-accept, open again for every build with
    per-target flags); and a -Wno-error on another target's line must not
    hide a genuine promotion."""
    from capybase.verification import _is_cc_werror_warning as is_promo
    hard = ("ext/standard/user_filters.c:191:51: error: passing argument 3 "
            "of 'userfilter_assign_stream' from incompatible pointer type "
            "[-Wincompatible-pointer-types]")
    own = ("cc -DZEND_SIGNALS -c ext/standard/user_filters.c -o "
           "ext/standard/user_filters.lo")
    # the file's own line carries no -Werror: a real error, alone...
    assert is_promo(hard, own) is False
    # ...and still a real error when another target is built with -Werror
    other = ("gcc -O2 -Werror -c tests/helper.c -o tests/helper.o\n" + own)
    assert is_promo(hard, other) is False
    # a configure probe's line promotes nothing either
    probe = ("configure:1234: checking whether cc accepts -Werror\n"
             "cc -Werror -c conftest.c -o conftest.o\n" + own)
    assert is_promo(hard, probe) is False
    # the mirror: a genuine explicit promotion is not hidden by another
    # target's -Wno-error=CAT
    real = "ext/standard/user_filters.c:191:5: error: unused variable 'x' [-Werror=unused-variable]"
    strict_own = ("cc -Werror=unused-variable -c ext/standard/user_filters.c "
                  "-o ext/standard/user_filters.lo")
    quiet_other = ("cc -Wno-error=unused-variable -c tests/helper.c\n" + strict_own)
    assert is_promo(real, quiet_other) is True
    # a plain tag IS promoted when the file's own line says so
    plain = "ext/standard/user_filters.c:191:5: error: unused variable 'x' [-Wunused-variable]"
    assert is_promo(plain, strict_own) is True
    assert is_promo(plain, other) is False
    # the file is matched across spellings: a libtool line prints a path
    # relative to the tree where the diagnostic prints an absolute one
    lt = ("/bin/bash ./libtool --tag=CC --mode=compile cc -Werror=unused-variable "
          "-c ext/standard/user_filters.c")
    absdiag = ("/w/tree/ext/standard/user_filters.c:191:5: error: unused "
               "variable 'x' [-Wunused-variable]")
    assert is_promo(absdiag, lt) is True
    # no compile line for the file at all: no evidence, nothing promoted
    assert is_promo(plain, "gcc -O2 -Werror -c tests/helper.c") is False
    # a caller holding one target's output and naming no file: unchanged
    assert is_promo(plain, strict_own.replace("ext/standard/user_filters.c", "x.c")) is False
    assert is_promo(plain, strict_own) is True


def test_clangs_combined_werror_tag_is_a_promotion_by_construction():
    """clang lists the flag's components comma-separated: a real promotion
    must not be charged to the merge for lacking gcc's -Werror=cat form."""
    from capybase.verification import _is_cc_werror_warning as is_promo
    clang = "a.cpp:5:9: error: unused variable 'x' [-Werror,-Wunused-variable]"
    assert is_promo(clang, "clang++ -Werror=unused-variable -c a.cpp") is True
    # ...and it is one even with no build output at hand, like gcc's form
    assert is_promo(clang, None) is True
    # a plain clang tag is still NOT evidence on its own
    plain = "a.cpp:5:9: error: unused variable 'x' [-Wunused-variable]"
    assert is_promo(plain, None) is False
    assert is_promo(plain, "clang++ -c a.cpp") is False


def test_a_linker_line_reaches_the_gate_as_merge_relevant():
    """A linker line carries neither the word `error` nor a file:line:col
    location: `/usr/bin/ld: main.o: in function 'main': undefined
    reference to 'helper'`. Phase 2's admission dropped it, the build
    read as a summary-only infrastructure failure and the file was
    ACCEPTED - so a merge that removed a definition while the other side
    kept its call shipped. Admitted, the line is unparseable by location
    and so falls to the merge-relevant bucket: the repair loop runs, and
    the whole-file gate, which holds the pristine sides, decides whether
    a side defines the symbol (merge-attributable) or the tree never had
    it (infrastructure)."""
    from capybase.causal_validation import linker_undefined_symbols
    from capybase.orchestrator import _classify_build_error_lines
    from capybase.verification import _phase2_error_lines

    link = ("/usr/bin/ld: main.o: in function 'main': "
            "undefined reference to 'helper'")
    out = link + "\ncollect2: error: ld returned 1 exit status\nmake[1]: *** [Makefile:42: prog] Error 1\n"
    lines = _phase2_error_lines(out, "src/main.c")
    assert link in lines
    merge, env = _classify_build_error_lines(lines, "src/main.c", out)
    assert merge and any("helper" in m for m in merge)

    # the one wording, across the shapes a linker prints
    assert linker_undefined_symbols("undefined reference to `helper'") == ["helper"]
    assert linker_undefined_symbols("undefined reference to \u2018ns::Foo::bar\u2019") == ["ns::Foo::bar"]
    assert linker_undefined_symbols("/usr/bin/ld: a.o: duplicate symbol 'x_init") == ["x_init"]
    assert linker_undefined_symbols("unresolved symbol: zlib_version") == ["zlib_version"]
    # not a linker diagnostic
    assert linker_undefined_symbols("cc -c main.c") == []
    assert linker_undefined_symbols("main.c:3:1: error: expected ';'") == []

    # a pure link failure is not a summary-only failure any more: the
    # driver line is no longer the only thing admitted
    assert not all(ln.startswith("make") for ln in lines)


def test_lift_session_build_records():
    mod = _load_harness()
    ev = SimpleNamespace  # journal events duck-type to these attrs
    events = [
        ev(event_type="step_started", payload={"step": 1}),
        ev(event_type="pre_continue_build", payload={
            "label": "pre_continue", "outcome": "fail",
            "duration_s": 12.5, "attributed_files": ["src/foo.c"]}),
        ev(event_type="gate_infra_abstain", payload={
            "signature": "libtool_version_mismatch",
            "evidence": "libtool: Version mismatch error...",
            "site": "whole_file_build", "path": "main.c"}),
        ev(event_type="gate_infra_abstain", payload={
            "signature": "libtool_version_mismatch",
            "evidence": "libtool: Version mismatch error...",
            "site": "causal_gate", "cmd": "make -j4"}),
        ev(event_type="gate_infra_abstain", payload={
            "signature": "autoreconf_failure",
            "evidence": "autoreconf: failed with exit status: 1",
            "site": "causal_gate", "path": "main.c"}),
        ev(event_type="pre_continue_build", payload={
            "label": "pre_continue", "outcome": "pass",
            "duration_s": 3.0, "attributed_files": []}),
        ev(event_type="gate_infra_abstain", payload={"signature": None}),
    ]
    rows, sigs = mod._lift_session_build_records(events)
    assert [r["site"] for r in rows] == ["pre_continue_gate"] * 2
    assert rows[0]["outcome"] == "fail" and rows[0]["duration_s"] == 12.5
    assert rows[0]["attributed"] == ["src/foo.c"]
    assert rows[1]["outcome"] == "pass"
    # deduped in journal order: one machinery-dead gate emits candidate
    # + baseline + confirmation abstentions of the SAME signature
    assert sigs == ["libtool_version_mismatch", "autoreconf_failure"]
    assert mod._lift_session_build_records(None) == ([], [])
    assert mod._lift_session_build_records([]) == ([], [])


def _autotools_prepare() -> str:
    from corpus._realworld_build import _c_build_pair
    prepare, build = _c_build_pair(
        has_cmake=False, has_autotools=True, has_configure=False,
        has_makefile=False, dataset="php", default_prepare="")
    assert "autoreconf" in prepare and "make" in build
    return prepare


def test_header_includer_error_is_attributed_not_sibling(tmp_path):
    """When a C/C++ conflict is in a header (e.g. ext/session/php_session.h)
    and a differently-stemmed TU (ext/session/session.c) fails to compile
    because it #includes that header, _cc_attribution and
    _classify_build_error_lines must treat the error as conflict-relevant
    rather than excusing it as sibling_only (php-history-0055)."""
    from capybase.orchestrator import _classify_build_error_lines
    from capybase.verification import (
        _attribute_to_merged_header,
        _cc_attribution,
        _phase2_error_lines,
    )

    ext_sess = tmp_path / "ext" / "session"
    ext_sess.mkdir(parents=True)
    (ext_sess / "php_session.h").write_text("typedef struct { int ok; } ps_g;\n")
    (ext_sess / "session.c").write_text(
        '#include "php_session.h"\nvoid f(ps_g *g) { g->missing = 1; }\n'
    )
    (ext_sess / "helper.h").write_text('#include "php_session.h"\n')
    (ext_sess / "indirect.c").write_text('#include "helper.h"\n')
    other = tmp_path / "ext" / "other"
    other.mkdir(parents=True)
    (other / "unrelated.c").write_text("int x;\n")
    # Local shadowing header: deps/foo/config.h shadows include/config.h.
    inc = tmp_path / "include"
    inc.mkdir()
    (inc / "config.h").write_text("#define A 1\n")
    deps = tmp_path / "deps" / "foo"
    deps.mkdir(parents=True)
    (deps / "config.h").write_text("#define B 1\n")
    (deps / "net.c").write_text('#include "config.h"\n')

    sess_err = (
        f"{ext_sess / 'session.c'}:2:18: error: 'ps_g' has no member named 'missing'"
    )
    assert _cc_attribution(
        sess_err, "ext/session/php_session.h", repo_root=tmp_path
    ) == "conflict"
    merge, env = _classify_build_error_lines(
        [sess_err], "ext/session/php_session.h", sess_err, repo_root=tmp_path
    )
    assert merge == [sess_err] and env == 0
    assert _attribute_to_merged_header(
        sess_err, ["ext/session/php_session.h"], repo_root=tmp_path
    ) == "ext/session/php_session.h"

    # 1-hop local quoted header include also attributes.
    ind_err = "ext/session/indirect.c:5:1: error: undeclared 'missing'"
    assert _cc_attribution(
        ind_err, "ext/session/php_session.h", repo_root=tmp_path
    ) == "conflict"

    # Unrelated TU that does not include the header stays sibling.
    unrel_err = "ext/other/unrelated.c:1:5: error: syntax error"
    assert _cc_attribution(
        unrel_err, "ext/session/php_session.h", repo_root=tmp_path
    ) == "sibling"
    merge_u, env_u = _classify_build_error_lines(
        [unrel_err], "ext/session/php_session.h", unrel_err, repo_root=tmp_path
    )
    assert merge_u == [] and env_u == 1

    # Shadowed local header does not falsely attribute to include/config.h.
    shadow_err = "deps/foo/net.c:2:1: error: bad"
    assert _cc_attribution(
        shadow_err, "include/config.h", repo_root=tmp_path
    ) == "sibling"

    # Compiler include-chain alone (even without files on disk) attributes.
    chain_err = "ext/other/other_hdr.h:10:1: error: unknown type name 'ps_g'"
    chain_out = (
        "In file included from ext/session/php_session.h:40,\n"
        "                 from ext/session/session.c:25:\n"
        + chain_err + "\n"
    )
    assert _cc_attribution(
        chain_err, "ext/session/php_session.h", build_output=chain_out
    ) == "conflict"

    # Header-file error lines themselves pass _phase2_error_lines.
    hdr_err = "ext/session/php_session.h:12:5: error: expected ';'"
    assert _phase2_error_lines(hdr_err + "\n", "ext/session/php_session.h") == [hdr_err]


def _stub_toolchain(repo: Path, autoreconf_rc: int, configure_rc: int):
    """PATH-stubbed autoreconf + an in-repo ./configure, both exiting
    the given rcs — the real string's arithmetic runs unmolested."""
    bin_dir = repo / "_stubbin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "autoreconf").write_text(
        f"#!/bin/sh\nexit {autoreconf_rc}\n")
    (bin_dir / "autoreconf").chmod(0o755)
    conf = repo / "configure"
    conf.write_text(f"#!/bin/sh\nexit {configure_rc}\n")
    conf.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    return env


def test_broken_autoreconf_rc_is_visible_in_prepare_diagnostics(tmp_path):
    """The complete-when leg: a deliberately-broken autoreconf surfaces
    its rc on stderr (where _PREPARE_DIAG's tail reads it), the overall
    rc stays configure's, and the `&&` composition semantics are
    unchanged (make gated on configure, autoreconf failure non-fatal
    there — exactly today's behavior)."""
    prepare = _autotools_prepare()
    env = _stub_toolchain(tmp_path, autoreconf_rc=1, configure_rc=7)

    proc = subprocess.run(
        ["sh", "-c", prepare], cwd=str(tmp_path), env=env,
        capture_output=True, text=True)
    assert proc.returncode == 7  # configure's rc, verbatim
    assert "autoreconf_rc=1" in proc.stderr
    assert "configure_rc=7" in proc.stderr

    # checks.py composes `f"{prepare} && {build}"` — make must stay
    # gated on configure exactly as with the old string.
    proc2 = subprocess.run(
        ["sh", "-c", f"{prepare} && echo MAKE-RAN"], cwd=str(tmp_path),
        env=env, capture_output=True, text=True)
    assert proc2.returncode == 7
    assert "MAKE-RAN" not in proc2.stdout
    assert "autoreconf_rc=1" in proc2.stderr


def test_successful_prepare_reports_zero_rcs_and_runs_make(tmp_path):
    prepare = _autotools_prepare()
    env = _stub_toolchain(tmp_path, autoreconf_rc=0, configure_rc=0)
    proc = subprocess.run(
        ["sh", "-c", f"{prepare} && echo MAKE-RAN"], cwd=str(tmp_path),
        env=env, capture_output=True, text=True)
    assert proc.returncode == 0
    assert "MAKE-RAN" in proc.stdout
    assert "autoreconf_rc=0" in proc.stderr
    assert "configure_rc=0" in proc.stderr


# NEVER pin a bare /tmp repo/cwd: git then creates /tmp/.git and
# pollutes the host's shared tmp ancestry for unrelated tooling.
import tempfile as _tmpfile_mod
_ISOLATED_REPO = _tmpfile_mod.mkdtemp(prefix="capybase-test-")
