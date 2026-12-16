"""Test execution (RF-811): _run_tests, command resolution, cargo cwd, build-error classification — the class's test/build execution concern.

Moved VERBATIM from orchestrator.py (byte-identical
method bodies; the 2,000,000-byte tracked-file cap forced the
split). Extraction only — no behavior change. The methods stay
real methods on Orchestrator through inheritance, so instance
overrides and getsource(Orchestrator, name) keep working (the
jury_pipeline pattern, 25f3186e).

NOT a test module despite the test_ prefix — the name follows
the concern (test execution); pytest collects only tests/ (its
testpaths), and the package already carries test_output.py and
test_discovery.py under the same convention.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from capybase.deterministic_rungs import _phase2_fallback_build_cmd
from capybase.journal import exc_text
from capybase.unit_outcomes import StepResult
from pathlib import Path


@dataclass
class _SuiteRun:
    """What one run of the suite stage found. Kept per content for the
    session, so a later gate on the same content replays the verdict and
    the feedback instead of running the suite again."""

    outcome: str                      # pass | fail | timeout | undecided
    passed: "bool | None"             # True, False, or None (undecided)
    returncode: "int | None"
    duration_s: float
    sha: "str | None"
    failing: list = field(default_factory=list)
    tail: str = ""
    delta: object = None              # the repair feed, when there is one
    errors: list = field(default_factory=list)
    reason: str = ""
    verdict_text: str = ""

    def event(self) -> dict:
        return {"outcome": self.outcome,
                "duration_s": self.duration_s, "returncode": self.returncode,
                "content_sha": self.sha, "failing": list(self.failing),
                "tail": self.tail}


#: How the suite stage's own reason begins. The two reopen rungs fire on
#: it (a build that passed and a suite that failed); a timeout and a
#: build gate's failure begin otherwise.
SUITE_FAILED = "suite gate failed"
#: The gate's reason when the suite stage judged a tree whose build stage
#: did not pass. The build comes first: it is the cause, and it stands on
#: every candidate too. Both reopen rungs enter on ``SUITE_FAILED`` alone
#: and their asks speak of a suite that failed on a build that passed, so
#: on this reason each declines before any ask.
BUILD_FAILED_FIRST = "pre-continue build failed"

# The gate's verdict is these eight loose attributes. Every gate resets
# them as it starts and writes them as it ends, so a gate that judges a
# candidate tree replaces the verdict on the shipped tree with its own. A
# rung that re-gates a candidate and then puts the candidate's bytes back
# puts the verdict back with them: taken as one thing, put back as one.
# The continuity regressions are set by every command-stage gate; they
# ride with the rest, or a declined rung's candidate leaves its own
# regressions standing as the shipped tree's.
GATE_STASH_KEYS = (
    "_last_gate_error_lines", "_last_gate_reason",
    "_last_attributed_merge_errors", "_last_causal_delta",
    "_last_test_verdict", "_last_tests_compiler_indictment",
    "_last_gate_cmd", "_last_continuity_regressions")


def gate_stash(orch) -> dict:
    """The verdict as it stands, one value per key of ``GATE_STASH_KEYS``.
    An attribute the orchestrator does not carry yet is stashed as None
    and put back as None; every reader of the family reads either the
    same. The values are kept by identity: a round that undoes its gate
    hands back the very delta and command it entered on."""
    return {k: getattr(orch, k, None) for k in GATE_STASH_KEYS}


def gate_restore(orch, stash) -> None:
    """Put a verdict back whole. The lists are the gate's own objects and
    no writer of the family edits one in place — each gate assigns new
    ones — so the stashed ones are exactly what stood."""
    for k, v in (stash or {}).items():
        setattr(orch, k, v)


def _suite_text(stream) -> str:
    return (stream or b"").decode("utf-8", "replace") if isinstance(
        stream, bytes) else (stream or "")


def _suite_record_tail(stdout: str, stderr: str) -> str:
    """The last words of each stream, the tests' own first — and the
    error of a driver that aborts, when the stream outruns its share.

    The streams were concatenated and the last 600 characters kept: for a
    suite whose compiler notes close stderr, that is always their end,
    however long the tests' own output — a suite killed at its budget
    with its tests looping read as one still compiling. Each stream now
    keeps its own end. A driver that aborts names its error once, above
    its stack and its own summary line, and a suite command that builds
    before it runs prints the compiler's notes first: the error is the
    first line after the stream's last blank line, and it is kept when
    the end alone would cut it (sqlite-history-0053: once the stack and
    the summary survived and the error did not, once the head was a note
    in test_fs.c). Never longer than 600 characters: the row lifts this
    tail's last 600."""
    err_part = stderr[-190:]
    # rstrip: a stream ends with its newline, and that empty last line
    # would be the "last blank line" of them all
    lines = stderr.rstrip().split("\n")
    start = 0
    for k, ln in enumerate(lines):
        if not ln.strip():
            start = k + 1
    head = next((ln for ln in lines[start:] if ln.strip()), "")[:200]
    if head.strip() and head not in err_part:
        err_part = head + "\n[...]\n" + stderr[-150:]
    if not err_part.strip():
        return stdout[-600:]
    room = 590 - len(err_part)
    out_part = stdout[-room:] if room > 0 else ""
    if not out_part.strip():
        return err_part[-600:]
    return out_part + "\n[stderr]\n" + err_part


class TestExecutionMixin:
    # ------------------------------------------------------------------
    # TRIAL-R97-a: the file wall's ACTIVE clock (duckdb-0370's law).
    # The per-file wall (`max_wall_time_per_file_seconds`) existed to
    # bound unproductive GRINDING — nested retries, model loops. A
    # verify BUILD is productive, individually timeout-capped, and
    # memoized; metering it against the wall meant ONE 598s duckdb
    # header rebuild (whole_side_probe side=replayed) consumed the
    # whole 600s budget to the second, and every remaining rescue
    # (side_takeover, context_merge, the repair ladder) declined
    # `wall_deadline` instantly on a session whose resolver-active
    # time was ~50s. The wall now meters ACTIVE time: every
    # build_probe's duration (deposited by the journal subscriber
    # wired at the file-round head) is subtracted from the clock the
    # deadline checks read. The case-level ceiling still bounds the
    # total — builds extend strategy, never the case.
    def _wall_active_now(self) -> float:
        """The file wall's clock reading with this file round's
        verify-build deposits subtracted (fail-open: an unseeded
        state reads as plain monotonic time)."""
        import time as _wt
        return _wt.monotonic() - getattr(
            self, "_file_wall_build_seconds", 0.0)

    def _wall_deposit_event(self, event) -> None:
        """The journal subscriber: build_probe events deposit their
        duration_s into the current file round's exclusion bank.
        Listener exceptions are swallowed by the journal itself (a
        wall bookkeeping fault must never break a rebase)."""
        try:
            if getattr(event, "event_type", "") != "build_probe":
                return
            d = float((event.payload or {}).get("duration_s") or 0.0)
            if d > 0:
                self._file_wall_build_seconds = (
                    getattr(self, "_file_wall_build_seconds", 0.0) + d)
        except Exception:  # noqa: BLE001 — the wall stays fail-open
            pass

    # ------------------------------------------------------------------
    # The gate: the label's command (the build stage), then the suite
    # stage. One verdict for both; the stage that failed is the one whose
    # feedback the repair chains read.
    def _run_tests(self, label: str, result: StepResult, *,
                   causal_decides: bool = True) -> bool:
        """The gate between a step's resolution and its continue.

        The build stage is the label's command, as it always was. With
        ``config.tests.suite`` set, the suite stage runs after it and the
        gate passes only if the suite passes too. Every caller gets both
        stages — the between-steps gate and each repair chain's re-gate —
        so a candidate the suite rejects is accepted nowhere.

        When the build stage fails, the suite stage still runs unless the
        build's evidence has indicted the candidate. An indicted failure
        has engaged the repair ladder, and its feedback stands (each
        re-gate runs both stages). An unindicted one is, under an advisory
        gate, a failure the step would be carried through: there the suite
        is what judges, so a commit is never continued on a tree that
        passed neither stage. The gate has still failed.

        Where the suite judged a tree whose build stage did not pass — it
        failed and indicted nobody, or it continued only because the
        pristine target fails the same way — and the suite failed too, the
        gate's reason names the build failure first and the suite's second
        (``_build_failure_first``)."""
        self._last_gate_reason = None
        self._last_tests_compiler_indictment = False
        # The stage's words go with them: a stage that runs writes its own,
        # and one that returns with no verdict — a required gate with no
        # command — would leave an earlier gate's standing as this gate's
        # build words.
        self._last_test_verdict = None
        ok = self._run_command_stage(label, result,
                                     causal_decides=causal_decides)
        # The build stage as it stands, read before the suite stage writes
        # over the gate's fields. The step's ``tests_passed`` is False for
        # a build that failed and for one that continued on degraded
        # evidence alike; unset, for no build command at all.
        build_passed = (ok and getattr(result, "tests_passed", None)
                         is not False)
        build_words = getattr(self, "_last_test_verdict", None)
        tests = self.config.tests
        suite = tests.suite
        if not suite:
            return ok
        if ok and build_passed:
            return self._run_suite_stage(
                result, cmd=str(suite),
                merged_paths=self._step_merged_paths(result))
        if getattr(self, "_last_tests_compiler_indictment", False):
            # An indicted build's evidence has engaged the repair ladder and
            # stands: the suite is not run on a tree that does not build.
            return False
        suite_ok = self._run_suite_stage(
            result, cmd=str(suite),
            merged_paths=self._step_merged_paths(result))
        if getattr(tests, label, None):
            # A build ran and did not pass: its failure is named first. Where
            # no command stood — a required gate with none configured — the
            # stage ran nothing, and there is no build failure to name: the
            # suite's reason stands as the gate's.
            self._build_failure_first(build_words)
        return ok and suite_ok

    def _build_failure_first(self, build_words) -> None:
        """The suite stage has judged a tree whose build stage did not
        pass. A failed suite is named by the build's failure first — the
        cause, in the build's own words — and by the suite's reason after
        it. A suite that passed leaves the gate as it was: the step is
        carried through the advisory build failure, as before."""
        reason = getattr(self, "_last_gate_reason", None)
        if not reason:
            return
        self._last_gate_reason = (
            f"{BUILD_FAILED_FIRST}: {build_words or 'no readable verdict'}; "
            f"the suite stage failed on the same tree: {reason}")

    def _run_suite_stage(self, result: StepResult, *, cmd: str,
                         merged_paths=()) -> bool:
        """The gate's second stage: the registered suite, once per content.

        The suite runs in a shell from the repo, under its own budget and
        with the address-space ceiling lifted (a suite can map far more
        than a build). The verdict is the exit code and the success line: a
        zero exit whose output carries the line passes; a nonzero exit
        fails; anything else — no line, a timeout, a command that could
        not run — is undecided, and never a pass.

        Once per content: the tree the worktree's tracked files would
        commit keys this session's verdicts. A later gate on the same
        content replays what was recorded; the suite is not run again on
        it. A run that does not agree with itself is the suite's property,
        and a second run would only hide it.

        A failure hands the repair chains what the output says — compile
        and link errors of the test targets as located diagnostics, each
        failed test as one root diagnostic; an output in a format the
        reader knows not hands on its failure-shaped lines, marked unread —
        and always marks the gate
        indicted: under an advisory gate the step would otherwise continue
        past it. The suite is the gate's own requirement, so its failures
        are read against a passing baseline: every one of them is the
        candidate's to answer for."""
        import re as _ss_re
        import subprocess
        import time as _ss_time
        from capybase.causal_validation import (
            ROLE_ROOT,
            ValidationConclusion,
            ValidationEvidence,
            ValidatorOutcome,
            classify_delta,
            render_diagnostic,
        )
        from capybase.suite_output import parse_suite_output, unread_failure_lines
        from capybase.verification import _run_shell_tree
        from capybase.worktree_content import worktree_content_sha

        memo = getattr(self, "_suite_verdicts", None)
        if memo is None:
            memo = self._suite_verdicts = {}
        repo = str(self.git.repo)
        sha = worktree_content_sha(repo)
        record = memo.get(sha) if sha else None
        if record is not None:
            self._suite_stage_apply(result, cmd, record)
            self.journal.emit(
                "suite_gate",
                {**record.event(), "duration_s": 0.0,
                 "command": cmd[:200], "reused": f"session:{sha}"},
                step_index=self.step)
            return record.passed is True

        budget = int(self.config.tests.suite_timeout_seconds or 1800)
        self.journal.emit(
            "suite_gate_started",
            {"command": cmd[:200], "content_sha": sha, "timeout_s": budget},
            step_index=self.step)
        _t0 = _ss_time.monotonic()
        outcome, passed, returncode, output, note = (
            "undecided", None, None, "", "")
        out_text = err_text = ""
        try:
            proc = _run_shell_tree(cmd, cwd=repo, timeout=budget,
                                   lift_as_limit=True)
            returncode = proc.returncode
            out_text, err_text = (_suite_text(proc.stdout),
                                  _suite_text(proc.stderr))
        except subprocess.TimeoutExpired as exc:
            outcome = "timeout"
            out_text, err_text = (_suite_text(exc.stdout),
                                  _suite_text(exc.stderr))
        except Exception as exc:  # noqa: BLE001 — a suite that could not run
            note = f"{type(exc).__name__}: {str(exc)[:160]}"
        output = out_text + err_text
        elapsed_s = _ss_time.monotonic() - _t0
        duration = round(elapsed_s, 1)
        _ledger = getattr(self, "cost_ledger", None)
        if _ledger is not None:
            try:
                from capybase.cost_ledger import CostRecord
                _ledger.charge(
                    CostRecord(
                        mechanism="test_gate",
                        wall_ms=int(elapsed_s * 1000),
                        process_launches=1,
                    ),
                    step=self.step,
                )
            except Exception:  # noqa: BLE001 — accounting never blocks the gate
                pass

        if outcome == "timeout":
            pass
        elif returncode is None:
            # The run raised before it produced a process, so no exit
            # code exists; `None != 0` would grade a suite that never
            # ran as "fail", and both reopen rungs — they enter on the
            # SUITE_FAILED prefix — would spend their asks on nothing.
            # The verdict stays undecided and `note` says what happened.
            pass
        elif returncode != 0:
            outcome, passed = "fail", False
        else:
            pattern = str(self.config.tests.suite_ok or "")
            try:
                matched = (not pattern
                           or _ss_re.search(pattern, output) is not None)
            except _ss_re.error as exc:
                note = f"suite_ok is not a regular expression: {exc}"
                matched = False
            if matched:
                outcome, passed = "pass", True

        delta, errors, failing, reason, verdict_text = None, [], [], "", ""
        if passed is True:
            result.tests_passed = True
            verdict_text = "suite passed"
        else:
            # What the output says. Build shapes (a test target that does
            # not compile, a symbol missing at link) come first, located;
            # each failed test follows, named.
            diags: list = []
            if output:
                try:
                    # A section head of a runner's summary can be shaped
                    # like a line of another tool (run-tests.php's "FAILED
                    # TEST SUMMARY" reads as a pytest line); what that
                    # yields has no message and says nothing to the ladder.
                    diags.extend(
                        d for d in self._gate_diagnostics(cmd, output)
                        if str(getattr(d, "message", "") or "").strip())
                except Exception:  # noqa: BLE001 — the feed is best-effort
                    pass
                diags.extend(parse_suite_output(output, (repo,)))
            failing = [render_diagnostic(d)[:160] for d in diags
                       if d.role == ROLE_ROOT][:12]
            unread: list[str] = []
            if outcome == "fail" and not failing:
                # The reader knows no format in this output, so no test is
                # named. The output is still evidence: a repair shown
                # nothing of a failing suite is asked blind. What says a
                # failure goes on the record as unread suite output.
                unread = unread_failure_lines(output)
                failing = list(unread)
            if outcome == "fail" and diags:
                # One classification for both stages: against the gate's
                # requirement, so every root diagnostic is new and the
                # tree-owning rule (a failing baseline's blind spots) has
                # nothing to withhold.
                candidate = ValidationEvidence(
                    validator="suite", command=cmd,
                    outcome=ValidatorOutcome.FAIL,
                    diagnostics=tuple(diags),
                    timed_out=False, infra_failure=False)
                _owned = set(merged_paths or ())
                _owned |= set(getattr(self, "_step_conflict_paths", ()) or ())
                _owned |= set(getattr(self, "_units_by_path", {}) or {})
                report = classify_delta(
                    ValidationEvidence(
                        validator="suite", command=cmd,
                        outcome=ValidatorOutcome.PASS),
                    candidate, roots=(repo,), owned_paths=tuple(_owned))
                if report.conclusion is ValidationConclusion.CANDIDATE_REGRESSION:
                    errors = [render_diagnostic(d)
                              for d in report.root_new_diagnostics[:10]]
                    if errors:
                        delta = report
            if outcome == "fail":
                if unread:
                    reason = (
                        f"{SUITE_FAILED} (exit {returncode}): the output "
                        "names no test this reader knows; "
                        f"{len(unread)} failure-shaped line(s) go on unread")
                elif failing:
                    reason = SUITE_FAILED + ": " + "; ".join(failing[:5])
                else:
                    reason = (
                        f"{SUITE_FAILED} (exit {returncode}) with no "
                        "readable failure")
            elif outcome == "timeout":
                reason = f"suite gate timed out after {budget}s"
            elif note:
                reason = f"suite gate could not run: {note}"
            else:
                reason = ("suite gate undecided: exit 0 without the "
                          "success line")
            verdict_text = reason.split(": ", 1)[-1] if failing else reason
            self.out("  " + self._warn(f"! {reason}"))

        record = _SuiteRun(
            outcome=outcome, passed=passed, returncode=returncode,
            duration_s=duration, sha=sha, failing=failing,
            tail=_suite_record_tail(out_text, err_text), delta=delta,
            errors=errors, reason=reason,
            verdict_text=verdict_text)
        # Only memoize runs that actually executed (including timeouts and
        # exit-0 runs missing suite_ok). When the command could not launch
        # (returncode is None and not a timeout), nothing ran; freezing that
        # undecided record would block every later gate on identical bytes.
        if sha and not (outcome == "undecided" and returncode is None):
            memo[sha] = record
        self._suite_stage_apply(result, cmd, record)
        self.journal.emit(
            "suite_gate", {**record.event(), "command": cmd[:200]},
            step_index=self.step)
        return passed is True

    def _suite_stage_apply(self, result: StepResult, cmd: str,
                           record: "_SuiteRun") -> None:
        """Leave the suite stage's verdict where the gate's readers look:
        the step's test fields, and — on a failure — the repair chains'
        inputs and the indictment that keeps an advisory gate from
        continuing past it."""
        result.tests_passed = record.passed
        result.tests_timed_out = record.outcome == "timeout"
        self._last_test_verdict = record.verdict_text or None
        self._last_tests_compiler_indictment = record.passed is not True
        self._last_causal_delta = record.delta
        self._last_attributed_merge_errors = list(record.errors)
        self._last_gate_error_lines = (
            list(record.failing) if record.passed is not True else []
        )
        self._last_gate_reason = (record.reason if record.passed is not True
                                  else None)
        if record.passed is not True:
            self._last_gate_cmd = cmd

    def _run_command_stage(self, label: str, result: StepResult, *,
                           causal_decides: bool = True) -> bool:
        """The gate's first stage: the label's command."""
        cmd = getattr(self.config.tests, label) if hasattr(self.config.tests, label) else None
        if not cmd:
            # Bug #10: when tests.required=True but the per-label command is
            # explicitly unset, the prior code silently returned True — skipping
            # a user-REQUIRED test gate. A required gate with no command is a
            # misconfiguration that must escalate (return False) so the rebase
            # doesn't continue past a gate the user demanded. When required=False
            # (the permissive case), no command means no gate configured → pass.
            if self.config.tests.required:
                self.journal.emit(
                    "tests_required_but_no_command",
                    {"label": label},
                    step_index=self.step,
                )
                self.out(
                    f"  tests.required is set but no `{label}` command is "
                    f"configured; cannot run the required test gate. Set "
                    f"[tests] {label} to your suite's command."
                )
                # No command ran here, so this stage has no verdict for the
                # step either.
                result.tests_passed = None
                return False
            # No command, no verdict: clear what a previous gate's suite
            # stage left on the step, or a re-gate reads that stale False
            # as the build's and relabels the suite's failure as the
            # build's first (the reopen rungs enter on the suite prefix
            # alone and never fire).
            result.tests_passed = None
            return True
        # Whether the configured command is the shipped default (vs an explicit
        # user choice). The default is Python-centric ("pytest"); for a repo it
        # doesn't fit (Go/JS/etc. with no pytest and no cargo), a "command not
        # found" must NOT block the rebase — that's the absence of a test gate
        # for this repo, not a failing test. An explicit user command that's
        # missing still fails (it was a deliberate choice).
        is_default_cmd = cmd.strip() == "pytest"
        configured_cmd = cmd
        cmd = self._resolve_test_command(cmd)
        # the resolver substituted `cargo test` for the pytest default
        # because the tree says cargo: a "not found" verdict then means
        # the cargo BINARY is missing, not that the repo has no cargo
        _resolver_substituted = cmd != configured_cmd
        # S28-168: honor the SYNTAX_ONLY degrade in the gate itself. After
        # a generic full-build timeout, "re-running a build that just timed
        # out at the same cap adds zero information" — yet this gate kept
        # launching full-tree builds, each dying at its cap (duckdb-0080:
        # 300s rc=-1 AFTER two capped probes; 87-98% of the slow-PASS walls
        # was build seconds). Advisory build gates skip under the degrade —
        # the continue outcome is unchanged (the killed build read rc=-1 /
        # unknown and never blocked) — while a required gate keeps its
        # policy. Journaled for the census.
        # S30-240: the timeout-degradation skip is gone with the caps —
        # build gates run whenever their policy says to; a build takes
        # what the tree needs (the first one warms the shared ccache)
        self.journal.emit("tests_started", {"label": label, "command": cmd}, step_index=self.step)
        # Sprint-19 P4 (D4.1): make-output parsing. The runner's verdict
        # parser misses compile errors in raw make output (protobuf-0065:
        # rc=2, verdict unknown, diagnostics [] — the merge's real defect
        # invisible at the gate). Extract the error-carrying lines so they
        # surface in the journal and feed the attribution below.
        self._last_tests_compiler_indictment = False
        # The attributed-error list and the gate command are written only
        # inside the indictment and causal arms. When a gate fails without
        # either firing (a sibling-only failure), neither writer runs, and
        # the PREVIOUS gate's list stood: the seam capture stored it as the
        # composition that stalled, and the stall path, the context-fault
        # round and micro-CEGIS picked their paths and windows from another
        # step's diagnostics. Each gate starts with nothing attributed.
        self._last_attributed_merge_errors = []
        self._last_gate_cmd = None
        # TRIAL-R95-a: the gate's RAW error lines, stashed for the
        # blame screen (M+D's input). The seam capture reads the
        # attributed list alone, which is EMPTY for sibling-only
        # failures — duckdb-0204: the V1_4_5 era pocket starved the
        # screen at no_parseable_error_files. This stash is CONSUMED BY
        # M+D ALONE; the seam's own consumers (the stall fork, the
        # context-fault round, micro-CEGIS) keep the attributed list —
        # feeding THEM raw baseline-inclusive lines would change paths
        # that work.
        self._last_gate_error_lines = None
        self._last_causal_delta = None
        _is_build_gate = bool(_phase2_fallback_build_cmd(cmd))
        # For ``cargo test`` in a workspace (no root Cargo.toml), cargo must run
        # from a member crate's directory — it can't discover the project from
        # the workspace root. Anchor on the first conflicted file's nearest crate
        # dir (the same nearest-manifest logic the cargo syntax check uses).
        test_cwd = self._cargo_test_cwd(result, cmd)
        import time as _time
        _gate_started = _time.monotonic()
        run = self._run_test_command(cmd, cwd=test_cwd)
        # EF+: the test gate's charge (launches include the
        # lock-retries — the true count, not a flat 1) —
        # accounting rides the journal, never gates
        from capybase.cost_ledger import CostRecord
        self.cost_ledger.charge(CostRecord(
            mechanism="test_gate",
            wall_ms=int((_time.monotonic() - _gate_started)
                        * 1000),
            process_launches=getattr(self,
                                     "_last_gate_launches", 1)),
            step=self.step)
        # The shipped-default command wasn't found and couldn't be auto-resolved
        # to one that exists (e.g. a Go/JS repo with no pytest and no cargo),
        # or the resolver substituted `cargo test` and the cargo binary itself
        # is missing. Treat it as "no test gate for this repo" rather than a
        # hard failure: warn and continue. Never applies to an explicit
        # user-configured command.
        if (
            is_default_cmd
            and not run.passed
            and run.verdict.kind == "unknown"
            and "not found" in (run.verdict.summary or "")
        ):
            self.journal.emit(
                "tests_default_unresolved",
                {"label": label, "command": cmd, "summary": run.verdict.summary},
                step_index=self.step,
            )
            _why_not = ("cargo binary not found" if _resolver_substituted
                        else "no cargo detected")
            self.out(
                f"  no test command for this repo (default `{cmd}` not found, "
                f"{_why_not}); skipping the {label} test gate. Set "
                f"[tests] {label} to your suite's command to enable it."
            )
            # As on the no-command arm: this stage wrote no verdict, so
            # clear what a previous gate's suite stage left rather than
            # let a re-gate read it as the build's.
            result.tests_passed = None
            return True
        # Sprint-19 P4 (D4.2): compiler-authority attribution. When the gate
        # command IS a build and it failed with error lines that positively
        # locate in a file this session wrote, the compiler is indicting the
        # merge itself — that escalates regardless of tests.required (a
        # silent wrong merge is the worst outcome); advisory config covers
        # unattributable failures — sibling/environmental/unknown — which
        # keep today's non-blocking behavior). Strict positive attribution
        # only: unparseable lines never trigger the override.
        _error_lines = [
            ln for ln in ((run.stdout or "") + (run.stderr or "")).splitlines()
            if "error" in ln.lower()
        ][:20]
        # D0 (sprint-23): parallel builds can swallow the per-file gcc
        # diagnostics, leaving only the make driver summary — the gate
        # fails "blind" (protobuf-0051/0065: rc=2, empty diagnostics,
        # every error-keyed mechanism starved). When a build gate fails
        # with no attributable lines, re-run SERIALLY once to recover
        # the real diagnostics. Cheap relative to a blind escalate.
        if (_is_build_gate and not run.passed and not run.timed_out
                and cmd and not _error_lines):
            import re as _re_d0
            _serial_cmd = _re_d0.sub(r"-j\d+\s*", "", cmd).strip()
            if _serial_cmd and _serial_cmd != cmd:
                _serial_ok, _serial_out = self._run_raw_test(_serial_cmd)
                _error_lines = [
                    ln for ln in (_serial_out or "").splitlines()
                    if "error" in ln.lower()
                ][:20]
                self.journal.emit(
                    "build_diagnostic_recovery",
                    {"command": _serial_cmd,
                     "recovered_lines": len(_error_lines)},
                    step_index=self.step,
                )
        _attributed: list[str] = []
        _attributed_paths: list[str] = []
        _localized_attribution: dict[str, str] = {}
        _attribution_declines: dict = {}
        if _is_build_gate and not run.passed and _error_lines and not run.timed_out:
            (_attributed, _attributed_paths, _localized_attribution,
             _attribution_declines) = self._attribute_gate_errors(
                _error_lines, result, test_cwd,
                build_output=(run.stdout or "") + (run.stderr or ""))
        _tests_payload = {
            "label": label,
            "passed": run.passed,
            "returncode": run.returncode,
            "timed_out": run.timed_out,
            "verdict": run.verdict.kind,
            "verdict_summary": run.verdict.summary,
            "diagnostics": (
                run.verdict.diagnostics[:5] or _error_lines[:5]
            ),
            "build_gate": _is_build_gate,
            "attributed_merge_errors": _attributed,
            "duration_s": round(_time.monotonic() - _gate_started, 1),
            "stdout_tail": run.stdout[-1000:],
            "stderr_tail": run.stderr[-1000:],
        }
        if _localized_attribution:
            _tests_payload["localized_attribution"] = _localized_attribution
        if _attribution_declines:
            _tests_payload["attribution_declines"] = _attribution_declines
        self.journal.emit(
            "tests_finished",
            _tests_payload,
            step_index=self.step,
        )
        if _is_build_gate:
            # S30-4b: the pre-continue build becomes a RECORDED SITE. The
            # harness's wall census (harness_builds) reads this event via
            # the session subscription and lifts it onto the case row —
            # the gate that killed duckdb-0014/0114 + protobuf-0063 left
            # no outcome/duration/attribution record, which is the only
            # reason attribution-vs-drift stayed open for those classes.
            # outcome/duration mirror the census row shape; the attributed
            # FILES (not the error lines — tests_finished already carries
            # those) are what the next paired comparison joins on.
            self.journal.emit(
                "pre_continue_build",
                {
                    "label": label,
                    "command": (cmd or "")[:200],
                    "outcome": ("pass" if run.passed
                                else "timeout" if run.timed_out
                                else "fail"),
                    "duration_s": round(
                        _time.monotonic() - _gate_started, 1),
                    "attributed_files": _attributed_paths,
                    # S31-B1 (the pre-continue staleness observation,
                    # detector half): a sub-50ms PASSING build gate may
                    # have rebuilt NOTHING — the vacuous class reproduced
                    # mechanically (a source whose mtime is not newer than
                    # its object → make: nothing to be done, exit 0). The
                    # known discriminant (redis-0032): 0.0s pass +
                    # session-gate-pass = honest; the anomaly pairs with
                    # cross-boundary disagreement. The flag turns the next
                    # live sighting into an immediate diagnosis; it never
                    # gates anything.
                    "vacuous_pass_possible": bool(
                        run.passed
                        and (_time.monotonic() - _gate_started) < 0.05),
                    # FU-RR45R-d: the CONTENT FINGERPRINT the gate ran
                    # against (sha of `git diff` — the worktree's merged
                    # state). duckdb-0114's rerun: six failing pre-
                    # continue gates, then the post-run runner build
                    # PASSED — with no fingerprint on either side the
                    # divergence (content-changed vs a lying incremental
                    # .o) could not self-arbitrate. Advisory; never a
                    # gate input.
                    "worktree_diff_sha": self._worktree_diff_sha(),
                },
                step_index=self.step,
            )
        if _attributed:
            # FU-PH15-7: the CONTENT-INDEPENDENCE DISCOUNT. An error the
            # PRISTINE SIDES' builds also produce never indicts the merge —
            # the era/environment class (sqlite-0117's byte-perfect buffer
            # failed the gate on preupdate-hook era errors the replayed
            # side's own build fails with). The waiver is fail-closed: any
            # side-specific error, a broken side leg, or an undecidable
            # probe keeps the indictment below unchanged.
            if self._indictment_content_independent(cmd, result, _attributed):
                self.journal.emit(
                    "compiler_indictment_content_independent",
                    {"label": label, "command": cmd,
                     "attributed_merge_errors": _attributed,
                     "tests_required": bool(self.config.tests.required)},
                    step_index=self.step,
                )
                self.out(
                    "  " + self._warn(
                        f"! {label} build errors attributed to merged "
                        f"file(s) but reproduced by the pristine sides' "
                        f"builds — environment, not the merge (indictment "
                        f"waived)"
                    )
                )
            else:
                self._last_tests_compiler_indictment = True
                # Sprint-20 S20.6: stash the indictment context so the run
                # loop's micro-CEGIS rung (before the compiler-authority
                # escalate) can repair from the SAME attributed errors.
                self._last_gate_cmd = cmd
                self._last_attributed_merge_errors = list(_attributed)
                # TRIAL-R95-a: the raw lines ride beside the
                # attributed list — see the reset-block note above
                # for the consumer split.
                self._last_gate_error_lines = list(_error_lines)
                self.journal.emit(
                    "compiler_authority_override",
                    {"label": label, "command": cmd,
                     "attributed_merge_errors": _attributed,
                     "tests_required": bool(self.config.tests.required)},
                    step_index=self.step,
                )
                self.out(
                    "  " + self._warn(
                        f"! {label} build failed with errors attributed to "
                        f"merged file(s) — escalating (compiler authority)"
                    )
                )
        # A gate that did not finish gives no verdict. It carried
        # passed=False here, and the acceptance policy read that as the
        # candidate having failed its tests.
        result.tests_timed_out = bool(run.timed_out)
        result.tests_passed = None if run.timed_out else run.passed
        # Stash the parsed verdict for the accept report (the report is written
        # after this call returns, in run()'s loop, and needs the human-readable
        # verdict like "1 test failed" / "compile error").
        self._last_test_verdict = run.verdict.summary or None
        # Test-continuity diff: tests that PASSED pre-rebase but
        # no longer pass are regressions the merge introduced — high-signal
        # counterexamples. Sharpen the verdict so the human/model sees WHICH
        # baseline tests broke, not just "tests failed".
        # s27-74 (ninth pass): ONLY diff when the run actually reached the
        # tests — a compile error or a timeout produces a partial/empty
        # passing-set, and baseline-minus-empty flags nearly every
        # baseline-passing test as a phantom regression (fed straight into
        # _observe_drift's "0% FPR" channel).
        # s27-76 (tenth pass): diff ONLY when the run reached AND completed
        # the tests (kinds passed/failed). The s27-75 list missed no_tests/
        # unknown — and the shipped default gate is bare `pytest` (no -v)
        # while baseline capture forces -v, so a failing run's parsed
        # passing-set is empty and baseline-minus-empty flags the WHOLE
        # baseline. The empty-postmerge skip inside
        # _test_continuity_regressions covers that residue.
        _continuity_valid = run.verdict is not None and run.verdict.kind in (
            "passed", "failed")
        regressions = (self._test_continuity_regressions(run.stdout, cmd)
                       if _continuity_valid else [])
        # Stash for the drift detector: _observe_drift (run after this gate)
        # reads the step's regressions as the behavioral-drift primary signal.
        # Set unconditionally — an empty list means "no regressions this step".
        self._last_continuity_regressions = list(regressions)
        if regressions:
            names = ", ".join(regressions[:5]) + (" ..." if len(regressions) > 5 else "")
            self._last_test_verdict = (
                f"{len(regressions)} test(s) that passed pre-rebase now fail: {names}"
            )
            self.journal.emit(
                "test_continuity_regressions",
                {"regressions": regressions, "label": label},
                step_index=self.step,
            )
        if not run.passed:
            # Surface the parsed verdict so the human sees *why* the tests failed
            # (compile error vs. test failure vs. timeout vs. lock contention),
            # not just the return code.
            self.out(
                "  " + self._warn(
                    f"! {label} tests failed (rc={run.returncode}): "
                    f"{run.verdict.summary or 'unknown'}"
                )
            )
            for d in run.verdict.diagnostics[:3]:
                self.out(f"      {d}")
            if regressions:
                self.out(
                    "  " + self._warn(
                        f"  test-continuity: passed pre-rebase, now failing: {names}"
                    )
                )
        # P24-P28 (S29-224): the causal/differential layer. The legacy
        # verdict stands; on a failure the SAME validator is lazily
        # evaluated against the pristine target T (cached by
        # tree+command+toolchain) and the delta classifies the failure.
        # Both interpretations ride one journal event (P28's shadow —
        # the harvest's A/B attribution without running the corpus
        # twice); the gate decision integrates the conclusion (P26/P29).
        # Capability-aware: _run_tests is duck-typed by stub hosts that
        # carry no causal layer — they run pure-legacy. causal_decides
        # is False for the side-picker probe: the probe DISCRIMINATES
        # sides with strong pass/fail evidence, and weak no-new-
        # regression evidence must not flip its 0-vs-1-passed arithmetic
        # (the shadow still journals there).
        if hasattr(self, "_causal_enabled") and self._causal_enabled():
            from capybase.causal_validation import (ValidationConclusion,
                                                    acceptance_limit,
                                                    render_diagnostic)
            causal_conclusion, delta = None, None
            try:
                causal_conclusion, delta = self._causal_gate_analysis(
                    label, cmd, run, test_cwd,
                    merged_paths=self._step_merged_paths(result))
            except Exception as exc:  # noqa: BLE001 — fail-open, always
                self.journal.emit(
                    "causal_validation_error",
                    {"error": exc_text(exc, 200)}, step_index=self.step)
            # P31 (S29-235): stability handling. A first-comparison
            # CANDIDATE_REGRESSION on a POTENTIALLY_NONDETERMINISTIC
            # validator gets ONE confirmation run of the same gate
            # (baseline is cached). Reproduction disagrees -> downgrade
            # to VALIDATION_UNKNOWN: a single flaky failure never
            # acquires authoritative causal-regression status (and never
            # arms the authority path). Deterministic validators skip
            # this — their failures reproduce or the tree changed.
            if (causal_decides and delta is not None
                    and causal_conclusion is ValidationConclusion.CANDIDATE_REGRESSION
                    and self._validator_stability(cmd)
                    == "potentially_nondeterministic"):
                self.journal.emit(
                    "causal_confirmation_started",
                    {"label": label,
                     "stability": "potentially_nondeterministic"},
                    step_index=self.step)
                run2 = self._run_test_command(cmd, cwd=test_cwd)
                # RR29-07: the confirmation re-run was bare — a
                # transient raise on exactly the flaky-validator path
                # this branch de-risks terminated the session loop.
                try:
                    conclusion2, delta2 = self._causal_gate_analysis(
                        label, cmd, run2, test_cwd, confirmation_run=True,
                        merged_paths=self._step_merged_paths(result))
                except Exception as exc:  # noqa: BLE001 — fail-open
                    # RR30-40: safe-state FIRST, emit guarded — a
                    # broken sink's raise from the old leading emit
                    # killed the loop.
                    causal_conclusion = \
                        ValidationConclusion.VALIDATION_UNKNOWN
                    conclusion2 = None
                    delta2 = None
                    try:
                        self.journal.emit(
                            "causal_confirmation_error",
                            {"label": label, "error": exc_text(exc, 200)},
                            step_index=self.step)
                    except Exception:  # noqa: BLE001 — state stands
                        pass
                if conclusion2 is ValidationConclusion.CANDIDATE_REGRESSION:
                    self.journal.emit(
                        "causal_confirmation_confirmed",
                        {"label": label},
                        step_index=self.step)
                else:
                    causal_conclusion = ValidationConclusion.VALIDATION_UNKNOWN
                    delta = delta2
                    self.journal.emit(
                        "causal_confirmation_downgrade",
                        {"label": label,
                         "confirmation": (conclusion2.value
                                          if conclusion2 else "none"),
                         "acceptance_limit": acceptance_limit(
                             ValidationConclusion.VALIDATION_UNKNOWN)},
                        step_index=self.step)
            if causal_decides and delta is not None and \
                    causal_conclusion is ValidationConclusion.CANDIDATE_REGRESSION:
                # P26/P27: a NEW candidate-only failure is a regression
                # REGARDLESS of which file reports it (the header-edit
                # class legacy location attribution structurally misses).
                # Arm the compiler-authority path with the new-only
                # diagnostics — proven candidate-caused by construction,
                # they are both the escalation evidence and the CEGIS
                # feedback (pre-existing failures never pollute it).
                # ROOT causes only (S29-234): build-driver summaries are
                # fallout of a root, not independent repair objectives.
                new_only = [render_diagnostic(d)
                            for d in delta.root_new_diagnostics[:10]]
                self._last_causal_delta = delta   # P37's loop input
                self._last_tests_compiler_indictment = True
                self._last_attributed_merge_errors = new_only
                self._last_gate_cmd = cmd
                self.journal.emit(
                    "causal_authority_override",
                    {"label": label,
                     "new_diagnostics": new_only[:5],
                     "acceptance_limit": acceptance_limit(causal_conclusion),
                     "tests_required": bool(self.config.tests.required)},
                    step_index=self.step)
            if (causal_decides and not run.passed and delta is not None
                    and causal_conclusion is ValidationConclusion.NO_NEW_REGRESSION):
                # P26: NO_NEW_REGRESSION is WEAKER evidence than a pass —
                # the gate continues, recorded as exactly that (never a
                # pass): the candidate introduced nothing the pristine
                # target lacked, wherever the diagnostic points.
                self._last_test_verdict = (
                    (self._last_test_verdict or "tests failed")
                    + " — no new regression vs the pristine target "
                      "(degraded evidence)")
                self.journal.emit(
                    "causal_gate_continue",
                    {"label": label, "conclusion": "NO_NEW_REGRESSION",
                     "acceptance_limit": acceptance_limit(
                         ValidationConclusion.NO_NEW_REGRESSION)},
                    step_index=self.step)
                self.out(
                    "  " + self._warn(
                        f"! {label} failed but introduced nothing new vs "
                        "the pristine target — continuing "
                        "(no-new-regression, degraded evidence)"))
                return True
        return run.passed

    def _run_test_command(self, cmd: str, *, cwd: str | None = None):
        """Run the test command, retrying on transient lock contention.

        cargo emits ``Blocking waiting for file lock on build directory`` when
        another cargo process holds the target/ lock — a transient condition
        unrelated to the merge. Aborting on it would reject a correct rebase;
        retrying (with a short backoff) is correct. Other verdicts are returned
        as-is for the caller to act on. Bounded to a few retries so a genuinely
        stuck lock still terminates.
        """
        import time

        max_lock_retries = 3
        backoff_seconds = 5.0
        for attempt in range(max_lock_retries + 1):
            run = self.tests.run(cmd, cwd=cwd)
            # EF+: the gate's true launch count (retries included)
            # — the charge site reads this (the _last_* stash
            # family's pattern)
            self._last_gate_launches = attempt + 1
            # s27-76: a PASSED run is never retried even if its output
            # text looks transient (a test named "*lock*" printed under -v)
            if run.passed or not run.verdict.is_transient \
                    or attempt == max_lock_retries:
                return run
            self.journal.emit(
                "tests_lock_retry",
                {"attempt": attempt + 1, "verdict": run.verdict.kind,
                 "summary": run.verdict.summary},
                step_index=self.step,
            )
            self.out(
                f"  ... {run.verdict.summary}; retrying in {backoff_seconds:.0f}s "
                f"(attempt {attempt + 1}/{max_lock_retries})"
            )
            time.sleep(backoff_seconds)
        return run

    def _resolve_test_command(self, cmd: str) -> str:
        """Resolve a (possibly language-default) test command to a real one.

        The shipped default is ``"pytest"`` (Python-centric). When that default
        is configured and the repo is a Cargo project with no pytest on PATH,
        substitute ``"cargo test"`` — a pure-Rust repo would otherwise fail
        every ``run`` at the pre-continue gate. An *explicit* command (anything
        other than the bare ``"pytest"`` default, including a user who set
        ``pre_continue = "cargo test"`` themselves) is returned unchanged:
        we never override a deliberate choice. This keeps Python repos on
        pytest (the common case) while making Rust repos work out of the box.
        """
        if cmd.strip() != "pytest":
            return cmd
        # A repo "has cargo" when the root OR any top-level subdir has a
        # Cargo.toml (workspaces: each crate lives in a subdir, no root
        # manifest). Without this, a workspace Rust repo stays on pytest and
        # fails the gate with "No such file or directory: 'pytest'".
        if not _repo_has_cargo(self.git.repo):
            return cmd
        # It's a cargo repo. Prefer ``cargo test`` UNLESS this is also a real
        # Python project (has a pyproject.toml/setup.py) — then it's a genuine
        # mixed repo and we honor the configured pytest default. The presence of
        # ``pytest`` on PATH alone is NOT enough: it may be a *different*
        # project's venv (e.g. capybase's own dev venv), not this repo's. A cargo
        # repo with stray ``.py`` utility scripts but no Python project manifest
        # is Rust-dominant → cargo test.
        if _has_python_project(self.git.repo):
            return cmd
        return "cargo test"

    def _cargo_test_cwd(self, result: StepResult, cmd: str) -> str | None:
        """The directory to run ``cargo test`` from, or None to use the repo root.

        For a ``cargo test`` invocation in a workspace (no root Cargo.toml), cargo
        can't discover the project from the workspace root — it needs to run from
        a member crate's directory. We anchor on the first conflicted file's
        nearest crate dir (the same nearest-manifest logic the cargo syntax check
        uses), so the test gate runs the crate the conflict actually touches. For
        a single-crate-at-root layout (root Cargo.toml), cargo runs fine from the
        repo root → None (the runner's default cwd).
        """
        if not cmd.strip().startswith("cargo"):
            return None
        from capybase.adapters.lsp import _has_cargo_manifest, nearest_cargo_manifest_dir

        # Root manifest → cargo discovers from the repo root; no override needed.
        if _has_cargo_manifest(str(self.git.repo)):
            return None
        # Workspace: find the crate dir to run cargo from. Anchor on the
        # conflict paths first, then the staged files (an edit-resolved step has
        # staged the resolution but has no units_by_path), then any member crate.
        # Without this fallback, a step with NO conflicts (clean apply, or a step
        # fully resolved by direct edit) leaves units_by_path empty → no path to
        # anchor on → cargo runs from the workspace root, which has no
        # Cargo.toml → ``could not find Cargo.toml`` aborts a correct rebase.
        anchor_paths: list[str] = list(result.units_by_path)
        if not anchor_paths:
            try:
                anchor_paths = self.git.staged_paths()
            except Exception:  # noqa: BLE001 - advisory
                anchor_paths = []
        for path in anchor_paths:
            crate_dir = nearest_cargo_manifest_dir(str(self.git.repo), path)
            if crate_dir is not None:
                return str(crate_dir)
        # Last resort: scan top-level subdirs for any member crate. cargo must
        # run from SOME crate dir; the workspace root has no manifest.
        try:
            for entry in self.git.repo.iterdir():
                if entry.is_dir() and (entry / "Cargo.toml").is_file():
                    return str(entry)
        except OSError:  # noqa: BLE001
            pass
        return None


def _classify_build_error_lines(
    error_lines: list[str],
    path: str,
    build_output: str | None = None,
    repo_root: str | Path | None = None,
) -> tuple[list[str], int]:
    """Split build error lines into (merge-relevant, environmental count).

    Mirrors verify_file's error localization (research §9): a whole-tree
    build compiles many TUs, and a pre-existing error in a SIBLING file is
    not caused by the merge. Returns the lines that implicate the conflict
    file (or are unparseable — conservative) plus how many were positively
    classified as sibling/-Werror/build-driver noise.

    ``build_output`` (the raw build output, its compile lines included) is
    the evidence a plain ``[-W…]`` tag is a ``-Werror`` promotion: gcc 14+
    tags hard errors by default in that shape, so the tag alone never
    excuses a conflict-file error. ``repo_root`` lets header-conflict
    attribution check whether a differently-stemmed failing TU ``#include``s
    the conflicted header.
    """
    from capybase.verification import (
        _cc_attribution,
        _is_build_driver_noise_line,
        _is_build_infra_error_line,
        _is_cc_werror_warning,
    )

    merge_lines: list[str] = []
    env_ct = 0
    for ln in error_lines:
        if _is_build_driver_noise_line(ln):
            env_ct += 1  # build-driver summary or OOM kill, not a gcc diagnostic
            continue
        # S30-4a: machinery death (the infra signatures — libtool version
        # mismatch and siblings) is environmental by doctrine; without
        # this the unparseable line fell to the conservative merge bucket
        # and raw-build callers synthesized merge-relevant CEGIS feedback
        # from it. The machinery-file guard keeps a machinery-file
        # conflict's own failures merge-relevant.
        if _is_build_infra_error_line(ln, path):
            env_ct += 1
            continue
        if _is_cc_werror_warning(ln, build_output):
            env_ct += 1
            continue
        if _cc_attribution(
            ln, path, repo_root=repo_root, build_output=build_output
        ) == "sibling":
            env_ct += 1
            continue
        merge_lines.append(ln)  # conflict-file error, or unparseable
    return merge_lines, env_ct


def _is_compile_flavored_failure(hard_failures) -> bool:
    """True when a failure came from a whole-file COMPILE gate.

    The whole-side repair rung's trigger: cargo check, the Phase-2 build
    test, or a build-branch failure inside verify_file (all tagged
    ``detail.source="whole_file_build"`` at emission, the sprint-19 D5
    rule — no message string-matching for the tagged paths). Standalone
    parse/splice-coherence failures (brace imbalance, py_compile,
    standalone rustc) are deliberately excluded: those are the
    deterministic/CEGIS repairs' territory, and a pristine-side swap must
    not preempt them.
    """
    for f in hard_failures or []:
        v = getattr(f, "validator", "") or ""
        d = getattr(f, "detail", None) or {}
        if isinstance(d, dict) and d.get("source") == "whole_file_build":
            return True
        if v == "build_test":
            return True
        if v == "syntax" and (getattr(f, "message", "") or "").startswith(
                "cargo check"):
            return True
    return False


def _repo_has_cargo(repo_root: Path) -> bool:
    """Whether ``repo_root`` is (part of) a Cargo project.

    True when the root OR any immediate top-level subdirectory contains a
    ``Cargo.toml``. The subdir check handles Cargo WORKSPACES, where each member
    crate lives in its own subdirectory and there's no root manifest. Only one
    level deep is scanned: a workspace's member crates sit directly under the
    root, and a deeper scan risks matching an unrelated vendored crate. Used by
    the auto-substitution of ``cargo test`` for the default ``pytest`` test gate.
    """
    if (repo_root / "Cargo.toml").is_file():
        return True
    try:
        for entry in repo_root.iterdir():
            if entry.is_dir() and (entry / "Cargo.toml").is_file():
                return True
    except OSError:  # noqa: BLE001 - unreadable dir → treat as no cargo
        return False
    return False


def _has_python_project(repo_root: Path) -> bool:
    """Whether ``repo_root`` is a real Python project (vs stray ``.py`` scripts).

    True when a Python project manifest is present at the root (``pyproject.toml``
    or ``setup.py``). These are the conventional markers a Python project declares
    its build/test setup; their absence means stray ``.py`` utility scripts don't
    constitute a Python project. Used to distinguish a genuine mixed repo (cargo +
    Python → honor the configured pytest) from a Rust-dominant repo with incidental
    ``.py`` files (→ cargo test).
    """
    return (repo_root / "pyproject.toml").is_file() or (
        repo_root / "setup.py"
    ).is_file()
