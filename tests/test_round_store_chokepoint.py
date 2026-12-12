"""The round store at the chokepoint: every seat that asks the model
keeps what it was shown and what answered — the ask stored before the
call, the reply after, under the seat's key (the file's path for a
per-file ask, a stable stem where several callers share one). The
adjudication seats here are driven on synthetic sides of their shape:
before the chokepoint they stored neither half, so a shipped ballot
could not be checked against what the model was shown."""
from __future__ import annotations

from types import SimpleNamespace as NS

from capybase.adapters.llm_openai import LLMResponse
from capybase.orchestrator import Orchestrator

BASE = "def run(key):\n    return key\n"
SIDES = {
    "current": "def run(key):\n    return prep(key)\n",
    "replayed": "def run(key):\n    return handle(key)\n",
}


class _KeepingJournal:
    """A journal whose round store is on: each stored half is recorded."""

    def __init__(self) -> None:
        self.rounds: list[tuple] = []
        self.events: list[str] = []

    def store_prompt(self, unit_id, attempt, text):
        self.rounds.append(("prompt", unit_id, attempt, text))

    def store_response(self, unit_id, attempt, text):
        self.rounds.append(("reply", unit_id, attempt, text))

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
    orch.resolution_engine.config = NS(max_tokens=2048)
    orch.step = 0
    return orch


def _rounds(orch) -> list:
    return [(k, u, n) for k, u, n, _t in orch.journal.rounds]


def test_whole_side_adjudication_keeps_its_round():
    orch = _orch('{"choice": "current", "confidence": 0.9, '
                 '"reason": "the rename is consistent"}')
    side, via = orch._adjudicate_whole_side(
        "lib.py", "python", BASE, SIDES)
    assert (side, via) == ("current", "llm_adjudication")
    assert _rounds(orch) == [("prompt", "lib.py", 0),
                             ("reply", "lib.py", 0)]
    shown, answered = orch.journal.rounds
    assert shown[3] == orch.resolution_engine.asks[0][0]
    assert "current" in answered[3]


def test_tier2_ballot_keeps_its_round():
    orch = _orch('{"decision": "current", "confidence": 0.9, '
                 '"reason": "the deleted helper has no caller"}')
    choice = orch._f1_tier2_adjudicate("lib.py", "python", BASE, SIDES)
    assert choice == "current"
    assert _rounds(orch) == [("prompt", "lib.py", 0),
                             ("reply", "lib.py", 0)]
    shown, answered = orch.journal.rounds
    assert shown[3] == orch.resolution_engine.asks[0][0]
    assert answered[3] != ""
