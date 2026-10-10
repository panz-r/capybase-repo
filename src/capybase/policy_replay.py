"""M10-17 (S29-355's registration): OFFLINE POLICY REPLAY over
accumulated sessions — replay the v0 and v1 routing decisions
from historical routing-state events with NO git, NO models,
NO compilers, NO tests (the journals are the only input; the
policy functions are pure). ``capybase policy-replay <paths>``
compares a policy TWEAK across the whole history in seconds
instead of repository reruns — the registration's
complete-when.

WHAT REPLAY MEANS, HONESTLY, PER POLICY:
- v0 is FROZEN rules over the unit's conflict sides — text the
  journal never carried — so v0's replay IS its recorded
  ``routing_shadow`` decision at each selection point (the
  event journaled the choice and the reason; the rules have no
  tweak dimension to recompute). The v0 fold reports the
  recorded agreement and the disagreement pairs.
- v1 is a SNAPSHOT ranking — and both knobs are replayable:
  the snapshot itself and rank's ``cost_weight`` (0.0 in the
  runtime shadow BY DOCTRINE — S29-367b recorded that this
  replay is where a cost preference honestly enters). The
  replay recomputes ``policy_v1.rank`` over each event's
  journaled eligible set: the tweak's choice beside what
  actually ran and beside what the runtime shadow recorded.

THE DISAGREEMENT ROWS carry the registration's fields
verbatim: each policy's choice, whether the alternative's
outcome is KNOWN — ``actual`` (a mechanism_attempt exists
whose fingerprint is recomputable from the event's state_key +
the alternative: the alternative really ran against this very
state) or ``shadow`` (M10-13's counterfactual rows for the
same state) or unknown (named, never guessed) — and the
ESTIMATED COST DIFFERENCE from the snapshot's own cost model
(per-mechanism median wall; None when either side is
unmeasured — never a guess).

THE HINDSIGHT NOTE (named, not hidden): a snapshot trained
from the same roots being replayed answers "what would the
CURRENT policy choose at these historical points" — evaluation
data for comparing tweaks, not a causal counterfactual. The
outcome-known columns are the evidence; the replay never
claims the alternative WOULD have solved the unit.

THE DOCTRINE (M10-9/17's crosswalk): the offline-journal-mining
CLI shape — tolerant readers (garbled lines counted and named,
never a crash), event dedup on (session_id, seq) — the
journal-copies law; ingest the same set twice, get the same
report — and a canonical, byte-identical rendering.
"""

from __future__ import annotations

import json
from pathlib import Path

#: the journal events the fold consumes (the routing-state
#: events the runtime already emits at every selection point)
V0_EVENT = "routing_shadow"
V1_EVENT = "routing_v1_shadow"
ATTEMPT_EVENT = "mechanism_attempt"
COUNTERFACTUAL_EVENT = "counterfactual_shadow"

#: the outcome-known vocabulary (the registration's "actual
#: or shadow"; unknown is None — absent, never a filler)
KNOWN_ACTUAL = "actual"
KNOWN_SHADOW = "shadow"


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _validate_snapshot(snapshot) -> None:
    """The provided snapshot is a CALLER ARGUMENT (P73:
    construction validates) — a wrong shape refuses loudly
    here, not as a TypeError deep inside rank. The check is
    deliberately lighter than the runtime's load law (the
    replay has no blanket except for a bad number to vanish
    into — it would crash visibly, which is correct for an
    offline tool)."""
    if not isinstance(snapshot, dict):
        raise ValueError(
            "the replay snapshot must be a JSON object, got "
            f"{type(snapshot).__name__}")
    mech = snapshot.get("mechanisms")
    glob = snapshot.get("global")
    if not isinstance(mech, dict) or not isinstance(glob, dict):
        raise ValueError(
            "the replay snapshot must carry 'mechanisms' and "
            "'global' objects")
    for name, entry in mech.items():
        if not isinstance(entry, dict):
            raise ValueError(
                f"snapshot mechanism {name!r} must be an object")


def _validate_cost_weight(cost_weight) -> float:
    """A cost preference, not a cost INVERSION: the weight is
    a real number >= 0.0 (bool refused — it is an int
    subclass)."""
    if not _is_num(cost_weight) or cost_weight < 0:
        raise ValueError(
            "cost_weight must be a real number >= 0.0, got "
            f"{cost_weight!r}")
    return float(cost_weight)


def _scan_events(roots) -> "tuple[list, int]":
    """Tolerant scan (the routing_dataset pattern): each root
    is a journal file or a directory searched recursively;
    events dedup on (session_id, seq) — the journal-copies
    law; garbled lines are counted, never fatal."""
    events: list = []
    unreadable = 0
    seen_dirs: set = set()
    seen_keys: set = set()
    for root in roots:
        root = Path(root)
        if (root / "journal.jsonl").is_file():
            candidates = [root / "journal.jsonl"]
        elif root.is_file() and root.name == "journal.jsonl":
            candidates = [root]
        else:
            candidates = sorted(
                root.glob("**/journal.jsonl"),
                key=lambda p: p.stat().st_mtime, reverse=True)
        for journal in candidates:
            if not journal.is_file():
                continue
            session_dir = journal.parent
            if session_dir in seen_dirs:
                continue
            seen_dirs.add(session_dir)
            for line in journal.read_text(
                    encoding="utf-8",
                    errors="replace").splitlines():
                try:
                    ev = json.loads(line)
                    if isinstance(ev, dict):
                        key = (str(ev.get("session_id") or ""),
                               ev.get("seq"))
                        if key not in seen_keys:
                            seen_keys.add(key)
                            events.append(ev)
                        continue
                except json.JSONDecodeError:
                    pass
                unreadable += 1
    return events, unreadable


def replay_policy(roots, *, snapshot=None,
                  cost_weight: float = 0.0) -> dict:
    """The replay fold. ``snapshot=None`` trains v1 from the
    same roots (``policy_v1.train_snapshot``); a provided
    snapshot is validated and used verbatim. Returns the
    report dict (canonical render via ``render_report``)."""
    from capybase.mechanism_attempt import attempt_fingerprint
    from capybase.policy_v1 import rank, train_snapshot

    cost_weight = _validate_cost_weight(cost_weight)
    events, unreadable = _scan_events(roots)

    trained_audit: "dict | None" = None
    if snapshot is None:
        snapshot, trained_audit = train_snapshot(list(roots))
        snapshot_source = "trained"
    else:
        _validate_snapshot(snapshot)
        snapshot_source = "provided"

    v0_rows: list = []
    v1_rows: list = []
    attempts: dict = {}          # (session, fingerprint) -> row
    counterfactual: dict = {}    # (session, state_key) -> rows
    session_ids: set = set()
    for ev in events:
        et = ev.get("event_type", "")
        if et not in (V0_EVENT, V1_EVENT, ATTEMPT_EVENT,
                      COUNTERFACTUAL_EVENT):
            continue
        p = ev.get("payload")
        if not isinstance(p, dict):
            unreadable += 1
            continue
        sid = str(ev.get("session_id") or "")
        session_ids.add(sid)
        if et == V0_EVENT:
            v0_rows.append({
                "session_id": sid, "seq": ev.get("seq"),
                "state_key": str(p.get("state_key") or ""),
                "legacy_choice": str(p.get("legacy_choice")
                                     or ""),
                "v0_choice": p.get("v0_choice"),
                "agree": bool(p.get("agree")),
            })
        elif et == V1_EVENT:
            eligible = p.get("eligible")
            v1_rows.append({
                "session_id": sid, "seq": ev.get("seq"),
                "state_key": str(p.get("state_key") or ""),
                "running_choice": str(p.get("running_choice")
                                      or ""),
                "recorded_v1_choice": p.get("v1_choice"),
                "recorded_agree": bool(p.get("agree")),
                "eligible": ([str(m) for m in eligible]
                             if isinstance(eligible, list)
                             else []),
            })
        elif et == ATTEMPT_EVENT:
            key = (sid, str(p.get("fingerprint") or ""))
            # first wins — deterministic under the seq order;
            # the once-per-state law makes a true duplicate
            # unreachable, this only names the tie rule
            attempts.setdefault(key, {
                "mechanism": str(p.get("mechanism") or ""),
                "outcome": str(p.get("outcome") or ""),
                "wall_ms": p.get("wall_ms")})
        else:
            alts = p.get("alternatives")
            rows = [{"mechanism": str(a.get("mechanism") or ""),
                     "proposal_outcome": str(
                         a.get("proposal_outcome") or "")}
                    for a in alts if isinstance(a, dict)] \
                if isinstance(alts, list) else []
            key = (sid, str(p.get("state_key") or ""))
            # LAST event wins per (session, state, mechanism)
            # — the S29-368b supersede doctrine: a repair
            # re-acceptance supersedes the earlier text
            merged = counterfactual.setdefault(key, {})
            for row in rows:
                merged[row["mechanism"]] = \
                    row["proposal_outcome"]

    # v0's fold: the recorded decisions, counted and paired
    v0_rows.sort(key=lambda r: (r["session_id"],
                                r["seq"] or 0))
    pairs: dict = {}
    for r in v0_rows:
        key = (r["legacy_choice"], str(r["v0_choice"]))
        pairs[key] = pairs.get(key, 0) + 1
    v0_agree = sum(1 for r in v0_rows if r["agree"])

    # v1's fold: recompute the ranking under the tweak
    v1_rows.sort(key=lambda r: (r["session_id"],
                                r["seq"] or 0))
    v0_by_join: dict = {}
    for r in v0_rows:
        v0_by_join.setdefault(
            (r["session_id"], r["state_key"],
             r["legacy_choice"]), r["v0_choice"])

    def _median(mech: "str | None"):
        if not mech:
            return None
        e = snapshot.get("mechanisms", {}).get(mech)
        if not isinstance(e, dict):
            return None
        v = e.get("median_wall_ms")
        return v if _is_num(v) else None

    disagreements: list = []
    replay_agree = 0
    no_choice = 0
    matches_recorded = 0
    for r in v1_rows:
        order = rank(list(r["eligible"]), snapshot,
                     cost_weight=cost_weight) \
            if r["eligible"] else []
        replay_choice = order[0] if order else None
        if replay_choice is None:
            no_choice += 1
        elif replay_choice == r["running_choice"]:
            replay_agree += 1
        if replay_choice is not None \
                and replay_choice == r["recorded_v1_choice"]:
            matches_recorded += 1
        if replay_choice is None \
                or replay_choice == r["running_choice"]:
            continue
        # the registration's disagreement row: each policy's
        # choice, the alternative's outcome (known or not),
        # the estimated cost difference
        alt = replay_choice
        fp = attempt_fingerprint(r["state_key"], alt)
        attempt = attempts.get((r["session_id"], fp))
        cf = counterfactual.get((r["session_id"],
                                 r["state_key"]), {})
        shadow_outcome = cf.get(alt)
        if attempt is not None:
            known, actual_outcome = KNOWN_ACTUAL, \
                attempt["outcome"]
            shadow = None
        elif shadow_outcome is not None:
            known, actual_outcome = KNOWN_SHADOW, None
            shadow = shadow_outcome
        else:
            known = actual_outcome = shadow = None
        med_alt = _median(alt)
        med_run = _median(r["running_choice"])
        cost_delta = (round(med_alt - med_run, 3)
                      if med_alt is not None
                      and med_run is not None else None)
        disagreements.append({
            "session_id": r["session_id"],
            "seq": r["seq"],
            "state_key": r["state_key"],
            "running_choice": r["running_choice"],
            "replay_v1_choice": alt,
            "recorded_v1_choice": r["recorded_v1_choice"],
            "v0_choice": v0_by_join.get(
                (r["session_id"], r["state_key"],
                 r["running_choice"])),
            "outcome_known": known,
            "actual_outcome": actual_outcome,
            "shadow_outcome": shadow,
            "cost_delta_median_ms": cost_delta,
        })

    known_actual = sum(1 for d in disagreements
                       if d["outcome_known"] == KNOWN_ACTUAL)
    known_shadow = sum(1 for d in disagreements
                       if d["outcome_known"] == KNOWN_SHADOW)
    report = {
        "v0": {
            "selection_points": len(v0_rows),
            "agree": v0_agree,
            "disagree": len(v0_rows) - v0_agree,
            "pairs": [{"legacy_choice": lc, "v0_choice": vc,
                       "count": pairs[(lc, vc)]}
                      for lc, vc in sorted(pairs)],
        },
        "v1": {
            "selection_points": len(v1_rows),
            "replay_agree": replay_agree,
            "replay_disagree": len(disagreements),
            "no_choice": no_choice,
            "recorded_agree": sum(1 for r in v1_rows
                                  if r["recorded_agree"]),
            "matches_recorded": matches_recorded,
            "cost_weight": cost_weight,
            "snapshot_source": snapshot_source,
        },
        "disagreements": disagreements,
        "outcome_known": {
            "actual": known_actual,
            "shadow": known_shadow,
            "unknown": len(disagreements)
                       - known_actual - known_shadow,
        },
        "sessions": len(session_ids),
        "unreadable": unreadable,
    }
    if trained_audit is not None:
        report["trained_snapshot"] = {
            "rows": trained_audit["rows"],
            "labeled": trained_audit["labeled"],
            "sessions": trained_audit["sessions"],
            "dataset_unreadable":
                trained_audit["dataset_unreadable"],
            "labels_unreadable":
                trained_audit["labels_unreadable"],
        }
    return report


def render_report(report: dict) -> str:
    """The canonical serialization — byte-identical on rerun
    by construction (sorted keys, compact separators)."""
    return json.dumps(report, sort_keys=True,
                      separators=(",", ":")) + "\n"
