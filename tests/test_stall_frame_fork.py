"""S31-DESIGN3 (T1-T4): the stall frame fork.

At the compiler-authority seam, two pristine-side feasibility probes
(write the side's whole file, run the SAME gate, restore) decide:
exactly one clean frame is taken deterministically; BOTH clean is the
semantic tie and only there does ONE SystemOne choice question
arbitrate. THE CONTRACT: True only when the same gate genuinely passes
on the taken frame; every decline leaves the honest escalation
byte-identical. These pin the probe discipline (snapshot/restore),
the deterministic routing, the tie wire's packet and arms, the latch,
and the real-shape fixtures.
"""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from capybase.config import Config
from capybase.decisions import DecisionAnswer, DecisionOutcome
from capybase.orchestrator import Orchestrator

CUR_OPT = Orchestrator._STALL_FRAME_CURRENT
REP_OPT = Orchestrator._STALL_FRAME_REPLAYED


class _Journal:
    def __init__(self) -> None:
        self.events: list[tuple] = []

    def emit(self, name, payload, **kw):
        self.events.append((name, payload))


class _Client:
    def __init__(self, outcome: DecisionOutcome) -> None:
        self.outcome = outcome
        self.asks: list = []

    def ask(self, question, *, unit_key="session"):
        self.asks.append((question, unit_key))
        return self.outcome


@dataclass
class _Git:
    repo: Path
    _blobs: dict = field(default_factory=dict)

    def read_blob(self, ref, path):
        return self._blobs.get((ref, path))

    # the fork writes through the backend; the fake answers it with a
    # plain write under the repo, as the landing fakes do
    def write_worktree_file(self, path, data):
        (self.repo / path).write_bytes(data)

    def _read_rebase_ref(self, key):
        return None            # no stopped rebase behind this fake


@dataclass
class _Unit:
    unit_id: str = "u"


@dataclass
class _Result:
    units_by_path: dict = field(default_factory=dict)


class _FakeOrch:
    """The minimum self the fork touches. The gate answers by FILE
    CONTENT: a write passes iff the file equals one of `clean_texts`."""

    step = 1
    _STALL_FRAME_CURRENT = Orchestrator._STALL_FRAME_CURRENT
    _STALL_FRAME_REPLAYED = Orchestrator._STALL_FRAME_REPLAYED
    _subject_note = staticmethod(Orchestrator._subject_note)
    _step_merged_paths = Orchestrator._step_merged_paths
    # the multi-probe seam: records consultation; None = declined
    def _stall_multi_frame_probe(self, result, path, single_probes,
                                  entry_errors=()):
        if not hasattr(self, "multi_calls"):
            self.multi_calls = []
        self.multi_calls.append((path, dict(single_probes),
                                 list(entry_errors)))
        return None

    def __init__(self, *, flag=True, clean_texts=(), diagnostics=(),
                 multi_file=False) -> None:
        self.config = Config()
        self.journal = _Journal()
        self.repo = Path(tempfile.mkdtemp(prefix="stall-fork-"))
        self.git = _Git(repo=self.repo)
        self.path = "pkg/file.c"
        (self.repo / self.path).parent.mkdir(parents=True)
        # the staged merged buffer
        self.merged_text = "int merged() { return OLD; }\n"
        (self.repo / self.path).write_text(self.merged_text,
                                           encoding="utf-8")
        self.cur_text = "int cur() { return NEW_CUR; }\n"
        self.rep_text = "int rep() { return NEW_REP; }\n"
        self.clean_texts = set(clean_texts)
        paths = [self.path] + (["pkg/other.c"] if multi_file else [])
        self.result = _Result(
            units_by_path={p: [_Unit(f"{p}:1:0")] for p in paths})
        if multi_file:
            (self.repo / "pkg/other.c").parent.mkdir(
                parents=True, exist_ok=True)
            (self.repo / "pkg/other.c").write_text("x\n")
        self._gate_calls = 0
        self._gate_flags: list[bool] = []

    # -- the seams the fork touches (overridable surface) --
    def _stall_stage_sides(self, path):
        return {"current": self.cur_text, "replayed": self.rep_text}

    def _stall_attributed_path(self, result):
        return self.path

    def _micro_re_gate(self, result, *, stage=True):
        self._gate_calls += 1
        self._gate_flags.append(stage)      # RR-F-04: probe vs take wire
        text = (self.repo / self.path).read_text(encoding="utf-8")
        return text in self.clean_texts

    def _micro_path_for_stem(self, merged_paths, stem):
        return self.path

    def _future_obligations_for(self, unit):
        return None


def _outcome(choice=None, *, ok=True, error=None):
    return DecisionOutcome(
        ok=ok, error=error,
        answer=(DecisionAnswer(choice=choice) if choice else None))


def _fork(fake, client=None):
    fake._decision_client = client
    return Orchestrator._try_stall_frame_fork(fake, fake.result)


def _probes(fake):
    return [(n, p) for n, p in fake.journal.events
            if n == "stall_frame_probe"]


def _decision(fake):
    return [(n, p) for n, p in fake.journal.events
            if n == "stall_coherence_decision"]


# ---------------------------------------------------------------------------
# T1: the probe discipline
# ---------------------------------------------------------------------------


def test_probes_restore_and_journal_the_pair():
    fake = _FakeOrch(clean_texts=())          # neither frame passes
    out = _fork(fake)
    assert out is False
    names, payloads = zip(*_probes(fake))
    assert [p["side"] for p in payloads] == ["current", "replayed"]
    assert all(p["passed"] is False for p in payloads)
    # byte-identical restore after both probes
    assert (fake.repo / fake.path).read_text() == fake.merged_text
    assert _decision(fake)[0][1]["outcome"] == "neither_feasible"



def test_latch_once_per_step_path():
    fake = _FakeOrch()
    fake.clean_texts = set()
    _fork(fake)
    calls = fake._gate_calls
    again = Orchestrator._try_stall_frame_fork(fake, fake.result)
    assert again is False
    assert fake._gate_calls == calls          # no re-probe, latched
    fake.step = 2
    _ = Orchestrator._try_stall_frame_fork(fake, fake.result)
    assert fake._gate_calls > calls           # a new step re-arms


# ---------------------------------------------------------------------------
# T2: the deterministic path
# ---------------------------------------------------------------------------


def test_deterministic_current_frame():
    fake = _FakeOrch()
    fake.clean_texts = {fake.cur_text}
    out = _fork(fake)
    assert out is True
    assert (fake.repo / fake.path).read_text() == fake.cur_text
    (n, p), = _decision(fake)
    assert p["phase"] == "deterministic"
    assert p["outcome"] == "frame_current"
    assert p["current"] is True and p["replayed"] is False
    assert fake.path in (fake._micro_patched_paths or [])


def test_deterministic_replayed_frame():
    fake = _FakeOrch()
    fake.clean_texts = {fake.rep_text}
    assert _fork(fake) is True
    assert (fake.repo / fake.path).read_text() == fake.rep_text
    assert _decision(fake)[0][1]["outcome"] == "frame_replayed"


def test_deterministic_regate_failure_restores():
    """The probe said clean but the final gate breaks (the flaky
    shape): restore + the escalation's False."""
    fake = _FakeOrch()
    fake.clean_texts = {fake.cur_text}
    real_gate = fake._micro_re_gate
    calls = {"n": 0}

    def flaky(result, *, stage=True):
        calls["n"] += 1
        # pass the probe (first two calls), fail the take (third)
        return calls["n"] <= 2 and real_gate(result)

    fake._micro_re_gate = flaky
    assert _fork(fake) is False
    assert (fake.repo / fake.path).read_text() == fake.merged_text
    assert _decision(fake)[-1][1]["outcome"] == "regate_failed"


def test_multi_file_attribution_declines():
    fake = _FakeOrch(multi_file=True, clean_texts=("x",))
    fake._stall_attributed_path = (
        Orchestrator._stall_attributed_path.__get__(fake))
    # no diagnostics configured -> unattributable in the real helper
    assert _fork(fake) is False
    assert _probes(fake) == []
    # the decline NAMES itself (the live run's silent-decline find)
    assert _decision(fake)[0][1]["outcome"] == "declined_attribution"


def test_single_merged_path_arms_without_attribution():
    """v1.1 (the live find): the specimen's errors point at a
    NON-merged downstream file; a single-merged-path step arms on it —
    the probes are the safety."""
    fake = _FakeOrch(clean_texts=())          # single path, no diags
    fake._stall_attributed_path = (
        Orchestrator._stall_attributed_path.__get__(fake))
    out = _fork(fake)
    assert out is False                        # neither frame clean
    assert len(_probes(fake)) == 2             # but the fork ARMED
    assert _decision(fake)[0][1]["outcome"] == "neither_feasible"


# ---------------------------------------------------------------------------
# T3: the tie wire
# ---------------------------------------------------------------------------


def _tie_fake():
    fake = _FakeOrch()
    fake.clean_texts = {fake.cur_text, fake.rep_text}
    fake._step_file_era = {fake.path: {
        "vote": "current", "cur_hits": 5, "rep_hits": 1,
        "cur_churn": 40, "rep_churn": 12}}
    return fake


def test_tie_honor_current_writes_the_frame():
    fake = _tie_fake()
    client = _Client(_outcome(CUR_OPT))
    out = _fork(fake, client)
    assert out is True
    assert (fake.repo / fake.path).read_text() == fake.cur_text
    (q, unit_key), = client.asks
    assert unit_key == f"{fake.path}:stall"      # the per-path budget key
    assert q.key == "stall_frame_fork"
    state = "\n".join(q.context)
    assert "both sides' whole files build clean" in state
    assert "the replayed side is the commit being applied" in state
    assert "build probed clean" in state
    assert "era vote (file-level): winner=current" in state
    assert "future obligations naming symbols in this file: 0" in state
    assert "this step also merged 0 other files" in state
    d = q.criteria_descriptions
    assert "1 unique lines" in d[CUR_OPT] or "unique" in d[CUR_OPT]
    assert "restored" in d[REP_OPT]
    assert "NONE_OF_THE_ABOVE" in q.text           # the merge semantics
    (n, p), = _decision(fake)
    assert p["phase"] == "tie" and p["outcome"] == "frame_current"


def test_the_tie_evidence_counts_this_step_s_merged_paths_alone():
    """The tie wire's question tells the model how many other files this
    step also merged. The unit-loop channel accumulates across steps and
    is never cleared, so on the second step of a rebase whose first
    merged anything, the count named those paths too — at the one ask
    where a model authorizes a destructive whole-file take. The
    attribution arm reads the step's own channels for its count; the
    evidence built one screen down did not."""
    fake = _tie_fake()
    fake._units_by_path = {"pkg/prior.c": [_Unit("pkg/prior.c:1:0")]}
    client = _Client(_outcome(CUR_OPT))
    assert _fork(fake, client) is True
    (q, _unit_key), = client.asks
    state = "\n".join(q.context)
    assert "this step also merged 0 other files" in state
    assert "pkg/prior.c" not in state


def test_tie_honor_replayed_writes_the_frame():
    fake = _tie_fake()
    client = _Client(_outcome(REP_OPT))
    assert _fork(fake, client) is True
    assert (fake.repo / fake.path).read_text() == fake.rep_text


def test_tie_none_abstains_and_restores():
    fake = _tie_fake()
    client = _Client(_outcome("NONE_OF_THE_ABOVE"))
    assert _fork(fake, client) is False
    assert (fake.repo / fake.path).read_text() == fake.merged_text
    (n, p), = _decision(fake)
    assert p["outcome"] == "abstained"
    assert p["chosen"] == "NONE_OF_THE_ABOVE"


def test_tie_not_ready_unavailable_zero_wire():
    fake = _tie_fake()
    client = _Client(_outcome(None, ok=False, error="not_ready"))
    assert _fork(fake, client) is False
    assert (fake.repo / fake.path).read_text() == fake.merged_text
    (n, p), = _decision(fake)
    assert p["outcome"] == "unavailable"
    assert p["wire_error"] == "not_ready"


# ---------------------------------------------------------------------------
# The gate's verdict goes back with the buffer: the probes re-gate on a
# side's whole file, and a passing gate clears the stashes the reason of
# an escalation is composed from. A fork that takes nothing puts the
# pre-fork buffer back — the buffer that failed the gate.
# ---------------------------------------------------------------------------

_ENTRY_LINES = ["p.c:9:1: error: expected ';' before '}' token"]


def _clearing_gate(fake):
    """The one effect of the real gate that matters here: a pass clears
    the stashes an escalation's reason is read from."""
    real_gate = fake._micro_re_gate

    def gate(result, *, stage=True):
        ok = real_gate(result, stage=stage)
        if ok:
            fake._last_tests_compiler_indictment = False
            fake._last_gate_error_lines = []
            fake._last_attributed_merge_errors = []
        return ok

    fake._micro_re_gate = gate


def _entered_failed(fake):
    fake._last_tests_compiler_indictment = True
    fake._last_gate_error_lines = list(_ENTRY_LINES)
    fake._last_attributed_merge_errors = list(_ENTRY_LINES)


def test_a_tie_the_seat_leaves_unjudged_keeps_the_entry_verdict():
    """Both frames probed clean and the seat declined: the buffer that
    failed the gate is back, and the gate's verdict on it must be back
    with it. Left cleared, an error attributed to a merged file escalated
    as "pre-continue build failed with UNATTRIBUTED errors"."""
    fake = _tie_fake()
    _clearing_gate(fake)
    _entered_failed(fake)
    assert _fork(fake, _Client(_outcome(None, ok=False, error="not_ready"))) \
        is False
    assert (fake.repo / fake.path).read_text() == fake.merged_text
    assert fake._last_tests_compiler_indictment is True
    assert fake._last_gate_error_lines == _ENTRY_LINES
    assert fake._last_attributed_merge_errors == _ENTRY_LINES


def test_a_failed_take_keeps_the_entry_verdict():
    """The same for the one clean frame whose take fails its own gate."""
    fake = _FakeOrch()
    fake.clean_texts = {fake.cur_text}
    real_gate = fake._micro_re_gate
    calls = {"n": 0}

    def flaky(result, *, stage=True):
        calls["n"] += 1
        return calls["n"] <= 2 and real_gate(result)

    fake._micro_re_gate = flaky
    _clearing_gate(fake)
    _entered_failed(fake)
    assert _fork(fake) is False
    assert (fake.repo / fake.path).read_text() == fake.merged_text
    assert fake._last_tests_compiler_indictment is True
    assert fake._last_gate_error_lines == _ENTRY_LINES


def test_a_taken_frame_keeps_its_own_passing_gate():
    """A frame that lands keeps what its own gate said of it."""
    fake = _tie_fake()
    _clearing_gate(fake)
    _entered_failed(fake)
    assert _fork(fake, _Client(_outcome(CUR_OPT))) is True
    assert fake._last_tests_compiler_indictment is False
    assert fake._last_gate_error_lines == []


# ---------------------------------------------------------------------------
# T4: the real-shape fixtures (jsonc-0004: oracle = current frame)
# ---------------------------------------------------------------------------


def test_jsonc_0004_deterministic_shape():
    case_path = (Path(__file__).resolve().parent.parent
                 / "extracted-testdata" / "realworld"
                 / "jsonc-history-0004.json")
    if not case_path.is_file():
        return
    case = json.loads(case_path.read_text(encoding="utf-8"))
    fake = _FakeOrch()
    fake.path = case["conflict_path"]
    fake.cur_text = case["current"]
    fake.rep_text = case["replayed"]
    fake.clean_texts = {fake.cur_text}       # current probed clean only
    (fake.repo / fake.path).parent.mkdir(parents=True, exist_ok=True)
    (fake.repo / fake.path).write_text("merged\n", encoding="utf-8")
    fake.merged_text = "merged\n"
    fake.result = _Result(units_by_path={fake.path: [_Unit()]})
    assert _fork(fake) is True
    assert (fake.repo / fake.path).read_text() == fake.cur_text
    (n, p), = _decision(fake)
    assert p["outcome"] == "frame_current"   # the census's oracle frame


def test_jsonc_0004_tie_packet_numbers():
    case_path = (Path(__file__).resolve().parent.parent
                 / "extracted-testdata" / "realworld"
                 / "jsonc-history-0004.json")
    if not case_path.is_file():
        return
    case = json.loads(case_path.read_text(encoding="utf-8"))
    fake = _FakeOrch()
    fake.path = case["conflict_path"]
    fake.cur_text = case["current"]
    fake.rep_text = case["replayed"]
    fake.clean_texts = {fake.cur_text, fake.rep_text}   # the tie
    (fake.repo / fake.path).parent.mkdir(parents=True, exist_ok=True)
    (fake.repo / fake.path).write_text("merged\n", encoding="utf-8")
    fake.merged_text = "merged\n"
    fake.result = _Result(units_by_path={fake.path: [_Unit()]})
    client = _Client(_outcome(CUR_OPT))
    assert _fork(fake, client) is True
    q, unit_key = client.asks[0]
    state = "\n".join(q.context)
    cur_l = len(case["current"].splitlines())
    rep_l = len(case["replayed"].splitlines())
    assert f"the current frame: {cur_l} lines" in state
    assert f"the replayed frame: {rep_l} lines" in state
    # the diff summary uses the REAL unique-line counts
    def _n(t):
        return {" ".join(l.split()) for l in t.splitlines() if l.strip()}
    a = len(_n(case["current"]) - _n(case["replayed"]))
    b = len(_n(case["replayed"]) - _n(case["current"]))
    assert f"keeps {a} lines only current's file has" in state
    assert f"drops {b} lines only replayed's file has" in state


# ---------------------------------------------------------------------------
# β2: the multi-file frame probe (the jsonc-0004 conversion's home)
# ---------------------------------------------------------------------------


class _MultiFake(_FakeOrch):
    """Drives the REAL multi-probe: diagnostics implicate pkg/other.c;
    the gate passes iff EVERY file of interest matches its allowed
    frame texts (clean_map)."""

    def __init__(self, *, blobs=None, clean_map=None, gate_ok=None):
        super().__init__()
        # the implicated non-merged file exists in the repo
        (self.repo / "pkg/other.c").write_text("int old_other;\n",
                                               encoding="utf-8")
        self.git._blobs = dict(blobs or {})
        self.clean_map = clean_map or {}
        self._gate_ok = gate_ok
        self.gate_calls = []
        self.gate_flags: list[bool] = []

    def _micro_re_gate(self, result, *, stage=True):
        self.gate_calls.append(
            (self.repo / self.path).read_text(encoding="utf-8").strip()
            + "|" + (self.repo / "pkg/other.c").read_text(
                encoding="utf-8").strip())
        self.gate_flags.append(stage)       # RR-F-04: probe vs take wire
        if self._gate_ok is not None:
            return self._gate_ok
        for rel, allowed in self.clean_map.items():
            if (self.repo / rel).read_text(encoding="utf-8").strip() \
                    not in allowed:
                return False
        return True


def _run_multi(fake):
    # the fork calls the multi-probe when neither single frame is clean
    fake._stall_multi_frame_probe = (
        Orchestrator._stall_multi_frame_probe.__get__(fake))
    return Orchestrator._try_stall_frame_fork(fake, fake.result)


def test_multi_frame_deterministic_take():
    """Neither single frame clean; the CURRENT multi-frame (frame +
    implicated file from HEAD) gates clean -> taken and staged."""
    fake = _MultiFake(
        blobs={("HEAD", "pkg/other.c"): b"int cur_other;\n",
               ("REBASE_HEAD", "pkg/other.c"): b"int rep_other;\n"},
        clean_map={"pkg/file.c": {"int cur() { return NEW_CUR; }"},
                   "pkg/other.c": {"int cur_other;"}},
    )
    fake._seam_entry_diagnostics = [
        "pkg/other.c:10:1: 'X' undeclared (first use in this function)"]
    fake._stall_stage_sides = lambda path: {
        "current": fake.cur_text, "replayed": fake.rep_text}
    out = _run_multi(fake)
    assert out is True
    assert (fake.repo / "pkg/other.c").read_text().strip() == \
        "int cur_other;"
    assert fake.path in (fake._micro_patched_paths or [])
    decs = [p for n, p in fake.journal.events
            if n == "stall_coherence_decision"]
    assert decs[-1]["phase"] == "multi_deterministic"
    assert decs[-1]["outcome"] == "frame_current"
    assert "pkg/other.c" in decs[-1]["files"]


def test_multi_frame_missing_blob_declines_that_side():
    """REBASE_HEAD lacks the implicated file -> the replayed multi-
    frame declines (all-or-nothing); current clean -> taken."""
    fake = _MultiFake(
        blobs={("HEAD", "pkg/other.c"): b"int cur_other;\n"},
        clean_map={"pkg/file.c": {"int cur() { return NEW_CUR; }"},
                   "pkg/other.c": {"int cur_other;"}},
    )
    fake._seam_entry_diagnostics = [
        "pkg/other.c:10:1: 'X' undeclared"]
    fake._stall_stage_sides = lambda path: {
        "current": fake.cur_text, "replayed": fake.rep_text}
    assert _run_multi(fake) is True


def test_multi_frame_neither_clean_declines_and_restores():
    fake = _MultiFake(
        blobs={("HEAD", "pkg/other.c"): b"int cur_other;\n",
               ("REBASE_HEAD", "pkg/other.c"): b"int rep_other;\n"},
        gate_ok=False)
    fake._seam_entry_diagnostics = ["pkg/other.c:10:1: 'X' undeclared"]
    fake._stall_stage_sides = lambda path: {
        "current": fake.cur_text, "replayed": fake.rep_text}
    assert _run_multi(fake) is False
    # byte-identical restore of BOTH files
    assert (fake.repo / "pkg/other.c").read_text() == "int old_other;\n"
    assert (fake.repo / fake.path).read_text() == fake.merged_text


def test_multi_frame_no_implicated_files_declines():
    fake = _MultiFake(blobs={}, gate_ok=True)
    fake._seam_entry_diagnostics = []       # nothing to implicate
    fake._stall_stage_sides = lambda path: {
        "current": fake.cur_text, "replayed": fake.rep_text}
    assert _run_multi(fake) is False
    # only the TWO single-file probes gated; the multi-probe declined
    # before any write (no implicated files)
    assert len(fake.gate_calls) == 2


def test_multi_probe_receives_the_entry_diagnostics():
    """S31-IMPROVE-R (the review's catch): every probe's re-gate
    OVERWRITES the stash with its own tree's errors — the multi-probe
    must receive the ENTRY snapshot, not the post-probe stash."""
    fake = _FakeOrch()
    fake.clean_texts = set()
    fake._seam_entry_diagnostics = [
        "pkg/other.c:10:1: 'X' undeclared"]        # the SEAM capture
    fake._last_attributed_merge_errors = [
        "stale.c:1:1: 'Y' undeclared"]             # a contaminated stash
    # simulate the probes' contamination: the gate mutates the stash
    def _contaminating_gate(result, *, stage=True):
        fake._last_attributed_merge_errors = [
            "somewhere_else.c:9:9: 'Y' undeclared"]
        return False
    fake._micro_re_gate = _contaminating_gate
    Orchestrator._try_stall_frame_fork(fake, fake.result)
    (p, probes, entry), = fake.multi_calls
    assert entry == ["pkg/other.c:10:1: 'X' undeclared"]


def test_multi_tie_gets_its_own_label():
    """The multi_tie shape must not be mislabelled neither_feasible
    by the caller (the census reads these outcomes)."""
    fake = _FakeOrch()
    fake.clean_texts = set()

    def _tie(result, path, single_probes, entry_errors=()):
        return "multi_tie"
    fake._stall_multi_frame_probe = _tie
    assert Orchestrator._try_stall_frame_fork(
        fake, fake.result) is False
    decs = [p for n, p in fake.journal.events
            if n == "stall_coherence_decision"]
    assert decs[-1]["outcome"] == "multi_tie_deferred"


# ---------------------------------------------------------------------------
# RR-F-04: the seam's index integrity — probes never stage, takes do;
# a failed take leaves no stale entry
# ---------------------------------------------------------------------------


def test_probes_gate_readonly_the_take_gates_staged():
    """RR-F-04: the T1 probes re-gate with stage=False (a passing probe
    is feasibility evidence ONLY — the old code git-added the probed
    side into the index and _restore() fixed just the worktree); the
    take re-gates with stage=True (the staging doctrine)."""
    fake = _FakeOrch()
    fake.clean_texts = {fake.cur_text}
    assert _fork(fake) is True
    # two probes (read-only) then the take (staged)
    assert fake._gate_flags == [False, False, True]


def test_failed_take_leaves_no_stale_entry():
    """RR-F-04: the take's gate failure restores the buffer AND removes
    its _micro_patched_paths entry — a stale entry would let a later
    seam's staged re-gate ship the restore-reverted buffer."""
    fake = _FakeOrch()
    fake.clean_texts = {fake.cur_text}
    real_gate = fake._micro_re_gate
    calls = {"n": 0}

    def flaky(result, *, stage=True):
        calls["n"] += 1
        return calls["n"] <= 2 and real_gate(result)

    fake._micro_re_gate = flaky
    assert _fork(fake) is False
    assert (fake.repo / fake.path).read_text() == fake.merged_text
    assert fake.path not in (fake._micro_patched_paths or [])


def _half_way_write(monkeypatch, when) -> list:
    """``Path.write_bytes`` fails half-way — the first half written, then
    ``OSError`` — once ``when()`` says so; every other write is the real
    one. Returns the list every write is counted in."""
    real = Path.write_bytes
    writes: list = []
    failed: list = []

    def _half(self, data):
        writes.append(len(data))
        if when() and not failed:
            failed.append(1)
            real(self, data[:len(data) // 2])
            raise OSError("no space left on device")
        return real(self, data)
    monkeypatch.setattr(Path, "write_bytes", _half)
    return writes


def test_a_probe_write_that_fails_half_way_is_no_evidence(monkeypatch):
    """A probe writes a side's whole file before it gates, and the write
    sat outside every try: one that failed half-way raised out of the
    fork with the truncated file standing, and the other side was never
    probed. The write's failure is the probe's answer now: that side is
    not feasible, its bytes go back with the verdict on them, and the
    other side is probed as before."""
    fake = _FakeOrch()
    fake.clean_texts = {fake.rep_text}
    writes = _half_way_write(monkeypatch, lambda: True)
    assert _fork(fake) is True
    assert [p["passed"] for _n, p in _probes(fake)] == [False, True]
    assert (fake.repo / fake.path).read_text() == fake.rep_text
    # the failed write never reached the gate: the other side's probe
    # (read-only) and the staged take are the two calls
    assert fake._gate_flags == [False, True]


def test_a_take_write_that_fails_half_way_restores_and_untakes(monkeypatch):
    """The take writes its frame before it gates. A write that failed
    half-way raised out of the fork with the truncated file standing and
    the path left in the patched list. The failure is the take's now:
    the bytes go back, the entry goes, and the fork declines as a take
    whose gate failed."""
    fake = _FakeOrch()
    fake.clean_texts = {fake.cur_text}
    # the first write after both probes are journaled is the take's
    writes = _half_way_write(
        monkeypatch, lambda: len(_probes(fake)) == 2)
    assert _fork(fake) is False
    assert len(writes) == 6                 # both probes, the take, its restore
    assert (fake.repo / fake.path).read_text() == fake.merged_text
    assert fake.path not in (fake._micro_patched_paths or [])
    assert _decision(fake)[-1][1]["outcome"] == "regate_failed"


def test_a_multi_frame_take_write_that_fails_half_way_restores_every_file(
        monkeypatch):
    """The multi-frame take writes each implicated file and the frame
    before it gates, and its writes sat outside that try. One that
    failed half-way raised out of the fork: every path stayed in the
    patched list. The failure is the take's now: every file goes back,
    the entries go, and the fork declines as a take whose gate failed."""
    fake = _MultiFake(
        blobs={("HEAD", "pkg/other.c"): b"int cur_other;\n",
               ("REBASE_HEAD", "pkg/other.c"): b"int rep_other;\n"},
        clean_map={"pkg/file.c": {"int cur() { return NEW_CUR; }"},
                   "pkg/other.c": {"int cur_other;"}},
    )
    fake._seam_entry_diagnostics = [
        "pkg/other.c:10:1: 'X' undeclared (first use in this function)"]
    fake._stall_stage_sides = lambda path: {
        "current": fake.cur_text, "replayed": fake.rep_text}
    files = (fake.path, "pkg/other.c")
    before = {rel: (fake.repo / rel).read_bytes() for rel in files}
    tracked = list(getattr(fake, "_micro_patched_paths", None) or [])
    # the first write after both multi-frame probes are journaled is
    # the take's
    writes = _half_way_write(
        monkeypatch,
        lambda: len([1 for _n, p in _probes(fake) if p.get("multi")]) == 2)
    assert _run_multi(fake) is False
    assert len(writes) > 13               # the probes, the take, its restore
    assert {rel: (fake.repo / rel).read_bytes() for rel in files} == before
    assert list(fake._micro_patched_paths or []) == tracked
    decs = [p for n, p in fake.journal.events
            if n == "stall_coherence_decision"]
    assert decs[-1]["phase"] == "multi_deterministic"
    assert decs[-1]["outcome"] == "regate_failed"


def test_multi_probes_gate_readonly_the_take_gates_staged():
    """RR-F-04: the multi-frame probes stage=False, the multi-take
    stage=True (the single-probe wire, held at the multi level too)."""
    fake = _MultiFake(
        blobs={("HEAD", "pkg/other.c"): b"int cur_other;\n",
               ("REBASE_HEAD", "pkg/other.c"): b"int rep_other;\n"},
        clean_map={"pkg/file.c": {"int cur() { return NEW_CUR; }"},
                   "pkg/other.c": {"int cur_other;"}},
    )
    fake._seam_entry_diagnostics = [
        "pkg/other.c:10:1: 'X' undeclared (first use in this function)"]
    fake._stall_stage_sides = lambda path: {
        "current": fake.cur_text, "replayed": fake.rep_text}
    assert _run_multi(fake) is True
    # 2 single probes + 2 multi probes (read-only) then the take (staged)
    assert fake.gate_flags == [False, False, False, False, True]


def test_multi_frame_take_no_duplicate_tracking():
    """RR3-03 (fails pre-fix): the singles stage already appended the
    frame path before the multi-probe runs, so every post-singles
    multi-take DUPLICATED it in _micro_patched_paths (the extend used
    the raw implicated+[path], not the deduped _added the RR-F-04
    comment and the failed-re-gate cleanup both promise) — polluted
    tracking and a leak the staged consumer iterates. The take tracks
    exactly what it ADDS."""
    fake = _MultiFake(
        blobs={("HEAD", "pkg/other.c"): b"int cur_other;\n",
               ("REBASE_HEAD", "pkg/other.c"): b"int rep_other;\n"},
        clean_map={"pkg/file.c": {"int cur() { return NEW_CUR; }"},
                   "pkg/other.c": {"int cur_other;"}},
    )
    fake._seam_entry_diagnostics = [
        "pkg/other.c:10:1: 'X' undeclared (first use in this function)"]
    fake._stall_stage_sides = lambda path: {
        "current": fake.cur_text, "replayed": fake.rep_text}
    fake._micro_patched_paths = [fake.path]   # the singles stage's entry
    out = _run_multi(fake)
    assert out is True
    tracked = fake._micro_patched_paths
    assert tracked.count(fake.path) == 1, \
        f"duplicate tracking: {tracked}"
    assert "pkg/other.c" in tracked


def test_multi_frame_writes_bytes_back_when_a_stem_matches_a_binary_file():
    """An error in the merged file has that file's stem, and the probe's
    lookup by stem can find a file of another kind first
    (nlohmann-json-history-0027: the stem "json" of an error in
    include/nlohmann/json.hpp matched doc/json.gif). The blob is read as
    bytes through surrogateescape (RR58-09); written through a strict
    encoder it emptied the file and raised before the restore ran, and
    the session died with a traceback on a tree it had changed. The probe
    writes bytes now, and restores whatever its gate did."""
    gif = b"GIF89a\x80\x00" + bytes(range(256))
    fake = _MultiFake(
        blobs={("HEAD", "doc/file.gif"): gif,
               ("REBASE_HEAD", "doc/file.gif"): gif},
        gate_ok=False)
    (fake.repo / "doc").mkdir()
    (fake.repo / "doc" / "file.gif").write_bytes(gif)
    fake._seam_entry_diagnostics = [
        "pkg/file.c:6803:21: error: 'x' has no member named 'get'"]
    fake._stall_stage_sides = lambda path: {
        "current": fake.cur_text, "replayed": fake.rep_text}
    assert _run_multi(fake) is False
    # both files are the session's again, byte for byte
    assert (fake.repo / "doc" / "file.gif").read_bytes() == gif
    assert (fake.repo / fake.path).read_text() == fake.merged_text
    probes = [p for n, p in fake.journal.events
              if n == "stall_frame_probe" and p.get("multi")]
    assert [p["files"] for p in probes] == [["doc/file.gif"]] * 2


# ---------------------------------------------------------------------------
# a probe judges a result of its own
# ---------------------------------------------------------------------------


def _with_the_real_gate(fake):
    """The fork with the real micro re-gate. The gate answers by file
    content and, as the gate does, writes its verdict on the result it is
    handed; every result it was handed is kept."""
    held = []

    def _run_tests(label, result, **kw):
        held.append(result)
        clean = (fake.repo / fake.path).read_text(encoding="utf-8") in fake.clean_texts
        result.tests_passed = clean
        return clean
    fake._run_tests = _run_tests
    fake._micro_re_gate = Orchestrator._micro_re_gate.__get__(fake)
    fake.gate_results = held
    return fake


def test_a_tie_that_declines_leaves_the_seams_verdict_on_the_step():
    """Both frames probe clean and the tie abstains: the step escalates.
    The probes handed the step's own result to the gate, which writes its
    verdict there, so the step's record then said its tree had passed the
    tests, and the experience of a failed tree read as passing. A probe
    judges a result of its own: the step keeps the verdict the seam left
    on it."""
    fake = _with_the_real_gate(_tie_fake())
    fake.result.tests_passed = False       # the seam's verdict on the merged tree
    assert _fork(fake, _Client(_outcome("NONE_OF_THE_ABOVE"))) is False
    assert fake.result.tests_passed is False
    assert len(fake.gate_results) == 2
    assert all(r is not fake.result for r in fake.gate_results)


def test_the_probe_flavor_gates_a_throwaway_result_and_the_take_the_steps_own():
    """What the two flavors hand the gate. The throwaway carries the
    step's units: the gate reads them for the merged paths and for the
    crate a cargo check runs from. The take judges the step's own result,
    and its verdict is the step's."""
    from types import SimpleNamespace

    from capybase.unit_outcomes import StepResult

    held = []

    def _run_tests(label, result, **kw):
        held.append(result)
        result.tests_passed = True
        return True
    holder = SimpleNamespace(step=3, journal=_Journal(), _micro_patched_paths=[])
    holder._run_tests = _run_tests
    # the take stages through the real helper (nothing is patched here)
    holder._stage_shipped_paths = (
        Orchestrator._stage_shipped_paths.__get__(holder))
    result = StepResult(step_index=3)
    result.tests_passed = False
    result.units_by_path = {"pkg/a.c": []}
    assert Orchestrator._micro_re_gate(holder, result, stage=False) is True
    assert held[0] is not result and held[0].step_index == 3
    assert list(held[0].units_by_path) == ["pkg/a.c"]
    assert result.tests_passed is False
    assert Orchestrator._micro_re_gate(holder, result) is True
    assert held[1] is result and result.tests_passed is True


# ---------------------------------------------------------------------------
# the fork's writes are the backend's — atomic, and a failed restore is said
# ---------------------------------------------------------------------------


def _real_write(fake):
    """The fake's git answers the backend's real write (tmp + replace).
    No git call stands behind it for a file that exists."""
    from capybase.git_backend import GitBackend
    fake.git.write_worktree_file = (
        GitBackend.write_worktree_file.__get__(fake.git))


def _full_disk(monkeypatch, repo) -> list:
    """Every write-open under ``repo`` meets a full disk: on an existing
    file the truncate lands, then the write has no room. Returns the
    names the disk refused."""
    import builtins
    import io
    import os
    real_open = builtins.open
    refused: list[str] = []

    def _no_room(file, mode="r", *args, **kwargs):
        under = (isinstance(file, os.PathLike)
                 and repo in Path(os.fspath(file)).parents)
        if ("w" in mode or "a" in mode) and under:
            handle = real_open(file, mode, *args, **kwargs)
            handle.close()
            refused.append(os.fspath(file))
            raise OSError(28, "No space left on device")
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", _no_room)
    monkeypatch.setattr(io, "open", _no_room)
    return refused


def _failed_restores(fake):
    return [p for n, p in fake.journal.events
            if n == "stall_frame_restore_failed"]


def test_a_full_disk_at_the_probes_leaves_the_buffer_standing(monkeypatch):
    """The probes and their restores write through the backend's atomic
    write. They were the bare in-place Path.write_bytes: on a full disk
    the probe's write-open truncated the merged file before the write
    failed, and the restore that followed failed the same way and said
    nothing — the buffer the fork entered on stood truncated, with the
    escalation composed over it. A failed atomic write leaves the file
    standing, and a restore that cannot run is journaled with its path."""
    import os
    fake = _FakeOrch()                       # neither frame passes
    _real_write(fake)
    _full_disk(monkeypatch, fake.repo)
    assert _fork(fake) is False
    assert [p["passed"] for _n, p in _probes(fake)] == [False, False]
    assert (fake.repo / fake.path).read_text() == fake.merged_text
    assert not [n for n in os.listdir(fake.repo / "pkg") if ".tmp." in n]
    restores = _failed_restores(fake)
    assert restores, "the restore that could not run is not journaled"
    assert {p["path"] for p in restores} == {fake.path}
    assert "No space left on device" in restores[0]["error"]


def test_a_full_disk_at_the_take_leaves_the_buffer_standing(monkeypatch):
    """The take's write and its restore too: a take whose write the disk
    refuses declines as a take whose gate failed, with the buffer the
    fork entered on still on disk."""
    import builtins
    import io
    import os
    fake = _FakeOrch()                       # one clean frame: the take follows
    fake.clean_texts = {fake.cur_text}
    _real_write(fake)
    real_open = builtins.open

    def _no_room(file, mode="r", *args, **kwargs):
        # room for both probes; none once they are journaled — the take's
        under = (isinstance(file, os.PathLike)
                 and fake.repo in Path(os.fspath(file)).parents)
        if ("w" in mode or "a" in mode) and under \
                and len(_probes(fake)) == 2:
            raise OSError(28, "No space left on device")
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", _no_room)
    monkeypatch.setattr(io, "open", _no_room)
    assert _fork(fake) is False
    assert [p["passed"] for _n, p in _probes(fake)] == [True, False]
    assert (fake.repo / fake.path).read_text() == fake.merged_text
    assert fake.path not in (fake._micro_patched_paths or [])
    assert _decision(fake)[-1][1]["outcome"] == "regate_failed"
    assert {p["path"] for p in _failed_restores(fake)} == {fake.path}


def test_a_multi_frame_restore_that_cannot_run_names_each_file(monkeypatch):
    """The multi-frame probe writes each implicated file and the frame
    through the same backend write, and a restore that fails is journaled
    per file — its helper's restore swallowed the failure."""
    fake = _MultiFake(
        blobs={("HEAD", "pkg/other.c"): b"int cur_other;\n",
               ("REBASE_HEAD", "pkg/other.c"): b"int rep_other;\n"},
        gate_ok=False)
    fake._seam_entry_diagnostics = [
        "pkg/other.c:10:1: 'X' undeclared (first use in this function)"]
    fake._stall_stage_sides = lambda path: {
        "current": fake.cur_text, "replayed": fake.rep_text}
    files = (fake.path, "pkg/other.c")
    before = {rel: (fake.repo / rel).read_bytes() for rel in files}
    _real_write(fake)
    _full_disk(monkeypatch, fake.repo)
    assert _run_multi(fake) is False
    assert {rel: (fake.repo / rel).read_bytes() for rel in files} == before
    restores = _failed_restores(fake)
    assert restores, "the restores that could not run are not journaled"
    assert {p["path"] for p in restores} == set(files)


def test_the_applied_commit_subject_is_read_through_git(tmp_path):
    """The tie question's state tells the decider the applied commit's
    subject. The fork read the stopped rebase's message file at
    `repo/.git/rebase-merge/message` — in a linked worktree `.git` is a
    pointer file, the joined path is never one, and the state silently
    lost the subject. The backend resolves the state file through git."""
    from capybase.git_backend import GitBackend
    from tests.test_empty_side_decision import _linked_worktree

    wt = _linked_worktree(tmp_path, "Drop the stale frame\n\nbody\n")
    backend = GitBackend(repo=str(wt))
    fake = _tie_fake()
    plain = fake.git                      # the write face stays the fake's

    class _Git:
        repo = plain.repo         # the merged buffer stays the fake's

        def _read_rebase_ref(self, key):
            return backend._read_rebase_ref(key)

        def write_worktree_file(self, path, data):
            plain.write_worktree_file(path, data)

        def read_blob(self, ref, path):
            return plain.read_blob(ref, path)

    fake.git = _Git()
    client = _Client(_outcome(CUR_OPT))
    _fork(fake, client)
    (q, _unit_key), = client.asks
    assert "applied commit subject: Drop the stale frame" in "\n".join(q.context)
