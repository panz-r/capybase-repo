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


def test_the_accept_via_aliases(tmp_path):
    """S29-375b (the review's live probe): two mechanisms emit
    their acceptances under SHORTER via spellings than their
    attempt names ('structural'/'sbcr' vs
    'structural_resolve'/'combination_search') — with exact
    matching every such solve labeled NO_EFFECT (probed on a
    real structural accept: solved -> no_effect; the learner
    never saw their contributions) and their counterfactual
    covers were unreachable. The fold normalizes through the
    alias map; the payloads stay unchanged."""
    from capybase.contribution_labels import (
        _via_family_matches, _via_matches)
    assert _via_matches("structural", "structural_resolve")
    assert _via_matches("sbcr", "combination_search")
    assert _via_family_matches("structural_resolve", "structural")
    assert _via_family_matches("combination_search", "sbcr")
    assert _via_family_matches("sbcr", "combination_search")
    # non-aliases stay exact-only
    assert not _via_matches("structural", "docs_union")
    assert not _via_family_matches("sbcr", "list_union")


def test_the_alias_fixes_real_journals(tmp_path, monkeypatch):
    """THE LIVE LEGS: a real structural accept and a real sbcr
    accept, folded — each solve now labels UNIQUE (both were
    no_effect before the aliases; the structural leg probed
    on a real disjoint-conflict journal)."""
    from pathlib import Path as _P

    from tests.conftest import git
    from capybase.config import Config
    from capybase.contribution_labels import fold_contributions
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine
    from tests.test_counterfactual_shadow import (
        _UnionClient, _drive, _events)
    from tests.test_structural_orchestrator import (
        CallCountingClient, _config as _st_cfg,
        _make_disjoint_conflict)

    monkeypatch.setenv("CAPYBASE_PATCH_MAP", "0")
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    monkeypatch.delenv("CAPYBASE_REPLAY_PLANNER", raising=False)

    # structural: disjoint conflict, no LLM, folded
    repo = tmp_path / "st"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    _make_disjoint_conflict(repo)
    cfg = _st_cfg(repo)
    cfg.features.counterfactual_shadow = True
    client = CallCountingClient()
    orch = Orchestrator(
        cfg, repo=str(repo), resolution_engine=ResolutionEngine(
            cfg.model, client=client),
        out=lambda *_a, **_k: None)
    orch.run()
    journal = next(repo.rglob("journal.jsonl"))
    rows = fold_contributions([journal.parent])["rows"]
    solved = {r["mechanism"]: r["contribution"] for r in rows
              if r.get("outcome") == "solved"}
    assert solved == {"structural_resolve":
                      "unique_contribution"}

    # sbcr: the addition shape, folded
    repo2 = tmp_path / "add"
    repo2.mkdir()
    git(repo2, "init", "-q", "-b", "main")
    (repo2 / "items.txt").write_text("")
    git(repo2, "add", "-A"); git(repo2, "commit", "-qm", "S")
    git(repo2, "checkout", "-q", "-b", "feat")
    (repo2 / "items.txt").write_text("c1\nd1\n")
    git(repo2, "add", "-A"); git(repo2, "commit", "-qm", "R")
    git(repo2, "checkout", "-q", "main")
    (repo2 / "items.txt").write_text("a1\nb1\n")
    git(repo2, "add", "-A"); git(repo2, "commit", "-qm", "T")
    git(repo2, "checkout", "-q", "feat")
    cfg2 = Config()
    cfg2.model.model = "fake"
    cfg2.tests.required = False
    cfg2.tests.pre_continue = "true"
    cfg2.tests.final = "true"
    cfg2.future.enable_source_portfolio = False
    cfg2.features.structural_resolution = False
    cfg2.features.counterfactual_shadow = True
    rep = _drive(repo2, cfg2, client=_UnionClient())
    rows2 = fold_contributions(
        [_P(rep.state_path).parent])["rows"]
    solved2 = {r["mechanism"]: r["contribution"] for r in rows2
               if r.get("outcome") == "solved"}
    assert solved2 == {"combination_search":
                       "unique_contribution"}


def test_rr19_21_torn_journal_never_launders():
    """RR19-21 leg 1 REJECTED (observation-false, and the blueprint is a
    total regression): the report's failure states ('timeout', 'error',
    'aborted') DO NOT EXIST in the final_result vocabulary — both
    derivations (routing_dataset._final_result and fold_contributions)
    map any journal with neither an escalated event nor session_completed
    to 'unknown', and the consumer ALREADY launders unknown to
    UNKNOWN-for-all ('a torn journal's counterfactual is also unknowable
    — unknown, never laundered'). The blueprint's whitelist
    ('accepted'/'resolved'/'merged') does not contain the REAL success
    value 'completed' — adopting it would label every successful session
    UNKNOWN. This pin freezes the timeout/crash class (the torn journal)
    through the real fold."""
    import json
    from pathlib import Path
    from capybase.contribution_labels import UNKNOWN, fold_contributions
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        # the report's timeout journal: attempts + an acceptance recorded,
        # but the session DIED before session_completed (no terminal event)
        events = [
            {"event_type": "mechanism_attempt", "unit_id": "u1",
             "payload": {"mechanism": "list_union", "outcome": "solved"}},
            {"event_type": "candidate_accepted", "unit_id": "u1",
             "payload": {"via": "list_union"}},
        ]
        (d / "journal.jsonl").write_text(
            "\n".join(json.dumps(e) for e in events) + "\n",
            encoding="utf-8")
        out = fold_contributions([str(d)])
        assert out["sessions"] == 1
        assert out["rows"], "the torn journal still reports its rows"
        assert all(r["contribution"] == UNKNOWN for r in out["rows"]), out


def test_rr26_20_torn_sessions_stay_unknown_and_cross_key_solves_resolve():
    """RR26-20 (fails pre-fix on both legs): (A) label_attempts laundered
    a TORN session's solved attempts into unique_contribution — the
    fold guarded `unknown` at its own call site, but the function's
    door only checked `escalated`, so any direct caller (or a future
    fold refactor) violated the no-guess law the module is named for:
    a session that never established completion has an unknowable
    counterfactual. (B) acceptances and attempts keyed themselves
    `unit_id OR path` (first non-empty) — an acceptance carrying only
    path against an attempt carrying unit_id+path desynced the join
    and a GENUINE solve labeled no_effect, silently depressing the
    learner's effectiveness scores. Both sides now index under EVERY
    identity they carry and resolve uid-first-path-second."""
    from capybase.contribution_labels import (
        NO_EFFECT, UNKNOWN, UNIQUE, label_attempts,
    )

    att = [{"outcome": "solved", "mechanism": "structural_resolve",
            "unit_id": "u1"}]
    acc = [{"via": "structural", "unit_id": "u1"}]

    # Leg A: the torn session is unknown at the function's own door
    # (pre-fix: unique_contribution — the laundered claim)
    assert label_attempts(att, acc, "unknown")[0]["contribution"] \
        == UNKNOWN
    # escalated unchanged (control, green both sides)
    assert label_attempts(att, acc, "escalated")[0]["contribution"] \
        == UNKNOWN

    # Leg B: the cross-key join resolves (pre-fix: no_effect)
    att_b = [{"outcome": "solved", "mechanism": "structural_resolve",
              "unit_id": "u1", "path": "a.py"}]
    acc_b = [{"via": "structural", "path": "a.py"}]
    assert label_attempts(att_b, acc_b, "completed")[0][
        "contribution"] == UNIQUE
    # the mirror: path-carrying attempt against an acceptance carrying
    # both (the shared key is the path). An attempt with ONLY path
    # against an acceptance with ONLY unit_id shares no join key at
    # all — that pair stays no_effect, honestly unresolvable
    acc_c = [{"via": "structural", "unit_id": "u1", "path": "a.py"}]
    att_c = [{"outcome": "solved", "mechanism": "structural_resolve",
              "path": "a.py"}]
    assert label_attempts(att_c, acc_c, "completed")[0][
        "contribution"] == UNIQUE
    # supersession survives the dual indexing: the LAST acceptance per
    # unit still wins (control)
    acc2 = [{"via": "structural", "unit_id": "u1"},
            {"via": "combination_search", "unit_id": "u1"}]
    assert label_attempts(att, acc2, "completed")[0]["contribution"] \
        == NO_EFFECT
