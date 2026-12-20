"""S31-DESIGN5 (α2b): the context-owned-fault round.

A fault at composed coordinates OUTSIDE every unit span (the
composition itself created it — libuv-0056's non-identical duplicate)
skips the model leg by the attribution policy; this round is ONE
bounded json-mode SEARCH/REPLACE repair of the auto-merged context
(the unit resolutions stand), re-gated by the SAME gate. Every
decline leaves the honest escalation unchanged.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from capybase.config import Config
from capybase.orchestrator import Orchestrator


class _Journal:
    def __init__(self) -> None:
        self.events = []

    def emit(self, name, payload, **kw):
        self.events.append((name, payload))


class _Engine:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.config = type("C", (), {"max_tokens": 1024})()
        self.prompts = []
        self.asks: list = []        # the budget each ask carried

    def raw_complete(self, prompt, **kw):
        self.prompts.append(prompt)
        self.asks.append(kw.get("max_tokens"))
        if self.error:
            raise self.error
        return type("R", (), {"text": self.response})()


@dataclass
class _Git:
    repo: Path
    staged: list = field(default_factory=list)

    def stage_paths(self, paths):
        self.staged.extend(paths)

    def write_worktree_file(self, path, data):
        # the backend's atomic write; the stand-in answers a plain write
        (self.repo / path).write_bytes(data)


@dataclass
class _Result:
    units_by_path: dict = field(default_factory=dict)


class _FakeOrch:
    step = 1
    # The round stages through the real helper (a refused staging declines
    # the round); it reads this object's git.
    _stage_shipped_paths = Orchestrator._stage_shipped_paths

    def __init__(self, *, flag=True, signal=True):
        self.config = Config()
        self.journal = _Journal()
        self.repo = Path(tempfile.mkdtemp(prefix="cfr-"))
        self.git = _Git(repo=self.repo)
        self.path = "src/f.c"
        # the composed buffer with a DUPLICATED definition (the
        # libuv-0056 shape: the merge echoed a definition)
        self.buffer = (
            "int dup_fn(void) { return 1; }\n"
            "int mid(void) { return 2; }\n"
            "int dup_fn(void) { return 1; }\n"
            "int tail(void) { return 3; }\n")
        (self.repo / self.path).parent.mkdir(parents=True,
                                              exist_ok=True)
        (self.repo / self.path).write_text(self.buffer,
                                           encoding="utf-8")
        self._last_context_owned_skip = (
            (1, self.path) if signal else None)
        # the seam snapshot (the R4 discipline: the seam captures
        # once, the forks prefer it over the mutable stash)
        self._seam_entry_diagnostics = [
            "src/f.c:3:5: error: redefinition of 'dup_fn'"]
        self._micro_patched_paths = None
        self._gate_passes = None
        self.gate_calls = 0
        self.writes = []
        self.engine = _Engine()
        self.resolution_engine = self.engine

    def _micro_re_gate(self, result):
        self.gate_calls += 1
        if self._gate_passes is None:
            # pass iff the duplicate is GONE (the repaired tree)
            text = (self.repo / self.path).read_text(encoding="utf-8")
            return text.count("int dup_fn") == 1
        return self._gate_passes

    def _write_worktree_only(self, path, text, accepted=None):
        self.writes.append(text)
        (self.repo / path).write_text(text, encoding="utf-8")


GOOD_EDITS = ('{"edits": [{"search": "int dup_fn(void) { return 1; }\\n'
              'int mid(void) { return 2; }\\n'
              'int dup_fn(void) { return 1; }", '
              '"replace": "int dup_fn(void) { return 1; }\\n'
              'int mid(void) { return 2; }"}]}')

BAD_EDITS = ('{"edits": [{"search": "NOT PRESENT", '
             '"replace": "x"}]}')


def _round(fake):
    return Orchestrator._try_context_fault_round(fake, fake.result) \
        if hasattr(fake, "result") else \
        Orchestrator._try_context_fault_round(
            fake, _Result(units_by_path={}))


def _ev(fake):
    return [p for n, p in fake.journal.events
            if n == "context_fault_round"]



def test_no_signal_declines():
    fake = _FakeOrch(signal=False)
    assert _round(fake) is False
    assert _ev(fake) == []


def test_repaired_round_passes_the_gate():
    fake = _FakeOrch()
    fake.engine.response = GOOD_EDITS
    assert _round(fake) is True
    # the prompt carries the contract: resolutions FINAL, repair the
    # context, the duplicate rule, the JSON edit format
    p = fake.engine.prompts[0]
    assert "FINAL" in p and "duplicated" in p
    assert "edits" in p
    # the repaired tree (one duplicate removed) re-gated clean
    assert (fake.repo / fake.path).read_text().count(
        "int dup_fn") == 1
    assert fake.path in fake._micro_patched_paths
    evs = _ev(fake)
    assert len(evs) == 1, fake.journal.events
    e = evs[0]
    assert e["outcome"] == "repaired" and e["edits"] == 1


def test_regate_failure_restores_the_buffer():
    fake = _FakeOrch()
    fake.engine.response = GOOD_EDITS
    fake._gate_passes = False        # the gate refuses the repair
    assert _round(fake) is False
    assert (fake.repo / fake.path).read_text() == fake.buffer
    # RR-F-04: the declined entry leaves _micro_patched_paths too — a
    # stale entry would let a later staged re-gate git-add whatever the
    # worktree held at ITS moment.
    assert fake.path not in (fake._micro_patched_paths or [])
    evs = _ev(fake)
    assert len(evs) == 1, fake.journal.events
    assert evs[0]["outcome"] == "regate_failed"


def test_a_declined_round_does_not_leave_its_verdict_standing():
    """The round's re-gate says its piece on a repaired tree it then puts
    back. The verdict on the tree the round entered on goes back with it,
    or the stall fork's path attribution and the reason of an escalation
    read a verdict about a tree that is gone."""
    from capybase.test_execution import gate_stash
    from tests.gate_verdict import gate_said

    fake = _FakeOrch()
    fake.engine.response = GOOD_EDITS
    gate_said(fake, "src/f.c:1:1: error: the tree's own failure")
    entry = gate_stash(fake)

    def _micro_re_gate(result):
        gate_said(fake, "src/f.c:9:9: error: the repaired tree's failure")
        return False
    fake._micro_re_gate = _micro_re_gate
    assert _round(fake) is False
    assert (fake.repo / fake.path).read_text() == fake.buffer
    assert gate_stash(fake) == entry


def test_a_landed_round_keeps_its_own_gates_verdict():
    fake = _FakeOrch()
    fake.engine.response = GOOD_EDITS
    fake._last_gate_reason = "the seam gate's reason"
    fake._last_causal_delta = "the seam gate's delta"

    def _micro_re_gate(result):
        fake._last_gate_reason = None            # a passing gate clears it
        fake._last_causal_delta = "the passing gate's"
        return True
    fake._micro_re_gate = _micro_re_gate
    assert _round(fake) is True
    assert fake._last_gate_reason is None
    assert fake._last_causal_delta == "the passing gate's"


def test_unparseable_declines():
    fake = _FakeOrch()
    fake.engine.error = ValueError("bad json")
    assert _round(fake) is False
    evs = _ev(fake)
    assert len(evs) == 1, fake.journal.events
    assert evs[0]["outcome"] == "unparseable"


def test_no_applicable_edits_declines():
    fake = _FakeOrch()
    fake.engine.response = BAD_EDITS
    assert _round(fake) is False
    evs = _ev(fake)
    assert len(evs) == 1, fake.journal.events
    assert evs[0]["outcome"] == "no_applicable_edits"
    assert (fake.repo / fake.path).read_text() == fake.buffer


def test_seam_snapshot_wins_over_the_contaminated_stash():
    """R4: the round reads the SEAM capture; the stash may hold a
    LATER repair's intermediate-tree errors by the time it runs."""
    fake = _FakeOrch()
    fake._seam_entry_diagnostics = [
        "src/f.c:3:5: error: redefinition of 'dup_fn'"]
    # the stash contaminated by some intermediate gate run
    fake._last_attributed_merge_errors = [
        "other.c:1:1: error: something else entirely"]
    fake.engine.response = GOOD_EDITS
    assert _round(fake) is True
    assert "src/f.c:3:5" in fake.engine.prompts[0]
    assert "other.c" not in fake.engine.prompts[0]


def test_stale_signal_declines_and_latch():
    fake = _FakeOrch()
    fake._last_context_owned_skip = (0, fake.path)   # an old step
    assert _round(fake) is False
    assert _ev(fake) == []
    # the latch: the signal consumed -> a second round declines
    # AND journals (the named-decline discipline)
    fake2 = _FakeOrch()
    fake2.engine.response = GOOD_EDITS
    assert _round(fake2) is True
    assert fake2.gate_calls == 1
    # a SECOND context-owned skip in the same step re-arms the
    # signal — the latch (not the signal) declines, and journals
    fake2._last_context_owned_skip = (1, fake2.path)
    assert Orchestrator._try_context_fault_round(
        fake2, _Result(units_by_path={})) is False
    assert fake2.gate_calls == 1
    assert _ev(fake2)[-1]["outcome"] == "declined_latch"


def test_custom_revalidate_flavor_stages_on_pass():
    """F1's second flavor: the caller's revalidate (verify_file) is
    the criterion; staging is explicit; the gate helper is UNUSED."""
    fake = _FakeOrch()
    fake.engine.response = GOOD_EDITS
    fake.gate_calls = 999       # would fail loudly if used
    calls = {"n": 0}

    def _rv(text):
        calls["n"] += 1
        return text.count("int dup_fn") == 1

    assert Orchestrator._try_context_fault_round(
        fake, _Result(units_by_path={}), revalidate=_rv) is True
    assert calls["n"] == 1
    assert fake.gate_calls == 999          # the gate never ran
    assert fake.git.staged == [fake.path]  # explicit staging
    # RR-F-04: the ship consumes the list entry (this flavor bypasses
    # _micro_re_gate's own staged-success clear)
    assert fake.path not in (fake._micro_patched_paths or [])


def test_custom_revalidate_failure_restores():
    fake = _FakeOrch()
    fake.engine.response = GOOD_EDITS

    def _rv(text):
        return False

    assert Orchestrator._try_context_fault_round(
        fake, _Result(units_by_path={}), revalidate=_rv) is False
    assert (fake.repo / fake.path).read_text() == fake.buffer
    assert fake.path not in (fake._micro_patched_paths or [])
    evs = _ev(fake)
    assert evs[-1]["outcome"] == "regate_failed"


def test_a_failed_staging_declines_the_round_and_restores_the_buffer():
    """The ship commits the INDEX. A path whose staging failed is in the
    index with its PRE-round text while the worktree holds the repair: a
    success here would ship the unrepaired file with the run recording
    the repair."""
    fake = _FakeOrch()
    fake.engine.response = GOOD_EDITS

    def _refuse(paths):
        raise RuntimeError("index.lock exists")

    fake.git.stage_paths = _refuse

    def _rv(text):
        return text.count("int dup_fn") == 1

    assert Orchestrator._try_context_fault_round(
        fake, _Result(units_by_path={}), revalidate=_rv) is False
    assert (fake.repo / fake.path).read_text() == fake.buffer
    assert fake.path not in (fake._micro_patched_paths or [])
    evs = _ev(fake)
    assert evs[-1]["outcome"] == "stage_failed"
    assert "index.lock" in evs[-1]["error"]


def test_splice_fault_attribution_routes_edges_to_the_round():
    """F3: regions innocent (each resolution's brace delta matches its
    base's) => EDGE-attributed — the sea-orm/polars shape — routing to
    the context round's class; a deviating region is named."""
    from capybase.orchestrator import _splice_fault_attribution
    from types import SimpleNamespace as NS

    def _u(base, resolved):
        return (NS(base=NS(text=base)),
                NS(resolved_text=resolved))
    # both regions balanced-like-their-base: the imbalance is at the
    # edges (an extra '}' lives in the CONTEXT between/around them)
    edge = [_u("int a() {\n return 1;\n}\n", "int a() {\n return 2;\n}\n"),
            _u("int b() {\n return 3;\n}\n", "int b() {\n return 4;\n}\n")]
    assert _splice_fault_attribution("", edge) == ("edge", None)
    # the second region's resolution lost a brace: region-attributed
    region = [_u("int a() {\n return 1;\n}\n", "int a() {\n return 2;\n}\n"),
              _u("int b() {\n return 3;\n}\n", "int b() {\n return 3;\n")]
    kind, unit = _splice_fault_attribution("", region)
    assert kind == "region" and unit is region[1][0]


def test_rr_f11_windowing_parses_non_cc_diagnostics():
    """RR-F-11 leg 1: the round's windowing used the CC-only regex —
    splice-coherence, Rust, and Python diagnostics all parsed to None
    and the ±15-line window fell to the MIDDLE of the file. The shared
    parse_failure_line now covers all three shapes; the window lands on
    the named error line."""
    for fpath, diag in (
            ("src/f.c", "splice coherence: unbalanced braces at line 60"),
            ("src/lib.rs", "src/lib.rs:60:5: error[E0308]: mismatched types"),
            ("x.py", "ValueError: boom (File x.py, line 60, in f)")):
        fake = _FakeOrch()
        fake.path = fpath
        fake._last_context_owned_skip = (1, fpath)
        lines = [f"filler_{i}" for i in range(1, 71)]
        lines[59] = "TARGET_LINE_SIXTY(x)"
        lines[34] = "MIDDLE_MARKER(y)"
        fake.buffer = "\n".join(lines) + "\n"
        (fake.repo / fake.path).parent.mkdir(parents=True, exist_ok=True)
        (fake.repo / fake.path).write_text(fake.buffer,
                                           encoding="utf-8")
        fake._seam_entry_diagnostics = [diag]
        fake.engine.response = GOOD_EDITS   # won't apply; prompt sent
        _round(fake)
        assert fake.engine.prompts, diag
        p = fake.engine.prompts[0]
        assert "TARGET_LINE_SIXTY" in p, diag
        assert "MIDDLE_MARKER" not in p, diag


def test_rr_f11_comment_braces_do_not_misattribute():
    """RR-F-11 leg 3: a brace inside a comment in the RESOLUTION made
    the raw count misattribute ('region') and block the context-owned
    routing; the delta runs on masked text now."""
    from capybase.orchestrator import _splice_fault_attribution
    from types import SimpleNamespace as NS
    u = (NS(base=NS(text="int a() {\n return 1;\n}\n"), language="c"),
         NS(resolved_text=("int a() {\n return 2;\n}"
                           "  // float f() { broken brace in comment\n")))
    assert _splice_fault_attribution("", [u]) == ("edge", None)


def test_rr_f11_refined_base_hunk_beats_whole_file_base():
    """RR-F-11 leg 3: u.base.text is the WHOLE stage-1 base file — its
    imbalance OUTSIDE the hunk (an earlier unclosed scope) misattributed
    every innocent region; the diff3-refined base HUNK is the comparison
    base when available."""
    from capybase.orchestrator import _splice_fault_attribution
    from types import SimpleNamespace as NS
    u = (NS(base=NS(text="struct S {\nint a() {\n return 1;\n}\n"),
            structural_metadata={
                "diff3_refined": {"base": "int a() {\n return 1;\n}\n"}},
            language="c"),
         NS(resolved_text="int a() {\n return 2;\n}\n"))
    assert _splice_fault_attribution("", [u]) == ("edge", None)


def test_rr_f11_empty_base_hunk_is_unjudgeable_not_guilty():
    """RR-F-11 leg 3: split sub-units carry base '' — a hunk that
    legitimately opens a scope read as deviant against the empty base;
    no hunk-level base text means SKIPPED, not region-attributed."""
    from capybase.orchestrator import _splice_fault_attribution
    from types import SimpleNamespace as NS
    u = (NS(base=NS(text=""), language="c"),
         NS(resolved_text="class Outer {\n"))
    assert _splice_fault_attribution("", [u]) == ("edge", None)


def test_rr_f11_seam_capture_and_disk_write_wiring():
    """RR-F-11 leg 2 wiring: the per-file seam capture is UNCONDITIONAL
    (the write-once guard kept File 1's errors all session); the tail
    WRITES the memory buffer to disk before the round (it reads
    file_p from disk); run() resets the seam diagnostics per step."""
    import inspect
    from capybase import orchestrator as orch_mod
    resolve_src = inspect.getsource(orch_mod.Orchestrator._resolve_step)
    i_guard = resolve_src.index("_seam_entry_diagnostics = [")
    assert "if not (getattr(self" not in resolve_src[
        i_guard - 400:i_guard], "the write-once guard is gone"
    i_write = resolve_src.index(
        "_write_worktree_only(\n                                path,"
        " buffer")
    i_cfr = resolve_src.index("_cfr_ok = self._try_context_fault_round(",
                              i_write)
    assert i_write < i_cfr, "the buffer is written BEFORE the round"
    # run() resets the seam diagnostics per step, through the one seat
    # that names the step's stashes
    run_src = inspect.getsource(
            orch_mod.Orchestrator._run_inner)  # RR29-61 seam
    assert "self._reset_step_state()" in run_src
    reset_src = inspect.getsource(orch_mod.Orchestrator._reset_step_state)
    assert "self._seam_entry_diagnostics = []" in reset_src


def test_rr21_41_rustc_arrow_coordinates_parse():
    """RR21-41 (fails pre-fix, both legs): _compile_rust returned only
    the first 'error...' line — rustc keeps the COORDINATES on the
    NEXT line ('--> file:line:col') — and parse_failure_line had no
    arrow arm, so the failure was LINELESS: fault attribution fell to
    the file-midpoint window and the repair prompt centered on
    unrelated code (an error at line 42 of a 2000-line file read as
    line 1000). The compiler leg carries the coordinate line beside
    the error text; the parser reads the arrow format."""
    from capybase.context_builder import SharedBuilderCore
    msg = ("error[E0425]: cannot find value `foo` in this scope "
           "(  --> src/main.rs:42:15)")
    assert SharedBuilderCore.parse_failure_line(msg) == 42
    # the arrow arm works standalone too
    assert SharedBuilderCore.parse_failure_line("  --> lib.rs:7:9") == 7
    # controls: the gcc and python arms unchanged; a genuinely
    # lineless rustc line still None (the honest unknown)
    assert SharedBuilderCore.parse_failure_line(
        "src/main.c:10:3: error: undeclared") == 10
    assert SharedBuilderCore.parse_failure_line("line 7 failed") == 7
    assert SharedBuilderCore.parse_failure_line(
        "error[E0425]: cannot find value `foo`") is None
    # the compiler leg: the coordinate rides beside the error
    from capybase.verification import _compile_rust
    err_lines = [
        "error[E0425]: cannot find value `foo` in this scope",
        "  --> src/main.rs:42:15",
        "   |",
        "42 |     let x = foo();",
    ]
    import capybase.verification as V
    orig = V._rustc_metadata_compile
    V._rustc_metadata_compile = (
        lambda *a, **k: (False, err_lines))
    try:
        ok, msg2 = _compile_rust("fn main() { foo(); }")
    finally:
        V._rustc_metadata_compile = orig
    assert ok is False
    assert "--> src/main.rs:42:15" in msg2
    assert SharedBuilderCore.parse_failure_line(msg2) == 42


def test_parse_failure_line_ignores_foreign_file_coordinates():
    """redis-history-0049 / libuv-history-0082: compiler diagnostics often
    report a macro expansion in an included header (adlist.h:57) or an error
    in another translation unit (uv-common.c:97). When the target file path
    is given, parse_failure_line must ignore coordinates belonging to other
    files and pick the target file's own line (or None if none matches)."""
    from capybase.context_builder import MergeContextBuilder, SharedBuilderCore

    # Header-only diagnostic does not name redis.c -> None (never line 57).
    hdr_only = "adlist.h:57:20: error: 'listNode' has no member named 'val'"
    assert SharedBuilderCore.parse_failure_line(hdr_only, path="redis.c") is None

    # Mixed diagnostic: skip adlist.h:57 and return redis.c's line 8964.
    mixed = (
        "adlist.h:57:20: error: 'listNode' has no member named 'val'; "
        "redis.c:8964:12: error: too few arguments to function 'foo'"
    )
    assert SharedBuilderCore.parse_failure_line(mixed, path="redis.c") == 8964

    # Another translation unit does not name include/uv.h -> None.
    other_tu = "src/uv-common.c:97:5: error: stray '\\' in program"
    assert SharedBuilderCore.parse_failure_line(
        other_tu, path="include/uv.h") is None

    # Worktree-prefixed path matches include/uv.h; different directory does not.
    assert SharedBuilderCore.parse_failure_line(
        "/var/tmp/wt/r/include/uv.h:125:35: error: stray '\\'",
        path="include/uv.h") == 125
    assert SharedBuilderCore.parse_failure_line(
        "/other/src/uv.h:125:35: error: stray '\\'",
        path="include/uv.h") is None

    # Bare basename from subdir make still matches src/redis.c.
    assert SharedBuilderCore.parse_failure_line(
        "redis.c:8964:12: error: undeclared", path="src/redis.c") == 8964

    # MergeContextBuilder.window_lines passes path so adlist.h:57 never opens
    # a spurious region around line 57 of redis.c.
    buf = "\n".join(f"line_{i}();" for i in range(1, 201)) + "\n"
    regions, _ = MergeContextBuilder().window_lines(
        buf, [(150, 155)], [hdr_only], k=3, path="redis.c")
    assert all(s > 100 for s, _e in regions), f"foreign line windowed: {regions}"


def _window(fake, window, model_max):
    fake.engine.config = type("C", (), {"max_tokens": model_max,
                                        "context_window": window})()


def test_the_rounds_ask_stays_inside_the_window():
    """The round's ask spelled its budget as the greater of 2048 and the
    configured maximum with no term for the window. On a server that
    refuses a budget above the window the ask died whatever the prompt's
    size, and the round declined as a failed call. The budget is capped
    by what the window leaves, as the adjudication asks' are."""
    from capybase.conflict_model import estimate_tokens
    fake = _FakeOrch()
    fake.engine.response = GOOD_EDITS
    _window(fake, 8192, 60000)
    assert _round(fake) is True
    asked, = fake.engine.asks
    assert 2048 <= asked <= 8192 - estimate_tokens(fake.engine.prompts[0])


def test_an_over_window_prompt_declines_before_the_call():
    """A prompt that cannot stand beside the floor reply in the window
    makes no call: the round declines by name, with the estimates, where
    the doomed call came back as a transport failure."""
    fake = _FakeOrch()
    fake.engine.response = GOOD_EDITS
    _window(fake, 1024, 1024)
    assert _round(fake) is False
    assert fake.engine.prompts == []          # the doomed call never ran
    assert fake.gate_calls == 0
    last = _ev(fake)[-1]
    assert last["outcome"] == "prompt_over_window"
    assert last["window"] == 1024 and last["output_tokens~"] == 2048
    assert last["prompt_tokens~"] + 2048 > 1024 - 256
    assert last["estimator"]


def test_no_diagnostic_window_is_dropped_by_a_line_cap():
    """The prompt's context window carried a 130-line cap after the
    windows were built. Three windows of thirty-one lines hold at most
    ninety-three, so the cap suggested a budget law that did not exist:
    no diagnostic's window could be dropped by it."""
    import re

    fake = _FakeOrch()
    big = "".join(f"int line_{i}(void) {{ return {i}; }}\n"
                  for i in range(1, 5001))
    fake.buffer = big
    (fake.repo / fake.path).write_text(big, encoding="utf-8")
    fake._seam_entry_diagnostics = [
        "src/f.c:10:1: error: first", "src/f.c:2500:1: error: second",
        "src/f.c:4990:1: error: third"]
    fake.engine.response = BAD_EDITS
    _round(fake)
    prompt, = fake.engine.prompts
    numbered = re.findall(r"(?m)^(\d+): ", prompt)
    assert 2500 in map(int, numbered) and 4990 in map(int, numbered)
    assert 10 in map(int, numbered)
    assert len(numbered) <= 93          # three windows of thirty-one
