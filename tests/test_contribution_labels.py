"""M10-10: the contribution labels — unique only when the
mechanism IS the unit's final acceptance; no_effect for
unused work; unknown where the counterfactual is unknowable;
marginal/redundant RESERVED (would-have evidence is M10-13's).
"""

from capybase.contribution_labels import (
    MARGINAL, REDUNDANT, UNIQUE, UNKNOWN, NO_EFFECT,
    label_attempts,
)


def _a(mech, outcome, unit="u1"):
    return {"mechanism": mech, "outcome": outcome,
            "unit_id": unit, "path": "f.py"}


def test_only_a_mattered_is_unique():
    rows = label_attempts(
        [_a("exact_reuse", "declined"),
         _a("structural_resolve", "declined"),
         _a("list_union", "solved")],
        [{"unit_id": "u1", "via": "list_union"}],
        "completed")
    assert [r["contribution"] for r in rows] == \
        [NO_EFFECT, NO_EFFECT, UNIQUE]


def test_superseded_solve_is_no_effect():
    """A produced a candidate; B's later acceptance
    superseded it — A's solve was never USED."""
    rows = label_attempts(
        [_a("list_union", "solved"),
         _a("llm", "solved")],
        [{"unit_id": "u1", "via": "list_union"},
         {"unit_id": "u1", "via": "llm"}],   # the LAST wins
        "completed")
    assert rows[0]["contribution"] == NO_EFFECT
    assert rows[1]["contribution"] == UNIQUE


def test_escalated_is_unknown_never_laundered():
    rows = label_attempts(
        [_a("list_union", "solved"),
         _a("llm", "declined")],
        [{"unit_id": "u1", "via": "list_union"}],
        "escalated")
    assert all(r["contribution"] == UNKNOWN for r in rows)


def test_marginal_and_redundant_reserved():
    """The would-have evidence does not exist yet — asserting
    marginal/redundant from schedule alone would be the guess
    the registration forbids; the labels are reserved."""
    rows = label_attempts(
        [_a("sbcr", "declined"),      # seeded the solver?
         _a("llm", "solved")],
        [{"unit_id": "u1", "via": "llm"}],
        "completed")
    # the seeder's marginality is UNKNOWABLE today — it is
    # labeled no_effect (nothing it produced was used), and
    # the reserved labels never appear from this folder
    assert rows[0]["contribution"] == NO_EFFECT
    assert all(r["contribution"] not in (MARGINAL, REDUNDANT)
               for r in rows)


def test_the_fold_labels_from_real_journal_shapes(tmp_path):
    """THE REVIEW'S PROOF: a REAL-shaped journal (acceptance
    payloads WITHOUT unit_id — the identity rides the event's
    top level; via='plain_llm' — the family label) labels the
    model solve UNIQUE through the fold."""
    import json as _json
    from capybase.contribution_labels import fold_contributions
    d = tmp_path / "s1"
    d.mkdir()
    lines = [
        {"seq": 1, "session_id": "s", "event_type":
         "session_started", "payload": {}},
        {"seq": 2, "session_id": "s", "event_type":
         "mechanism_attempt", "unit_id": "f.py:1:0",
         "path": "f.py", "payload": {
             "mechanism": "llm", "outcome": "solved"}},
        {"seq": 3, "session_id": "s", "event_type":
         "candidate_accepted", "unit_id": "f.py:1:0",
         "path": "f.py", "payload": {
             "candidate_id": "x", "via": "plain_llm"}},
        {"seq": 4, "session_id": "s", "event_type":
         "session_completed", "payload": {}},
    ]
    (d / "journal.jsonl").write_text(
        "\n".join(_json.dumps(l) for l in lines) + "\n",
        encoding="utf-8")
    report = fold_contributions([tmp_path])
    assert report["rows"][0]["contribution"] == UNIQUE


def test_the_superseded_cover_is_not_a_cover(tmp_path):
    """M10-13's review find, pinned: the counterfactual fires
    at EVERY acceptance — a repair re-acceptance supersedes
    the earlier text, and a cover of a SUPERSEDED acceptance
    must not launder REDUNDANT onto the final answer. Only
    the LAST via-matching event per unit counts (the same
    last-wins doctrine the acceptances themselves follow)."""
    import json as _json

    def _journal(cfs, name):
        lines = [
            {"seq": 1, "session_id": "s", "event_type":
             "session_started", "payload": {}},
            {"seq": 2, "session_id": "s", "event_type":
             "mechanism_attempt", "unit_id": "u1",
             "path": "AUTHORS", "payload": {
                 "mechanism": "llm", "outcome": "solved"}},
            {"seq": 3, "session_id": "s", "event_type":
             "candidate_accepted", "unit_id": "u1",
             "path": "AUTHORS", "payload": {
                 "candidate_id": "c1", "via": "plain_llm"}},
            # the superseding re-acceptance (the repair)
            {"seq": 4, "session_id": "s", "event_type":
             "candidate_accepted", "unit_id": "u1",
             "path": "AUTHORS", "payload": {
                 "candidate_id": "c2", "via": "plain_llm"}},
        ]
        for i, cf in enumerate(cfs):
            lines.append({
                "seq": 5 + i, "session_id": "s",
                "event_type": "counterfactual_shadow",
                "unit_id": "u1", "path": "AUTHORS",
                "payload": cf})
        lines.append({"seq": 9, "session_id": "s",
                      "event_type": "session_completed",
                      "payload": {}})
        from capybase.contribution_labels import (
            fold_contributions)
        d = tmp_path / name
        d.mkdir()
        (d / "journal.jsonl").write_text(
            "\n".join(_json.dumps(l) for l in lines) + "\n",
            encoding="utf-8")
        return fold_contributions([d])["rows"][0][
            "contribution"]

    covered = {"via": "plain_llm", "state_key": "k1",
               "alternatives": [
                   {"mechanism": "list_union",
                    "proposal_outcome": "would_have_solved"}]}
    differs = {"via": "plain_llm", "state_key": "k2",
               "alternatives": [
                   {"mechanism": "list_union",
                    "proposal_outcome": "differs"}]}
    # the stale cover is FIRST, the final answer differs ->
    # NOT redundant (the review's laundering probe, now fixed)
    assert _journal([covered, differs], "stale-first") == UNIQUE
    # the reverse order: the FINAL acceptance IS covered ->
    # redundant stands
    assert _journal([differs, covered], "final-covered") \
        == REDUNDANT
