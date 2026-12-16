"""The window pre-flight at the four asks that cap their completion.

The mid-band subsumption adjudicator declines an over-window prompt
before the call and journals the estimates. The three adjudication seats
that copied its window cap, and the component-merge ask, copied the cap
alone: an over-window prompt still made the doomed call and came back as
a generic failure with no record of why. Each seat declines first now —
prompt plus the 2048 reply floor inside the window less the 256 drift
margin, or no call.
"""
import json
from types import SimpleNamespace as NS

from capybase.f1_adjudication import f1_tier2_prompt
from capybase.orchestrator import Orchestrator, estimate_tokens

WINDOW = 8192
BIG = "int f(void) { return 1; }\n" * 20_000      # ~4.6M chars >> the window
# one reply for the three adjudication seats: the two that read
# `choice` and the tier-2 ballot, which reads `decision`
CHOICE = json.dumps({"choice": "replayed", "decision": "replayed",
                     "confidence": 0.95, "reason": "the newer pass"})


def _orch(window=WINDOW, reply=None):
    o = Orchestrator.__new__(Orchestrator)
    o.config = NS(features=NS())
    events: list = []
    calls: list = []
    o.journal = NS(emit=lambda name, payload, **kw: events.append(
        (name, payload)))
    o.step = 1
    o.git = NS(repo="stub-repo")

    def _raw_complete(prompt, **kw):
        calls.append(kw.get("max_tokens"))
        return NS(text=CHOICE if reply is None else reply)
    o.resolution_engine = NS(
        raw_complete=_raw_complete,
        config=NS(context_window=window, max_tokens=2048))
    o.events, o.calls = events, calls
    return o


def _over(events, name):
    return [p for n, p in events if n == name]


# --- the shared raw adjudication seat (_adjudicate_raw) ------------------

def test_raw_adjudication_declines_an_over_window_prompt():
    o = _orch()
    out = o._adjudicate_raw("decide:\n" + BIG)
    assert out is None
    assert o.calls == []                      # the doomed call never ran
    rows = _over(o.events, "adjudication_prompt_over_window")
    assert len(rows) == 1
    assert rows[0]["window"] == WINDOW
    assert rows[0]["output_tokens~"] == 2048
    assert rows[0]["prompt_tokens~"] > WINDOW
    assert rows[0]["estimator"]


def test_raw_adjudication_asks_a_fitting_prompt():
    o = _orch()
    out = o._adjudicate_raw("decide:\nint a;\n")
    assert out == {"choice": "replayed", "confidence": 0.95,
                   "reason": "the newer pass"}
    assert len(o.calls) == 1 and o.calls[0] >= 2048
    assert not _over(o.events, "adjudication_prompt_over_window")


# --- the F1 tier-2 ballot -----------------------------------------------

def _tier2(o, sides):
    return o._f1_tier2_adjudicate("p.rs", "rust", "fn base() {}\n", sides)


def test_tier2_ballot_declines_an_over_window_prompt():
    # the ballot's prompt is bounded (the diff hunks are clipped), so
    # the over-window band is the small window: this one leaves no room
    # for the floor reply
    window = 3072
    sides = {"current": BIG, "replayed": BIG + "fn extra() {}\n"}
    ptok = estimate_tokens(
        f1_tier2_prompt("p.rs", "fn base() {}\n",
                        sides["current"], sides["replayed"]))
    assert ptok + 2048 > window - 256
    o = _orch(window=window)
    out = _tier2(o, sides)
    assert out is None                       # weave: the standing outcome
    assert o.calls == []
    rows = _over(o.events, "f1_tier2_adjudication_prompt_over_window")
    assert len(rows) == 1 and rows[0]["window"] == window
    assert rows[0]["prompt_tokens~"] == ptok
    assert not [n for n, _ in o.events if n == "f1_tier2_adjudication_failed"]


def test_tier2_ballot_asks_a_fitting_prompt():
    o = _orch()
    out = _tier2(o, {"current": "fn a() { 1 }\n", "replayed": "fn a() { 2 }\n"})
    assert out == "replayed"
    assert len(o.calls) == 1 and o.calls[0] >= 2048
    assert not _over(o.events, "f1_tier2_adjudication_prompt_over_window")


# --- the whole-side adjudication -----------------------------------------

def _sides_over():
    long_line = "int f(void) { return 1; }  " * 60
    cur = (long_line + "\n") * 1200          # the prompt clips at 1200 lines
    return {"current": cur, "replayed": cur.replace("1", "2")}


def test_whole_side_adjudication_declines_an_over_window_prompt():
    o = _orch()
    picked, via = o._adjudicate_whole_side(
        "p.c", "c", "int base;\n", _sides_over())
    assert o.calls == []
    assert via == "churn_heuristic"          # the standing fallback
    assert picked in ("current", "replayed")
    rows = _over(o.events, "whole_side_adjudication_prompt_over_window")
    assert len(rows) == 1 and rows[0]["prompt_tokens~"] > WINDOW
    # the fallback's own record: the model was never asked
    tail = _over(o.events, "whole_side_adjudication")
    assert len(tail) == 1 and tail[0]["llm"] is None
    assert not [n for n, _ in o.events
                if n == "whole_side_adjudication_failed"]


def test_whole_side_adjudication_asks_a_fitting_prompt():
    o = _orch()
    picked, via = o._adjudicate_whole_side(
        "p.c", "c", "int base;\n",
        {"current": "int cur(void) { return 1; }\n",
         "replayed": "int rep(void) { return 2; }\n"})
    assert (picked, via) == ("replayed", "llm_adjudication")
    assert len(o.calls) == 1 and o.calls[0] >= 2048
    assert not _over(o.events, "whole_side_adjudication_prompt_over_window")


# --- the component-merge ask ---------------------------------------------

MERGED = ("```\n"
          "def run():\n"
          "    log('start')\n"
          "    return compute(2)\n"
          "```\n")


def _merge(o, cur, rep):
    unit = NS(unit_id="lib.py:0:0", path="lib.py", language="python")
    return o._component_merge_ask(unit, "run", cur, rep)


def test_component_merge_declines_an_over_window_prompt():
    o = _orch(reply=MERGED)
    out = _merge(o, "def run():\n" + BIG + "    return compute(1)\n",
                 "def run():\n    return compute(2)\n")
    assert out is None                       # the component is skipped
    assert o.calls == []
    rows = _over(o.events, "component_merge_prompt_over_window")
    assert len(rows) == 1 and rows[0]["prompt_tokens~"] > WINDOW


def test_component_merge_asks_a_fitting_prompt():
    o = _orch(reply=MERGED)
    merged = _merge(o, "def run():\n    log('start')\n    return compute(1)\n",
                    "def run():\n    return compute(2)\n")
    assert merged is not None and "log('start')" in merged
    assert len(o.calls) == 1 and o.calls[0] >= 2048
    assert not _over(o.events, "component_merge_prompt_over_window")
