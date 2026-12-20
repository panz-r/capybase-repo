"""Compiler-authority override at the final gate — sprint-19 P4 (D4).

protobuf-0065: the final pre_continue build completed with rc=2 — the
merge's real compile defect surfaced in make's output — but the verdict
parsed as ``unknown`` with empty diagnostics, and with
``tests.required=False`` the advisory gate let a build-broken merge ship
(sim 0.997). Two hardenings tested here:

1. Make-output parsing: error-carrying lines surface as diagnostics in
   the tests_finished event even when the runner's verdict parser found
   none.
2. Strict positive attribution: when the gate command IS a build and
   error lines positively locate in a file the session wrote, the gate
   escalates regardless of tests.required (compiler authority).
   Unattributable failures (sibling files, driver summaries, timeouts,
   unparseable lines) keep the advisory behavior.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.orchestrator import Orchestrator, _phase2_fallback_build_cmd


class _RecJournal:
    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def emit(self, event, payload, **_kw):
        self.events.append((event, payload))


class _StubOrch(Orchestrator):
    """Just enough orchestrator for _run_tests; no git, no engine."""

    def __init__(self, *, tests_required=False, pre_continue="make -j4"):
        self.journal = _RecJournal()
        self.step = 1
        from capybase.cost_ledger import CostLedger
        self.cost_ledger = CostLedger(self.journal)
        self.config = SimpleNamespace(
            tests=SimpleNamespace(
                required=tests_required, pre_continue=pre_continue,
                suite=None))  # the declared field: no suite stage
        self._last_tests_compiler_indictment = False

    def out(self, msg):
        pass

    def _warn(self, msg):
        return msg

    def _resolve_test_command(self, cmd):
        return cmd

    def _cargo_test_cwd(self, result, cmd):
        return None

    def _test_continuity_regressions(self, stdout, cmd):
        return []


def _run(cmd_output: str, *, rc=2, passed=False, kind="unknown",
         diagnostics=None, timed_out=False):
    return SimpleNamespace(
        passed=passed, returncode=rc, timed_out=timed_out,
        verdict=SimpleNamespace(
            kind=kind, summary="unknown", diagnostics=diagnostics or []),
        stdout=cmd_output, stderr="",
    )


def _result(paths=("src/text_format.cc",)):
    return SimpleNamespace(
        units_by_path={p: [] for p in paths}, escalated=False, reason="")


def _attach(orch, run):
    orch._run_test_command = lambda cmd, *, cwd=None: run
    return orch


# ---------------------------------------------------------------------------
# _phase2_fallback_build_cmd — the build-gate recognition
# ---------------------------------------------------------------------------

def test_build_cmd_recognition():
    assert _phase2_fallback_build_cmd("make -j4") == "make -j4"
    assert _phase2_fallback_build_cmd("./configure && make -j4").endswith("make -j4")
    assert _phase2_fallback_build_cmd("cmake --build build") == "cmake --build build"
    assert _phase2_fallback_build_cmd("true") == ""
    assert _phase2_fallback_build_cmd("pytest") == ""


# ---------------------------------------------------------------------------
# Attribution + override in _run_tests
# ---------------------------------------------------------------------------

def test_attributed_in_file_error_fails_gate_under_advisory():
    # 0065's shape: make rc=2, gcc error line in the merged file
    run = _run(
        "make[1]: Entering directory\n"
        "  CC src/text_format.cc\n"
        "src/text_format.cc:2553:41: error: 'kUtf8DebugString' was not "
        "declared in this scope\n"
        "make[1]: *** [Makefile:1234: src/text_format.o] Error 1\n"
    )
    orch = _attach(_StubOrch(tests_required=False), run)
    ok = orch._run_tests("pre_continue", _result())
    assert ok is False
    assert orch._last_tests_compiler_indictment is True
    override = [p for e, p in orch.journal.events
                if e == "compiler_authority_override"]
    assert override and override[0]["tests_required"] is False
    assert override[0]["attributed_merge_errors"]
    # D4.1: the diagnostics surfaced despite the empty parsed verdict
    fin = [p for e, p in orch.journal.events if e == "tests_finished"][0]
    assert fin["diagnostics"]
    assert fin["build_gate"] is True


def test_sibling_error_respects_advisory():
    run = _run(
        "tool/lemon.c:88:12: error: use of undeclared thing\n"
        "make: *** [Makefile:1: all] Error 2\n"
    )
    orch = _attach(_StubOrch(tests_required=False), run)
    ok = orch._run_tests("pre_continue", _result())
    assert ok is False  # run.passed is False — but...
    assert orch._last_tests_compiler_indictment is False  # ...no override


def test_a_gate_that_attributes_nothing_leaves_no_stale_attributed_list():
    """The attributed-error list and the gate command are written only
    inside the indictment and causal arms. A gate that fails WITHOUT either
    firing - a sibling-only failure - wrote neither, so the previous gate's
    list and command stood. The seam capture stored that list as the
    composition that stalled, and the stall path, the context-fault round
    and micro-CEGIS picked their paths and windows from another step's
    diagnostics.

    Two gates on one orchestrator: the first attributes a real in-file
    error; the second fails on a sibling file only. After the second, the
    gate may not still be carrying the first gate's errors."""
    indicting = _run(
        "src/text_format.cc:2553:41: error: 'kUtf8DebugString' was not "
        "declared in this scope\n"
        "make[1]: *** [Makefile:1234: src/text_format.o] Error 1\n"
    )
    orch = _attach(_StubOrch(tests_required=False), indicting)
    orch._run_tests("pre_continue", _result())
    assert orch._last_tests_compiler_indictment is True
    assert orch._last_attributed_merge_errors            # populated by gate 1
    assert orch._last_gate_cmd

    sibling_only = _run(
        "tool/lemon.c:88:12: error: use of undeclared thing\n"
        "make: *** [Makefile:1: all] Error 2\n"
    )
    _attach(orch, sibling_only)
    orch._run_tests("pre_continue", _result())
    assert orch._last_tests_compiler_indictment is False
    assert orch._last_attributed_merge_errors == [], (
        "the previous gate's attributed errors survived a gate that "
        "attributed nothing")
    assert orch._last_gate_cmd is None

    # and a third gate that attributes again records ITS OWN errors
    _attach(orch, indicting)
    orch._run_tests("pre_continue", _result())
    assert orch._last_attributed_merge_errors
    assert any("kUtf8DebugString" in str(e)
               for e in orch._last_attributed_merge_errors)


def test_unparseable_lines_never_trigger_override():
    run = _run("something went error wrong\n")
    orch = _attach(_StubOrch(tests_required=False), run)
    orch._run_tests("pre_continue", _result())
    assert orch._last_tests_compiler_indictment is False


def test_timeout_respects_advisory():
    run = _run("", timed_out=True)
    orch = _attach(_StubOrch(tests_required=False), run)
    orch._run_tests("pre_continue", _result())
    assert orch._last_tests_compiler_indictment is False


def test_non_build_command_never_overrides():
    run = _run("src/text_format.cc:1:1: error: boom\n")
    orch = _attach(
        _StubOrch(tests_required=False, pre_continue="pytest"), run)
    orch._run_tests("pre_continue", _result())
    assert orch._last_tests_compiler_indictment is False


def test_passing_build_sets_no_indictment():
    run = _run("", rc=0, passed=True, kind="pass")
    orch = _attach(_StubOrch(), run)
    ok = orch._run_tests("pre_continue", _result())
    assert ok is True
    assert orch._last_tests_compiler_indictment is False


def test_required_gate_still_fails_normally():
    run = _run("some test failure\n", kind="test_failure",
               diagnostics=["test_x failed"])
    orch = _attach(_StubOrch(tests_required=True), run)
    ok = orch._run_tests("pre_continue", _result())
    assert ok is False
    # no attribution, no override event — the required path is unchanged
    assert orch._last_tests_compiler_indictment is False


# ---------------------------------------------------------------------------
# FU-PH15-7 — the content-independence discount. The sqlite-0117 shape:
# the byte-perfect buffer's gate failure attributes by the span rule, but
# the error is UNAVOIDABLE content — the pristine sides' builds produce it
# too. An error the sides also produce never indicts the merge; the
# failure rides the advisory path (the session completes; the census row
# separates resolver from environment by the escalated flag).
# ---------------------------------------------------------------------------

def _ci_attach(orch, run, side_outputs, sides, merged_bytes, path):
    """The full fake: the merged gate fails with attributed errors, the
    pristine side texts exist, and each side leg's gate run returns its
    queued output (current leg first, replayed second)."""
    import pathlib
    _attach(orch, run)
    repo = pathlib.Path(orch.git.repo)
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_bytes(merged_bytes)
    calls = {"n": 0}

    def _raw(cmd):
        out = side_outputs[min(calls["n"], len(side_outputs) - 1)]
        calls["n"] += 1
        return False, out

    orch._run_raw_test = _raw
    orch._stall_stage_sides = lambda p: sides
    return orch, calls


def _ci_stub(tmp_path):
    orch = _StubOrch(tests_required=False)
    # the waiver's side probes write each pristine side and hand the
    # merged bytes back through the backend's write; the fake answers it
    # with a plain write under the repo
    orch.git = SimpleNamespace(
        repo=str(tmp_path),
        write_worktree_file=lambda path, data:
        (tmp_path / path).write_bytes(data),
        # the causal repair reads the index before it attempts anything:
        # a transactional repair declines over an unmerged one
        unmerged_paths=lambda: [])
    return orch


_ERA_ERR = ("src/vdbe.c:753:6: error: 'iMeta' undeclared here "
            "(not in a function)")


def test_fu_ph15_7_content_independent_indictment_waived(tmp_path):
    """THE victim: the attributed error (normalized — locations stripped)
    appears in BOTH side legs' outputs at DIFFERENT line numbers — the
    gate measured the environment, not the merge. The indictment is
    waived: the flag stays False, the waiver event journals, no override
    event fires, and the gate still failed (the advisory path decides)."""
    orch = _ci_stub(tmp_path)
    run = _run(
        "make[1]: Entering directory\n"
        f"{_ERA_ERR}\n"
        "make[1]: *** [Makefile:9: src/vdbe.lo] Error 1\n")
    # the SAME error at different locations on each side (the era class
    # shifts lines between texts — the normalization is load-bearing)
    side_cur = "src/vdbe.c:640:2: error: 'iMeta' undeclared here (not in a function)\n"
    side_rep = "src/vdbe.c:801:9: error: 'iMeta' undeclared here (not in a function)\n"
    orch, calls = _ci_attach(
        orch, run, [side_cur, side_rep],
        {"current": "int vdbe_old;\n", "replayed": "int vdbe_new;\n"},
        b"int vdbe_merged;\n", "src/vdbe.c")
    ok = orch._run_tests("pre_continue", _result(("src/vdbe.c",)))
    assert ok is False                     # the gate still failed
    assert orch._last_tests_compiler_indictment is False   # ...but waived
    events = [e for e, _ in orch.journal.events]
    assert "compiler_indictment_content_independent" in events
    assert "compiler_authority_override" not in events
    assert calls["n"] == 2                 # both side legs ran


def test_fu_ph15_7_side_specific_error_still_indicts(tmp_path):
    """CONTROL: the sides build clean (or fail differently) — the
    attributed error is merge-specific; today's indictment fires with the
    fakes PRESENT (they must not accidentally waive)."""
    orch = _ci_stub(tmp_path)
    run = _run(f"{_ERA_ERR}\n")
    orch, _ = _ci_attach(
        orch, run, ["all good\n", "make: *** [Makefile:1: all] Error 2\n"],
        {"current": "int a;\n", "replayed": "int b;\n"},
        b"int c;\n", "src/vdbe.c")
    orch._run_tests("pre_continue", _result(("src/vdbe.c",)))
    assert orch._last_tests_compiler_indictment is True
    events = [e for e, _ in orch.journal.events]
    assert "compiler_authority_override" in events
    assert "compiler_indictment_content_independent" not in events


def test_fu_ph15_7_partial_sharing_still_indicts(tmp_path):
    """TOTAL sharing only (the FU-PH15-2 law): one attributed error is
    side-shared, the other is merge-specific — the indictment stands."""
    orch = _ci_stub(tmp_path)
    run = _run(
        f"{_ERA_ERR}\n"
        "src/vdbe.c:99:1: error: 'DroppedByMerge' undeclared here\n")
    shared = "src/vdbe.c:640:2: error: 'iMeta' undeclared here (not in a function)\n"
    orch, _ = _ci_attach(
        orch, run, [shared, shared],
        {"current": "int a;\n", "replayed": "int b;\n"},
        b"int c;\n", "src/vdbe.c")
    orch._run_tests("pre_continue", _result(("src/vdbe.c",)))
    assert orch._last_tests_compiler_indictment is True


def test_fu_ph15_7_broken_side_leg_fails_closed(tmp_path):
    """A missing side text proves nothing — today's indictment (the
    FU-PH15-2 broken-leg law, fail-closed)."""
    orch = _ci_stub(tmp_path)
    run = _run(f"{_ERA_ERR}\n")
    _attach(orch, run)
    # no _stall_stage_sides fake, no real git sides on the stub — the
    # probe must fail closed, never crash the gate
    orch._stall_stage_sides = lambda p: None
    orch._run_raw_test = lambda cmd: (_ for _ in ()).throw(
        AssertionError("a broken side leg must not run the gate"))
    orch._run_tests("pre_continue", _result(("src/vdbe.c",)))
    assert orch._last_tests_compiler_indictment is True
    events = [e for e, _ in orch.journal.events]
    assert "compiler_authority_override" in events


def test_fu_ph15_7_worktree_restored_after_probe(tmp_path):
    """The probe's write-run-restore discipline: the merged worktree
    bytes are byte-exact after the side legs ran (the frame-probe
    doctrine; the finally restores even when a leg declines mid-way)."""
    orch = _ci_stub(tmp_path)
    run = _run(f"{_ERA_ERR}\n")
    import pathlib
    merged = b"int vdbe_merged;\nint second;\n"
    # the SECOND leg's side text is empty — the probe returns False
    # mid-way through the finally path
    orch, _ = _ci_attach(
        orch, run, ["out\n", "out2\n"],
        {"current": "int side_cur;\n", "replayed": ""},
        merged, "src/vdbe.c")
    orch._run_tests("pre_continue", _result(("src/vdbe.c",)))
    assert orch._last_tests_compiler_indictment is True   # fail-closed
    assert (pathlib.Path(str(tmp_path)) / "src/vdbe.c").read_bytes() == merged

def test_fu_ph15_7r_transport_shaped_step_waives(tmp_path):
    """THE VALIDATION RUN'S LIVE VICTIM (sqlite-0117, both gate rounds):
    the StepResult carries an EMPTY units_by_path — the rescue/transport
    arms return fresh StepResults, and _transport_landing_gate's synth is
    units-less BY DESIGN — while the step's conflict paths name the
    merged file. The waiver read only the result channel, so it declined
    in microseconds (266µs/141µs between the gate and indictment journal
    lines — no git subprocess, no side build ever ran) and the indictment
    fired on the very errors the sides would have reproduced. Pre-fix
    this exact shape indicts with ZERO side legs run; post-fix the
    FU-PH15-1b union law sources the paths and the probe runs."""
    orch = _ci_stub(tmp_path)
    run = _run(f"{_ERA_ERR}\n")
    side_cur = "src/vdbe.c:640:2: error: 'iMeta' undeclared here (not in a function)\n"
    side_rep = "src/vdbe.c:801:9: error: 'iMeta' undeclared here (not in a function)\n"
    orch, calls = _ci_attach(
        orch, run, [side_cur, side_rep],
        {"current": "int vdbe_old;\n", "replayed": "int vdbe_new;\n"},
        b"int vdbe_merged;\n", "src/vdbe.c")
    # the transport shape: the result channel is EMPTY, the step's
    # conflict paths (captured at step start) carry the merged path
    orch._step_conflict_paths = ("src/vdbe.c",)
    orch._run_tests("pre_continue", _result(()))
    assert calls["n"] == 2                 # both side legs RAN (pre-fix: 0)
    assert orch._last_tests_compiler_indictment is False
    events = [e for e, _ in orch.journal.events]
    assert "compiler_indictment_content_independent" in events
    assert "compiler_authority_override" not in events


def test_fu_ph15_7r_units_state_alone_sources_the_probe(tmp_path):
    """CONTROL-sibling of the union: the orchestrator's own
    _units_by_path state (the unit loop's accumulation) sources the
    probe when the result channel is empty — the dict arm of the same
    union, one source alone is enough (the live step-1 plan-rescue
    shape had ONLY _step_conflict_paths set: _resolve_step's rescue
    arm returns at 18921, BEFORE _gather_step at 18928, so the unit
    loop — and with it _units_by_path — never ran)."""
    orch = _ci_stub(tmp_path)
    run = _run(f"{_ERA_ERR}\n")
    shared = "src/vdbe.c:640:2: error: 'iMeta' undeclared here (not in a function)\n"
    orch, calls = _ci_attach(
        orch, run, [shared, shared],
        {"current": "int vdbe_old;\n", "replayed": "int vdbe_new;\n"},
        b"int vdbe_merged;\n", "src/vdbe.c")
    orch._units_by_path = {"src/vdbe.c": []}
    orch._run_tests("pre_continue", _result(()))
    assert calls["n"] == 2                 # pre-fix: 0 — instant decline
    assert orch._last_tests_compiler_indictment is False
    events = [e for e, _ in orch.journal.events]
    assert "compiler_indictment_content_independent" in events


def test_fu_ph15_7r_no_channel_at_all_still_fails_closed(tmp_path):
    """CONTROL: every channel empty — the waiver declines before any
    probe (nothing to stage), and attribution has nothing to map either
    (the S30-183 synth doctrine: an unattributable failure rides the
    advisory path), so NEITHER the waiver NOR the indictment fires."""
    orch = _ci_stub(tmp_path)
    run = _run(f"{_ERA_ERR}\n")
    orch, calls = _ci_attach(
        orch, run, ["x\n", "x\n"],
        {"current": "int a;\n", "replayed": "int b;\n"},
        b"int c;\n", "src/vdbe.c")
    orch._run_tests("pre_continue", _result(()))
    assert calls["n"] == 0                 # declined before any probe
    assert orch._last_tests_compiler_indictment is False
    events = [e for e, _ in orch.journal.events]
    assert "compiler_indictment_content_independent" not in events
    assert "compiler_authority_override" not in events


# ---------------------------------------------------------------------------
# RR3-01/02 (Round 12) — the union law extracted (_step_merged_paths) and
# extended to EVERY merged-paths consumer: the stall path's single-file
# arm, the frame fork, and micro-CEGIS's rollback snapshots were blind on
# transport/rescue steps (result.units_by_path empty by design there).
# ---------------------------------------------------------------------------

def _union_stub(tmp_path, conflict_paths=(), units_state=None):
    orch = _ci_stub(tmp_path)
    orch._step_conflict_paths = tuple(conflict_paths)
    if units_state is not None:
        orch._units_by_path = units_state
    return orch


def test_rr3_union_law_helper_channels():
    """The helper itself: result ∪ unit-loop state ∪ step conflict
    paths, deduped, order-stable; empty everywhere -> []."""
    orch = _union_stub(None)
    assert orch._step_merged_paths(_result(("a.py",))) == ["a.py"]
    orch._units_by_path = {"b.py": []}
    orch._step_conflict_paths = ("a.py", "c.py")
    assert orch._step_merged_paths(_result(("a.py",))) == [
        "a.py", "b.py", "c.py"]
    assert orch._step_merged_paths(_result(())) == ["b.py", "a.py", "c.py"]


def test_rr3_stall_path_arms_on_transport_shaped_steps(tmp_path):
    """RR3-01 leg A (fails pre-fix): _stall_attributed_path returned
    None on a units-less result — the single-file arm (the v1.1
    fallback: EXACTLY ONE merged path arms on it, the feasibility
    probes are the safety) never fired on transport/rescue steps.
    Post-fix the step's conflict path arms the fork."""
    orch = _union_stub(tmp_path, conflict_paths=("src/vdbe.c",))
    assert orch._stall_attributed_path(_result(())) == "src/vdbe.c"


def test_rr3_stall_path_multi_channel_conflict_path_declines(tmp_path):
    """CONTROL: two channels naming DIFFERENT paths stays multi-file —
    the fork requires exactly-one to arm without a positive
    attribution (today's decline, unchanged)."""
    orch = _union_stub(tmp_path, conflict_paths=("a.c", "b.c"))
    orch._last_attributed_merge_errors = []
    assert orch._stall_attributed_path(_result(())) is None


def test_rr3_stall_path_arms_on_the_seams_own_diagnostics(tmp_path):
    """A declined reopen leaves its own attributed errors on the live
    stashes. The fork's path attribution reads the seam's capture, as its
    probes do: the live list describes a tree that is gone."""
    orch = _union_stub(tmp_path, conflict_paths=("src/vdbe.c", "src/other.c"))
    orch._seam_entry_diagnostics = [_ERA_ERR]
    orch._last_attributed_merge_errors = ["src/other.c:9:9: error: a declined one's"]
    assert orch._stall_attributed_path(_result(())) == "src/vdbe.c"


def test_rr3_stall_path_falls_to_the_live_errors_without_a_seam_capture(tmp_path):
    """No capture of the seam (a run that never made one, or one that
    captured nothing): the live errors stand in, as before."""
    orch = _union_stub(tmp_path, conflict_paths=("src/vdbe.c", "src/other.c"))
    orch._seam_entry_diagnostics = []
    orch._last_attributed_merge_errors = [_ERA_ERR]
    assert orch._stall_attributed_path(_result(())) == "src/vdbe.c"


def test_rr3_every_merged_paths_consumer_reads_the_union():
    """WIRING (the F-01/F-24 getsource precedent): the stall path,
    the frame fork, micro-CEGIS, the attribution, and the waiver all
    source merged paths through _step_merged_paths — and the three
    RR3 sites no longer carry a bare result-channel read."""
    import importlib
    import inspect
    import re
    from capybase.orchestrator import Orchestrator

    def body_source(name):
        """The seat's own source — or, where the method is one delegation
        (its docstring names the home), the body's source in that home."""
        src = inspect.getsource(getattr(Orchestrator, name))
        m = re.search(r"\(the body is\s+(\w+)\.(\w+)\)", src)
        if m is None:
            return src
        home = importlib.import_module("capybase." + m.group(1))
        return inspect.getsource(getattr(home, m.group(2)))

    for name in ("_stall_attributed_path", "_try_stall_frame_fork",
                 "_try_micro_cegis", "_attribute_gate_errors",
                 "_indictment_content_independent"):
        src = body_source(name)
        assert "_step_merged_paths(" in src, name
        assert 'list(getattr(result, "units_by_path", {}) or {})' \
            not in src, f"{name} still reads the bare result channel"


def test_rr4_17_pre_continue_stash_spares_union_resolved(tmp_path):
    """RR4-17 (fails pre-fix at the classification): rescue/transport
    arms produce fresh StepResults whose units_by_path is EMPTY — the
    step's resolved paths live in the unit-loop accumulation and the
    step conflict paths. The pre-continue stash's old result-channel-only
    exclusion classified EVERY dirty file as non-resolution and stashed
    the step's own resolutions away (the continue shipped without them).
    The union (deliberately NOT step_scoped: a membership filter over a
    fresh dirty list — a stale extra entry is inert, a missing resolved
    path loses the resolution) spares them."""
    orch = _union_stub(tmp_path, units_state={"src/resolved.c": []})
    orch._step_conflict_paths = ("src/resolved.c",)
    result = _result(())                      # the transport shape: empty channel
    dirty = ["src/resolved.c", "config.h.in"]  # resolution + build artifact
    # RR43-47 (RF-878): the PRODUCTION filter (extracted as
    # _continue_stash_files) — the old test computed the same set
    # algebra inline, so an inverted or drifted production filter
    # (or its advisory swallow stashing everything) was invisible
    stash = orch._continue_stash_files(result, dirty)
    assert stash == ["config.h.in"]           # only the artifact is stashed


def test_rr4_18_causal_repair_and_validation_read_the_union():
    """RR4-18 WIRING (the getsource precedent): _try_causal_repair's
    graph path set (and its transaction snapshot's initial file set)
    plus _run_tests' TWO causal gate analyses (the first comparison and
    the stability confirmation rerun) all starve on transport-shaped
    steps when they read the result channel alone — units_by_path is
    EMPTY there by design, the paths live in the unit-loop
    accumulation and the step conflict paths."""
    import inspect
    from capybase.orchestrator import Orchestrator
    for name in ("_try_causal_repair", "_run_tests"):
        src = inspect.getsource(getattr(Orchestrator, name))
        assert "self._step_merged_paths(result)" in src, name
        assert 'getattr(result, "units_by_path"' not in src, (
            f"{name} still reads the bare result channel")


class _CaptureAbort(Exception):
    """Stops _try_causal_repair right after the graph's candidate set
    is observable (the snapshot capture) — the loop's rounds are not
    this test's subject."""


def test_rr4_18_transport_step_paths_reach_the_causal_context(tmp_path):
    """RR4-18 CONTRACT — RR43-46 (RF-887) re-authored: the old test
    computed the union IN THE TEST (set algebra that cannot fail once
    the helper assert holds) and never invoked _try_causal_repair, so
    a starved feed (the exact defect RR4-18 fixed) stayed green. This
    drive runs the REAL _try_causal_repair on a transport-shaped step
    (empty result channel) and asserts the graph's candidate set —
    captured at the snapshot the loop actually takes — carries the
    step's merged files ∪ the root diagnostics' paths, not diag-only.
    """
    from capybase.causal_validation import Diagnostic

    orch = _union_stub(tmp_path, units_state={"src/merged.c": []})
    orch._step_conflict_paths = ("src/merged.c",)
    orch._last_gate_cmd = "make -j4"
    orch._last_causal_delta = SimpleNamespace(
        root_new_diagnostics=[
            Diagnostic(tool="gcc", message="error: 'x' undeclared",
                       path="src/diag.c", symbol="x")])
    captured: list[list[str]] = []

    def _snap(paths):
        captured.append(list(paths))
        raise _CaptureAbort()

    orch._snapshot_candidate_state = _snap
    try:
        orch._try_causal_repair(_result(()))
    except _CaptureAbort:
        pass
    assert captured, "the causal loop reached its graph snapshot"
    assert captured[0] == ["src/diag.c", "src/merged.c"], captured[0]


def test_rr4_17_run_reads_the_union_at_the_stash_site():
    """WIRING (the RR3 getsource precedent, targeted at the site): the
    continue-stash block inside run() classifies through the union —
    the bare `set(result.units_by_path.keys())` read is gone.
    RR43-47: the filter is now the NAMED _continue_stash_files helper
    (extracted so the law is drivable) — the site calls it, and the
    helper carries the union read."""
    import inspect
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._run_inner)  # RR29-61 seam
    assert "self._continue_stash_files(" in src
    assert "dirty_tracked_files()" in src
    assert "set(result.units_by_path.keys())" not in src
    helper = inspect.getsource(Orchestrator._continue_stash_files)
    assert "self._step_merged_paths(result)" in helper


def test_rr3_review_stale_prior_step_path_breaks_no_count(tmp_path):
    """THE RR3-01 LANDING'S REVIEW VICTIM: _units_by_path accumulates
    ACROSS steps (never cleared), and the stall path's exactly-one arm
    COUNTS paths — a stale prior-step path plus this step's single
    conflict path read as TWO under the full union, declining the
    fork's single-file arm on multi-step rebases where it used to
    fire. The stall path reads STEP-SCOPED channels only; the stale
    channel stays available to name-based consumers."""
    orch = _union_stub(tmp_path, conflict_paths=("src/this_step.c",))
    orch._units_by_path = {"src/prior_step.c": []}   # cross-step stale
    assert orch._stall_attributed_path(_result(())) == "src/this_step.c"
    # the full union (name-based consumers) still sees both channels
    assert orch._step_merged_paths(_result(())) == [
        "src/prior_step.c", "src/this_step.c"]


def test_rr3_04_indictment_sets_under_required_gates():
    """RR3-04's PREMISE (the load-bearing pin): the compiler indictment
    sets under tests.required=True — a required gate that runs a build
    fails with attributed compile errors just like an advisory one, so
    the `not required` exclusion starved micro-CEGIS on exactly the
    production CI shape, sending trivial breakages to the LLM causal
    loop or the escalate instead of the deterministic-first rung."""
    orch = _StubOrch(tests_required=True)
    run = _run(f"{_ERA_ERR}\n")
    orch = _attach(orch, run)
    orch._run_tests("pre_continue", _result(("src/vdbe.c",)))
    assert orch._last_tests_compiler_indictment is True


def test_rr3_04_the_rung_is_indiction_only():
    """WIRING (getsource precedent): the micro-CEGIS rung's condition
    carries no `not tests.required` exclusion — the attribution is the
    shape gate; the re-gate (the same pre_continue command via
    _run_tests) is the policy guarantee."""
    import inspect
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._run_inner)  # RR29-61 seam
    needle = "and self._try_micro_cegis(result)):"
    i = src.index(needle)
    block = src[i - 200:i + len(needle)]
    assert "not self.config.tests.required" not in block
    assert "_last_tests_compiler_indictment" in block
    assert block.count("self._try_") == 1        # the rung's own condition alone


def test_rr3_05_the_unit_brief_rides_the_step(tmp_path):
    """RR3-05 (LOW, telemetry): _m15_unit_brief omitted step=, so every
    investigation event under the unit seat journaled step_index=None —
    off the rebase timeline. The merge-site sibling already passed it.
    Behavioral pin: a recording investigator sees the kwarg."""
    orch = _ci_stub(tmp_path)
    orch.step = 7
    seen = {}

    class _Inv:
        unit_states = {}

        def brief_for(self, unit, *, step=None):
            seen["step"] = step
            return "brief"

    orch._m15_investigator = _Inv()
    orch._cascade_mechanism = lambda name, fn, unit: fn(unit)

    class _U:
        unit_id = "x.c:1:0"
        path = "x.c"

    assert orch._m15_unit_brief(_U()) == "brief"
    assert seen["step"] == 7


def test_rr5_28_single_sided_conflicts_reach_the_path_channel():
    """RR5-28 (fails pre-fix): _step_conflict_paths recorded only the
    BOTH-SIDED paths (the blob dict's membership leaked into the path
    channel) — a delete/modify path in conflict was invisible to every
    _step_merged_paths consumer: the gate-error attribution, the
    indictment waiver, the RR4-17 stash exclusion, the stall path. The
    channel now carries every unmerged path; the BLOBS capture stays
    both-sides-only (the line invariant needs both sides)."""
    from types import SimpleNamespace as NS
    from capybase.orchestrator import Orchestrator

    def _read_stage(p, stage):
        if p == "src/deleted.c" and stage == 3:
            raise FileNotFoundError("delete/modify: no stage 3")
        return b"side"

    orch = NS(git=NS(
        unmerged_paths=lambda: ["src/both.c", "src/deleted.c"],
        read_stage_blob=_read_stage), _step_conflict_paths=())
    cap = Orchestrator._capture_both_sides_for_step(orch)
    assert list(cap) == ["src/both.c"]          # blobs: both-sides only
    assert orch._step_conflict_paths == [
        "src/both.c", "src/deleted.c"]          # paths: every unmerged


def test_a_failed_step_start_capture_leaves_no_prior_step_paths():
    """A failed capture is NO paths, not the previous step's. The
    capture is advisory and swallows the unmerged listing's failure
    (it raises through the raw runner on a failure or a timeout); it
    used to return None with the last successful capture still in
    place, and the step then ran its attribution, its gate's
    owned-path set and the stash filter on another step's paths."""
    from types import SimpleNamespace as NS
    from capybase.git_backend import GitError
    from capybase.orchestrator import Orchestrator

    def _raise():
        raise GitError("git ls-files timed out (>30s)")

    orch = NS(git=NS(unmerged_paths=_raise),
              _step_conflict_paths=("src/prev.c",))
    assert Orchestrator._capture_both_sides_for_step(orch) is None
    assert list(orch._step_conflict_paths) == []


def test_a_failed_capture_does_not_step_scope_the_stash_filter(tmp_path):
    """The stash filter keeps the un-step-scoped union after a failed
    capture. A step a rescue or transport arm resolved carries no
    units in its result, and the union's step-scoped read drops the
    unit-loop accumulation — so on a transport-shaped step with the
    capture empty that read names nothing and the step's own
    resolution is stashed away (RR4-17's defect). The union still
    spares it; the filter is step-scoped only once the capture can be
    relied on."""
    from capybase.git_backend import GitError
    from capybase.orchestrator import Orchestrator

    def _raise():
        raise GitError("git ls-files timed out (>30s)")

    orch = _union_stub(tmp_path, units_state={"src/resolved.c": []},
                       conflict_paths=("src/prev.c",))
    orch.git.unmerged_paths = _raise
    assert Orchestrator._capture_both_sides_for_step(orch) is None
    result = _result(())                       # the transport shape
    assert orch._step_merged_paths(result, step_scoped=True) == []
    dirty = ["src/resolved.c", "config.h.in"]  # resolution + build artifact
    assert orch._continue_stash_files(result, dirty) == ["config.h.in"]


def test_a_failed_restore_in_the_waiver_names_the_file(tmp_path, monkeypatch):
    """The waiver puts each pristine side's text into the merged files and
    writes the merged texts back afterwards. A restore that failed (a full
    disk) declined the waiver correctly and said nothing, while the merged
    file now held a pristine side's text. The path and the error are
    journaled; the waiver is still declined, so today's indictment stands."""
    import pathlib
    orch = _ci_stub(tmp_path)
    run = _run("make[1]: Entering directory\n" f"{_ERA_ERR}\n")
    side_cur = "src/vdbe.c:640:2: error: 'iMeta' undeclared here (not in a function)\n"
    side_rep = "src/vdbe.c:801:9: error: 'iMeta' undeclared here (not in a function)\n"
    merged = b"int vdbe_merged;\n"
    orch, _calls = _ci_attach(
        orch, run, [side_cur, side_rep],
        {"current": "int vdbe_old;\n", "replayed": "int vdbe_new;\n"},
        merged, "src/vdbe.c")
    real = pathlib.Path.write_bytes

    def _no_room(self, data):
        if data == merged:                 # the write-back of the merged text
            raise OSError(28, "No space left on device")
        return real(self, data)

    monkeypatch.setattr(pathlib.Path, "write_bytes", _no_room)
    ok = orch._run_tests("pre_continue", _result(("src/vdbe.c",)))
    assert ok is False
    assert orch._last_tests_compiler_indictment is True   # fail closed
    events = [p for e, p in orch.journal.events
              if e == "indictment_waiver_restore_failed"]
    assert events, "the failed restore is not journaled"
    assert events[0]["path"] == "src/vdbe.c"
    assert events[0]["error"] == "OSError: [Errno 28] No space left on device"


def test_a_full_disk_at_the_side_write_leaves_the_merged_file_whole(
        tmp_path, monkeypatch):
    """The side-text probe writes its trial text through the backend's
    atomic write, as the restore beside it does. The forward write was the
    module's last in-place one: on a full disk the write-open truncated
    the merged file before the write failed, and the restore that follows
    can fail on the same full disk — the merged path then stood truncated.
    With the atomic write a failed probe write leaves the merged bytes
    standing; the waiver is declined and the failed restore journaled
    either way."""
    import builtins
    import io
    import os
    from pathlib import Path

    from capybase.git_backend import GitBackend

    orch = _ci_stub(tmp_path)
    backend = GitBackend.__new__(GitBackend)       # the real write, no git
    backend.repo = tmp_path
    orch.git = backend
    merged = b"int vdbe_merged;\n"
    shared = "src/vdbe.c:640:2: error: 'iMeta' undeclared here (not in a function)\n"
    orch, _calls = _ci_attach(
        orch, _run(f"{_ERA_ERR}\n"), [shared, shared],
        {"current": "int vdbe_old;\n", "replayed": "int vdbe_new;\n"},
        merged, "src/vdbe.c")
    real_open = builtins.open

    def _full_disk(file, mode="r", *args, **kwargs):
        # what a full disk does to a write-open under the repo: the
        # truncate lands, then the write has no room
        under_repo = (isinstance(file, os.PathLike)
                      and tmp_path in Path(os.fspath(file)).parents)
        if ("w" in mode or "a" in mode) and under_repo:
            handle = real_open(file, mode, *args, **kwargs)
            handle.close()
            raise OSError(28, "No space left on device")
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", _full_disk)
    monkeypatch.setattr(io, "open", _full_disk)
    ok = orch._run_tests("pre_continue", _result(("src/vdbe.c",)))
    assert ok is False
    assert orch._last_tests_compiler_indictment is True   # fail closed
    assert (tmp_path / "src/vdbe.c").read_bytes() == merged
    events = [p for e, p in orch.journal.events
              if e == "indictment_waiver_restore_failed"]
    assert events, "the failed restore is not journaled"
    assert events[0]["path"] == "src/vdbe.c"
