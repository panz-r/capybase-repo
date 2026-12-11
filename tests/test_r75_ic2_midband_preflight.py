"""R75-IC2 — the midband subsumption adjudicator's window pre-flight
(duckdb-0061's registration, completed: the R74 live shape).

The live case (TRIAL-R74, duckdb-0061): the side-collapse collapse's
midband_subsumption adjudication call DIED with a raw HTTP 400 — the
prompt carried whole sides of a 312KB generated peg-grammar header,
many times the endpoint's window. The fail-open path held (the
collapse accepted, the R72-IC1 union bar flagged it — the design
worked), but the death journaled as
midband_subsumption_adjudication_failed instead of a clean window
decline, and burned a doomed round trip. The v2 merge route has had
exactly this pre-flight since R56; this pins it at the midband seat:
prompt + the sample ask must fit the window (256 drift margin, the
v2 guard's own law) or the adjudication declines cleanly with the
estimates journaled. NOT flag-gated: the doomed call's outcome was
already None — this changes the journal and the round trip, not any
decision.
"""
import json
from types import SimpleNamespace as NS

import capybase.orchestrator as orch_mod
from capybase.orchestrator import Orchestrator


def _resp(text):
    return NS(text=text)


def _orch(events, calls, window, side_texts):
    o = Orchestrator.__new__(Orchestrator)
    o.config = NS(features=NS())
    o.journal = NS(emit=lambda name, payload, **kw: events.append(
        (name, payload)))
    o.step = 1
    o.git = NS(repo="stub-repo")

    def _raw_complete(prompt, **kw):
        calls.append(len(prompt))
        return _resp(json.dumps(
            {"verdict": "superseded", "confidence": 0.95,
             "reason": "loser adds nothing"}))
    o.resolution_engine = NS(
        raw_complete=_raw_complete,
        config=NS(context_window=window, max_tokens=2048))
    return o


def _run(monkeypatch, orch, sides, winner="current"):
    monkeypatch.setattr(
        orch_mod, "gather_winner_tree", lambda *a, **k: {},
        raising=False)
    import capybase.subsumption_evidence as _se
    monkeypatch.setattr(_se, "gather_winner_tree", lambda *a, **k: {})
    return orch._adjudicate_subsumption(
        "p.hpp", "cpp", "int base(void);\n", sides, winner)


def test_r75_ic2_over_window_prompt_declines_cleanly(monkeypatch):
    """THE LIVE SHAPE: whole sides far over the window — no LLM call,
    a clean midband_subsumption_prompt_over_window event with the
    estimates, and None (the standing fail-open outcome)."""
    events: list = []
    calls: list = []
    big = "x" * 200_000          # ~50k tokens >> the 8192 window
    out = _run(monkeypatch, _orch(events, calls, 8192, None),
               {"current": big, "replayed": big + "y"})
    assert out is None
    assert calls == []                      # the doomed call never ran
    ows = [p for n, p in events
           if n == "midband_subsumption_prompt_over_window"]
    assert len(ows) == 1
    assert ows[0]["window"] == 8192
    assert ows[0]["prompt_tokens~"] > 8192
    assert ows[0]["estimator"]


def test_r75_ic2_fitting_prompt_adjudicates_normally(monkeypatch):
    """A fitting prompt: the sample loop runs as before and the
    adjudication returns its verdict (the standing law untouched)."""
    events: list = []
    calls: list = []
    out = _run(monkeypatch, _orch(events, calls, 8192, None),
               {"current": "int cur(void);\n",
                "replayed": "int rep(void);\n"})
    assert out is not None
    assert out["verdict"] == "superseded"
    assert len(calls) == 3                  # the three-sample ballot
    assert not any(n == "midband_subsumption_prompt_over_window"
                   for n, _ in events)


def test_sample_ask_honors_the_window_the_preflight_cleared(monkeypatch):
    """The draw's ask must fit the window the pre-flight just cleared.
    The guard sizes the output at a fixed 2048 precisely because
    config.max_tokens can exceed the window and make the guard
    unsatisfiable — then asking max(2048, config.max_tokens) uncapped
    reintroduces the same doomed call on the band where the prompt fits
    but config.max_tokens does not: all three paid draws go out over the
    window and die on the server class that refuses an over-window
    max_tokens, and the seat declines as a generic failure where a
    capped ask would have returned a verdict. The v2 route's spelling:
    ask min(window - prompt_tok, max(out_tok, model_max))."""
    events: list = []
    asks: list = []

    def _raw_complete(prompt, **kw):
        asks.append(kw.get("max_tokens"))
        return _resp(json.dumps(
            {"verdict": "superseded", "confidence": 0.95,
             "reason": "loser adds nothing"}))

    o = _orch(events, [], 8192, None)
    o.resolution_engine = NS(
        raw_complete=_raw_complete,
        config=NS(context_window=8192, max_tokens=60000))
    import capybase.subsumption_evidence as _se
    monkeypatch.setattr(_se, "gather_winner_tree", lambda *a, **k: {})
    out = o._adjudicate_subsumption(
        "p.hpp", "cpp", "int base(void);\n",
        {"current": "int cur(void);\n", "replayed": "int rep(void);\n"},
        "current")
    assert out is not None and out["verdict"] == "superseded"
    assert len(asks) == 3
    # the guard passed, so prompt + 2048 fit with the 256 margin; the
    # ask must therefore sit inside the window and keep the 2048 floor
    assert all(2048 <= a <= 8192 for a in asks)
