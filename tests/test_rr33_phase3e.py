"""REVIEW-REPORT-21 Round 33 — Phase 3 group E pins (the boundary
hygiene set): RR33-29 (the lock's mid-write eviction), 30 (the
fetch-wall clamp), 31 (the drift launder), 32 (qualified exit
tokens), 33 (all-locations attribution), 34 (the masked usage
fallback), 35 (resolved-oid self-rebase), 36 (the seven-corner
docstring), 37 (recursive key validation), 12 (the framing
docstring's honest guarantee), 13 (the refusal's real fixes)."""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def test_rr33_29_a_mid_write_lock_is_never_evicted(tmp_path):
    """RR33-29 (fails pre-fix): a just-created lock is empty/partial
    — live_lock JSONDecodeErrors to None and the eviction unlinked
    the WINNER's live lock, then acquired: two concurrent runs
    mutating one worktree under a lock that reported success to
    both. A NON-EMPTY young lock never evicts; only provably stale
    ones (parseable-and-dead, or empty-and-old) do."""
    import time
    from capybase.runlock import _acquire_lock_file, lock_path

    p = lock_path(tmp_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('{"pid": not-json-yet', encoding="utf-8")  # partial
    assert _acquire_lock_file(tmp_path) is False      # pre-fix: True
    assert p.exists()                                 # never unlinked
    # an EMPTY lock older than the grace window evicts (crashed
    # pre-write create — the provably-stale class)
    p.write_text("", encoding="utf-8")
    old = time.time() - 60
    import os
    os.utime(p, (old, old))
    assert _acquire_lock_file(tmp_path) is True


def test_rr33_30_the_fetch_wall_clamps_non_finite_and_zero():
    """RR33-30 (wiring; fails pre-fix): float() caught only
    ValueError — inf/nan escaped as crashes from subprocess.run's
    timeout and '0' silently removed the wall. The RR33-07 clamp
    form: non-finite or non-positive reads as the default."""
    src = (REPO / "src/capybase/materialization.py").read_text()
    i = src.index("CAPYBASE_PROMISOR_FETCH_WALL")
    seg = src[i:i + 700]
    assert "isfinite(_fetch_wall)" in seg
    assert "_fetch_wall <= 0" in seg
    assert "_fetch_wall = 300.0" in seg


def test_rr33_31_escalated_steps_do_not_launder_regressions():
    """RR33-31 (fails pre-fix): the orchestrator stamped ESCALATED
    (no-outcome) steps 'deterministic', and drift's pre_existing
    collected regressions from EVERY deterministic-stamped row — a
    prior LLM step's regression was laundered out of
    total_regressions by any later escalated observation. 'none' is
    its own mechanism: no advisory (nothing resolved to drift from)
    and no laundering."""
    from capybase.drift import DriftMonitor

    m = DriftMonitor()
    m._active = True
    m.observe(commit_index=1, mechanism="llm",
              regressed_tests=["t1"], coverage_note="baseline")
    m.observe(commit_index=2, mechanism="none",
              regressed_tests=["t1"], coverage_note="baseline")
    m.observe(commit_index=3, mechanism="none",
              regressed_tests=["t2"], coverage_note="baseline")
    assert m.total_regressions == 2     # pre-fix: t1 laundered → 1
    # a 'none' row never fires the per-step advisory either
    assert not (m.history[1].is_drift or m.history[2].is_drift)
    assert m.history[0].is_drift       # the llm row still does


def test_rr33_32_the_qualified_exit_spellings_are_covered():
    """RR33-32 (wiring; fails pre-fix): std::process::exit(0),
    pytest.exit(...), and GTEST_SKIP(); dodged both the early-exit
    prefixes and the suppression tokens — vacuous passes laundered
    into accepted transplants."""
    src = (REPO / "src/capybase/transplant.py").read_text()
    i = src.index("_EARLY_EXIT_PREFIXES")
    assert "process::exit" in src[i:i + 500]
    assert "pytest.exit" in src[i:i + 500]
    j = src.index("_TRANSPLANT_SUPPRESSIONS")
    seg = src[j:j + 400]
    assert "pytest.exit" in seg and "GTEST_SKIP" in seg


def test_rr33_33_include_chain_preambles_do_not_discard_the_target():
    """RR33-33 (fails pre-fix): the gap finder took the FIRST
    path:line:col per message and skipped the ENTIRE message on a
    basename mismatch — gcc's include-chain preamble made the
    target's real 'parse.cpp:42:9: foo was not declared' silently
    discarded. All locations now; the DIAGNOSTIC's own (the last
    basename-matching) wins."""
    from capybase.signature_repair import extract_signature_gaps

    msg = ("In file included from src/other.cpp:3:0,\n"
           "                 from src/parse.cpp:1:0:\n"
           "src/parse.cpp:42:9: error: 'foo' was not declared in "
           "this scope")
    gaps = extract_signature_gaps([msg], target_path="parse.cpp")
    assert gaps == [("foo", 42)]        # pre-fix: [] (discarded)


def test_rr33_34_the_usage_fallback_searches_masked_lines():
    """RR33-34 (fails pre-fix): the fallback matched identifiers in
    trailing comments and string literals — the injection aimed at
    a non-code line and the false gate-decline memoized for the
    (identifier, decl) pair. The search runs on masked lines."""
    from capybase.signature_repair import inject_declaration

    buf = ("// uses foo somewhere\n"
           "const char *s = \"call foo() please\";\n"
           "int main() {\n"
           "    return foo();\n"
           "}\n")
    out = inject_declaration(buf, "foo", None, "int foo();")
    assert out is not None
    # the injection lands immediately before the CODE usage (the
    # 4th line), never after the comment (1) or the string (2)
    i = out.index("int foo();")
    assert out[:i].count("\n") == 3     # pre-fix: 1 (the string line)


def test_rr33_35_symbolic_aliases_block_and_oid_coincidence_is_honest(repo):
    """RR33-35 (fails pre-fix; CALIBRATED against RR16-64's pinned
    law): the gate was a raw string set — heads/main NAMES the
    current branch symbolically and bypassed it. The blueprint's
    plain resolved-OID comparison was REJECTED: a freshly-cut
    branch shares the upstream's OID and RR16-64 pins that shape as
    the up-to-date NO-OP, never a self-rebase. The reconciled law:
    a spelling whose SYMBOLIC name is the current branch blocks;
    an oid-coincident differently-named target passes with the
    HONEST detail (the old "target differs from current HEAD" was
    false exactly there)."""
    from capybase.config import Config
    from capybase.git_backend import GitBackend
    from capybase.preflight import run_rebase_preflight
    from tests.conftest import git

    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "branch", "upstream")
    (repo / "a.txt").write_text("b\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "diverge")
    report = run_rebase_preflight(
        GitBackend(repo), Config(), "heads/main", llm_ping=False)
    row = next(c for c in report.checks
               if c.name == "not-self-rebase")
    assert not row.ok                    # pre-fix: ok (a no-op ran)
    # the oid-coincident up-to-date shape passes HONESTLY
    report2 = run_rebase_preflight(
        GitBackend(repo), Config(), "main^0", llm_ping=False)
    row2 = next(c for c in report2.checks
                if c.name == "not-self-rebase")
    assert row2.ok
    assert "up-to-date" in row2.detail   # pre-fix: "differs" (false)


def test_rr33_36_the_docstring_states_the_seven_corner_cycle():
    """RR33-36 (wiring; fails pre-fix): the header documented 'all 8
    palette corners' INCLUDING the base — the exact cycle RR23-35
    removed. The doc invites regression to the pinned defect."""
    src = (REPO / "src/capybase/retry_ladder.py").read_text()[:1400]
    assert "SEVEN" in src and "non-base corners" in src
    assert "all 8" not in src


def test_rr33_37_nested_mixed_keys_raise_at_the_door():
    """RR33-37 (fails pre-fix): the mixed-key guard validated
    top-level keys only — a nested dict with an int key passed and
    raised the unnamed deep TypeError from sorted() mid-shrink.
    Every depth is the JSON value space."""
    from capybase.minimize import minimize_input

    def _pred(v):
        return True
    try:
        minimize_input({"payload": {1: "x", "a": "y"}}, _pred)
        raised = None
    except ValueError as exc:
        raised = exc
    except TypeError as exc:            # pre-fix: the deep crash
        raised = exc
    assert isinstance(raised, ValueError), raised


def test_rr33_12_the_framing_docstring_states_the_real_guarantee():
    """RR33-12 (wiring; fails pre-fix): _framed's docstring claimed
    embedding impossibility chr(31) does not provide (a field
    containing the separator still shifts a boundary); the honest
    guarantee + the length-prefixed alternative named."""
    src = (REPO / "src/capybase/replay_plan.py").read_text()
    i = src.index("def _framed")
    seg = src[i:i + 1200]
    assert "ACTUAL guarantee" in seg
    assert "length-prefixing" in seg
    assert "can never shift a boundary" not in seg


def test_rr33_13_the_refusal_names_fixes_the_cli_has():
    """RR33-13 (fails pre-fix): the no-endpoint refusal's fix #3
    named --base-url/--model flags that exist only in the eval
    harness, not the CLI. The real per-field environment forms."""
    from capybase.provider_config import ProviderError, resolve_provider
    try:
        resolve_provider(environ={})
        raised = None
    except ProviderError as exc:
        raised = exc
    assert raised is not None
    assert "CAPYBASE_BASE_URL=URL" in str(raised)
    assert "--base-url URL" not in str(raised)


def test_rr33_10_the_resurrection_count_is_the_gates_own_measure():
    """RR33-10 (fails pre-fix): the identity gate filters on
    NON-BLANK lines but block_line_count counted RAW lines — a
    3-line dead function plus 37 blank/separator lines reported
    'brought back 40 line(s)' (~13x), ranked blank-padded blocks
    above code-dense ones in the largest-first sorts, and inflated
    count-keyed calibration features. The count is the gate's own
    measure; the text keeps the raw lines."""
    from capybase.merge_intent import detect_resurrection

    dead = "".join(f"dead{i}\n" for i in range(3))
    base = "keep\n" + dead + "\n" * 37 + "tail\n"
    ours = "keep\ntail\n"
    result = base                        # the take brings it all back
    blocks = detect_resurrection(base, ours, result, min_block_lines=3)
    assert blocks and blocks[0].block_line_count == 3   # pre-fix: 40
    assert blocks[0].text.count("\n") >= 39             # text intact
