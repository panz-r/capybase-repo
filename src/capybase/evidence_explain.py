"""M7 / EF-K (S29-255): `capybase evidence explain` — the
architecture made visible. THE DESIGN'S TEST (the registration,
verbatim): "if explanations are hard to generate, the evidence
architecture is not clean enough — explainability is the design's
test." This module renders an explanation from the journal's
recorded fabric events and decision traces with ZERO extra
plumbing: every line below is a read of what the adapters already
journal. If a future explain line needs new plumbing, that is a
fabric defect, not an explain feature.

Per CLAIM: its state, the witnesses (independence groups with
producers and evidence classes — correlated observations collapsed
by group, never counted by record), the attached contradictions
(visible even when the floor lets a proof stand — the acceptance
domain's stop reads here), the MODEL INVOLVEMENT with its guards
(the MODEL_PROPOSAL records touching the claim, and what
established or refuted the claim DESPITE them — EF7 rendered for a
human), and freshness under a supplied world.

Per DECISION: which policy version, which rule path, which claims.
"""

from __future__ import annotations

from pathlib import Path

from capybase.evidence_fabric import (
    CLASS_MODEL_PROPOSAL,
    POLARITY_CONTRADICT,
    Decision,
    Fabric,
    EVENT_DECISION_MADE,
    freshness,
)


def _iter_journal(path):
    """The tolerant journal reader (the same doctrine as every
    fabric reader; EF-M consolidates the iterators)."""
    import json

    p = Path(path)
    if not p.is_file():
        return [], []
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return [], []
    fabric_events: list[tuple[str, object]] = []
    decisions: list[Decision] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except Exception:  # noqa: BLE001 — wrong json skips
            continue
        if not isinstance(d, dict) or not d.get("event_type"):
            continue
        et = str(d["event_type"])
        if et == EVENT_DECISION_MADE:
            dec = Decision.from_dict(d.get("payload") or {})
            if dec is not None:
                decisions.append(dec)
        else:
            fabric_events.append((et, d.get("payload")))
    return fabric_events, decisions


def explain_session(path, *, current: dict | None = None) -> str:
    """The full explanation of one session journal. ``current``
    optionally supplies the world's fingerprints — each claim then
    shows which of its records went stale (EF12 rendered)."""
    fabric_events, decisions = _iter_journal(path)
    fab = Fabric.from_events(fabric_events)
    out: list[str] = ["evidence explain"]
    out.append(f"  claims: {len(fab.claims)}   "
               f"records: {len(fab.records)}   "
               f"decisions: {len(decisions)}")
    if not fab.claims:
        # RR23-13: a claimless journal is not a decisionless one —
        # preflight aborts and structural gates decide BEFORE any
        # fabric claim exists (the header above already tallies
        # them). The note stands in for the claims section; the
        # decisions below still render.
        out.append("  (no fabric claims in this journal)")
    else:
        for claim in fab.claims:
            key = claim.key
            state = fab.claim_state(key, current=current)
            out.append("")
            out.append(f"claim: {claim.text} — {state}")
            support = fab.evidence_for(key)
            for polarity, label in ((None, "witnesses"),
                                    (POLARITY_CONTRADICT,
                                     "contradictions")):
                if polarity is None:
                    groups = fab.witnesses(key)
                    recs = [r for r in support
                            if r.polarity != POLARITY_CONTRADICT]
                else:
                    groups = fab.witnesses(
                        key, polarity=POLARITY_CONTRADICT)
                    recs = [r for r in support
                            if r.polarity == POLARITY_CONTRADICT]
                if not groups and not recs:
                    continue
                by_group: dict[str, list] = {}
                for r in recs:
                    by_group.setdefault(r.independence_group
                                        or "(unattributed)",
                                        []).append(r)
                out.append(f"  {label} ({len(groups)}):")
                for g in sorted(by_group):
                    for r in by_group[g]:
                        cls = f", {r.evidence_class}" \
                            if polarity is None else \
                            f", {r.evidence_class} CONTRADICT"
                        out.append(f"    {r.producer}{cls}")
                        out.append(f"      {r.assertion[:110]}")
            model = [r for r in support
                     if r.evidence_class == CLASS_MODEL_PROPOSAL]
            if model:
                beside = [
                    r for r in support
                    if r.evidence_class != CLASS_MODEL_PROPOSAL
                    and r.polarity != POLARITY_CONTRADICT]
                out.append(f"  model involvement ({len(model)}): "
                           "proposals, never authority")
                for r in model:
                    ctx = r.raw_details.get("task_family") or ""
                    out.append(f"    {r.producer}"
                               + (f" [{ctx}]" if ctx else ""))
                    out.append(f"      {r.assertion[:110]}")
                if not beside:
                    out.append(
                        "    nothing deterministic established this "
                        "claim (a proposal, not a fact)")
                elif state == "ESTABLISHED":
                    out.append(
                        "    established despite them by: "
                        + ", ".join(sorted(
                            r.producer for r in beside)))
                else:
                    # deterministic records exist but did NOT establish
                    # (weaker classes / the floor) — never overstate
                    out.append(
                        "    deterministic context beside them "
                        "(not establishing): "
                        + ", ".join(sorted(
                            r.producer for r in beside)))
            if current is not None:
                stale = [r.id for r in support
                         if freshness(r, current) == "STALE"]
                if stale:
                    out.append(f"  stale under the supplied world: "
                               f"{len(stale)} record(s)")
    for dec in decisions:
        out.append("")
        out.append(f"decision: {dec.policy_name}/v{dec.policy_version}"
                   f" {dec.result} ({dec.rule_path})")
        out.append(f"  claims: {len(dec.input_claims)}   "
                   f"evidence: {len(dec.evidence_ids)}")
    return "\n".join(out)
