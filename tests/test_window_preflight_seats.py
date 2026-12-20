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


def test_no_ask_spells_a_budget_the_window_does_not_cap():
    """One law for every ask's budget. An ask that passed the greater
    of a fixed floor and the configured maximum, with no term for the
    window, died on the server that holds a budget to the window
    whatever the prompt's size — the shape the adjudication asks, the
    component merge, the context merge, the two context repairs, the
    comment pass and the jury each spelled on their own. No call in the
    package passes that spelling, and no ask through the round store
    passes the configured maximum alone; the seats that keep a window
    arithmetic of their own cap by it. (The calibration probes pass the
    configured maximum by design — they measure it — and are not asks
    through the store.)"""
    import ast
    from pathlib import Path

    import capybase

    offenders = []
    for source in sorted(Path(capybase.__file__).parent.rglob("*.py")):
        for node in ast.walk(ast.parse(source.read_text())):
            if not isinstance(node, ast.Call):
                continue
            for value in (kw.value for kw in node.keywords
                          if kw.arg == "max_tokens"):
                reads_the_maximum = (
                    isinstance(value, ast.Attribute)
                    and value.attr == "max_tokens")
                uncapped = (
                    isinstance(value, ast.Call)
                    and isinstance(value.func, ast.Name)
                    and value.func.id == "max"
                    and any(isinstance(a, ast.Attribute)
                            and a.attr == "max_tokens"
                            for a in value.args))
                through_the_store = (
                    isinstance(node.func, ast.Name)
                    and node.func.id == "round_complete")
                if uncapped or (reads_the_maximum and through_the_store):
                    offenders.append(f"{source.name}:{value.lineno}")
            # an ask through the round store that spells no budget at all
            # goes out with the configured maximum: the same shape, by
            # omission — the store forwards only what the caller passes
            if (isinstance(node.func, ast.Name)
                    and node.func.id == "round_complete"
                    and not any(kw.arg == "max_tokens"
                                for kw in node.keywords)):
                offenders.append(f"{source.name}:{node.lineno}")
    assert offenders == []


def test_window_ask_floors_the_budget_and_caps_it_by_the_window():
    """The helper's own arithmetic: the larger of the seat's output
    estimate and the configured maximum, capped by what the window
    leaves and never under 256; a seat that fits its prompt by a budget
    law of its own takes the cap alone."""
    from types import SimpleNamespace as NS

    from capybase.orchestrator import window_ask

    def _orch(window, model_max):
        return NS(resolution_engine=NS(config=NS(
            context_window=window, max_tokens=model_max)),
            journal=NS(emit=lambda *a, **k: None), step=1)

    prompt = "x" * 4000
    ptok = estimate_tokens(prompt)
    assert ptok + 2048 <= 8192 - 256       # the prompt fits beside the floor
    # the configured maximum is the budget, the window leaves room for it
    assert window_ask(_orch(8192, 60000), prompt, seat="s") == 8192 - ptok
    # a small configured maximum does not shrink the seat's floor
    assert window_ask(_orch(8192, 100), prompt, seat="s") == 2048
    # a seat's larger output estimate holds
    assert window_ask(_orch(8192, 100), prompt, seat="s",
                      output_tokens=4096) == 4096
    # no second pre-flight for a seat with a budget law of its own: the
    # cap alone — what the window leaves, and 256 at the floor
    assert window_ask(_orch(2048, 100), prompt, seat="s",
                      preflight=False) == 2048 - ptok
    assert window_ask(_orch(1500, 100), prompt, seat="s",
                      preflight=False) == 256
    # a zero or absent window is no window: nothing is capped by it
    assert window_ask(_orch(0, 60000), prompt, seat="s") == 60000
    assert window_ask(NS(resolution_engine=NS(config=NS()), journal=None,
                         step=1), prompt, seat="s") == 2048


def test_no_configured_window_declines_no_prompt():
    """A config that states no context window states no cap: no prompt is
    over a window nobody named, and the reply's budget is the seat's floor
    or the configured maximum, whole. The seats read an unstated window as
    8192 — a prompt larger than that was refused by its own harness, and a
    fitting one had its reply cut to what 8192 left."""
    from capybase.orchestrator import window_ask

    def _seat(window, model_max):
        return NS(resolution_engine=NS(config=NS(
            context_window=window, max_tokens=model_max)),
            journal=NS(emit=lambda *a, **k: None), step=1)

    big = "x" * 200_000          # far over any window the seats assumed
    assert window_ask(_seat(0, 60000), big, seat="s") == 60000
    # absent altogether
    bare = NS(resolution_engine=NS(config=NS(max_tokens=60000)),
              journal=NS(emit=lambda *a, **k: None), step=1)
    assert window_ask(bare, big, seat="s") == 60000
    # through a seat: the ask is made, and nothing is journaled over a window
    o = _orch(0)
    out = o._adjudicate_raw("decide:\n" + BIG)
    assert out == {"choice": "replayed", "confidence": 0.95,
                   "reason": "the newer pass"}
    assert o.calls == [2048]
    assert not _over(o.events, "adjudication_prompt_over_window")


# --- the comment pass and the jury: the two asks that took the cap alone --

BIG_COMMENT = "# " + "y" * 24_000 + "\n"    # ~6K tokens: over a 4096 window


def _real(tmp_path, name, reply, window=4096):
    """A real orchestrator — the two seats read the repo, the comment
    ledger and the round store — with a stated window and a recording
    engine."""
    from tests.test_scaffold_floor_m12 import _orch

    orch = _orch(tmp_path, name)
    orch.calls = []

    def _raw(prompt, **kw):
        orch.calls.append(kw.get("max_tokens"))
        return NS(text=reply)
    orch.resolution_engine = NS(
        raw_complete=_raw, config=NS(context_window=window, max_tokens=2048))
    return orch


def _journal(orch):
    return [(e.event_type, e.payload) for e in orch.journal.read_events()]


def test_comment_pass_declines_an_over_window_prompt(tmp_path):
    from capybase.conflict_model import ConflictSide, ConflictUnit

    o = _real(tmp_path, "pre-comment", '{"actions": []}')
    unit = ConflictUnit(
        session_id="s", step_index=0, path="f.py", language="python",
        unit_id="f.py:0", marker_span=(0, 1),
        base=ConflictSide(label="BASE", text="# old\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=BIG_COMMENT),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="# r\n"),
        original_worktree_text="<<<<<<< HEAD\n" + BIG_COMMENT
                               + "=======\n# r\n>>>>>>> branch\n")
    out = o._run_comment_pass(
        "f.py", BIG_COMMENT, [], unit.original_worktree_text, [unit], "python")
    assert o.calls == []                      # the doomed call never ran
    rows = _over(_journal(o), "comment_cegis_prompt_over_window")
    assert len(rows) == 1 and rows[0]["window"] == 4096
    assert rows[0]["prompt_tokens~"] > 4096 and rows[0]["output_tokens~"] == 2048
    # the loop's own record: the ask was not made, and it says why
    fails = _over([e for e in out.events], "comment_model_call_failed")
    assert len(fails) == 1 and "over the window" in fails[0]["error"]
    assert out.succeeded is False


def test_jury_declines_an_over_window_prompt(tmp_path):
    for mode in ("shadow", "enforce"):
        o = _real(tmp_path, f"pre-jury-{mode}", '{"claims": []}')
        out = o._run_jury(
            "m.py", NS(succeeded=True, buffer="int main(){return 0;}\n",
                       final_plan=NS(actions=[NS(
                           operation="rewrite", text=BIG_COMMENT,
                           lineage_id="L1")])),
            [], "c", "int main(){return 0;}\n", "int main(){return 1;}\n",
            "int main(){return 2;}\n", mode=mode)
        assert o.calls == [], mode              # the doomed call never ran
        rows = _over(_journal(o), "jury_prompt_over_window")
        assert len(rows) == 1 and rows[0]["window"] == 4096, mode
        assert rows[0]["prompt_tokens~"] > 4096, mode
        if mode == "shadow":
            assert out == []
            assert [p["reason"] for p in
                    _over(_journal(o), "jury_shadow_skipped")] == [
                "atomize failed: PromptOverWindow"]
        else:
            # fail closed, as for a call that came back refused
            assert len(out) == 1 and out[0].route == "human_review"
            assert "atomize failed" in out[0].reason
