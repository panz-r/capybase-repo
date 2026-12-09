"""The round-persistence law for the unpersisted model asks: prompt
before the call, response after — the discipline the whole-file region
round already carries (its own comment names it the law of every other
seat). Four seats asked the model and wrote nothing: a micro-patch
accept that shipped could not be checked against what the model was
shown. Pinned at each seat with a recording journal."""

from __future__ import annotations

from types import SimpleNamespace


class _RoundJournal:
    """emit + the round-artifact stores, recording instead of writing."""

    def __init__(self):
        self.events = []
        self.prompts = []
        self.responses = []

    def emit(self, event, payload, **kw):
        self.events.append((event, payload))

    def store_prompt(self, unit_id, attempt, text):
        self.prompts.append((unit_id, attempt, text))

    def store_response(self, unit_id, attempt, text):
        self.responses.append((unit_id, attempt, text))


def _persists_config():
    return SimpleNamespace(
        model=SimpleNamespace(model="fake", context_window=0),
        journal=SimpleNamespace(enabled=True, store_prompts=True),
    )


def _py_unit(text, path="src/f.py"):
    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit)

    unit = ConflictUnit(
        session_id="s", step_index=1, path=path, language="python",
        conflict_type="UU", unit_id=f"{path}:1:0",
        unit_kind="whole_file",
        base=ConflictSide(label="BASE", text=text),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=text),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=text),
        original_worktree_text=text, marker_span=None,
        structural_metadata={})
    cand = CandidateResolution(
        candidate_id=f"{path}:1:0:structural", unit_id=f"{path}:1:0",
        model_name="structural", prompt_version="structural",
        resolved_text=text, provenance="deterministic_structural")
    return unit, cand


def test_the_micro_patch_round_is_stored():
    from capybase.orchestrator import Orchestrator

    orch = object.__new__(Orchestrator)
    orch.journal = _RoundJournal()
    orch.step = 1
    orch.config = _persists_config()
    text = "pad_row_one = 1\nfix_touch = 2\npad_row_three = 3\n"
    orch.resolution_engine = SimpleNamespace(
        raw_complete=lambda prompt, **kw: SimpleNamespace(
            text='{"resolved_text": "'
                 "pad_row_one = 1\\nfix_touch = 2\\n"
                 'pad_row_three = 3"}'))
    unit, cand = _py_unit(text)
    failures = [SimpleNamespace(
        validator="build", message="src/f.py:2:1: error: pad_defect",
        detail={})]
    orch._micro_patch_repair(
        "src/f.py", text, [(unit, cand)], failures)
    assert len(orch.journal.prompts) == 1, (
        "the micro-patch ask must persist its prompt")
    assert len(orch.journal.responses) == 1, (
        "the micro-patch ask must persist its response")
    uid, attempt, _ = orch.journal.prompts[0]
    assert (uid, attempt) == ("src/f.py:1:0", 0)
    assert orch.journal.responses[0][0] == "src/f.py:1:0"


def test_the_adjudication_ask_is_stored():
    from capybase.orchestrator import Orchestrator

    orch = object.__new__(Orchestrator)
    orch.journal = _RoundJournal()
    orch.step = 1
    orch.config = _persists_config()
    orch.resolution_engine = SimpleNamespace(
        config=SimpleNamespace(max_tokens=512),
        raw_complete=lambda prompt, **kw: SimpleNamespace(
            text='{"choice": "keep_delete", "confidence": 0.9, '
                 '"reason": "deliberate removal"}'))
    adj = orch._adjudicate_raw("decide")
    assert adj is not None and adj["choice"] == "keep_delete"
    assert len(orch.journal.prompts) == 1, (
        "the adjudication ask must persist its prompt")
    assert len(orch.journal.responses) == 1, (
        "the adjudication ask must persist its response")
    assert orch.journal.prompts[0][1] == 0
    assert orch.journal.responses[0][:2] == orch.journal.prompts[0][:2]


def test_the_component_merge_ask_is_stored():
    from capybase.orchestrator import Orchestrator

    orch = object.__new__(Orchestrator)
    orch.journal = _RoundJournal()
    orch.step = 1
    orch.config = _persists_config()
    orch.resolution_engine = SimpleNamespace(
        config=SimpleNamespace(max_tokens=512),
        raw_complete=lambda prompt, **kw: SimpleNamespace(
            text="```cpp\nalpha_line_one\nbeta_line_two\n```"))
    unit = SimpleNamespace(language="cpp", path="m.cpp",
                           unit_id="m.cpp:1:0")
    merged = orch._component_merge_ask(
        unit, "pad_comp", "alpha_line_one\n", "beta_line_two\n")
    assert merged is not None
    assert len(orch.journal.prompts) == 1, (
        "the component ask must persist its prompt")
    assert len(orch.journal.responses) == 1, (
        "the component ask must persist its response")
    assert orch.journal.prompts[0][0] == "m.cpp:1:0"
    assert orch.journal.responses[0][0] == "m.cpp:1:0"


def test_the_ordered_splice_response_is_stored(tmp_path):
    from capybase.orchestrator import Orchestrator

    orch = object.__new__(Orchestrator)
    orch.journal = _RoundJournal()
    orch.step = 1
    orch.config = SimpleNamespace(
        model=SimpleNamespace(model="fake"),
        journal=SimpleNamespace(enabled=True, store_prompts=True),
        future=SimpleNamespace(
            splice_fitness_low=0.3, sbcr_floor=0.6,
            splice_max_chunks=16, splice_max_glue_insertions=2,
            splice_max_glue_lines=2),
    )
    orch.verification = SimpleNamespace(
        verify=lambda unit, cand: SimpleNamespace(
            passed=False, hard_failures=[]))
    orch.resolution_engine = SimpleNamespace(
        raw_complete=lambda prompt, **kw: SimpleNamespace(
            text='{"order": ["A1", "R1"]}'))
    unit = SimpleNamespace(
        path="m.cpp", language="cpp", unit_id="m.cpp:1:0",
        structural_metadata={"_sbcr_fitness": 0.45},
        current=SimpleNamespace(text="alpha_pad\n"),
        replayed=SimpleNamespace(text="beta_pad\n"))
    orch._try_ordered_splice(unit)
    assert len(orch.journal.prompts) == 1, (
        "the splice pick already persisted its prompt")
    assert len(orch.journal.responses) == 1, (
        "the splice pick must persist its response too")
    assert orch.journal.responses[0][0] == "m.cpp:1:0"
