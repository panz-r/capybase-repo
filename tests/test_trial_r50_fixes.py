"""TRIAL-R50's ledgered fixes: IC1 (the causal loop's churn guard —
unowned files are never written) and IC2 (the escalation reason
agrees with the attribution evidence). Source-law pins at deep inline
seats (the run loop and the causal loop's apply path), stash-RED."""

from __future__ import annotations

import inspect
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def test_r50_ic1_the_churn_guard_one_chance_per_unowned_file():
    """duckdb-0122: the symbol-rename rung rewrote src/parser/parser.cpp
    (an unowned sibling whose error the harness's OWN phase2 classifier
    had marked environmental) — GetTokenizer -> get_tokenizer ->
    GetTokenizer across six rounds, the R43-0127 churn disease. The
    guard's law: an unowned file gets ONE chance (the p38 golden is the
    design — caller.py, a real diagnostic, one edit, re-gate clean); a
    SECOND plan touching a file whose first chance failed the re-gate
    rejects the whole plan, journaled, before any write."""
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._try_causal_repair)
    i = src.index("unowned_path_churn")
    guard = src[i - 800:i + 500]
    assert "self._step_merged_paths(result)" in guard
    assert "_causal_unowned_tried" in guard
    assert "causal_repair_plan_rejected" in guard
    # the FIRST unowned plan passes (records the try, no rejection)
    assert "_causal_unowned_tried.update(_unowned)" in guard
    # the guard sits BEFORE the apply (nothing is written first)
    apply_i = src.index("write_worktree_file")
    assert i < apply_i, "the guard must precede the write seat"
    # and the churn rejection returns (declines)
    assert "return False" in src[i:i + 500]
    # the tried-set resets per invocation (the loop-head init)
    head = src.index("_causal_applied_files: set[str] = set()")
    assert "_causal_unowned_tried: set[str] = set()" in src[head:head + 200]


def test_r50_ic1_the_p38_golden_still_repairs_unowned_callers():
    """The design law the first cut of this guard broke: the causal
    loop's whole job includes the p38 class — an unowned includer a
    merged rename broke gets its ONE edit and the re-gate passes."""
    # the live law is the family test itself
    # (test_p38_golden_deterministic_repair_end_to_end, green under
    # this guard) — caller.py is not in the golden's merged paths, so
    # the golden passes ONLY under the one-chance law (an ownership-
    # only guard fails it). This pin asserts the guard's shape cannot
    # regress to ownership-only:
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._try_causal_repair)
    # ownership-only rejection is absent: the guard keys on _churned,
    # not on _unowned alone
    assert "if _churned:" in src
    assert "if _unowned:" not in src


def test_r50_ic2_the_reason_agrees_with_the_evidence():
    """The old STATIC fall-through text claimed 'errors attributed to a
    merged file' on EVERY escalation — duckdb-0122 escalated with an
    EMPTY attributed list on its own row (all six rounds declined
    attribution: file_absent_or_no_markers; the indictment was armed by
    the causal-delta 'new-only diagnostics' arm, not by attribution).
    The reason now has three arms, and the unattributed class names
    itself."""
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator)
    # The window runs from the escalation to the unattributed reason's own
    # first literal. It was counted off the word UNATTRIBUTED, which a
    # comment above the reason also carries: reworded one line longer, the
    # comment carried the reason out of the window and the pin failed on a
    # tree whose behavior had not changed.
    unattributed = '"pre-continue build failed with UNATTRIBUTED "'
    reason = src.index(unattributed)
    head = src.rindex("result.escalated = True", 0, reason)
    block = src[head:reason + 200]
    # the three arms, in order
    required = block.index('"pre-continue tests failed"')  # required
    # the arm keys on the indictment as the seam captured it
    indicted = block.index("_seam_entry_indicted", required)  # the arm key
    assert "attributed to a merged file" in block           # attributed
    assert "UNATTRIBUTED" in block                          # the new class
    # the phrase spans the split literal ("repair " + "ladder declined)")
    assert "ladder declined" in block
    # the UNATTRIBUTED arm is the ELSE — reached when the indictment
    # flag is False, i.e. the causal-delta arm did not arm it either
    assert block.index("else:", indicted) < block.index(unattributed)


def test_r50_ic2_the_r50_row_evidence_stands():
    """The live evidence this fix keys on (the control, against the
    retained trial row): every round's attributed list was EMPTY while
    the escalated reason claimed attribution."""
    import json
    rows = json.load(open("/var/tmp/m15abc/resultsR50.json"))
    r = [x for x in rows if x["id"] == "duckdb-history-0122"][0]
    assert r["verdict"] == "ESCALATE"
    assert "attributed to a merged file" in r["reason"]
    # and the journal's every tests_finished round attributed nothing
    import glob
    j = glob.glob("/var/tmp/m15abc/flightsR50/flights/"
                  "duckdb-history-0122/*/journal.jsonl")[0]
    rounds = [json.loads(l) for l in open(j)
              if json.loads(l)["event_type"] == "tests_finished"]
    assert rounds and all(
        not p["payload"]["attributed_merge_errors"] for p in rounds)
