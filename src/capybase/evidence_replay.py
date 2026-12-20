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


from capybase.evidence_fabric import (
    Decision,
    Fabric,
    EVENT_DECISION_MADE,
)


def resolve_policy_class(registry, name):
    """RR26-32 exact-name-first lookup with the NORMALIZED fallback —
    an external journal's "repair_policy"/"repairpolicy" names the
    same class the registry keys CamelCase; the name is an identity,
    casing/underscores are spelling. RR30-34: extracted so attribution
    shares the ONE law (its exact-only lookup certified baseline_agreed
    over a SUBSET while this replay re-derived the full set)."""
    cls = registry.get(name)
    if cls is None:
        _norm = {k.strip().lower().replace("_", ""): v
                 for k, v in registry.items()}
        cls = _norm.get(str(name).strip().lower().replace("_", ""))
    return cls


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


def _journal_events(path, *, count_unreadable=False):
    # RR21-52: project from the CANONICAL tolerant reader (EF-M /
    # S29-255's partial-states doctrine — its own docstring: 'a
    # second tolerant parser is a defect'). The hand-rolled twin
    # caught only JSONDecodeError (a torn line raising anything
    # else crashed the whole replay) and passed non-dict payloads
    # through to consumers that assume dicts. ``count_unreadable``
    # mirrors the reader's own convention: the return becomes
    # (events, unreadable_lines) — the non-blank physical lines
    # that parsed to nothing, which this projection would otherwise
    # drop with their count discarded.
    from capybase.journal import iter_journal_events
    rows, unreadable = iter_journal_events(path,
                                           count_unreadable=True)
    events = [(event_type, payload)
              for _session_id, event_type, payload in rows]
    return (events, unreadable) if count_unreadable else events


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
    - unreadable_lines: journal lines that died in the canonical
      reader (torn, non-JSON, wrong shapes) — NAMED, never folded
      into a clean count
    """
    events, unreadable_lines = _journal_events(
        path, count_unreadable=True)
    fab = Fabric.from_events(
        (et, p) for et, p in events
        if et != EVENT_DECISION_MADE)
    registry = policies if policies is not None \
        else policy_registry()
    report = {"decisions": 0, "agreed": 0, "diverged": [],
              "unresolved": [],
              "unreadable_lines": unreadable_lines,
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
        # RR26-32: exact name first, then the NORMALIZED lookup —
        # an external journal's "repair_policy"/"repairpolicy" names
        # the same class the registry keys CamelCase; the name is an
        # identity, casing/underscores are spelling
        cls = resolve_policy_class(registry, recorded.policy_name)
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
            # RR24-66: STRING keys parse through the fabric's
            # tolerant _claim_key (tuple(k) shredded them into
            # characters); STRUCTURED keys pass through verbatim —
            # the policies' own key vocabulary (a hand-built
            # 2-element key is the policy's business, not ours).
            # RR31-34: the shared parsing law (parse_claim_keys) —
            # the identical rule the attribution seat now uses.
            from capybase.evidence_fabric import parse_claim_keys
            claim_keys, bad_key = parse_claim_keys(recorded)
            if bad_key is not None:
                report["unresolved"].append(
                    {"policy": recorded.policy_name,
                     "reason": bad_key})
                continue
            replayed = policy_inst.decide_keys(
                fab, claim_keys, current=current)
        except Exception as exc:  # noqa: BLE001 — never fatal, by contract
            report["unresolved"].append(
                {"policy": recorded.policy_name,
                 "reason": f"policy execution error: "
                           f"{type(exc).__name__}: {exc}"})
            continue
        # RR26-32: Decision.from_dict STRINGIFIES (result=str(...)),
        # and the public policies= injection channel legitimately
        # carries custom policies whose decide_keys returns NATIVE
        # True/False/ints — True == "True" is False, and identical
        # verdicts read as divergences. Compare on the recorded side's
        # own stringification contract; str==str is byte-identical.
        if (str(replayed.result) == str(recorded.result)
                and str(replayed.rule_path) == str(recorded.rule_path)):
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
    # RR26-32: the render tolerates a partial report (a caller's
    # hand-built dict) — .get chains, never a KeyError at the surface
    _fab = report.get("fabric") or {}
    _diverged = report.get("diverged") or []
    _unresolved = report.get("unresolved") or []
    lines = ["evidence replay",
             f"  fabric: {_fab.get('claims', 0)} claims / "
             f"{_fab.get('records', 0)} records",
             f"  decisions: {report.get('decisions', 0)}",
             f"  agreed: {report.get('agreed', 0)}",
             f"  diverged: {len(_diverged)}",
             f"  unresolved: {len(_unresolved)}"]
    if report.get("unreadable_lines"):
        lines.append(f"  ! {report['unreadable_lines']} journal "
                     "line(s) unreadable (torn / non-JSON / wrong "
                     "shape) — the canonical reader skipped them")
    for d in _diverged[:10]:
        lines.append(
            f"    ~ {d['policy']}: recorded "
            f"{d['recorded']['result']}/{d['recorded']['rule_path']}"
            f" -> replayed "
            f"{d['replayed']['result']}/{d['replayed']['rule_path']}")
    for u in _unresolved[:5]:
        lines.append(f"    ? {u['policy']}: {u['reason']}")
    return "\n".join(lines)
