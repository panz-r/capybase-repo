"""REVIEW-REPORT-18 Phase 9 pins — the extension-II residuals
(RR30-40..50: the exception-ordering/latch family, the killpg drain,
the probe-restore twin, the duplicate/unreachable baselines, the
causal derivative gate, the CC path normalization, and RR30-43's
witness for the RR30-18 root fix).

Victim pins stash-verified RED pre-fix on the six-file stash
(verification.py, orchestrator.py, jury_pipeline.py,
causal_validation.py, adapters/tests.py); RR30-43 is a witness pin
(its root was fixed by the RR30-18 lexer landing in Phase 5 —
green both sides of THIS round's stash by design, freezing the
law the report re-anchored).
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- 44

def test_rr30_44_noncanonical_conflict_spellings_stay_conflict():
    """RR30-44 (fails pre-fix): _cc_attribution compared Path.parent
    STRINGS — an absolute CMake diagnostic for the conflict file
    (/repo/src/net.c vs src/net.c) read 'sibling' and the caller's
    pre-existing-infrastructure arm set syntax_ok=True, excusing the
    very error the gate exists to catch."""
    from capybase.verification import _cc_attribution
    msg = ("/repo/build/../src/net.c:12:3: error: use of undeclared "
           "identifier 'x'")
    assert _cc_attribution(msg, "src/net.c") == "conflict"
    assert _cc_attribution("./src/net.c:1:1: error: x", "src/net.c") \
        == "conflict"
    assert _cc_attribution("../src/net.c:1:1: error: x", "src/net.c") \
        == "conflict"
    # controls: the RR29-19 victim shape stays sibling; bare names work
    assert _cc_attribution("tools/net.c:1:1: error: x", "src/net.c") \
        == "sibling"
    assert _cc_attribution("net.c:1:1: error: x", "net.c") == "conflict"


# ---------------------------------------------------------------- 40

def test_rr30_40_broken_sink_cannot_skip_the_latch(tmp_path):
    """RR30-40 (fails pre-fix): the enforce-degradation handler opened
    with an unguarded journal.emit — when the original raise CAME from
    a broken sink (ENOSPC/EROFS), the handler's own emit failed
    identically, skipping the latch, the pending-clear and the
    return: the step crashed with the stranded pending intact
    (acceptance-by-omission, the shape RR29-01 exists to kill)."""
    from capybase.jury_enforce import HumanReviewOutcome
    from tests.test_scaffold_floor_m12 import _orch

    orch = _orch(tmp_path, "rr30-40")
    fake = SimpleNamespace(
        succeeded=True, buffer="int main(){return 0;}\n",
        final_plan=SimpleNamespace(actions=[
            SimpleNamespace(operation="rewrite",
                            text="invariant", lineage_id="L1")]))
    orch._run_comment_pass = lambda *a, **k: fake

    def _boom(*a, **k):
        raise RuntimeError("chair fault")
    orch._run_jury = _boom
    orch._pending_jury_degraded = [HumanReviewOutcome(
        route="human_review", claim_id="c1", lineage_id="L1",
        effective_verdict="unknown", reason="pre-fault degrade")]

    def _broken_emit(*a, **k):
        raise OSError(28, "No space left on device")
    orch.journal.emit = _broken_emit
    orch.config.future.jury_mode = "enforce"
    res = orch._reconcile_comments(
        "m.py", "buf", [], "<<<<<<<\na\n=======\nb\n>>>>>>>\n", [],
        "python")
    assert res is None                       # None returned, no raise
    assert "m.py" in orch._jury_blocked_paths   # the latch stood
    assert getattr(orch, "_pending_jury_degraded", []) == []  # cleared


# ---------------------------------------------------------------- 48

def _rr48_evidence(diags, outcome):
    from capybase.causal_validation import ValidationEvidence
    return ValidationEvidence(
        validator="pre_continue", command="cargo build", outcome=outcome,
        diagnostics=tuple(diags), toolchain="rustc-1.8")


def test_rr30_48_derivative_only_failure_on_passing_baseline_regresses():
    """RR30-48 leg a (fails pre-fix): counts and deltas iterate ALL
    diagnostics with no role filter — a candidate whose only parseable
    new evidence was the demoted summary kept cand_counts non-empty,
    bypassed the outcome-first table, and a genuinely broken build
    passed the gate as NO_NEW_REGRESSION."""
    from capybase.causal_validation import (
        ValidationConclusion, ValidatorOutcome, classify_delta,
        parse_build_output,
    )
    ROOTS = ("/repo",)
    diags = parse_build_output(
        "error: could not compile `x` due to 2 previous errors\n",
        driver_tool="cargo", roots=ROOTS)
    assert all(d.role == "derivative" for d in diags)   # precondition
    r = classify_delta(
        _rr48_evidence([], ValidatorOutcome.PASS),
        _rr48_evidence(diags, ValidatorOutcome.FAIL), ROOTS)
    assert r.conclusion is ValidationConclusion.CANDIDATE_REGRESSION
    assert "derivative-role" in r.note


def test_rr30_48_improving_candidate_stays_no_new_regression():
    """RR30-48 control (green both sides): the RR29-03 shape — baseline
    FAIL 2 errors, candidate FAIL 1 — must not become a regression."""
    from capybase.causal_validation import (
        ValidationConclusion, ValidatorOutcome, classify_delta,
        parse_build_output,
    )
    ROOTS = ("/repo",)
    base = parse_build_output(
        "error[E1]: a\nerror[E1]: b\n"
        "error: could not compile `x` due to 2 previous errors\n",
        driver_tool="cargo", roots=ROOTS)
    cand = parse_build_output(
        "error[E1]: a\n"
        "error: could not compile `x` due to 1 previous error\n",
        driver_tool="cargo", roots=ROOTS)
    r = classify_delta(
        _rr48_evidence(base, ValidatorOutcome.FAIL),
        _rr48_evidence(cand, ValidatorOutcome.FAIL), ROOTS)
    assert r.conclusion is ValidationConclusion.NO_NEW_REGRESSION


def test_rr30_48_located_compile_error_stays_root():
    """RR30-48 leg b (fails pre-fix): the prefix match demoted on
    message CONTENT alone — a genuine compile_error! root starting
    with a summary phrase vanished from the repair objective. A span
    restores the root role; a terminal summary (no span) stays
    derivative."""
    from capybase.causal_validation import (
        ROLE_DERIVATIVE, ROLE_ROOT, parse_build_output,
    )
    ROOTS = ("/repo",)
    located = parse_build_output(
        "error: could not compile without the `serde` feature\n"
        " --> src/lib.rs:4:5\n",
        driver_tool="cargo", roots=ROOTS)
    assert [(d.role, d.path) for d in located] \
        == [(ROLE_ROOT, "src/lib.rs")]
    summary = parse_build_output(
        "error: could not compile `x` due to 2 previous errors\n",
        driver_tool="cargo", roots=ROOTS)
    assert all(d.role == ROLE_DERIVATIVE for d in summary)


# ---------------------------------------------------------------- 41

def test_rr30_41_killpg_drain_appends_never_replaces(tmp_path):
    """RR30-41 (fails pre-fix): the killpg leg's first action rebound
    out/err from the DRAINED pipes — capped_communicate got immediate
    EOF and returned ("", ""), so the child's complete failure output
    was discarded and a real failure and a silent hang became
    indistinguishable (RR28-21's append-never-replace law, verbatim,
    at the missed twin)."""
    import subprocess
    from capybase.adapters.tests import TestRunner
    from capybase.git_backend import GitBackend

    _repo = tmp_path / "rr30-41"
    _repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=_repo,
                   check=True)
    (_repo / "k.txt").write_text("x\n")
    subprocess.run(["git", "add", "-A"], cwd=_repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "b"], cwd=_repo, check=True)
    child = tmp_path / "hang.py"
    child.write_text(
        "import sys, time, os\n"
        "sys.stdout.write('2 tests FAILED\\n')\n"
        "sys.stdout.flush()\n"
        "os.close(1); os.close(2)\n"
        "time.sleep(60)\n")
    r = TestRunner(git=GitBackend(str(_repo)), timeout_seconds=2)
    t0 = time.monotonic()
    res = r.run(f"{sys.executable} {child}")
    assert res.timed_out is True
    assert time.monotonic() - t0 < 30            # the gate returns
    assert "2 tests FAILED" in (res.stdout or "")   # the head SURVIVES


# ---------------------------------------------------------------- 42

def test_rr30_42_probe_loop_restores_on_exception():
    """RR30-42 (fails pre-fix): the side-takeover probe loop called
    verify_file with NO try — a raise exited with the last probed side
    on disk while the caller's belt swallowed it, and the end-of-step
    write staged an unaccepted pristine side as the resolution
    (RR29-08's contract, at the twin it missed)."""
    from tests.test_side_takeover_rescue import _PassVer, _args, _orch
    from tests.test_side_takeover_rescue import _SPLICED

    class _RaiseOnSecond(_PassVer):
        def verify_file(self, *a, **k):
            if len(self.calls) >= 1:
                raise RuntimeError("verify_file fault")
            return super().verify_file(*a, **k)

    orch = _orch(_RaiseOnSecond(ok_texts=set()))
    with pytest.raises(RuntimeError):
        orch._try_side_takeover_rescue(*_args(orch))
    # the worktree is restored to the PRE-PROBE text (the recorded
    # worktree text — the fake repo path has no file, so the fallback
    # applies)
    assert orch._writes[-1] == _SPLICED


# ---------------------------------------------------------------- 45

def test_rr30_45_baseline_suppression_counts_occurrences():
    """RR30-45 (fails pre-fix): the baseline key-set suppressed by
    SHAPE — one pre-existing (process, return) pair whitewashed a
    merge-introduced STACKED return in the same function, the check's
    own target, shipping the Frankenstein clean."""
    from capybase.verification import VerificationEngine
    whole = ("def process(x):\n"
             "    out_a = x\n"
             "    return out_a\n"
             "    return out_b\n"
             "    print('legacy debug')\n")
    orig = ("def process(x):\n"
            "    out = x\n"
            "    return out\n"
            "    print('legacy debug')\n")
    hard, feats = [], {}
    VerificationEngine._run_unreachable_code_check(
        None, "m.py", "python", whole, hard, feats, original=orig)
    # exactly the occurrence ABOVE the baseline's count flags
    assert len(hard) == 1 and "line 5" in hard[0].message
    # control: whole identical to the baseline stays clean
    hard2, feats2 = [], {}
    VerificationEngine._run_unreachable_code_check(
        None, "m.py", "python", orig, hard2, feats2, original=orig)
    assert hard2 == []


# ---------------------------------------------------------------- 46+47

def test_rr30_46_tag_typed_functions_are_not_type_definitions():
    """RR30-46 (fails pre-fix): the Allman lookahead counted a
    function whose return type names the tag (struct Config
    *config_new(void)) as a Config definition — a merge adding a
    second factory hard-failed duplicate_definition on valid C."""
    from capybase.verification import _c_rawline_dupes
    factories = ("struct Config *config_new(void)\n{\n    return 0;\n}\n"
                 "struct Config *config_clone(void)\n{\n    return 0;\n}\n")
    assert _c_rawline_dupes(factories) is None
    # control: two genuine definitions still flag
    real = "struct Config { int a; };\nstruct Config { int b; };\n"
    assert _c_rawline_dupes(real) == [("struct", "Config", [1, 2])]


def test_rr30_47_guard_amnesty_is_exclusivity_aware():
    """RR30-47 (fails pre-fix): the amnesty was depth-only — orthogonal
    guards (co-active under dual macros, a genuine redefinition), a
    merge duplicating an already-guarded struct inside its own #ifdef,
    and a depth-0 original plus a guarded copy all sailed."""
    from capybase.verification import _c_rawline_dupes
    orth = ("#ifdef HAVE_SSL\nstruct NetBuf { int s; };\n#endif\n"
            "#ifdef ENABLE_TRACE\nstruct NetBuf { int t; };\n#endif\n")
    assert _c_rawline_dupes(orth) == [("struct", "NetBuf", [2, 5])]
    inside = ("#ifdef X\nstruct NetBuf { int s; };\n"
              "struct NetBuf { int t; };\n#endif\n")
    assert _c_rawline_dupes(inside) == [("struct", "NetBuf", [2, 3])]
    mixed = ("struct NetBuf { int s; };\n"
             "#ifdef X\nstruct NetBuf { int t; };\n#endif\n")
    assert _c_rawline_dupes(mixed) == [("struct", "NetBuf", [1, 3])]
    # control: TRUE #if/#else twins are structurally exclusive — clean
    twins = ("#if defined(A)\nstruct NetBuf { int s; };\n#else\n"
             "struct NetBuf { int t; };\n#endif\n")
    assert _c_rawline_dupes(twins) is None


# ---------------------------------------------------------------- 49

def test_rr30_49_baseline_scans_with_the_wholes_tool(monkeypatch):
    """RR30-49 (fails pre-fix): the baseline's raw scan activated only
    when the BASELINE parser also degraded — a parser-healthy baseline
    that normalizes away a raw-line duplicate emptied baseline_keys
    whenever only the WHOLE degraded, hard-failing pre-existing
    duplicates as merge-introduced."""
    from capybase.verification import VerificationEngine
    dupe_text = "struct NetBuf { int s; };\nstruct NetBuf { int t; };\n"
    calls = []
    fake = SimpleNamespace(
        is_available=lambda lang: True,
        # parser: degraded on the whole, healthy-but-blind baseline
        duplicate_dependencies=None,
        duplicate_definitions=lambda text, lang: (
            calls.append(text) or
            (None if "REPAIRED" in text else [])),
    )
    # RR31 review: patch BOTH resolution surfaces — from-import reads
    # the package ATTRIBUTE once a prior test imported the real
    # submodule, and with only sys.modules patched this pin passed
    # VACUOUSLY in full-suite runs (probe: the real module via the
    # attribute yields the same hard == [], so the fake never had to
    # engage and the law went unexercised).
    import capybase.adapters as _adapters_pkg
    monkeypatch.setattr(_adapters_pkg, "structural", fake,
                        raising=False)
    monkeypatch.setitem(sys.modules, "capybase.adapters.structural",
                        fake)
    hard, feats = [], {}
    VerificationEngine._run_duplicate_definition_check(
        None, "f.c", "c", "REPAIRED\n" + dupe_text, hard, feats,
        original=dupe_text)
    assert hard == []                        # pre-existing: suppressed
    assert feats["duplicate_definition_checked"] is True
    # the bite check: the FAKE engaged (not a vacuous pass over the
    # real module) — it was consulted, and the whole's None (the
    # degraded parse only the fake produces) forced the baseline's
    # raw-union scan, the exact mechanism RR30-49 landed
    assert calls and any("REPAIRED" in t for t in calls), calls


# ---------------------------------------------------------------- 43

def test_rr30_43_continued_comments_do_not_shift_member_splits():
    """RR30-43 (WITNESS — the root was fixed by the RR30-18 lexer
    landing): a c/cpp `// x \\` continuation before a top-level entity
    keeps masked_lines' one-for-one law, so the member-split points
    shift by exactly the inserted line count — no IndexError, no
    wrong-line depths (the report's own pin spec)."""
    from capybase.conflict_extractor import _class_member_split_points
    plain = ("class A {\n"
             "public:\n"
             "    void one();\n"
             "    void two();\n"
             "};\n")
    cont = "// note: legacy macro \\\nusage detail\n" + plain
    p1 = _class_member_split_points(plain, "cpp")
    p2 = _class_member_split_points(cont, "cpp")
    assert p1, "the plain control must produce points"
    assert p2 == [i + 2 for i in p1]   # exactly the two inserted lines


# ---------------------------------------------------------------- 50

def test_rr30_50_the_drain_is_a_real_finally(tmp_path):
    """RR30-50 (fails pre-fix): the drain's comment claimed FINALLY
    semantics the straight-line tail did not have — a BaseException
    between an append and the tail bypassed both, stranding typed
    outcomes for the next enforce run to mis-apply. The wrapper's
    finally clears on EVERY exit."""
    from tests.test_scaffold_floor_m12 import _orch
    from capybase.jury_enforce import HumanReviewOutcome

    orch = _orch(tmp_path, "rr30-50")
    orch._pending_jury_degraded = [HumanReviewOutcome(
        route="human_review", claim_id="c1", lineage_id="L1",
        effective_verdict="unknown", reason="pre-interrupt degrade")]

    class _Interrupt(BaseException):
        pass

    def _raising_inner(*a, **k):
        raise _Interrupt()
    orch._run_jury_inner = _raising_inner
    with pytest.raises(_Interrupt):         # BaseException propagates
        orch._run_jury("m.py", None, [], "python", "b", "c", "r",
                       mode="enforce")
    assert getattr(orch, "_pending_jury_degraded", []) == []  # cleared
