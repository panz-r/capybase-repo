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
    # RR30-33 added the named fabric_skipped_records count; RR34-12
    # added the unresolved-key census; RR38-103 the untested-decision
    # disclosure; the unreadable-decision census joined them (the
    # sibling readers carry theirs)
    assert attribute(tmp_path / "nowhere.jsonl") == {
        "baseline_agreed": True, "decisions": 0, "producers": [],
        "unreadable_decisions": 0, "unreadable_lines": 0,
        "fabric_skipped_records": 0,
        "unresolved_key_decisions": 0, "untested_decisions": 0}
    empty = tmp_path / "journal.jsonl"
    empty.write_text("corrupt\n", encoding="utf-8")
    r = attribute(empty)
    assert r["decisions"] == 0 and r["producers"] == []


def test_a_torn_decision_event_is_counted_not_silently_dropped(tmp_path):
    """(fails pre-fix): _load appended what parsed and said nothing
    about the rest — a journal with one torn decision_made line gave
    an attribution report that undercounted its decisions and flagged
    nothing, and the honesty guard then certified agreement over the
    survivors alone. The sibling readers carry the census (explain
    prints how many are unreadable, replay names each drop as a
    wrong-shaped decision event); the attribution reader counts its
    drops and renders the count beside the decisions count."""
    path = _journal(tmp_path)
    torn = path.read_text(encoding="utf-8") + json.dumps({
        "seq": 99, "timestamp": "2026-10-07T00:00:00",
        "session_id": "s", "event_type": "decision_made",
        "payload": {"policy_name": "RepairPolicy",
                    "policy_version": "1"}}) + "\n"
    path.write_text(torn, encoding="utf-8")
    report = attribute(path)
    assert report["decisions"] == 2      # the survivors
    assert report.get("unreadable_decisions") == 1, (
        "the torn decision event left no trace in the report")
    text = render_attribution(report)
    assert "1 decision event(s) unreadable" in text


def test_a_line_the_canonical_reader_drops_is_counted_too(tmp_path):
    """(fails pre-fix): the wrong-shaped-payload census never sees a
    line that dies IN the canonical reader — a truncated copy of a
    good decision line is not JSON at all, so the journal row is
    dropped with its count discarded and the report certified
    agreement over the survivors alone. The reader's own census
    (count_unreadable) counts the non-blank physical lines that
    parsed to nothing; the report carries it as its own row."""
    path = _journal(tmp_path)
    torn = path.read_text(encoding="utf-8")
    torn += torn.splitlines()[-1][:60] + "\n"   # a truncated copy
    path.write_text(torn, encoding="utf-8")
    report = attribute(path)
    assert report.get("unreadable_lines") == 1, (
        "a line the canonical reader dropped left no trace in the "
        "report")
    assert report["decisions"] == 2      # the survivors, unchanged
    text = render_attribution(report)
    assert "1 journal line(s) unreadable" in text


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


def test_rr24_66_string_claim_keys_count_as_consumed(tmp_path):
    """RR24-66 (fails pre-fix): _touched built its key set with
    tuple(k) — a string-form claim key ('P|S|O', the legacy and
    cross-fabric spelling Decision.from_dict PRESERVES as a
    string) shredded into CHARACTERS, tuple(c) in keys was always
    False, and every string-keyed decision read unconsumed —
    false deprecation telemetry for active producers. The fabric's
    tolerant _claim_key parses every spelling."""
    import json
    from capybase.evidence_attribution import attribute

    journal = tmp_path / "journal.jsonl"
    # RR30-33: the claim must be DECLARED with parseable refs for the
    # record to be fabric-admitted (consumption flows through admitted
    # records now); the STRING-form decision keys — this test's law —
    # ride unchanged.
    events = [
        {"event_type": "claim_created",
         "payload": {"claim": ["validates", "region:R1", "file:F1"]}},
        {"event_type": "evidence_observed",
         "payload": {"record": {"id": "r1", "producer": "probe_a",
                                "polarity": "SUPPORT",
                                "evidence_class": "PROOF"},
                     "claims": [["validates", "region:R1", "file:F1"]]}},
        {"event_type": "decision_made",
         "payload": {"result": "auto", "policy_name": "p",
                     "policy_version": "1",
                     "input_claims": ["validates|region:R1|file:F1"],
                     "evidence_ids": ["r1"], "rule_path": ""}},
    ]
    journal.write_text(
        "\n".join(json.dumps(e) for e in events) + "\n")
    rep = attribute(journal)
    probe = next(p for p in rep["producers"]
                 if p.get("producer") == "probe_a")
    assert probe["decisions_consuming"] >= 1
    assert probe["unconsumed"] is False


def test_rr27_08_payload_claims_and_derive_parse_every_spelling(tmp_path):
    """RR27-08 (fails pre-fix on both legs — RR24-66's law applied to
    the two sites it missed): (A) the decision's keys were parsed but
    the OBSERVED event's claims were still tuple(c)'d — a string
    claim 'P|S|O' shredded into ('P','|','S','|','O') and the
    membership was ALWAYS False: every string-keyed decision read
    unconsumed (false deprecation telemetry). (B) _derive's
    [tuple(k) for k in dec.input_claims] shredded string claims the
    same way — the replayed policy found ZERO matching claims,
    diverged from the recorded decision for a baseless reason, and
    baseline_agreed went False, blinding the whole counterfactual
    report. Both sites parse through the tolerant _claim_key (JSON
    lists normalized as tuples in transit); unparseable keys skip."""
    import json
    from unittest.mock import Mock
    from capybase.evidence_attribution import _derive, attribute
    from capybase.evidence_fabric import Fabric

    # Leg A: the payload carries STRING claims; the decision keys are
    # strings too — the producer reads CONSUMED (pre-fix: unconsumed)
    journal = tmp_path / "journal.jsonl"
    # RR30-33: declared claim (parseable refs) so the record is
    # fabric-admitted; the string spellings — this test's law — ride
    # on both the payload's claims and the decision's input_claims.
    events = [
        {"event_type": "claim_created",
         "payload": {"claim": ["validates", "region:R1", "file:F1"]}},
        {"event_type": "evidence_observed",
         "payload": {"record": {"id": "r1", "producer": "probe_s",
                                "polarity": "SUPPORT",
                                "evidence_class": "PROOF"},
                     # the recorder's list spelling (a string-form
                     # payload claim is malformed for the fabric's
                     # replay and skips whole — RR30-33); the law's
                     # subject is the STRING decision key below
                     "claims": [["validates", "region:R1",
                                 "file:F1"]]}},
        {"event_type": "decision_made",
         "payload": {"result": "auto", "policy_name": "p",
                     "policy_version": "1",
                     "input_claims": ["validates|region:R1|file:F1"],
                     "evidence_ids": ["r1"], "rule_path": ""}},
    ]
    journal.write_text(
        "\n".join(json.dumps(e) for e in events) + "\n")
    rep = attribute(journal)
    probe = next(p for p in rep["producers"]
                 if p.get("producer") == "probe_s")
    assert probe["decisions_consuming"] >= 1
    assert probe["unconsumed"] is False

    # Leg B: a string input claim reaches the policy as a REAL key —
    # the recorded result reproduces (pre-fix: empty input claims,
    # divergence). A registry policy that records what it was fed.
    class EchoPolicy:
        name = "echo"
        version = "1"

        def decide_keys(self, fab, keys, *, current=None):
            from capybase.evidence_fabric import Decision
            return Decision(
                result="ok:" + "|".join(k[0] for k in keys),
                policy_name=self.name, policy_version=self.version,
                input_claims=tuple(keys), evidence_ids=(),
                rule_path="r")

    dec = Mock(policy_name="echo",
               input_claims=("validates|plan:1|patch:2",),
               result="ok:validates", rule_path="r")
    derived = _derive(Fabric(), [dec], {"echo": EchoPolicy})
    assert derived[0]["result"] == ("ok:validates", "r")
    # a tuple-spelled claim rides identically (control)
    dec2 = Mock(policy_name="echo",
                input_claims=(("validates", "plan:1", "patch:2"),),
                result="ok:validates", rule_path="r")
    derived2 = _derive(Fabric(), [dec2], {"echo": EchoPolicy})
    assert derived2[0]["result"] == ("ok:validates", "r")
