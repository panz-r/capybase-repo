"""REVIEW-REPORT-23 Round 35 — Phase 4b pins (RF-720's small-law
bundle + the last seats): RR35-26 (the loud sentinel re-raises),
RR35-27 (every mutation fires), RR35-29 (the unresolved bucket),
RR35-30 (refuse-don't-drop at the witness seat), RR35-31 (the chair
inside the per-case try), RR35-32 (the empty implicated set),
RR35-33 (quiet never leaks logging tracebacks), RR35-34 (one
--profile resolver), RR35-35 (the pre-kill re-read), RR35-36 (the
honest fallback text), RR35-40 (language at the causal projection)."""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

SRC = Path(__file__).resolve().parent.parent / "src" / "capybase"


def test_rr35_26_the_loud_sentinel_raises_past_the_blanket():
    """RR35-26 (fails pre-fix): _bump's deliberately-loud ValueError
    (RR26-35) fell into compute_metrics' advisory blanket — a future
    counter-name typo wiped the WHOLE report to empty, the exact
    zero-signal failure the loudness exists to prevent."""
    import capybase.metrics as M

    class _Store:
        def __iter__(self):
            return iter([NS(
                provenance="DETERMINISTIC_PROVEN", outcome="accepted",
                validator_features={"introduced_diagnostics": 0})])

    def _boom(*a, **k):
        raise ValueError("_bump: 'nope' is not a counter")

    real = M._bump
    M._bump = _boom
    try:
        with pytest.raises(ValueError, match="not a counter"):
            M.compute_metrics(_Store())
    finally:
        M._bump = real


def test_rr35_27_every_mutation_fires_on_a_base_comment():
    """RR35-27 (fails pre-fix): six of ten WORD_MUTATIONS matched NO
    base comment — the builder silently skipped them, so the prompt-
    regression benchmark was blind to modality-strengthening (its
    flagship first entry), quantifier, ordering, polarity, unit, and
    complexity axes while reporting green. The corpus carries them
    now and the module asserts coverage at import."""
    import re
    import capybase.jury_benchmark as jb
    fired = set()
    for pat, repl, _e, _d in jb.WORD_MUTATIONS:
        assert any(
            re.sub(pat, repl, c[0], flags=re.IGNORECASE) != c[0]
            for c in jb._BASE_COMMENTS), (pat, "fires on no base")
        fired.add(pat)
    assert len(fired) == 10          # all ten axes graded


def test_rr35_29_a_dead_sha_counts_as_an_error_not_a_root():
    """RR35-29 (fails pre-fix): a sha that resolves to NOTHING failed
    both probes and was classified C_ROOT_COMMIT — an ERROR laundered
    into a positive census claim under the module's own
    EVERY-OUTCOME-COUNTED law."""
    from types import SimpleNamespace as NS
    import capybase.sibling_runtime as sr

    def _fake_git(argv, *, cwd, timeout=60, env=None, text=False,
                  input=None):
        # RR58-21: the seats route through _git_bounded — the same
        # needle logic at the new seam (the sha probe fails,
        # everything else would run).
        needle = argv[-1]
        if needle.endswith("^2") or needle.endswith("^"):
            rc = 1            # parent probes fail
        else:
            rc = 1 if "deadbeef" in needle else 0
        return NS(returncode=rc, stdout=b"", stderr=b"")

    real = sr._git_bounded
    sr._git_bounded = _fake_git
    try:
        m = sr.mine_commit("/nowhere", "deadbeef")
        assert m.status == sr.C_ERROR
        assert "never a root" in m.note
        census = sr.SeriesCensus()
        sr._fold(census, m)
        assert census.errors == 1
        assert census.root_commits == 0     # pre-fix: 1
    finally:
        sr._git_bounded = real


def test_rr35_30_a_malformed_guard_entry_refuses():
    """RR35-30 (fails pre-fix): guard_witnesses filtered malformed
    entries out of the witness set — RR25-10's refuse-don't-drop
    doctrine at its enforcement twin: the rule then applied WITHOUT
    its counterexample check."""
    from capybase.guard_refine import guard_witnesses
    rule = NS(guard=(
        {"probe_id": "p1", "counterexample_id": "cx1"},
        {"probe_id": "p2", "counterexample_id": None},
    ))
    with pytest.raises(ValueError, match="malformed"):
        guard_witnesses(rule)
    ok = NS(guard=(
        {"probe_id": "p1", "counterexample_id": "cx1"},
        {"probe_id": "p2", "counterexample_id": "cx2"},
    ))
    assert guard_witnesses(ok) == ("cx1", "cx2")


def test_rr35_31_a_raising_chair_yields_error_rows():
    """RR35-31 (fails pre-fix): the evidence-packet build and the
    chair call sat OUTSIDE the per-case try — one raising chair
    aborted the benchmark and destroyed every accumulated result."""
    from capybase.jury_benchmark import (
        _build_mutation_cases, evaluate_jury,
    )

    class _Juror:
        def judge(self, packet):
            return NS(verdict="SUPPORTED", confidence=1.0)

    class _BoomChair:
        def route(self, *a, **k):
            raise RuntimeError("chair exploded")

    cases = _build_mutation_cases()
    results = evaluate_jury(_Juror(), _Juror(), _BoomChair(),
                            cases=cases[:2])
    assert len(results) == 2
    assert all(r.actual == "error" for r in results)


def test_rr35_32_the_empty_implicated_set_is_a_missing_fact():
    """RR35-32 (fails pre-fix): the maximally-unattributed failure
    (empty implicated set — a stale-generation strategy matching no
    live claim) was isolated as NOTHING; the module law says an
    unattributed failure IS a missing fact for the next round."""
    from capybase.revision import Counterexample, revise
    from capybase.hypothesis import HypothesisGraph
    graph = HypothesisGraph()          # no hypotheses: nothing implicated
    cx = Counterexample(strategy_kind="typed_plan",
                        failure_signals=["boom"], attempt_no=1)
    res = revise(graph, cx)
    assert res.missing_facts and any(
        "attributed to no live claim" in f for f in res.missing_facts)


def test_rr35_33_quiet_never_leaks_logging_tracebacks():
    """RR35-33 (fails pre-fix): only handler-CONSTRUCTION OSError was
    caught — a runtime emit failure (ENOSPC mid-run) printed '---
    Logging error ---' plus a traceback to stderr under --quiet,
    where the porcelain contract treats any byte as failure."""
    from capybase.logging_setup import configure_logging
    real = logging.raiseExceptions
    try:
        configure_logging(quiet=True, data_dir=None)
        assert logging.raiseExceptions is False
    finally:
        logging.raiseExceptions = real


def test_rr35_34_one_profile_resolver_for_both_seats():
    """RR35-34 (fails pre-fix): --profile is documented as 'Shared by
    all commands', but calibrate wrote the LITERAL value while the
    run path mapped a bare name to <config_dir>/model_profile.<n>.json
    — `calibrate --profile markdown` + `run --profile markdown`
    hard-refused on the profile the user just wrote."""
    from capybase.provider_config import profile_path_for
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = profile_path_for("markdown", td)
        assert p == Path(td) / "model_profile.markdown.json"
        # path-like values pass through unchanged
        assert profile_path_for(f"{td}/x.json", td) == Path(f"{td}/x.json")
    src = (SRC / "cli.py").read_text(encoding="utf-8")
    assert "profile_path_for(args.profile" in src   # the calibrate seat


def test_rr35_35_the_identity_is_reread_before_the_kill():
    """RR35-35: the stale-build sweep read identity (cmdline/cwd/
    stat), then SIGKILLed with no re-check — a pid freed and reused
    in the window died. Source-form: the re-read sits immediately
    before the kill, a mismatch skips."""
    src = (SRC / "process_hygiene.py").read_text(encoding="utf-8")
    i = src.index("os.kill(pid, signal.SIGKILL)")
    before = src[:i]
    assert '"/proc/{pid_dir}/cmdline", "rb"' in before[-1400:]
    assert "_now_argv != argv" in before[-1400:]


def test_rr35_36_the_fallback_names_the_staleness(tmp_path):
    """RR35-36 (fails pre-fix): _bundle_note's exists() fallback
    prevented only the NEVER-written case — a step-2 failed write
    over step-1's on-disk bundle printed step 1's path while
    presenting step 2's units. The fallback says exactly what is
    known: a bundle exists, from an earlier step's write."""
    from capybase.orchestrator import _BUNDLE_UNSET, Orchestrator
    note = Orchestrator._bundle_note
    orch = NS(paths=NS(final=tmp_path))
    # captured failure: the honest NOT-written, even with a file
    assert "NOT written" in note(orch, None)
    (tmp_path / "review-bundle.md").write_text("step 1 bundle")
    assert "NOT written" in note(orch, None)
    # the fallback: exists, and SAYS it is an earlier step's write
    fb = note(orch, _BUNDLE_UNSET)
    assert "exists" in fb and "earlier step" in fb
    # captured success: the plain path
    assert "review bundle:" in note(orch, tmp_path / "review-bundle.md")


def test_rr35_40_the_causal_projection_threads_language():
    """RR35-40 (fails pre-fix): ddf040fc's language threading covered
    three of project_expected_after_rewrites' four callers — the
    causal delta's obligation projection stayed bare, judging rust
    lifetime text by the non-rust masking model (the lone quote
    masks to EOL, hiding identifiers) and miscounting obl_regressed
    into the RR5-25 progress key. Source-form (the seat)."""
    src = (SRC / "orchestrator.py").read_text(encoding="utf-8")
    i = src.index("project_expected_after_rewrites(\n")
    seg = src[i:i + 400]
    assert "language_for(op.file))" in seg
