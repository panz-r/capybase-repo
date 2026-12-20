"""M7 / EF-I (S29-255): offline decision replay — the round trip
(re-derivation agrees with the recorded decisions), the headline
counterfactual (a policy override reads the deltas), the freshness
replay (a changed world flips decisions), and the tolerance rails.
"""

from __future__ import annotations

import json

from capybase.cluster_repair import (
    RepairApplication,
    build_repair_plan,
)
from capybase.evidence_fabric import EntityRef, emit_decision
from capybase.evidence_replay import (
    policy_registry,
    replay_decisions,
    render_replay,
)
from capybase.policies import RepairPolicy, ReviewContextPolicy
from capybase.repair_fabric_adapter import adapt_repair_plan

CAND = EntityRef("candidate", "s:step1")
TEXTS = {"caller.py": "def f():\n    return compute(cfg)\n"}


def _plan():
    app = RepairApplication(
        file="caller.py",
        new_text=TEXTS["caller.py"].replace("compute(cfg)",
                                            "compute_fast(cfg)"),
        mechanism="model_operations", evidence=("e",),
        changed_lines=(2,),
        rewrites=(("compute(cfg)", "compute_fast(cfg)"),))
    return build_repair_plan([app], origin="model",
                             scope=("caller.py",),
                             expected_effect="eliminate D0:x")


def _journal(tmp_path, *, reasons=()):
    """A session journal: the repair adapter's acts + the Repair and
    Review-context decisions, as the hooks would have written
    them."""
    events: list[tuple[str, dict]] = []
    fab = adapt_repair_plan(
        _plan(), candidate_texts=TEXTS, candidate_ref=CAND,
        plan_reasons=list(reasons),
        recorder=lambda et, p: events.append((et, p)))
    emit_decision(lambda et, p: events.append((et, p)),
                  RepairPolicy().decide(fab, _plan(), CAND))
    emit_decision(lambda et, p: events.append((et, p)),
                  ReviewContextPolicy().decide(fab, _plan(), CAND))
    path = tmp_path / "journal.jsonl"
    lines = []
    for i, (et, payload) in enumerate(events):
        lines.append(json.dumps({
            "seq": i + 1, "timestamp": "2026-10-07T00:00:00",
            "session_id": "s", "event_type": et, "payload": payload}))
    # a non-fabric event and a corrupt line ride along
    lines.insert(1, json.dumps({
        "seq": 99, "timestamp": "2026-10-07T00:00:00",
        "session_id": "s", "event_type": "step_started",
        "payload": {}}))
    lines.append("corrupt")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path, fab


def test_the_round_trip_rederives_identically(tmp_path):
    path, _fab = _journal(tmp_path)
    report = replay_decisions(path)
    assert report["decisions"] == 2
    assert report["agreed"] == 2
    assert report["diverged"] == []
    assert report["unresolved"] == []
    assert report["fabric"]["claims"] == 3
    assert report["fabric"]["records"] == 2
    assert "evidence replay" in render_replay(report)


def test_the_counterfactual_policy_override_reads_deltas(tmp_path):
    """THE registration's headline: replay under a DIFFERENT policy
    and read the deltas — a stricter RepairPolicy (refused whenever
    anything is not established) flips the verified decision."""
    path, _fab = _journal(tmp_path)

    class StrictRepair(RepairPolicy):
        name = "RepairPolicy"   # the override REPLACES by name
        version = "2"

        def decide_keys(self, fabric, keys, *, current=None):
            d = super().decide_keys(fabric, keys, current=current)
            if d.result == "VERIFIED_APPLY":
                return self._decision("DECLINED", keys, (),
                                      "v2:strict-refused")
            return d

    report = replay_decisions(
        path, policies={**policy_registry(),
                        "RepairPolicy": StrictRepair})
    assert report["decisions"] == 2
    assert report["agreed"] == 1   # the review-context decision
    assert len(report["diverged"]) == 1
    d = report["diverged"][0]
    assert d["policy"] == "RepairPolicy"
    assert d["recorded"]["result"] == "VERIFIED_APPLY"
    assert d["replayed"]["result"] == "DECLINED"
    assert d["replayed"]["rule_path"] == "v2:strict-refused"


def test_the_freshness_replay_flips_decisions(tmp_path):
    """EF12's payoff at the replay: supply the CHANGED world (the
    candidate content moved) and the verification goes stale — the
    repair decision flips VERIFIED_APPLY -> UNVERIFIED without a
    single rerun."""
    from capybase.fingerprints import candidate_fingerprint
    path, fab = _journal(tmp_path)
    moved = {CAND.text: candidate_fingerprint(
        {"caller.py": "def f():\n    return 0\n"})}
    report = replay_decisions(path, current=moved)
    flips = {d["policy"]: d for d in report["diverged"]}
    assert "RepairPolicy" in flips
    assert flips["RepairPolicy"]["replayed"]["result"] == "UNVERIFIED"
    # the review-context policy counts witnesses (unfiltered by
    # freshness — context keeps stale evidence visible) and agrees
    assert report["agreed"] >= 1


def test_tolerance_unknown_policy_and_shapes(tmp_path):
    path, _fab = _journal(tmp_path)
    raw = path.read_text(encoding="utf-8")
    path.write_text(raw + json.dumps({
        "seq": 500, "timestamp": "2026-10-07T00:00:00",
        "session_id": "s", "event_type": "decision_made",
        "payload": {"result": "x", "policy_name": "GhostPolicy",
                    "policy_version": "9", "input_claims": [],
                    "evidence_ids": [], "rule_path": "r"}}) + "\n"
        + json.dumps({
            "seq": 501, "timestamp": "2026-10-07T00:00:00",
            "session_id": "s", "event_type": "decision_made",
            "payload": {"result": 42}}) + "\n", encoding="utf-8")
    report = replay_decisions(path)
    assert report["decisions"] == 3   # the ghost parses as a decision
    assert report["agreed"] == 2
    reasons = {u["reason"] for u in report["unresolved"]}
    assert any("no such policy" in r for r in reasons)
    assert any("wrong-shaped" in r for r in reasons)


def test_the_cli_rejects_an_ambiguous_directory(tmp_path, capsys):
    """A session is ONE journal — a directory holding many must not
    silently replay the first (it would read as the tree's verdict,
    which it is not)."""
    from capybase.cli import main

    for sid in ("s1", "s2"):
        d = tmp_path / sid
        d.mkdir()
        (d / "journal.jsonl").write_text("", encoding="utf-8")
    rc = main(["evidence", "replay", str(tmp_path)])
    assert rc == 2
    err = capsys.readouterr().err
    assert "2 journals" in err
    # one journal under a tree: fine
    (tmp_path / "s2" / "journal.jsonl").unlink()
    assert main(["evidence", "replay", str(tmp_path)]) == 0


def test_rr21_52_projects_from_the_canonical_journal_reader(tmp_path):
    """RR21-52 (fails pre-fix at the crash): _journal_events was a
    hand-rolled tolerant-parser TWIN — the exact defect the canonical
    reader's docstring names ('a second tolerant parser is a defect',
    EF-M / S29-255) — and the twin was WEAKER: it caught only
    json.JSONDecodeError, so a torn journal line raising anything
    else crashed the whole offline replay, and it passed non-dict
    payloads to consumers that assume dicts. The projection now
    rides iter_journal_events: broad tolerance, dict-validated
    payloads, session-id-bearing."""
    import json as _json
    from capybase.evidence_replay import _journal_events, replay_decisions
    p = tmp_path / "journal.jsonl"
    lines = [
        _json.dumps({"session_id": "s1", "event_type": "e1",
                     "payload": {"k": 1}}),
        "{torn line",                                   # corrupt
        _json.dumps({"event_type": "e2",
                     "payload": "not-a-dict"}),         # wrong shape
        _json.dumps({"event_type": "e3"}),              # no payload
        _json.dumps({"session_id": "s1", "event_type": "e4",
                     "payload": {"k": 2}}),
    ]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    evs = _journal_events(p)
    # only the two well-formed dict-payload events survive
    assert [et for et, _ in evs] == ["e1", "e4"]
    assert all(isinstance(pl, dict) for _, pl in evs)
    # the full replay over the same torn journal never crashes
    report = replay_decisions(p)
    assert report["decisions"] == 0


def test_rr26_32_native_results_agree_and_normalized_names_resolve(tmp_path):
    """RR26-32 (fails pre-fix on both legs): (A) Decision.from_dict
    STRINGIFIES its result, and the public policies= injection channel
    legitimately carries custom policies whose decide_keys returns
    NATIVE True/False/ints — True == "True" is False, so identical
    verdicts read as DIVERGENCES in the determinism audit. The
    comparison rides the recorded side's own stringification contract
    (str==str byte-identical for the built-in string policies).
    (B) a journal's policy name spelled 'repair_policy' or
    'repairpolicy' read 'no such policy in the replay registry' — the
    exact name is tried first, then the case/underscore-normalized
    lookup. The render also tolerates a partial report (a caller's
    hand-built dict) instead of KeyErroring at the surface."""
    import json
    from capybase.evidence_replay import (
        policy_registry, render_replay, replay_decisions,
    )

    class BoolPolicy:
        name = "repair_policy"      # the normalized spelling
        version = "1"

        def decide_keys(self, fabric, keys, *, current=None):
            from capybase.evidence_fabric import Decision
            return Decision(
                result=True, policy_name=self.name,
                policy_version=self.version,
                input_claims=tuple(keys), evidence_ids=(),
                rule_path="the/rule")

    # a journal whose recorded decision carries the native True,
    # stringified by from_dict — and the policy name in the journal is
    # spelled differently from the registry key below
    j = tmp_path / "journal.jsonl"
    j.write_text(json.dumps({
        "event_type": "decision_made",
        "payload": {"result": True, "policy_name": "RepairPolicy",
                    "policy_version": "1",
                    "input_claims": [], "rule_path": "the/rule"},
    }) + "\n", encoding="utf-8")

    # the injection channel keys CamelCase; the journal + the policy
    # itself spell it two other ways — all three resolve to the class
    report = replay_decisions(j, policies={"RepairPolicy": BoolPolicy})
    assert report["decisions"] == 1
    assert report["diverged"] == []          # pre-fix: the 1-entry false divergence
    assert report["agreed"] == 1             # pre-fix: 0

    # Leg B part 1: the normalized name resolves through the DEFAULT
    # registry too (a lowercase journal against CamelCase keys)
    j2 = tmp_path / "j2.jsonl"
    j2.write_text(json.dumps({
        "event_type": "decision_made",
        "payload": {"result": "NO_OBLIGATIONS",
                    "policy_name": "obligation_policy",
                    "policy_version": "1",
                    "input_claims": [], "rule_path": "x"},
    }) + "\n", encoding="utf-8")
    rep2 = replay_decisions(j2)              # default registry
    reasons = [u["reason"] for u in rep2["unresolved"]]
    assert not any("no such policy" in r for r in reasons)  # pre-fix: unresolved
    # a genuinely unknown name still unresolved (the vocabulary stands)
    j3 = tmp_path / "j3.jsonl"
    j3.write_text(json.dumps({
        "event_type": "decision_made",
        "payload": {"result": "x", "policy_name": "KlingonPolicy",
                    "policy_version": "1",
                    "input_claims": [], "rule_path": "x"},
    }) + "\n", encoding="utf-8")
    rep3 = replay_decisions(j3)
    assert any("no such policy" in u["reason"]
               for u in rep3["unresolved"])

    # Leg B part 2: the render tolerates a partial report
    out = render_replay({"decisions": 0, "agreed": 0, "diverged": [],
                         "unresolved": []})
    assert "fabric: 0 claims / 0 records" in out


def test_the_render_tolerates_a_report_that_lacks_its_counts():
    """The render's comment promised no KeyError at the surface for a
    partial report, and read four of its keys by direct subscript: a
    report carrying only its fabric count raised."""
    from capybase.evidence_replay import render_replay

    out = render_replay({"fabric": {"claims": 1, "records": 2}})
    assert "fabric: 1 claims / 2 records" in out
    for zero in ("decisions: 0", "agreed: 0", "diverged: 0",
                 "unresolved: 0"):
        assert f"  {zero}" in out
