"""M7 / EF-K (S29-255): explain — the design's test. Every line of
the explanation is a read of what the adapters already journal; the
pins render a synthetic session end to end.
"""

from __future__ import annotations

import json

from capybase.cluster_repair import (
    RepairApplication,
    build_repair_plan,
)
from capybase.evidence_explain import explain_session
from capybase.evidence_fabric import EntityRef, emit_decision
from capybase.fingerprints import candidate_fingerprint
from capybase.policies import RepairPolicy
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
    events: list[tuple[str, dict]] = []
    fab = adapt_repair_plan(
        _plan(), candidate_texts=TEXTS, candidate_ref=CAND,
        plan_reasons=list(reasons),
        recorder=lambda et, p: events.append((et, p)))
    emit_decision(lambda et, p: events.append((et, p)),
                  RepairPolicy().decide(fab, _plan(), CAND))
    path = tmp_path / "journal.jsonl"
    path.write_text("\n".join(json.dumps({
        "seq": i + 1, "timestamp": "2026-10-07T00:00:00",
        "session_id": "s", "event_type": et, "payload": p})
        for i, (et, p) in enumerate(events)) + "\n",
        encoding="utf-8")
    return path


def test_the_full_explanation_the_designs_test(tmp_path):
    """The model-origin plan's claims render with witnesses, the
    MODEL INVOLVEMENT (the proposal, plus what established the
    claim DESPITE it), and the decision trace — all read from the
    journal, zero plumbing."""
    text = explain_session(_journal(tmp_path))
    assert "evidence explain" in text
    assert "claims: 3" in text and "decisions: 1" in text
    assert "ESTABLISHED" in text
    # the verifier and the model both appear, with their roles
    assert "cluster_repair/verify_plan" in text
    assert "model involvement" in text
    assert "established despite them by:" in text
    assert "repair/model_ladder" in text
    # the decision trace
    assert "RepairPolicy/v1 VERIFIED_APPLY (v1:all-established)" \
        in text


def test_the_rejected_plan_explains_the_refutation(tmp_path):
    text = explain_session(_journal(tmp_path,
                                    reasons=["preimage mismatch"]))
    assert "REFUTED" in text
    assert "the plan verifier rejected" in text
    assert "model involvement" in text
    # nothing deterministic established it — a proposal, not a fact
    assert "nothing deterministic established" in text


def test_freshness_renders_in_the_explanation(tmp_path):
    moved = {CAND.text: candidate_fingerprint(
        {"caller.py": "def f():\n    return 0\n"})}
    text = explain_session(_journal(tmp_path), current=moved)
    assert "stale under the supplied world: 2 record(s)" in text
    # the state itself re-derives under the world
    assert "UNKNOWN" in text


def test_tolerance_empty_and_missing(tmp_path):
    empty = tmp_path / "journal.jsonl"
    empty.write_text("", encoding="utf-8")
    assert "(no fabric claims" in explain_session(empty)
    assert "(no fabric claims" in explain_session(
        tmp_path / "nowhere.jsonl")


def test_never_overstates_an_unestablished_claim(tmp_path):
    """The review's wording catch: a claim with model proposals plus
    only WEAKER deterministic support (a heuristic) reads UNKNOWN —
    the explanation must say 'deterministic context (not
    establishing)', never 'established despite them'."""
    from capybase.evidence_fabric import (
        CLASS_HEURISTIC,
        CLASS_MODEL_PROPOSAL,
        POLARITY_SUPPORT,
        ClaimState,
        EvidenceRecord,
        Fabric,
    )
    fab = Fabric()
    keys = [("MAPS_TO", "region:R1", CAND.text)]
    fab.declare(*keys[0])
    for i, (cls, producer) in enumerate(
            ((CLASS_MODEL_PROPOSAL, "repair/model_ladder"),
             (CLASS_HEURISTIC, "evolution/mine"))):
        fab.observe(EvidenceRecord(
            id=f"r{i}", producer=producer, assertion="observed",
            polarity=POLARITY_SUPPORT, evidence_class=cls,
            subjects=(EntityRef.parse("region:R1"),)), claims=keys)
    assert fab.claim_state(keys[0]) == ClaimState.UNKNOWN
    path = tmp_path / "journal.jsonl"
    import json as _json
    events: list[tuple[str, dict]] = []
    for c in fab.claims:
        events.append(("claim_created",
                       {"claim": [c.predicate, c.subject.text,
                                  c.obj.text]}))
    for r in fab.records:
        for k in fab._attachments:
            if r.id in fab._attachments[k]:
                events.append(("evidence_observed", {
                    "record": r.to_dict(),
                    "claims": [list(k)]}))
    path.write_text("\n".join(_json.dumps({
        "seq": i, "timestamp": "2026-10-07T00:00:00",
        "session_id": "s", "event_type": et, "payload": p})
        for i, (et, p) in enumerate(events)) + "\n",
        encoding="utf-8")
    text = explain_session(path)
    assert "deterministic context beside them (not establishing)" \
        in text
    assert "established despite them" not in text
    assert "evolution/mine" in text


def test_rr23_13_claimless_journals_still_explain_their_decisions(tmp_path):
    """RR23-13 (fails pre-fix): explain_session early-returned on
    `not fab.claims` — a preflight abort or structural gate decides
    BEFORE any fabric claim exists, so the journal's decision
    records (already tallied in the header as `decisions: N`) were
    silently swallowed: the operator saw 'decisions: 1' with no
    decision line, the exact forensic blind spot for a REJECT one
    needs to read. The no-claims note stays; the decisions section
    renders after it."""
    events = [(  # a decision with NO fabric events around it
        "decision_made", {
            "policy_name": "candidate_acceptance",
            "policy_version": 1,
            "rule_path": "policy/strict_lint.yaml",
            "result": "REJECT",
            "input_claims": [],
            "evidence_ids": ["ev_001"],
            "rationale": "preflight abort",
        })]
    path = tmp_path / "journal.jsonl"
    path.write_text("\n".join(json.dumps({
        "seq": i + 1, "timestamp": "2026-10-07T00:00:00",
        "session_id": "s", "event_type": et, "payload": p})
        for i, (et, p) in enumerate(events)) + "\n",
        encoding="utf-8")
    text = explain_session(path)
    assert "claims: 0" in text and "decisions: 1" in text
    assert "(no fabric claims in this journal)" in text
    # the victim leg — the decision itself must render
    # (pre-fix: absent, swallowed by the early return)
    assert "decision: candidate_acceptance/v1 REJECT " \
        "(policy/strict_lint.yaml)" in text
    assert "claims: 0   evidence: 1" in text
    # the empty journal keeps its terse shape (no fabricated
    # sections, no crash)
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    text2 = explain_session(empty)
    assert "(no fabric claims in this journal)" in text2
    assert "decision:" not in text2


def test_rr23_13_claims_and_decisions_render_together(tmp_path):
    """The claims path is unchanged by the else-guard: a journal
    with BOTH fabric claims and a decision renders both sections
    (control for the re-indent)."""
    path = _journal(tmp_path)
    text = explain_session(path)
    assert text.count("claim: ") >= 1
    assert "decision: " in text
