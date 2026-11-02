"""M7 / EF-G (S29-255): the model-proposal adapter — the accepted
invocation as a MODEL_PROPOSAL record with its calibration context,
the claim's PERMANENT UNKNOWN (EF7 rendered visible), the
pass-identity law applied from the first line, and the journal
replay.
"""

from __future__ import annotations

from capybase.evidence_fabric import (
    ClaimState,
    EntityRef,
    Fabric,
    freshness,
)
from capybase.model_fabric_adapter import (
    adapt_model_invocation,
    invocation_pass_id,
)

CAND = EntityRef("candidate", "sess-7:step2")
TEXTS = {"caller.py": "def f():\n    return compute(cfg)\n"}


def _adapt(texts=None, recorder=None, rung=4, name="replace_region"):
    return adapt_model_invocation(
        rung=rung, name=name,
        candidate_texts=texts if texts is not None else TEXTS,
        candidate_ref=CAND, operations=2,
        model="gemma-test", task_family="repair_rung_4_replace_region",
        routing_enabled=True, prompt_chars=4321, fillin="old_text",
        recorder=recorder)


def test_the_proposal_is_forever_unknown_ef7_visible():
    """The claim carries a MODEL_PROPOSAL record — under the floor
    it can NEVER establish: the fabric says 'a proposal, not a
    fact', structurally. The calibration context rides the record
    (EF7's home): model, task family, the routing bucket, the
    prompt size."""
    events: list[tuple[str, dict]] = []
    fab = _adapt(recorder=lambda et, p: events.append((et, p)))
    rebuilt = Fabric.from_events(events)   # the journal replay
    pass_id = invocation_pass_id(rung=4, name="replace_region",
                                 candidate_texts=TEXTS)
    key = ("PROPOSED_REPAIR",
           f"model_invocation:{pass_id}", CAND.text)
    assert rebuilt.claim(key) is not None
    assert rebuilt.claim_state(key) == ClaimState.UNKNOWN
    assert rebuilt.witnesses(key) == (f"invocation:{pass_id}",)
    rec = rebuilt.evidence_for(key)[0]
    assert rec.raw_details["model"] == "gemma-test"
    assert rec.raw_details["task_family"] == \
        "repair_rung_4_replace_region"
    assert rec.raw_details["routing_enabled"] is True
    assert rec.raw_details["prompt_chars"] == 4321
    assert rec.raw_details["operations"] == 2
    # even under a FRESH world the proposal stays UNKNOWN (the
    # freshness law filters stale records; it never upgrades class)
    fp_same = {CAND.text: rec.raw_details["scope_fingerprints"][CAND.text]}
    assert rebuilt.claim_state(key, current=fp_same) == \
        ClaimState.UNKNOWN


def test_the_pass_identity_law_from_the_first_line():
    """(rung, name, CANDIDATE CONTENT): the same rung against a
    mutated candidate is a NEW invocation (two records); the same
    rung retried against an unchanged candidate collapses
    idempotently (the proposal ARTIFACT, not the call count)."""
    mutated = dict(TEXTS, **{"caller.py": "def f():\n    return 0\n"})
    events: list[tuple[str, dict]] = []
    _adapt(recorder=lambda et, p: events.append((et, p)))
    _adapt(texts=mutated,
           recorder=lambda et, p: events.append((et, p)))
    _adapt(recorder=lambda et, p: events.append((et, p)))   # retry
    fab = Fabric.from_events(events)
    assert len(fab.records) == 2     # v1 + v2; the retry collapsed
    ids = {r.id for r in fab.records}
    assert f"model-invocation:{invocation_pass_id(
        rung=4, name='replace_region', candidate_texts=TEXTS)}" in ids
    assert f"model-invocation:{invocation_pass_id(
        rung=4, name='replace_region', candidate_texts=mutated)}" in ids
    # different rungs never collide
    other = invocation_pass_id(rung=5, name="freeform",
                               candidate_texts=TEXTS)
    assert all(not r.id.endswith(other) for r in fab.records)


def test_freshness_scopes_to_the_candidate():
    fab = _adapt()
    rec = fab.records[0]
    same = dict(rec.raw_details["scope_fingerprints"])
    moved = {k: "different" for k in same}
    assert freshness(rec, same) == "FRESH"
    assert freshness(rec, moved) == "STALE"


def test_the_hook_fires_end_to_end(tmp_path):
    """The review's verification: the glue inside attempt() actually
    FIRES — a rung-3 acceptance through a REAL orchestrator journals
    the fabric acts (the claim + the MODEL_PROPOSAL record with the
    calibration context), and no fabric_adapter error rides."""
    import json as _json

    from capybase.causal_validation import Diagnostic
    from capybase.orchestrator import Orchestrator
    from tests.test_model_ladder import (
        _RecordingClient, _config, _shape,
    )

    g, cluster, diags, texts, targets = _shape()
    client = _RecordingClient([_json.dumps({
        "kind": "REPLACE_REGION", "file": "caller.py",
        "old_text": "connect('h')",
        "new_text": "connect('h', 8080)",
        "rationale": "the new port"})])
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    from tests.conftest import git
    git(repo, "init", "-q", "-b", "main")
    (repo / "seed.txt").write_text("seed\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "seed")
    orch = Orchestrator(_config(repo), repo=str(repo),
                        resolution_engine=None)
    orch.resolution_engine = type("E", (), {"client": client})()
    apps = orch._causal_model_repair(cluster, g, diags, texts,
                                     targets)
    assert apps, "the rung must accept for the hook to fire"
    journal = orch.journal.paths.journal.read_text(
        encoding="utf-8")
    kinds = [_json.loads(line)["event_type"]
             for line in journal.splitlines() if line.strip()]
    assert "claim_created" in kinds
    assert "evidence_observed" in kinds
    assert "causal_repair_model_rung" in kinds
    errors = [_json.loads(line)["payload"] for line in
              journal.splitlines() if line.strip() and
              _json.loads(line)["event_type"] ==
              "causal_repair_model_error"]
    assert not [e for e in errors
                if e.get("stage") == "fabric_adapter"]
    # the record carries the calibration home + the task family
    obs = [_json.loads(line)["payload"] for line in
           journal.splitlines() if line.strip() and
           _json.loads(line)["event_type"] == "evidence_observed"]
    rd = obs[0]["record"]["raw_details"]
    assert rd["task_family"] == "repair_rung_3_typed_plan"
    assert rd["operations"] == 1
    assert rd["prompt_chars"] > 0


def test_rr26_02_pass_id_hygiene_and_intake():
    """RR26-02 (probe verbatim: rung=True built 'rungTrue:...', a
    name with colons ('provider:model-v1') injected extra segments
    into the EntityRef-text delimiter structure, and
    candidate_texts=None crashed candidate_fingerprint with a bare
    TypeError at the END of model execution). The rung validates
    (bool refused by name, negatives refused), colons in the name
    fold to underscores, the texts mapping validates at BOTH
    doors, and the telemetry counts refuse booleans and
    negatives."""
    import pytest

    from capybase.evidence_fabric import EntityRef
    from capybase.model_fabric_adapter import (
        adapt_model_invocation, invocation_pass_id)

    for bad in (True, -1, 1.5):
        with pytest.raises(ValueError, match="rung"):
            invocation_pass_id(rung=bad, name="m",
                               candidate_texts={})
    for bad in ("", "  ", 7):
        with pytest.raises(ValueError, match="name"):
            invocation_pass_id(rung=1, name=bad,
                               candidate_texts={})
    with pytest.raises(ValueError, match="candidate_texts"):
        invocation_pass_id(rung=1, name="m", candidate_texts=None)

    pid = invocation_pass_id(rung=2, name="provider:model-v1",
                             candidate_texts={})
    # THREE segments: rung, name, fingerprint — the colon
    # delimiter structure holds
    assert len(pid.split(":")) == 3
    assert pid.startswith("rung2:provider_model-v1:")

    cand = EntityRef("candidate", "c1")
    for kw in ({"candidate_texts": None},
               {"operations": True}, {"operations": -1},
               {"prompt_chars": True}, {"prompt_chars": -3}):
        base = dict(rung=1, name="t",
                    candidate_texts={"f": "x"}, candidate_ref=cand,
                    operations=1, prompt_chars=0)
        base.update(kw)
        with pytest.raises(ValueError):
            adapt_model_invocation(**base)
    fab = adapt_model_invocation(
        rung=1, name="t", candidate_texts={"f": "x"},
        candidate_ref=cand, operations=2, prompt_chars=10)
    assert len(fab.records) == 1
