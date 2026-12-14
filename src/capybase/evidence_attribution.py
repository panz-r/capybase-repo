"""M7 / EF-L (S29-255): evaluation ATTRIBUTION — the counterfactual
replay: remove one mechanism's evidence, re-derive the decisions,
read what changed. PM4-16's provider-marginal-contribution
generalized to EVERY evidence producer — computed over the recorded
journal WITHOUT rerunning the corpus (the EF-I foundation; the
counterfactual fabric is the event stream minus one producer's
records, so no mechanism ever runs again).

THE DISTINCTIONS THE REPORT DRAWS (the registration's vocabulary):
- OBSERVED: the producer's records in the journal (counted).
- DECISION-CHANGED-BY (the marginal contribution): decisions whose
  re-derivation WITHOUT the producer differs from the recorded
  result — the flip list carries from/to verbatim; which flips are
  harmful vs helpful is the reader's call (the report never guesses
  a value ordering across policies).
- UNIQUE: decisions this producer alone changes — removing any
  OTHER single producer leaves them standing.
- REDUNDANT SUPPORT: records present, no decision changes without
  them (EF7's law made measurable: a model proposal NEVER flips a
  decision it cannot establish — the cleanest redundant-support
  reading in the system).

THE HONESTY GUARD: attribution is only meaningful over a journal
whose full-fabric replay AGREES with its recorded decisions — a
diverging baseline is reported (``baseline_agreed``) and the report
flags itself unusable rather than attributing over drift.
"""

from __future__ import annotations

from capybase.evidence_fabric import (
    Decision,
    Fabric,
    EVENT_DECISION_MADE,
    EVENT_EVIDENCE_OBSERVED,
)


def _load(path, *, count_unreadable=False):
    """(fabric_events, decisions, unreadable_decisions) from one
    journal — with ``count_unreadable`` (the canonical reader's own
    convention) the return gains a fourth element,
    ``unreadable_lines``. RR30-39: projected from the canonical
    iter_journal_events (EF-M/RR21-52's law — every journal consumer
    projects from the ONE iterator; this hand-rolled twin accepted
    non-dict payloads into the decision path, converging with the
    canonical reader only by downstream tolerance) and keyed on the
    EVENT_DECISION_MADE constant (a literal rename used to silently
    break this leg alone).

    RR38-40's census at this seat too: a decision event that fails to
    parse is COUNTED, never silently dropped — the sibling readers
    carry theirs (explain prints how many are unreadable, replay names
    each drop), and a silent undercount let the honesty guard certify
    agreement over the survivors alone. The census has a physical
    axis as well: a line that dies IN the canonical reader (torn,
    non-JSON, no event type, wrong payload shape) never reaches this
    projection, so its count is asked from the reader's own
    ``count_unreadable`` census and carried as its own row."""
    from capybase.journal import iter_journal_events

    events: list[tuple[str, object]] = []
    decisions: list[Decision] = []
    unreadable_decisions = 0
    rows, unreadable_lines = iter_journal_events(
        path, count_unreadable=True)
    for _sid, et, payload in rows:
        if et == EVENT_DECISION_MADE:
            dec = Decision.from_dict(
                payload if isinstance(payload, dict) else {})
            if dec is not None:
                decisions.append(dec)
            else:
                unreadable_decisions += 1
        else:
            events.append((et, payload))
    out = (events, decisions, unreadable_decisions)
    return (out + (unreadable_lines,)) if count_unreadable else out


def _producers_of(events, admitted=None) -> dict[str, int]:
    """RR30-33: ``admitted`` (the rebuilt fabric's record-id set) is
    the authority — the raw scan used to count records the fabric
    SKIPPED whole (a torn journal's undeclared-claim
    evidence_observed) and id-less records that matched every other
    id-less record of any producer."""
    out: dict[str, int] = {}
    for et, payload in events:
        if et != EVENT_EVIDENCE_OBSERVED or not isinstance(
                payload, dict):
            continue
        rec = payload.get("record") or {}
        rid = str(rec.get("id") or "")
        if admitted is not None and rid not in admitted:
            continue
        producer = str(rec.get("producer") or "")
        if producer:
            out[producer] = out.get(producer, 0) + 1
    return out


def _derive(fab, decisions, registry):
    """Re-derive every decision over the fabric; returns
    [{recorded, replayed}] with None where the policy is
    unknown."""
    from capybase.evidence_replay import resolve_policy_class
    out = []
    for dec in decisions:
        # RR30-34: the RR26-32 normalized lookup, shared with the
        # replay sibling — casing/underscores are spelling, not
        # identity; the exact-only lookup certified baseline_agreed
        # over a SUBSET of the decisions replay re-derives.
        cls = resolve_policy_class(registry, dec.policy_name)
        if cls is None:
            out.append({"decision": dec, "result": None})
            continue
        # RR27-08: RR24-66's law at THIS site too — tuple(k) on a
        # string-form input claim shredded it into CHARACTERS, the
        # policy found zero matching claims, and the replay diverged
        # from the recorded decision for a baseless reason (the
        # counterfactual report then declared itself unusable).
        # Unparseable keys skip: they can match nothing on the fabric.
        # RR31-34: the shared parsing law — an unparseable key makes
        # the decision UNRESOLVED (replay's own break-and-report),
        # never a certification over the surviving subset.
        from capybase.evidence_fabric import parse_claim_keys
        claim_keys, _bad_key = parse_claim_keys(dec)
        if _bad_key is not None:
            out.append({"decision": dec, "result": None})
            continue
        try:
            replayed = cls().decide_keys(fab, claim_keys)
        except Exception:  # noqa: BLE001 — RR30-32: replay's RR19-45
            # law at THIS site ("TOLERANT, ALWAYS … reported
            # (unresolved), never a crash") — a policy EXECUTION error
            # (a legacy journal's obsolete claim schema raising
            # IndexError inside decide_keys) killed the whole
            # attribution run and bypassed the honesty guard by
            # crashing instead of reporting; the decision rides as
            # unresolved (result None), the path the unknown-policy
            # leg already takes.
            out.append({"decision": dec, "result": None})
            continue
        out.append({"decision": dec,
                    "result": (replayed.result,
                               replayed.rule_path)})
    return out


def attribute(path, *, producers: list | None = None) -> dict:
    """The counterfactual attribution report over one session
    journal (see the module docstring). ``producers`` optionally
    restricts the counterfactuals to a named subset."""
    from capybase.evidence_replay import policy_registry

    events, decisions, unreadable_decisions, unreadable_lines = \
        _load(path, count_unreadable=True)
    registry = policy_registry()
    base_fab = Fabric.from_events(events)
    # RR30-33: the fabric's admission set governs the producer scans —
    # a raw-scan record the fabric skipped whole (torn journal, lost
    # claim_created) was counted as the producer's support while base
    # and every counterfactual were IDENTICAL (the skipped record is
    # in neither), reading redundant_support over evidence the
    # evidentiary base never contained.
    admitted = {r.id for r in base_fab.records}
    base = _derive(base_fab, decisions, registry)
    # RR19-70: the honesty guard must not pass VACUOUSLY — a journal
    # whose policies are ALL unknown to the registry (renamed, custom,
    # un-migrated) filtered to an empty generator and all([]) read
    # True, certifying baseline agreement over ZERO re-derived
    # decisions; every producer then reported redundant_support (no
    # flips — None pairs are skipped — and touched > 0), recommending
    # deprecation of evidence that was never actually counterfactually
    # tested.
    evaluable_base = [b for b in base if b["result"] is not None]
    baseline_agreed = (
        bool(evaluable_base) and all(
            b["result"] == (b["decision"].result,
                            b["decision"].rule_path)
            for b in evaluable_base)) if decisions else True
    observed = _producers_of(events, admitted)
    # RR30-33: the NAME census comes from the RAW scan — a producer
    # whose every record the fabric skipped still REPORTS (records: 0,
    # unconsumed), it does not vanish; the counts stay admission-bound.
    raw_names = _producers_of(events)
    names = sorted(raw_names) if producers is None else \
        sorted(p for p in producers if p in raw_names)
    # RR34-12: the unresolved census — decisions whose claim keys did
    # not parse are UNRESOLVED (the shared law's own words: never
    # decide over the surviving subset); the report NAMES them
    # (unique decisions, not per-producer scan invocations)
    # instead of letting the producer scan decide silently.
    unresolved_key_decisions: set[int] = set()

    def _touched(producer: str) -> "list[int]":
        # WHICH decisions' input claims this producer's records attach
        # to (indices into `decisions`) — "support" implies
        # consumption; records no decision reads are unconsumed, not
        # redundant
        producer_records = set()
        for et, payload in events:
            if et != EVENT_EVIDENCE_OBSERVED or not isinstance(
                    payload, dict):
                continue
            rec = payload.get("record") or {}
            rid = str(rec.get("id") or "")
            # RR30-33: only fabric-ADMITTED records attach — the
            # intersection also kills the id-less cross-match (an
            # empty id is never in the admission set).
            if rid not in admitted:
                continue
            if str(rec.get("producer") or "") != producer:
                continue
            producer_records.add(rid)
        touched: "list[int]" = []
        for di, dec in enumerate(decisions):
            # RR24-66: string-form keys ('P|S|O', legacy or
            # cross-fabric) are NOT iterables of parts — tuple(k)
            # shredded them into CHARACTERS and tuple(c) in keys
            # was always False, so every string-keyed decision
            # read unconsumed (false deprecation telemetry). The
            # fabric's tolerant _claim_key parses every spelling;
            # an unparseable key skips (it can match nothing).
            # RR32-29: the shared parse_claim_keys law (RR31-34) —
            # an unparseable key made _derive mark the decision
            # UNRESOLVED while THIS site skipped the key and kept
            # counting, so a decision whose only producer record
            # attached to a bad key lost redundant_support in the
            # producer scan: false deprecation telemetry over a
            # decision the same report marks unresolved.
            from capybase.evidence_fabric import (
                _claim_key, parse_claim_keys)
            pkeys, _unres = parse_claim_keys(dec)
            if _unres is not None:
                # RR34-12: _derive marks this decision UNRESOLVED;
                # the twin one seat over kept only [0] and counted
                # the producer record via the surviving key — false
                # redundant_support over a decision the same report
                # marks unresolved. The decision is skipped WHOLE
                # and counted into the census.
                unresolved_key_decisions.add(id(dec))
                continue
            keys = set(pkeys)
            for et, payload in events:
                if et != EVENT_EVIDENCE_OBSERVED or not isinstance(
                        payload, dict):
                    continue
                rec = payload.get("record") or {}
                if str(rec.get("id") or "") not in producer_records:
                    continue
                # RR27-08: the PAYLOAD side of RR24-66's law — the
                # decision's keys were parsed but the observed
                # event's claims were still tuple(c)'d: a string
                # claim shredded into characters and the membership
                # was ALWAYS False (every string-keyed decision read
                # unconsumed — false deprecation telemetry)
                def _matches(c) -> bool:
                    # a JSON list is a tuple in transit — normalize
                    # before the tolerant parse
                    if isinstance(c, list):
                        c = tuple(c)
                    try:
                        return _claim_key(c) in keys
                    except (ValueError, TypeError):
                        return False
                if any(_matches(c)
                       for c in payload.get("claims") or ()):
                    touched.append(di)
                    break
        return touched

    report = {
        "baseline_agreed": baseline_agreed,
        "decisions": len(decisions),
        # RR38-40's census at this seat: the drops are NAMED — the
        # decisions count is survivors only (the sibling readers carry
        # theirs; a silent undercount certified agreement over a
        # subset).
        "unreadable_decisions": unreadable_decisions,
        # the physical axis of the same census: lines the canonical
        # reader dropped (torn, non-JSON, wrong shapes) never reached
        # the projection above — the count is the reader's own, NAMED
        # here so the report never certifies over an unseen loss.
        "unreadable_lines": unreadable_lines,
        # RR30-33: the skipped count is NAMED, never silently folded
        # into a producer's support.
        "fabric_skipped_records": sum(
            1 for et, p in events
            if et == EVENT_EVIDENCE_OBSERVED and isinstance(p, dict)
            and str((p.get("record") or {}).get("id") or "")
            not in admitted),
        # RR38-103: decisions the base never re-derived (an unknown
        # policy, unparseable keys, a policy execution error) — no
        # counterfactual verdict may rest on them, and the count is
        # NAMED (the unresolved_key_decisions spelling).
        "untested_decisions": sum(1 for b in base
                                  if b["result"] is None),
        "producers": [],
    }
    flips_by_producer: dict[str, set[int]] = {}
    for producer in names:
        filtered = [
            (et, p) for et, p in events
            if not (et == EVENT_EVIDENCE_OBSERVED
                    and isinstance(p, dict)
                    and str((p.get("record") or {})
                            .get("producer") or "")
                    == producer)]
        fab = Fabric.from_events(filtered)
        derived = _derive(fab, decisions, registry)
        flips = []
        for i, (b, d) in enumerate(zip(base, derived)):
            if b["result"] is None or d["result"] is None:
                continue
            recorded = (b["decision"].result,
                        b["decision"].rule_path)
            if b["result"] == recorded and d["result"] != recorded:
                flips.append({
                    "policy": b["decision"].policy_name,
                    "from": b["result"][0],
                    "to": d["result"][0],
                    "rule": d["result"][1]})
                flips_by_producer.setdefault(
                    producer, set()).add(i)
        touched_idx = _touched(producer)
        touched = len(touched_idx)
        # RR38-103: RR19-70's law past its all-unknown corner — a
        # consuming decision computed on neither side reads "no flip"
        # by construction (None pairs are skipped above), so the
        # redundancy verdict demands that EVERY consuming decision was
        # actually re-derived; the untested ones are disclosed.
        untested = sum(1 for i in touched_idx
                       if base[i]["result"] is None
                       or derived[i]["result"] is None)
        report["producers"].append({
            "producer": producer,
            # RR30-33: admission-bound count — 0 for a fabric-skipped
            # producer (the raw count lives in fabric_skipped_records).
            "records": observed.get(producer, 0),
            "decisions_consuming": touched,
            "decisions_changed": len(flips),
            "decisions_untested": untested,
            "flips": flips[:20],
            "redundant_support": (not flips and touched > 0
                                  and baseline_agreed
                                  and untested == 0),
            "unconsumed": touched == 0,
        })
    # uniqueness: a decision is this producer's UNIQUE contribution
    # when no other single producer's removal changes it
    for entry in report["producers"]:
        mine = flips_by_producer.get(entry["producer"], set())
        others = set().union(*[
            s for p, s in flips_by_producer.items()
            if p != entry["producer"]]) if flips_by_producer else set()
        entry["unique_wins"] = len(mine - others)
    # RR34-12: decisions the producer scan skipped WHOLE — their keys
    # did not parse (the shared parse_claim_keys law). The census is
    # read AFTER the producer loop: the dict literal snapshots the
    # counter before _touched has run.
    report["unresolved_key_decisions"] = len(unresolved_key_decisions)
    return report


def render_attribution(report: dict) -> str:
    lines = ["evidence attribution"]
    lines.append(f"  decisions: {report['decisions']}   "
                 f"baseline agreed: "
                 f"{'yes' if report['baseline_agreed'] else 'NO'}")
    if report.get("unreadable_decisions"):
        lines.append(f"  ! {report['unreadable_decisions']} decision "
                     "event(s) unreadable (wrong-shaped) — the "
                     "decisions count is survivors only")
    if report.get("unreadable_lines"):
        lines.append(f"  ! {report['unreadable_lines']} journal "
                     "line(s) unreadable (torn / non-JSON / wrong "
                     "shape) — the canonical reader skipped them")
    # RR30-33: the fabric-skipped count is human-visible too — a
    # torn journal's producers report with zero admitted records.
    if report.get("fabric_skipped_records"):
        lines.append(f"  ! {report['fabric_skipped_records']} evidence "
                     "record(s) skipped by the fabric replay "
                     "(undeclared claims / malformed records) — "
                     "not counted as any producer's support")
    if report.get("untested_decisions"):
        lines.append(f"  ! {report['untested_decisions']} decision(s) "
                     "were never counterfactually re-derived (unknown "
                     "policy / unresolved keys / policy error) — no "
                     "redundancy verdict rests on them")
    if not report["baseline_agreed"]:
        lines.append("  ! the full-fabric replay diverges from the "
                     "recorded decisions —")
        lines.append("    attribution over drift is not meaningful; "
                     "fix the divergence first")
    for e in report["producers"]:
        lines.append(f"  {e['producer']}: {e['records']} record(s)")
        if e["unconsumed"]:
            lines.append("    not consumed by any decision")
            continue
        lines.append(f"    consuming decisions: "
                     f"{e['decisions_consuming']}"
                     f"   changed: {e['decisions_changed']}"
                     f"   unique: {e['unique_wins']}"
                     f"   redundant support: "
                     f"{'yes' if e['redundant_support'] else 'no'}")
        if e.get("decisions_untested"):
            lines.append(f"    untested: {e['decisions_untested']} "
                         "consuming decision(s) — redundancy withheld")
        for f in e["flips"][:8]:
            lines.append(f"      ~ {f['policy']}: {f['from']} -> "
                         f"{f['to']} ({f['rule']})")
    return "\n".join(lines)
