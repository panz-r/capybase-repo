"""Pins for the window-capped adjudication asks and the micro-CEGIS
rollback re-stage.

The adjudication seats here are driven on synthetic sides of their
shape: an ask sized ``max(2048, config.max_tokens)`` uncapped hands a
server that refuses an over-window ``max_tokens`` an ask past its
window — the whole-side adjudication falls to the churn heuristic and
the tier-2 ballot declines as a generic failure where a capped ask
returns a verdict. The subsumption adjudicator and the model-merge
twin already honor the window; these seats kept the literal.

The component-scoped merge ask of the decomposed resolve is the fourth:
it asked the literal for every component, and a refused ask skips the
component — a merge a capped ask would have produced is lost.
"""
from __future__ import annotations

from types import SimpleNamespace as NS

from capybase.adapters.llm_openai import LLMResponse
from capybase.conflict_model import estimate_tokens
from capybase.orchestrator import Orchestrator

WINDOW = 8192

BASE = "def run(key):\n    return key\n"
SIDES = {
    "current": "def run(key):\n    return prep(key)\n",
    "replayed": "def run(key):\n    return handle(key)\n",
}

BALLOT = '{"choice": "current", "confidence": 0.9, "reason": "r"}'
TIER2 = '{"decision": "current", "confidence": 0.9, "reason": "r"}'
MERGED_REPLY = (
    "```python\n"
    "def run(key):\n"
    "    if key:\n"
    "        return prep(key)\n"
    "    return handle(key)\n"
    "```\n")


class _KeepingJournal:
    def __init__(self) -> None:
        self.events: list[str] = []

    def store_prompt(self, unit_id, attempt, text):
        pass

    def store_response(self, unit_id, attempt, text):
        pass

    def emit(self, name, payload, **kw):
        self.events.append(name)


class _Engine:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.asks: list[tuple] = []

    def raw_complete(self, prompt, **kw):
        self.asks.append((prompt, kw))
        return LLMResponse(text=self.reply, finish_reason="stop")


def _orch(reply: str) -> Orchestrator:
    orch = Orchestrator.__new__(Orchestrator)
    orch.config = NS(journal=NS(enabled=True, store_prompts=True))
    orch.journal = _KeepingJournal()
    orch.resolution_engine = _Engine(reply)
    # A config whose default ask dwarfs the window — the band where an
    # uncapped ask crosses it on a server that refuses the ask.
    orch.resolution_engine.config = NS(context_window=WINDOW,
                                       max_tokens=60000)
    orch.step = 0
    return orch


def _asked_max_tokens(orch) -> tuple[int, int]:
    prompt, kw = orch.resolution_engine.asks[0]
    return kw["max_tokens"], estimate_tokens(prompt)


def test_whole_side_ask_honors_window():
    orch = _orch(BALLOT)
    side, via = orch._adjudicate_whole_side("lib.py", "python", BASE, SIDES)
    assert (side, via) == ("current", "llm_adjudication")
    asked, ptok = _asked_max_tokens(orch)
    assert asked <= WINDOW - ptok


def test_tier2_ask_honors_window():
    orch = _orch(TIER2)
    choice = orch._f1_tier2_adjudicate("lib.py", "python", BASE, SIDES)
    assert choice == "current"
    asked, ptok = _asked_max_tokens(orch)
    assert asked <= WINDOW - ptok


def test_shared_raw_ask_honors_window():
    orch = _orch(BALLOT)
    verdict = orch._adjudicate_raw("decide between the sides")
    assert verdict == {"choice": "current", "confidence": 0.9,
                       "reason": "r"}
    asked, ptok = _asked_max_tokens(orch)
    assert asked <= WINDOW - ptok


def test_component_merge_ask_honors_window():
    orch = _orch(MERGED_REPLY)
    unit = NS(unit_id="lib.py:0:0", path="lib.py", language="python")
    merged = orch._component_merge_ask(
        unit, "run", SIDES["current"].rstrip("\n"),
        SIDES["replayed"].rstrip("\n"))
    assert merged is not None                  # a merge: both sides' lines
    asked, ptok = _asked_max_tokens(orch)
    assert asked <= WINDOW - ptok


# --- the empty-fast-fail P2 arm's span gate at the loop head ---------
#
# A marker-span unit's whole-file side is not a span resolution: the
# arm is gated to span-None units. The gate stood after the
# fragment-share check and the whole-file verify — for a marker-span
# unit the P2 loop compiled each stage side as the whole file and
# emitted the fragment-share decline rows, all discarded by the gate.

def _scaffold_conflict():
    """A conflicted file whose hunk's neighborhood carries 12 distinct
    scaffold lines the judge can score."""
    scaffold = [f"scaffold_line_{i}" for i in range(12)]
    conflict = "\n".join(
        scaffold
        + ["<<<<<<< HEAD", "current_side_body()",
           "=======", "replayed_side_body()", ">>>>>>> other"])
    return scaffold, conflict


def _p2_orch(side_text, conflict):
    """An orch whose model replies are empty (both P1 sides fail
    verify) and whose stage sides are present, with the whole-file
    verify recorded, never passing."""
    orch = Orchestrator.__new__(Orchestrator)
    orch.config = NS(journal=NS(enabled=True, store_prompts=False))
    events: list[str] = []

    class _Journal:
        def emit(self, name, payload=None, **kw):
            events.append(name)

    class _Verification:
        def __init__(self) -> None:
            self.file_verifies: list[tuple] = []

        def verify(self, unit, cand):
            return NS(passed=False, hard_failures=[])

        def verify_file(self, path, language, worktree, spans, *,
                        repo_root, whole_text, whole_is_pristine_side):
            self.file_verifies.append((path, whole_text))
            return NS(passed=False, hard_failures=[])

    ver = _Verification()
    orch.journal = _Journal()
    orch.step = 0
    orch.verification = ver
    orch.git = NS(repo="/tmp/nowhere")
    orch._micro_stage_sides = lambda path: (
        {"current": side_text, "replayed": side_text}, conflict)

    from types import SimpleNamespace as NSUnit
    unit = NSUnit(
        unit_id="f.py:1", path="f.py", language="python",
        marker_span=(12, 16), unit_kind="marker",
        original_worktree_text=conflict,
        base=NSUnit(text=""),
        current=NSUnit(text="current_side_body()"),
        replayed=NSUnit(text="replayed_side_body()"),
    )
    failed = NSUnit(attempts=[])
    return orch, unit, failed, ver, events


def test_p2_arm_compiles_no_stage_side_for_a_marker_span_unit():
    """The span gate stands before the fragment-share check and the
    whole-file verify: a marker-span unit reaching the arm spends no
    compiler invocation on results the gate discards."""
    scaffold, conflict = _scaffold_conflict()
    side_text = "\n".join(scaffold) + "\nside_body()\n"   # share 1.0
    orch, unit, failed, ver, events = _p2_orch(side_text, conflict)
    assert orch._empty_fast_fail_recovery(unit, failed) is None
    assert ver.file_verifies == []


def test_p2_arm_emits_no_fragment_decline_for_a_marker_span_unit():
    """The span gate stands before the fragment-share check: a
    marker-span unit emits no fragment-share decline row the gate
    could never act on."""
    scaffold, conflict = _scaffold_conflict()
    side_text = "scaffold_line_0\nfragment_body()\n"      # share ~1/12
    orch, unit, failed, ver, events = _p2_orch(side_text, conflict)
    assert orch._empty_fast_fail_recovery(unit, failed) is None
    assert "whole_file_side_declined" not in events
    assert ver.file_verifies == []


# --- the micro-CEGIS rollback's re-stage after a refused restore ------
#
# The rollback re-stages each snapshot path after writing the pre-seam
# bytes back. A write that is refused (the file unwritable) while git
# can still read it leaves the worktree holding whatever it holds —
# staging it launders it into the index the continue commits, under a
# rollback event whose restage_failed is empty. The re-stage skips a
# path whose restore failed, and the event names the path.

def test_rollback_skips_the_restage_of_a_refused_restore(tmp_path):
    target = tmp_path / "lib.py"
    target.write_bytes(b"pristine\n")
    target.chmod(0o444)                      # readable, not writable
    try:
        orch = Orchestrator.__new__(Orchestrator)
        orch.step = 0
        orch._last_attributed_merge_errors = [
            "lib.c:1: error: redefinition of 'x'"]
        events: list[tuple[str, dict]] = []

        class _Journal:
            def emit(self, name, payload=None, **kw):
                events.append((name, dict(payload)))

        orch.journal = _Journal()
        stages: list[list[str]] = []

        class _Git:
            repo = str(tmp_path)

            # the rollback's handback writes through the backend's
            # atomic write; the fake answers it with a plain in-place
            # write so the refused write (the chmod'd file below)
            # still raises OSError
            def write_worktree_file(self, path, data):
                (tmp_path / path).write_bytes(data)

            def stage_paths(self, paths):
                stages.append(list(paths))

        orch.git = _Git()
        orch._step_merged_paths = lambda result: ["lib.py"]
        orch._micro_repair_duplicates = lambda paths, errors: True
        orch._micro_re_gate = lambda result: False
        orch._micro_inject_missing_symbols = lambda paths, errors: False
        orch._micro_patch_missing_symbols = lambda paths, errors: False

        assert orch._try_micro_cegis(object()) is False

        rollbacks = [p for n, p in events
                     if n == "micro_cegis_stage_rollback"]
        assert rollbacks, events
        # the declined repair is not staged into the index
        assert stages == []
        # the refused restore is named in the event, beside restage_failed
        assert rollbacks[0]["restore_failed"] == ["lib.py"]
    finally:
        target.chmod(0o644)


# --- the rescue-accept helpers stamp the retry count ------------------
#
# The unit loop's accept seats stamp outcome.retry_count (the feature
# vector and the memory record read it — an unstamped accept reports
# "accepted in 0 retries"). The rescue-accept helpers minted their
# outcomes without the stamp, and one of their callers — the
# post-construction oversized check — fires in-loop where the count
# can exceed zero.

def _accept_orch():
    orch = Orchestrator.__new__(Orchestrator)
    orch.step = 0

    class _Journal:
        def emit(self, name, payload=None, **kw):
            pass

    orch.journal = _Journal()
    orch.verification = NS(verify=lambda unit, cand: NS(
        passed=True, hard_failures=[]))
    orch.git = NS(repo="/tmp/nowhere")
    orch._strictness_blocks_pre_llm = (
        lambda unit, cand, val, mechanism: False)
    orch._journal_validation = lambda *a, **kw: None
    return orch


def _accept_unit():
    return NS(path="lib.py", unit_id="lib.py:1",
              base=NS(text=""), current=NS(text="body_one()"),
              replayed=NS(text="body_two()"), marker_span=(1, 2),
              original_worktree_text="")


def _accept_cand(unit):
    from capybase.conflict_model import CandidateResolution
    return CandidateResolution(
        candidate_id=f"{unit.unit_id}:rescue", unit_id=unit.unit_id,
        model_name="rescue", prompt_version="v1",
        resolved_text="body_one()\n")


def test_rescue_candidate_accept_stamps_the_count():
    orch = _accept_orch()
    unit = _accept_unit()
    out = orch._accept_rescue_candidate(
        unit, _accept_cand(unit), "mech", "why", retry_count=2)
    assert out is not None and out.retry_count == 2


def test_r3_accept_stamps_the_count():
    orch = _accept_orch()
    unit = _accept_unit()
    out = orch._accept_r3(
        unit, _accept_cand(unit), NS(passed=True, hard_failures=[]),
        None, retry_count=3)
    assert out is not None and out.retry_count == 3


def test_empty_fast_fail_accepts_stamp_the_count():
    orch = _accept_orch()
    unit = _accept_unit()
    # P1 arm: the single-side fallback accepts (verify passes).
    out = orch._empty_fast_fail_recovery(unit, NS(), retry_count=4)
    assert out is not None and out.retry_count == 4

    # P2 arm: both single sides fail, the whole-file side accepts.
    orch.verification = NS(
        verify=lambda unit, cand: NS(passed=False, hard_failures=[]),
        verify_file=lambda *a, **kw: NS(passed=True, hard_failures=[]))
    orch._micro_stage_sides = lambda path: (
        {"current": "side_body()\n", "replayed": "side_body()\n"}, "")
    from capybase.conflict_model import ConflictSide, ConflictUnit
    unit = ConflictUnit(
        session_id="s", step_index=0, path="lib.py", language="python",
        conflict_type="UU", unit_id="lib.py:1",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="body_one()"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="body_two()"),
        original_worktree_text="", marker_span=None)
    out = orch._empty_fast_fail_recovery(unit, NS(), retry_count=5)
    assert out is not None and out.retry_count == 5


def test_oversized_retry_accept_stamps_the_loop_count(tmp_path):
    """The corner: a RETRY whose prompt outgrows the window lands on the
    post-construction oversized check, and its decomposed-resolve accept
    returned the helper's outcome with retry_count == 0 — accepted in 0
    retries for an outcome produced on a retry."""
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (["init", "-q", "-b", "main"],
                ["config", "user.email", "t@t"],
                ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True)
    (repo / "a.c").write_text("int x = 1;\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "a.c"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"],
                   check=True)

    from capybase.config import Config
    from capybase.conflict_model import CandidateResolution, ConflictSide, \
        ConflictUnit

    cfg = Config()
    cfg.model.model = "fake"
    cfg.model.context_window = 8192
    cfg.journal.enabled = False
    cfg.journal.store_prompts = False
    cfg.future.enable_source_portfolio = False

    builds = {"n": 0}

    class _FakeEngine:
        config = cfg.model

        def build_attempt_prompt(self, unit, context, **kw):
            builds["n"] += 1
            if builds["n"] == 1:
                return ("resolve the unit", "v1", [])
            return ("word " * 12000, "v1", [])   # oversized on the retry

        def propose(self, unit, context, **kw):
            return [CandidateResolution(
                candidate_id=f"{unit.unit_id}:bad", unit_id=unit.unit_id,
                model_name="fake", resolved_text="<<<<<<< HEAD\n",
                prompt_version="v1")]

    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=_FakeEngine())
    orch.step = 1
    orch.journal.store_prompt = lambda *a, **kw: None
    orch._try_structural_resolve = lambda unit: None
    orch._try_combination_search = lambda unit: None
    orch._try_test_gated_side = lambda unit: None
    orch._try_block_capture = lambda unit: None

    unit = ConflictUnit(
        session_id=orch.session_id, step_index=1, path="a.c",
        language="c", conflict_type="UU", unit_id="a.c:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="int x = 1;\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="int x = 2;\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="int x = 3;\n"),
        original_worktree_text="int x = 2;\n", marker_span=(0, 1))

    from capybase.unit_outcomes import UnitOutcome
    stub = UnitOutcome(unit=unit, accepted=NS())
    orch._accept_decomposed_resolve = lambda unit: stub

    outcome = orch._resolve_unit(unit)
    assert outcome is stub
    assert builds["n"] >= 2          # the oversized guard fired on a retry
    assert outcome.retry_count == 1  # the loop's count, not 0
