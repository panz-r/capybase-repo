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

    def __init__(self, *, flag=True, clean_texts=(), diagnostics=(),
                 multi_file=False) -> None:
        self.config = Config()
        self.config.features.stall_frame_decision = flag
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

    # -- the seams the fork touches (overridable surface) --
    def _stall_stage_sides(self, path):
        return {"current": self.cur_text, "replayed": self.rep_text}

    def _stall_attributed_path(self, result):
        return self.path

    def _micro_re_gate(self, result):
        self._gate_calls += 1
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
    fake._stall_frame_client = client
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


def test_flag_off_is_inert():
    fake = _FakeOrch(flag=False, clean_texts=("anything",))
    assert _fork(fake) is False
    assert fake.journal.events == []
    assert fake._gate_calls == 0


def test_latch_once_per_step_path():
    fake = _FakeOrch(clean_texts=(fake.cur_text if False else "",)) \
        if False else _FakeOrch()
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
    fake = _FakeOrch(clean_texts=(fake_cur := None,)) if False else \
        _FakeOrch()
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

    def flaky(result):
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
