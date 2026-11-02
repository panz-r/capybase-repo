"""M7 / EF-I (S29-255): deterministic OFFLINE DECISION REPLAY —
`capybase evidence replay <journal>` recomputes decisions WITHOUT
rerunning git, compilers, tests, or models, because the evidence
was recorded (the fabric events) and the decisions were traced (the
decision_made events).

THE HEADLINE USE (the registration's): replay a session under a
DIFFERENT policy — the override map — and read the deltas ("old
policy 1,427 transport decisions vs new +38/-4: drill into 42 cases
in seconds instead of 30 hours"). The default replay (no override)
re-derives under the recorded policies' CURRENT registry versions
and compares with the recorded results — the replay-determinism
audit (same evidence + same policy version => the identical
decision, EF8's law).

FRESHNESS RIDES HERE (EF12's payoff): ``current`` supplies a world
({EntityRef.text: fingerprint}) and stale evidence loses authority
BEFORE a policy sees a state — a replay against a changed world
flips decisions exactly as the law demands.

TOLERANT, ALWAYS: a corrupt line, a wrong-shaped decision, or an
unknown policy name is reported (unresolved), never a crash — the
replay runs over partial states, the same doctrine as every reader
in the fabric.
"""

from __future__ import annotations

import json
from pathlib import Path

from capybase.evidence_fabric import (
    Decision,
    Fabric,
    EVENT_DECISION_MADE,
)


def policy_registry() -> dict:
    """The name -> policy-class registry (the replay's policy
    lookup; the override map's keys are the same names)."""
    from capybase.policies import (
        AcceptancePolicy,
        CausalPolicy,
        ObligationPolicy,
        PlannerPolicy,
        RepairPolicy,
        ReviewContextPolicy,
    )
    return {
        "RepairPolicy": RepairPolicy,
        "ObligationPolicy": ObligationPolicy,
        "CausalPolicy": CausalPolicy,
        "AcceptancePolicy": AcceptancePolicy,
        "ReviewContextPolicy": ReviewContextPolicy,
        "PlannerPolicy": PlannerPolicy,
    }


def _journal_events(path) -> list[tuple[str, object]]:
    # RR21-52: project from the CANONICAL tolerant reader (EF-M /
    # S29-255's partial-states doctrine — its own docstring: 'a
    # second tolerant parser is a defect'). The hand-rolled twin
    # caught only JSONDecodeError (a torn line raising anything
    # else crashed the whole replay) and passed non-dict payloads
    # through to consumers that assume dicts.
    from capybase.journal import iter_journal_events
    return [(event_type, payload)
            for _session_id, event_type, payload
            in iter_journal_events(path)]


def replay_decisions(path, *, policies: dict | None = None,
                     current: dict | None = None) -> dict:
    """Replay one session journal's decisions. Returns the report:

    - decisions: how many decision_made events were read
    - agreed: re-derivation matched result AND rule_path
    - diverged: [{policy, recorded, replayed}] — the drill-in list
    - unresolved: [{policy, reason}] — unknown policy names or
      wrong-shaped events (reported, never fatal)
    - fabric: {claims, records} — what the journal's fabric events
      rebuilt (the replay's evidentiary base)
    """
    events = _journal_events(path)
    fab = Fabric.from_events(
        (et, p) for et, p in events
        if et != EVENT_DECISION_MADE)
    registry = policies if policies is not None \
        else policy_registry()
    report = {"decisions": 0, "agreed": 0, "diverged": [],
              "unresolved": [],
              "fabric": {"claims": len(fab.claims),
                         "records": len(fab.records)}}
    for et, payload in events:
        if et != EVENT_DECISION_MADE or not isinstance(payload, dict):
            continue
        recorded = Decision.from_dict(payload)
        if recorded is None:
            report["unresolved"].append(
                {"policy": str(payload.get("policy_name") or "?"),
                 "reason": "wrong-shaped decision event"})
            continue
        report["decisions"] += 1
        cls = registry.get(recorded.policy_name)
        if cls is None:
            report["unresolved"].append(
                {"policy": recorded.policy_name,
                 "reason": "no such policy in the replay registry"})
            continue
        # RR19-45: the docstring's contract is "reported, never fatal"
        # — a policy EXECUTION error (a legacy journal's obsolete claim
        # schema raising inside decide_keys) used to kill the whole
        # replay at decision #k, losing visibility into every remaining
        # decision. The error is recorded by name and the replay walks
        # on. The registry accepts pre-configured instances too (the
        # policies= injection channel is public; classes instantiate,
        # instances pass through).
        policy_inst = cls() if isinstance(cls, type) else cls
        try:
            # RR24-66: the fabric's tolerant claim-key law, not
            # tuple(k) — a string key shredded into characters and
            # the policy saw nonsense keys for legacy journals.
            from capybase.evidence_fabric import _claim_key
            try:
                claim_keys = [_claim_key(k)
                              for k in recorded.input_claims]
            except (ValueError, TypeError) as exc:
                report["unresolved"].append(
                    {"policy": recorded.policy_name,
                     "reason": f"unparseable claim key: "
                               f"{type(exc).__name__}: {exc}"})
                continue
            replayed = policy_inst.decide_keys(
                fab, claim_keys, current=current)
        except Exception as exc:  # noqa: BLE001 — never fatal, by contract
            report["unresolved"].append(
                {"policy": recorded.policy_name,
                 "reason": f"policy execution error: "
                           f"{type(exc).__name__}: {exc}"})
            continue
        if (replayed.result == recorded.result
                and replayed.rule_path == recorded.rule_path):
            report["agreed"] += 1
        else:
            report["diverged"].append({
                "policy": recorded.policy_name,
                "recorded": {"result": recorded.result,
                             "rule_path": recorded.rule_path},
                "replayed": {"result": replayed.result,
                             "rule_path": replayed.rule_path}})
    return report


def render_replay(report: dict) -> str:
    """The human surface."""
    lines = ["evidence replay",
             f"  fabric: {report['fabric']['claims']} claims / "
             f"{report['fabric']['records']} records",
             f"  decisions: {report['decisions']}",
             f"  agreed: {report['agreed']}",
             f"  diverged: {len(report['diverged'])}",
             f"  unresolved: {len(report['unresolved'])}"]
    for d in report["diverged"][:10]:
        lines.append(
            f"    ~ {d['policy']}: recorded "
            f"{d['recorded']['result']}/{d['recorded']['rule_path']}"
            f" -> replayed "
            f"{d['replayed']['result']}/{d['replayed']['rule_path']}")
    for u in report["unresolved"][:5]:
        lines.append(f"    ? {u['policy']}: {u['reason']}")
    return "\n".join(lines)
