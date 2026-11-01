"""M7 / EF-L (S29-255): counterfactual attribution — the proof
load-bearing (necessary), the model proposal REDUNDANT (EF7
measured), uniqueness, the baseline honesty guard, tolerance.
"""

from __future__ import annotations

import json

from capybase.cluster_repair import (
    RepairApplication,
    build_repair_plan,
)
from capybase.evidence_attribution import (
    attribute,
    render_attribution,
)
from capybase.evidence_fabric import EntityRef, emit_decision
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


def _journal(tmp_path, *, include_context=True):
    events: list[tuple[str, dict]] = []
    fab = adapt_repair_plan(
        _plan(), candidate_texts=TEXTS, candidate_ref=CAND,
        plan_reasons=[],
        recorder=lambda et, p: events.append((et, p)))
    emit_decision(lambda et, p: events.append((et, p)),
                  RepairPolicy().decide(fab, _plan(), CAND))
    if include_context:
        emit_decision(lambda et, p: events.append((et, p)),
                      ReviewContextPolicy().decide(fab, _plan(),
                                                   CAND))
    path = tmp_path / "journal.jsonl"
    path.write_text("\n".join(json.dumps({
        "seq": i + 1, "timestamp": "2026-10-07T00:00:00",
        "session_id": "s", "event_type": et, "payload": p})
        for i, (et, p) in enumerate(events)) + "\n",
        encoding="utf-8")
    return path


def test_the_proof_is_load_bearing_the_proposal_is_redundant(
        tmp_path):
    """THE attribution reading: removing the VERIFIER flips the
    action decision (its proof was NECESSARY); removing the MODEL
    changes NOTHING (the proposal is redundant support to every
    decision — EF7's law measured by counterfactual)."""
    report = attribute(_journal(tmp_path))
    assert report["baseline_agreed"] is True
    assert report["decisions"] == 2
    by = {e["producer"]: e for e in report["producers"]}
    verify = by["cluster_repair/verify_plan"]
    assert verify["records"] == 1
    assert verify["decisions_changed"] == 1
    assert verify["redundant_support"] is False
    flip = verify["flips"][0]
    assert flip["policy"] == "RepairPolicy"
    assert flip["from"] == "VERIFIED_APPLY"
    assert flip["to"] == "UNVERIFIED"
    assert verify["unique_wins"] == 1
    model = by["repair/model_ladder"]
    assert model["records"] == 1
    assert model["decisions_changed"] == 0
    assert model["redundant_support"] is True
    assert model["unique_wins"] == 0
    text = render_attribution(report)
    assert "baseline agreed: yes" in text
    assert "cluster_repair/verify_plan: 1 record(s)" in text
    # both producers' records are consumed (their claims ride the
    # decisions' inputs) — the redundancy reading is real support
    assert by["repair/model_ladder"]["unconsumed"] is False
    assert by["repair/model_ladder"]["decisions_consuming"] == 2


def test_unconsumed_records_are_not_redundant_support(tmp_path):
    """The review's wording catch: records whose claims no
    decision reads are UNCONSUMED, not redundant support — EF-G's
    invocation claims ride no policy's inputs, and the report must
    say so instead of implying supported-but-replaceable."""
    from capybase.model_fabric_adapter import adapt_model_invocation
    events: list[tuple[str, dict]] = []
    fab = adapt_model_invocation(
        rung=4, name="replace_region",
        candidate_texts=TEXTS, candidate_ref=CAND, operations=1,
        recorder=lambda et, p: events.append((et, p)))
    # the plan's evidence journals too (so its decision
    # re-derives); the invocation's claim rides no decision input
    from capybase.evidence_fabric import emit_decision
    plan_fab = adapt_repair_plan(
        _plan(), candidate_texts=TEXTS, candidate_ref=CAND,
        plan_reasons=[],
        recorder=lambda et, p: events.append((et, p)))
    emit_decision(lambda et, p: events.append((et, p)),
                  RepairPolicy().decide(plan_fab, _plan(), CAND))
    path = tmp_path / "journal.jsonl"
    path.write_text("\n".join(json.dumps({
        "seq": i, "timestamp": "2026-10-07T00:00:00",
        "session_id": "s", "event_type": et, "payload": p})
        for i, (et, p) in enumerate(events)) + "\n",
        encoding="utf-8")
    report = attribute(path)
    assert report["baseline_agreed"] is True
    inv = {e["producer"]: e
           for e in report["producers"]}["repair/model_ladder/"                                           "replace_region"]
    assert inv["unconsumed"] is True
    assert inv["redundant_support"] is False   # never implied
    text = render_attribution(report)
    assert "not consumed by any decision" in text


def test_the_baseline_guard_flags_drift(tmp_path):
    """Attribution over a journal whose replay diverges is flagged
    unusable — never attributed over drift."""
    path = _journal(tmp_path)
    raw = path.read_text(encoding="utf-8")
    # tamper the recorded decision: the replay will disagree
    lines = [json.loads(x) for x in raw.splitlines() if x.strip()]
    for d in lines:
        if d["event_type"] == "decision_made":
            d["payload"]["result"] = "SOMETHING_ELSE"
            break
    path.write_text("\n".join(json.dumps(d) for d in lines) + "\n",
                    encoding="utf-8")
    report = attribute(path)
    assert report["baseline_agreed"] is False
    text = render_attribution(report)
    assert "not meaningful" in text
    # the report still computes (the reader sees both flags)
    assert report["producers"]


def test_tolerance_missing_and_empty(tmp_path):
    assert attribute(tmp_path / "nowhere.jsonl") == {
        "baseline_agreed": True, "decisions": 0, "producers": []}
    empty = tmp_path / "journal.jsonl"
    empty.write_text("corrupt\n", encoding="utf-8")
    r = attribute(empty)
    assert r["decisions"] == 0 and r["producers"] == []


def test_the_restricted_producer_subset(tmp_path):
    report = attribute(_journal(tmp_path),
                       producers=["repair/model_ladder"])
    assert [e["producer"] for e in report["producers"]] == \
        ["repair/model_ladder"]


def test_rr19_70_unknown_policies_do_not_certify_vacuously(tmp_path):
    """RR19-70 (fails pre-fix on both fields): the honesty guard filtered
    to re-derivable decisions and took all([]) — a journal whose
    policies are ALL unknown to the registry (the report's renamed or
    custom policy) certified baseline agreement over ZERO re-derived
    decisions, and every producer then reported redundant_support (no
    flips — None pairs are skipped — and touched > 0): a deprecation
    recommendation for evidence that was never counterfactually tested.
    The guard now demands at least one evaluable decision, and
    redundant_support requires baseline agreement."""
    src_path = _journal(tmp_path)
    lines = []
    for ln in src_path.read_text(encoding="utf-8").splitlines():
        d = json.loads(ln)
        if d.get("event_type") == "decision_made":
            d["payload"]["policy_name"] = "hybrid_v3"  # unregistered
        lines.append(json.dumps(d))
    path = tmp_path / "unknown_policy_journal.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    report = attribute(path)
    assert report["decisions"] >= 1
    assert report["baseline_agreed"] is False
    for entry in report["producers"]:
        if entry["decisions_consuming"] > 0:
            assert entry["redundant_support"] is False, entry
