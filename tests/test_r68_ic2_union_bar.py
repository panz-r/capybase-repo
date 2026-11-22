"""R68-IC2 — the takeover union bar (duckdb-0094's registration,
option (c): env-gated at birth; graduated default ON in fb081396 —
features.takeover_union_bar, with CAPYBASE_TAKEOVER_UNION_BAR=0 as
the harness kill switch).

The live case: the compile-clean takeover shipped CURRENT wholesale —
union share 1/3 journaled as telemetry-only (S31-D2's law), the
assurance pass vacuous (no tests), the replayed refactor silently
dropped. A takeover keeping less
than half the conflict union flags the step: the write stands
(compile-clean is still the best shippable state), the escalation is
the honesty, not a revert. The hatch bar's 0.5 precedent; the S28-149
drift-rescue landing stays out of scope (the registration named the
F1 takeover path alone).
"""
from types import SimpleNamespace as NS

from capybase.orchestrator import _takeover_union_bar_flag


# a marker file whose union is asymmetric: current 2 unique lines,
# replayed 6 — a current-only takeover keeps 2/8 = 25% < the bar
ORIGINAL = (
    "pre();\n"
    "<<<<<<< H\n"
    "cur_one();\n"
    "cur_two();\n"
    "=======\n"
    "rep_one();\n"
    "rep_two();\n"
    "rep_three();\n"
    "rep_four();\n"
    "rep_five();\n"
    "rep_six();\n"
    ">>>>>>> b\n"
    "post();\n"
)

CURRENT_TAKE = "pre();\ncur_one();\ncur_two();\npost();\n"      # 25%
UNION_TAKE = ("pre();\ncur_one();\ncur_two();\nrep_one();\nrep_two();\n"
              "rep_three();\nrep_four();\nrep_five();\nrep_six();\n"
              "post();\n")                                      # 100%


def _orch(armed: bool, events: list):
    return NS(config=NS(features=NS(takeover_union_bar=armed)),
              journal=NS(emit=lambda name, payload, **kw:
                         events.append((name, payload))),
              step=1)


def _result():
    return NS(escalated=False, reason="")


def test_r68_ic2_flag_off_default_lands_silent():
    """RR51-13: graduated fb081396 (the zero-flags law) — default ON; the env kill switch off-hands it. The takeover lands exactly as before — no
    escalation, no event (the flag is the entire change)."""
    events: list = []
    res = _result()
    _takeover_union_bar_flag(_orch(False, events), "p", "current",
                             ORIGINAL, CURRENT_TAKE, res)
    assert res.escalated is False and res.reason == ""
    assert events == []


def test_r68_ic2_low_union_share_flags_the_step():
    """The duckdb-0094 shape under the flag: a current takeover at 25%
    of the union escalates with the side and share named, and the
    journal carries the bar event (share + bar)."""
    events: list = []
    res = _result()
    _takeover_union_bar_flag(_orch(True, events), "src/p.cpp", "current",
                             ORIGINAL, CURRENT_TAKE, res)
    assert res.escalated is True
    assert "current" in res.reason and "25%" in res.reason
    assert events and events[0][0] == "takeover_union_bar"
    assert events[0][1]["share"] == 0.25 and events[0][1]["bar"] == 0.5


def test_r68_ic2_full_union_takeover_not_flagged():
    """A takeover keeping the whole union (a genuine subsumption) flags
    nothing — the bar targets one-sided LOSS, not takeovers."""
    events: list = []
    res = _result()
    _takeover_union_bar_flag(_orch(True, events), "p", "current",
                             ORIGINAL, UNION_TAKE, res)
    assert res.escalated is False
    assert events == []


def test_r68_ic2_non_marker_original_declines_cleanly():
    """No conflict content (a non-marker original) reads as None — no
    crash, no escalation; the bar only judges what it can measure."""
    events: list = []
    res = _result()
    _takeover_union_bar_flag(_orch(True, events), "p", "current",
                             "plain text, no markers", "whatever", res)
    assert res.escalated is False
    assert events == []
