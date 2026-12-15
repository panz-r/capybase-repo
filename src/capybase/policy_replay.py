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
import math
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


def _is_finite_num(v) -> bool:
    """A REAL finite number (the S29-370b law: NaN makes every
    comparison a lie and json.dumps emits it as a bare token —
    invalid strict JSON; bool is an int subclass and is
    refused)."""
    return (isinstance(v, (int, float))
            and not isinstance(v, bool)
            and math.isfinite(v))


#: rank() indexes solve_rate/p90_wall_ms directly (its global
#: fallback reads the same two) — REQUIRED, finite; the cost
#: model's median is validated where present
_SNAPSHOT_REQUIRED_NUM_FIELDS = ("solve_rate", "p90_wall_ms")
_SNAPSHOT_OPTIONAL_NUM_FIELDS = ("median_wall_ms",)


def _validate_snapshot(snapshot) -> None:
    """The provided snapshot is a CALLER ARGUMENT (P73:
    construction validates) — a wrong shape refuses loudly
    here, never as garbage inside rank. The review's lesson:
    a NaN entry does NOT crash rank — it LIES (every
    comparison False, the ordering degrades, the replay can
    silently flip its answer), so type-checking alone is not
    strictness; every numeric field the fold or rank reads
    must be FINITE."""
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

    def _check(entry, label):
        if not isinstance(entry, dict):
            raise ValueError(
                f"snapshot {label} must be an object")
        for field in (_SNAPSHOT_REQUIRED_NUM_FIELDS
                      + _SNAPSHOT_OPTIONAL_NUM_FIELDS):
            if field not in entry:
                if field in _SNAPSHOT_REQUIRED_NUM_FIELDS:
                    raise ValueError(
                        f"snapshot {label} requires {field} "
                        f"(rank reads it)")
                continue
            if not _is_finite_num(entry[field]):
                raise ValueError(
                    f"snapshot {label} {field} must be a real "
                    f"finite number, got {entry[field]!r}")

    for name, entry in mech.items():
        _check(entry, f"mechanism {name!r}")
        # RR24-78: the CONTEXT tier's entries are numeric fields the
        # context-aware rank reads — a NaN context solve_rate does
        # not crash rank, it LIES (the module's own lesson); the
        # validation stops at the mechanism level today.
        ctxs = entry.get("contexts")
        if isinstance(ctxs, dict):
            for cname, centry in ctxs.items():
                if not isinstance(centry, dict):
                    raise ValueError(
                        f"snapshot mechanism {name!r} context "
                        f"{cname!r} must be an object")
                # the context tier carries solve_rate (+ counts);
                # rank reads ONLY the rate from it — validate that
                # one field finitely (the module's NaN lesson).
                sr = centry.get("solve_rate")
                if not _is_finite_num(sr):
                    raise ValueError(
                        f"snapshot mechanism {name!r} context "
                        f"{cname!r} solve_rate must be a real "
                        f"finite number, got {sr!r}")
    _check(glob, "global")



def _validate_cost_weight(cost_weight) -> float:
    """A cost preference, not a cost INVERSION or a lie: the
    weight is a real FINITE number >= 0.0 (bool refused — it
    is an int subclass; NaN/inf refused — NaN degrades every
    comparison and inf degenerates the ranking to cost-only,
    both probed live in the review)."""
    if not _is_finite_num(cost_weight) or cost_weight < 0:
        raise ValueError(
            "cost_weight must be a real finite number >= 0.0, "
            f"got {cost_weight!r}")
    return float(cost_weight)


def _scan_events(roots) -> "tuple[list, int]":
    """Tolerant scan (the routing_dataset pattern): each root
    is a journal file or a directory searched recursively;
    events dedup on (session_id, seq) — the journal-copies
    law; garbled lines are counted, never fatal.

    RR37-27 (RF-742): a PROJECTION of the canonical iterator, never
    a second parser — the local loop's tolerance set had drifted
    from what every evidence consumer sees over the same file. An
    event without an INT seq is unkeyable: counted unreadable,
    never silently deduped away (S29-367b)."""
    from capybase.journal import iter_journal_events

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
            from capybase.routing_dataset import safe_mtime
            candidates = sorted(
                root.glob("**/journal.jsonl"),
                key=safe_mtime, reverse=True)
        for journal in candidates:
            if not journal.is_file():
                continue
            try:
                # RR17-28's law, as the cost fold keys it: the
                # RESOLVED directory — a session reached through
                # a symlink alias or a '..'-spelled root is ONE
                # journal to this scan, not one per spelling
                session_dir = journal.parent.resolve()
            except OSError:
                continue
            if session_dir in seen_dirs:
                continue
            seen_dirs.add(session_dir)
            # RR23-14: refused/vanished reads count unreadable,
            # never crash the replay's scan.
            from capybase.routing_dataset import read_journal_text
            if read_journal_text(journal) is None:
                unreadable += 1
                continue
            # RR37-24 rides along: the canonical reader's PHYSICAL
            # line axis (a U+2028 in a payload tore events apart
            # under the local splitlines())
            rows, bad = iter_journal_events(
                journal, with_seq=True, count_unreadable=True)
            unreadable += bad
            for sid, seq, etype, payload, raw in rows:
                if seq is None:
                    # THE SEQ GATE (the review's probe: a seq-less
                    # event keyed (sid, None) and every later one
                    # silently VANISHED — the S29-367b shape, an
                    # event class disappearing while the reader
                    # said nothing). A row that cannot be keyed
                    # cannot be lawfully deduped: name it, skip it
                    unreadable += 1
                    continue
                if not sid:
                    # an envelope without a session id (a hand-written
                    # harness journal — the product's own emit stamps
                    # it) is identified by its journal's RESOLVED
                    # directory, as the cost fold keys it: one journal
                    # is one session. Keyed on the empty id every such
                    # journal was the same session — the later ones'
                    # events deduped away against the first's sequence
                    # numbers, and the fold counted the many as one.
                    sid = str(session_dir)
                    raw = {**raw, "session_id": sid}
                key = (sid, seq)
                if key not in seen_keys:
                    seen_keys.add(key)
                    # the RAW dict (envelope fields included — the fold
                    # reads path/step_index): the canonical reader's
                    # own projection, nothing rebuilt beyond the
                    # identity an id-less envelope takes just above
                    events.append(raw)
    return events, unreadable


def replay_policy(roots, *, snapshot=None,
                  cost_weight: float = 0.0) -> dict:
    """The replay fold. ``snapshot=None`` trains v1 from the
    same roots (``policy_v1.train_snapshot``); a provided
    snapshot is validated and used verbatim. Returns the
    report dict (canonical render via ``render_report``)."""
    from capybase.mechanism_attempt import attempt_fingerprint
    from capybase.policy_v1 import _context_bucket, rank, train_snapshot

    cost_weight = _validate_cost_weight(cost_weight)
    events, unreadable = _scan_events(roots)

    trained_audit: "dict | None" = None
    trained_nonfinite_costs = 0
    if snapshot is None:
        snapshot, trained_audit = train_snapshot(list(roots))
        snapshot_source = "trained"
        # journals are UNTRUSTED: a tampered wall_ms (json
        # accepts NaN literals) rides routing_dataset's float
        # walls into learn()'s medians. A cost preference
        # cannot honestly rank on a non-finite cost — refuse
        # it; at weight 0 the rates (int counts by
        # construction) stay honest and the count is NAMED in
        # the report. RECORDED RESIDUAL: at weight 0 a
        # non-finite p90 still poisons rank's TIE-BREAK on
        # exactly-equal rates (the comparator's nan
        # comparisons are False) — the primary key is honest;
        # the tie-break arbitrariness is the named price of
        # not reimplementing train_snapshot (one source of
        # truth).
        # RR34-37 (the residual CLOSED at the source): learn() drops
        # non-finite-wall rows before the fold, so the snapshot can
        # no longer be born poisoned — the count is the PRODUCER'S
        # audit number (the excluded rows), still named here for the
        # report; the trained-side REFUSAL arm is retired (the
        # snapshot ranking on is clean by construction — the
        # mitigation the producer's fix supersedes).
        trained_nonfinite_costs = trained_audit.get(
            "trained_nonfinite_costs", 0)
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
            # RR38-90: the agreement IS this row's fact, on a channel
            # this function declares untrusted — bool() read the
            # string "false" as agreement (the numeric walls refuse
            # bools BY NAME; this seat trusted truthiness). A
            # non-boolean agreement is unreadable, never a guess in
            # either direction.
            if not isinstance(p.get("agree"), bool):
                unreadable += 1
                continue
            v0_rows.append({
                "session_id": sid, "seq": ev.get("seq"),
                "state_key": str(p.get("state_key") or ""),
                "legacy_choice": str(p.get("legacy_choice")
                                     or ""),
                "v0_choice": p.get("v0_choice"),
                "agree": p["agree"],
            })
        elif et == V1_EVENT:
            eligible = p.get("eligible")
            v1_rows.append({
                "session_id": sid, "seq": ev.get("seq"),
                "state_key": str(p.get("state_key") or ""),
                "running_choice": str(p.get("running_choice")
                                      or ""),
                "recorded_v1_choice": p.get("v1_choice"),
                # RR38-90: the row's replay content stands on its own;
                # only a real True is recorded agreement
                "recorded_agree": p.get("agree") is True,
                "eligible": ([str(m) for m in eligible]
                             if isinstance(eligible, list)
                             else []),
                # RR24-78: the shadow event journals the unit's PATH
                # at the event level — the replay re-derives the SAME
                # context bucket the online rank used (context-blind
                # ranking diverged from the recorded v1_choice on
                # every context-differentiated snapshot).
                "context": _context_bucket(
                    {"path": ev.get("path") or p.get("path") or ""}),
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
        # RR20-55: the join is (session, state) — the v0 event's
        # legacy_choice and the v1 event's running_choice NAME THE
        # SAME FACT (what the seam ran for that state); keying the
        # map by one and looking up by the other made every row
        # where the names differ read v0_choice=None — exactly the
        # disagreement rows this table exists to explain.
        v0_by_join.setdefault(
            (r["session_id"], r["state_key"]), r["v0_choice"])

    def _median(mech: "str | None"):
        if not mech:
            return None
        e = snapshot.get("mechanisms", {}).get(mech)
        if not isinstance(e, dict):
            return None
        v = e.get("median_wall_ms")
        return v if _is_finite_num(v) else None

    disagreements: list = []
    replay_agree = 0
    no_choice = 0
    matches_recorded = 0
    for r in v1_rows:
        order = rank(list(r["eligible"]), snapshot,
                     context=r.get("context") or None,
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
                (r["session_id"], r["state_key"])),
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
            "nonfinite_costs": trained_nonfinite_costs,
        }
    return report


def render_report(report: dict) -> str:
    """The canonical serialization — byte-identical on rerun
    by construction (sorted keys, compact separators).
    allow_nan=False is the VERIFIER half of the house law: a
    NaN/inf that ever slipped past construction's validation
    REFUSES here rather than serializing as a bare NaN/
    Infinity token — invalid strict JSON (the review's probe
    caught exactly that rendering)."""
    return json.dumps(report, sort_keys=True,
                      separators=(",", ":"),
                      allow_nan=False) + "\n"
