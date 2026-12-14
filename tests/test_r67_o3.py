"""Pins for the window-capped adjudication asks and the micro-CEGIS
rollback re-stage.

The adjudication seats here are driven on synthetic sides of their
shape: an ask sized ``max(2048, config.max_tokens)`` uncapped hands a
server that refuses an over-window ``max_tokens`` an ask past its
window — the whole-side adjudication falls to the churn heuristic and
the tier-2 ballot declines as a generic failure where a capped ask
returns a verdict. The subsumption adjudicator and the model-merge
twin already honor the window; these seats kept the literal.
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
