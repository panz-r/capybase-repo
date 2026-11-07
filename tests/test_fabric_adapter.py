"""M7 / EF-D (S29-255): the patch-map adapter — the obligation
ledger as fabric acts, the shadow-parity migration gate, the
independence-group discipline (the writer's account and the
independent verifier are two witnesses; one verification run is
ONE witness however many obligations it covers), and EF12's
freshness over the adapter's scoped records.
"""

from __future__ import annotations

from capybase.evidence_fabric import (
    CLASS_PROOF,
    ClaimState,
    EntityRef,
    Fabric,
    freshness,
)
from capybase.patch_map.fabric_adapter import (
    PREDICATE_FOR_STATE,
    adapt_partial_ledger,
    obligation_claim_key,
    shadow_parity,
)
from capybase.patch_map.partial import (
    ObligationState,
    PatchObligation,
)

STOP = "a1b2c3"
# RR38-25 MOVED LAW (RF-755): every record id and independence
# group carries the PASS identity ("{stopped_oid}:{stable_id}") —
# the same stopped commit rescued under two candidates is TWO
# witnesses, never one (Fabric observe is first-wins on id)
PASS = f"{STOP}:sess-1:step2"
CAND = EntityRef("candidate", "sess-1:step2")


def _ledger():
    """One obligation per terminal state — the 8/4/3 shape in
    miniature."""
    return [
        PatchObligation(
            obligation_id="C17", path="src/lib.rs",
            operation="APPLY", source_span=(10, 20),
            target_span=(1, 11),
            preimage=("old_a",), postimage=("new_a",),
            state=ObligationState.TRANSPORTED,
            replacement=("new_a",)),
        PatchObligation(
            obligation_id="C18", path="src/lib.rs",
            operation="NOOP", source_span=(30, 34),
            target_span=(21, 25),
            preimage=("same",), postimage=("same",),
            state=ObligationState.SATISFIED,
            replacement=("same",)),
        PatchObligation(
            obligation_id="C19", path="src/main.rs",
            operation="MODIFY", source_span=(40, 44),
            target_span=(31, 35),
            preimage=("x = 1",), postimage=("x = 2",),
            state=ObligationState.RESOLVED_RESIDUAL,
            replacement=("x = 2",)),
    ]


def _events():
    out: list[tuple[str, dict]] = []
    adapt_partial_ledger(
        _ledger(), stopped_oid=STOP, candidate_ref=CAND,
        recorder=lambda et, p: out.append((et, p)))
    return out


def test_the_ledger_becomes_established_claims():
    events = _events()
    fab = Fabric.from_events(events)    # the journal replay (EF-C)
    for o in _ledger():
        key = obligation_claim_key(o, CAND)
        assert fab.claim(key) is not None
        assert fab.claim_state(key) == ClaimState.ESTABLISHED
        # TWO witnesses, genuinely independent (the P18 doctrine):
        # the writer's account and the verifier's rebuild
        assert fab.witnesses(key) == (f"ledger:{PASS}",
                                      f"verify:{PASS}")
    # the predicates map the three terminal states
    assert PREDICATE_FOR_STATE[ObligationState.TRANSPORTED] == \
        "TRANSPORTED_BY"
    assert PREDICATE_FOR_STATE[ObligationState.SATISFIED] == \
        "SATISFIED_BY"
    assert PREDICATE_FOR_STATE[ObligationState.RESOLVED_RESIDUAL] == \
        "RESOLVED_IN"
    # the journal carries the acts: 3 claims + 6 observations
    kinds = [e for e, _p in events]
    assert kinds.count("claim_created") == 3
    assert kinds.count("evidence_observed") == 6


def test_one_verification_run_is_one_witness():
    """The correlation law: the rebuild proves the construction
    WHOLE — its records share ONE independence group across every
    obligation; per-claim witnesses stay at exactly two."""
    fab = adapt_partial_ledger(_ledger(), stopped_oid=STOP,
                               candidate_ref=CAND)
    groups = {r.independence_group for r in fab.records}
    assert groups == {f"ledger:{PASS}", f"verify:{PASS}"}
    proofs = [r for r in fab.records
              if r.evidence_class == CLASS_PROOF]
    assert len(proofs) == 3    # one per claim, all one group


def test_the_writers_word_alone_is_not_proof():
    """verify_ok=False — the declined install's honest shape: the
    ledger observed, every claim UNKNOWN (EF7-adjacent: the
    writer's own account never establishes)."""
    fab = adapt_partial_ledger(_ledger(), stopped_oid=STOP,
                               candidate_ref=CAND, verify_ok=False)
    for o in _ledger():
        assert fab.claim_state(
            obligation_claim_key(o, CAND)) == ClaimState.UNKNOWN
    agrees, discrepancies = shadow_parity(
        _ledger(), fab, candidate_ref=CAND, verify_ok=False)
    assert agrees and discrepancies == []


def test_shadow_parity_catches_divergence():
    """The migration gate: a ledger whose state was flipped after
    adaptation (or a fabric that lost its proof) is a NAMED
    discrepancy — observed, never hidden."""
    fab = adapt_partial_ledger(_ledger(), stopped_oid=STOP,
                               candidate_ref=CAND)
    flipped = list(_ledger())
    flipped[0] = PatchObligation(
        obligation_id="C17", path="src/lib.rs", operation="APPLY",
        source_span=(10, 20), target_span=(1, 11),
        preimage=("old_a",), postimage=("new_a",),
        state=ObligationState.SATISFIED, replacement=("new_a",))
    agrees, discrepancies = shadow_parity(
        flipped, fab, candidate_ref=CAND)
    assert not agrees
    assert len(discrepancies) == 1
    assert "C17" in discrepancies[0]
    assert "SATISFIED_BY" in discrepancies[0]
    # and a fabric built without proofs disagrees with an ACCEPTED
    # legacy decision
    bare = adapt_partial_ledger(_ledger(), stopped_oid=STOP,
                                candidate_ref=CAND, verify_ok=False)
    agrees2, discrepancies2 = shadow_parity(
        _ledger(), bare, candidate_ref=CAND)
    assert not agrees2 and len(discrepancies2) == 3


def test_the_records_scope_to_the_stop_ef12():
    """The composite freshness form over the stopped commit: the
    commit oid IS the tree's fingerprint — a replay against the
    same stop stays FRESH and ESTABLISHED; a different stop STALES
    every record and the claims lose authority."""
    fab = adapt_partial_ledger(_ledger(), stopped_oid=STOP,
                               candidate_ref=CAND)
    same = {f"commit:{STOP}": STOP}
    other = {f"commit:{STOP}": "fffeee"}
    for o in _ledger():
        key = obligation_claim_key(o, CAND)
        assert fab.claim_state(key, current=same) == \
            ClaimState.ESTABLISHED
        assert fab.claim_state(key, current=other) == \
            ClaimState.UNKNOWN
    assert all(freshness(r, other) == "STALE" for r in fab.records)


# --- the EF-D review's pin (S29-313t) -----------------------------------

def test_the_fabric_acts_are_absent_under_the_kill_switch():
    """The M3 doctrine, extended to the fabric: _try_partial_transport
    early-returns before ANY work when the transport is disabled —
    no fabric events, no parity event, nothing. The hook inherits
    the guard by construction (it sits after the early return);
    pinned so a future reordering cannot quietly emit fabric acts
    for a disabled subsystem."""
    from types import SimpleNamespace

    from capybase.orchestrator import Orchestrator

    events: list[tuple[str, dict]] = []
    stub = SimpleNamespace(
        _patch_map_transport_enabled=lambda: False,
        journal=SimpleNamespace(
            emit=lambda et, p, step_index=None:
                events.append((et, p))),
        step=1)
    Orchestrator._try_partial_transport(stub, None)
    assert events == []


# --- RR25-04 -----------------------------------------------------------

def test_rr25_04_tolerant_claim_key_and_generator_ledgers():
    """RR25-04 legs 1+2: obligation_claim_key crashed on the STRING
    ref form its own siblings accept (AttributeError 'str' has no
    attribute 'text' — probed verbatim), and adapt_partial_ledger
    walked ``ledger`` THREE times unmaterialized, so a generator
    ledger was exhausted by the declare pass and every claim sat at
    zero evidence — the probe's parity read 'fabric UNKNOWN !=
    legacy ESTABLISHED', a pure adapter artifact. The key now takes
    the tolerant intake; the ledger is materialized once. Controls:
    the EntityRef form gives the identical key, an unparseable ref
    raises ValueError (loud writes), and shadow_parity — which walks
    its ledger exactly ONCE — was already generator-safe (freeze:
    the report's materialize-in-parity blueprint is dead code there).
    Leg 2b REJECTED: the docstring's 'ONE record' reading loses to
    the pinned shape one test up — the correlation law rides the
    independence GROUP (witnesses() dedups by group), 'one per
    claim, all one group' has no behavioral victim."""
    fab = adapt_partial_ledger(
        (o for o in _ledger()), stopped_oid=STOP, candidate_ref=CAND)
    for o in _ledger():
        # the string form of the key helper — the leg-1 victim
        assert obligation_claim_key(o, "candidate:sess-1:step2") == \
            obligation_claim_key(o, CAND)
        assert fab.claim_state(
            obligation_claim_key(o, CAND)) == ClaimState.ESTABLISHED
    agrees, discrepancies = shadow_parity(
        _ledger(), fab, candidate_ref=CAND)
    assert agrees and discrepancies == []
    with __import__("pytest").raises(ValueError):
        obligation_claim_key(_ledger()[0], "not-a-ref")
    # a generator ledger through the SINGLE-pass parity walk (freeze)
    gen = (o for o in _ledger())
    agrees_g, disc_g = shadow_parity(gen, fab, candidate_ref=CAND)
    assert agrees_g and disc_g == []
    # the correlation law is unchanged by the materialization
    for o in _ledger():
        assert fab.witnesses(
            obligation_claim_key(o, CAND)) == (
            f"ledger:{PASS}", f"verify:{PASS}")
