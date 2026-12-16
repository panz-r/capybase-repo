"""S29-383 (the pre-harvest feedback round): THE RESOLUTION-
UNIVERSE PARTITION + THE HARVEST METRICS — the reporting fold
that keeps the final evaluation honest about WHERE cases
resolve. Roughly half the trial cases resolved BEFORE the
adaptive cascade (the patch-map transport, the planner, the
whole-file portfolio) — publishing "the router covered X% of
cases" without a denominator definition would make IMPROVED
pre-cascade machinery look like router regression.

THE PARTITION (never one exclusive label — a case can
traverse more than one stage; report both):
- entry_universe: where the case's resolution STARTED —
  "pre_cascade" when a rescue/whole-file accept resolved it
  with ZERO cascade attempts, "cascade" when the router
  entered (any mechanism_attempt);
- universes_participated: the SET of stages whose machinery
  ran — pre_cascade (a patch_map_rescued / replay_plan_
  rescued / true-side-portfolio accept), cascade (attempts),
  post_candidate (a candidate was created and REJECTED — the
  repair loop; CEGIS signatures; the honest repair signals).

THE METRICS (the feedback's two asks):
- waste_ratio: wasted_cost (NO_EFFECT + REDUNDANT attempts)
  over total_mechanism_cost — adaptive routing's first job is
  SAME correctness with LESS useless work; the components
  ride the report so the denominator is visible (UNKNOWN
  attempts count in the total, conservatively in neither
  bucket);
- shadow_data_quality: the counterfactual outcome
  distribution + coverage — the SA22 rate 0.0 is the
  SILENT-WRONG-MERGE rate (the semantic gate would have
  rejected nothing — enforcement unearned; it is NOT the
  shadow's usefulness); the cf distribution is the separate
  data-quality view (declines teach nothing — the harvest
  wants shadow rows where a different result is PLAUSIBLE),
  and authoritative_effect is 0 BY CONSTRUCTION (the shadow
  never acts; the tree-parity pins) — reported, never
  assumed nonzero.

THE DOCTRINE: the offline-journal-mining fold — tolerant
readers, event dedup on the layered identity (a real int
seq, else step_index, else the scan's counter), canonical
byte-identical render.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

# RR23-14: the journal-scan volatility guards live in ONE place
# (routing_dataset, the lowest fold module) — a second copy in
# each scanner would drift. (read_journal_text left the scan when
# RR38-08 moved it onto iter_journal_events; safe_mtime still keys
# the candidate ordering.)
from capybase.routing_dataset import (
    safe_mtime as _safe_mtime,
)
# the phase constant is routing_features' — declared once and named so
# an offline learner cannot mis-pair; not a re-spelling beside the
# harvest universe vocabulary
from capybase.routing_features import POST_CANDIDATE

#: the universe vocabulary
PRE_CASCADE = "pre_cascade"
CASCADE = "cascade"

#: the early-resolution signals (rescues + the whole-file
#: portfolio accept — a rescue SHADOW alone is a look, not a
#: resolution)
_RESCUE_EVENTS = frozenset({
    "patch_map_rescued", "replay_plan_rescued",
    "true_side_portfolio",
})
#: the repair-loop signals (a candidate EXISTED and the flow
#: repaired past it)
_REPAIR_EVENTS = frozenset({
    "candidate_rejected", "cegis_family_signature",
})

#: the counterfactual outcome vocabulary (M10-13) mapped to
#: the feedback's counters (would_have_solved IS the shadow's
#: SOLVED; the proposers are pure — PROGRESS is not in their
#: vocabulary, the counter stays 0 by honesty, not omission)
_CF_COUNTERS = {
    "would_have_solved": "shadow_solved",
    "differs": "shadow_differs",
    "no_change": "shadow_no_change",
    "declined": "shadow_declined",
}


def _scan_events(roots) -> "tuple[list, int]":
    """The tolerant scan, PROJECTED from the canonical reader (EF-M's
    one-iterator law, RF-748's retirement list): roots are journal
    files or directories; events dedup on the layered identity (a
    real int seq, else step_index, else the scan's own counter) —
    the journal-copies law; garbled lines counted by the iterator's
    own unreadable counter, never fatal.

    RR38-08: the hand parser split on splitlines' EXTENDED axis —
    the canonical writer (pydantic's model_dump_json) emits U+2028/
    U+2028-class separators RAW inside payload strings, the line tore
    into unparseable fragments, and the event VANISHED from the
    honest-partition report while inflating unreadable. The iterator
    reads the physical "\\n" axis and its tolerance covers the
    wrong-shape classes the hand parser crashed or diverged on (the
    RR37-27 drift: a dict event without a strict int seq is ADMITTED
    here with seq None — the evidence layer's own semantics — where
    the hand parser dropped it as unreadable)."""
    from capybase.journal import iter_journal_events
    events: list = []
    unreadable = 0
    seen_dirs: set = set()
    seen_keys: set = set()
    # RR23-34's unkeyable-row counter, bound ONCE for the scan as
    # the routing fold binds its own — reset per journal, two
    # same-named session directories under different roots keyed
    # the second journal's first anon event to the first's and the
    # journal-copies dedup ate it
    _anon = 0
    for root in roots:
        root = Path(root)
        if (root / "journal.jsonl").is_file():
            candidates = [root / "journal.jsonl"]
        elif root.is_file() and root.name == "journal.jsonl":
            candidates = [root]
        else:
            candidates = sorted(
                root.glob("**/journal.jsonl"),
                key=_safe_mtime, reverse=True)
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
            # RR23-14: a journal the OS takes away or REFUSES between
            # the is_file() check and the read counts unreadable (the
            # module's own doctrine), never a crash of the whole
            # harvest. The iterator's OSError shape is a silent
            # ([], 0), so the refusal is detected by a guarded probe
            # read (offline fold; the double read is the census's
            # price for naming what it could not consume).
            try:
                journal.read_text(encoding="utf-8",
                                  errors="replace")
            except OSError:
                unreadable += 1
                continue
            rows, _unr = iter_journal_events(
                journal, with_seq=True, count_unreadable=True)
            unreadable += _unr
            # the routing-dataset fold's fallback: the canonical
            # reader answers "" for an event with no session_id, and
            # the id-less rows of every journal then shared one
            # dedup-key head and one session bucket — the second
            # journal's first anon/seq-less event read as a COPY of
            # the first and vanished. The journal's RESOLVED directory
            # stands in — as the cost and policy folds key it, so two
            # same-named session directories under different roots are
            # two sessions here too — stamped on the event so the
            # per-session grouping in the fold reads the same identity.
            fallback_sid = str(session_dir)
            for sid, seq, _etype, _payload, raw in rows:
                sid = sid or fallback_sid
                if not str(raw.get("session_id") or ""):
                    raw["session_id"] = fallback_sid
                # routing_dataset's LAYERED key (the RR23-34 law): a
                # real int seq is the identity; else step_index (both
                # copies of a journal share it, so the copies-dedup
                # survives); else the scan's own counter (one per
                # scan, not per journal). Keying seq-less
                # rows as (sid, None) collapsed every later one into the
                # first and it silently VANISHED (probe: 2 seq-less
                # attempts + 2 bystanders -> 1 event admitted,
                # mechanism_attempts 0 — the version-skew class the same
                # round's RR38-09 calls in-threat-model).
                if isinstance(seq, int) and not isinstance(seq, bool):
                    key = (sid, seq)
                else:
                    step = raw.get("step_index")
                    if isinstance(step, int) \
                            and not isinstance(step, bool):
                        key = (sid, "step", step)
                    else:
                        key = (sid, "anon", _anon)
                        _anon += 1
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                events.append(raw)
    return events, unreadable


def classify_session(events: list) -> dict:
    """One session's universe shape: entry_universe (where
    resolution STARTED) + universes_participated (the SET —
    non-exclusive by design)."""
    kinds = {e.get("event_type", "") for e in events}
    has_cascade = "mechanism_attempt" in kinds
    has_rescue = bool(kinds & _RESCUE_EVENTS)
    has_repair = bool(kinds & _REPAIR_EVENTS)
    participated = []
    if has_rescue:
        participated.append(PRE_CASCADE)
    if has_cascade:
        participated.append(CASCADE)
    if has_repair:
        participated.append(POST_CANDIDATE)
    if has_rescue and not has_cascade:
        entry = PRE_CASCADE
    else:
        entry = CASCADE if has_cascade else (
            POST_CANDIDATE if has_repair else "none")
    return {"entry_universe": entry,
            "universes_participated": participated}


def fold_harvest_report(roots) -> dict:
    """The harvest report fold: the partition, the per-universe
    blocks, the waste ratio (over the contribution labels),
    and the shadow data-quality counters."""
    from capybase.contribution_labels import (
        MARGINAL, NO_EFFECT, REDUNDANT, UNIQUE, fold_contributions)
    from capybase.policy_v1 import merge_labeled
    from capybase.routing_dataset import fold_routing_dataset

    # RR17-06: materialize ONCE — _scan_events drains an iterator
    # input on the first pass and the two later list(roots) folds
    # read an exhausted generator (empty dataset, empty labels, the
    # waste ratio silently None) — the RR16-62 census class, next
    # site.
    roots = list(roots)
    events, unreadable = _scan_events(roots)

    # per-session grouping (one journal per session by the
    # dedup law; group by session_id — the scan stamped the
    # journal's directory name onto every id-less event, so the
    # fallback identity reads here too)
    sessions: dict = {}
    for ev in events:
        sid = str(ev.get("session_id") or "")
        sessions.setdefault(sid, []).append(ev)

    shape = {sid: classify_session(evs)
             for sid, evs in sessions.items()}

    def _count(pred):
        return sum(1 for s in shape.values() if pred(s))

    entry_pre = _count(lambda s: s["entry_universe"]
                       == PRE_CASCADE)
    entry_cascade = _count(lambda s: s["entry_universe"]
                           == CASCADE)

    # the waste ratio over the LABELED attempts (rows joined
    # with their contribution labels; wall_ms the cost unit)
    ds = fold_routing_dataset(list(roots))
    labels = fold_contributions(list(roots))
    merged = merge_labeled(ds["rows"], labels["rows"])
    wasted = useful = unknown = total = 0
    for row in merged:
        wall = row.get("wall_ms")
        if not isinstance(wall, (int, float)) \
                or isinstance(wall, bool):
            continue
        # RR23-15: NaN and ±inf walls PASS isinstance — a json
        # NaN literal (or 1e400, which json parses straight to
        # inf) rode into the sums unfiltered, poisoned total
        # (bool(nan) is True, so even the ratio branch fired:
        # nan/nan) and render_report's allow_nan=False contract
        # crashed the whole CLI on one bad telemetry row. A
        # negative wall is equally dishonest telemetry — both
        # refuse the row (the fold is tolerant: skip, count
        # nothing, never inherit the garbage).
        if not math.isfinite(wall) or wall < 0:
            continue
        wall = float(wall)
        # the accumulation guard: individually-FINITE absurd walls
        # (two ~1.8e308) can still overflow a SUM to inf — and the
        # report carries the sums themselves, so a ratio-only
        # sanitize would not save the render. A row whose addition
        # would break the sums' finiteness refuses itself; after
        # the loop all four sums are finite by induction (each
        # bucket is a subset of total's additions), making the
        # no-NaN render a theorem rather than a hope.
        if not math.isfinite(total + wall):
            continue
        total += wall
        c = row.get("contribution")
        if c in (NO_EFFECT, REDUNDANT):
            wasted += wall
        elif c in (UNIQUE, MARGINAL):
            useful += wall
        else:
            unknown += wall
    waste_ratio = (wasted / total) if total else None

    # the shadow data-quality counters + the SA22 rate's
    # interpretation, stated where the report reader needs it
    shadow = {"shadow_rows": 0, "shadow_solved": 0,
              "shadow_differs": 0, "shadow_no_change": 0,
              "shadow_declined": 0,
              "not_shadowed_declines": 0,
              # BY CONSTRUCTION (the shadow never acts; the
              # tree-parity pins) — reported, never assumed
              "authoritative_effect": 0}
    cascade_metrics = {"selection_points": 0,
                       "v1_selection_points": 0,
                       "v1_disagreements": 0,
                       "mechanism_attempts": 0}
    cost_totals = {"cost_recorded_events": 0}
    pre_cascade_provenance: dict = {}
    for ev in events:
        et = ev.get("event_type", "")
        p = ev.get("payload") or {}
        if et == "routing_shadow":
            cascade_metrics["selection_points"] += 1
        elif et == "routing_v1_shadow":
            cascade_metrics["v1_selection_points"] += 1
            if not p.get("agree"):
                cascade_metrics["v1_disagreements"] += 1
        elif et == "mechanism_attempt":
            cascade_metrics["mechanism_attempts"] += 1
        elif et == "counterfactual_shadow":
            for row in p.get("alternatives") or []:
                if isinstance(row, dict):
                    shadow["shadow_rows"] += 1
                    oc = row.get("proposal_outcome")
                    for vocab, counter in _CF_COUNTERS.items():
                        if oc == vocab:
                            shadow[counter] += 1
            for row in p.get("not_shadowed") or []:
                if isinstance(row, dict):
                    shadow["not_shadowed_declines"] += 1
        elif et == "cost_recorded":
            cost_totals["cost_recorded_events"] += 1
        elif et in _RESCUE_EVENTS:
            pre_cascade_provenance[et] = \
                pre_cascade_provenance.get(et, 0) + 1

    report = {
        "sessions": len(sessions),
        "resolution_universe": {
            "note": ("entry_universe is where resolution "
                     "STARTED; a case may participate in "
                     "several stages — improvements in "
                     "pre-cascade machinery legitimately "
                     "shrink the cascade fraction"),
            "entry_pre_cascade": entry_pre,
            "entry_cascade": entry_cascade,
            "entry_other": len(sessions)
                           - entry_pre - entry_cascade,
            "participation_counts": {
                PRE_CASCADE: _count(
                    lambda s: PRE_CASCADE
                    in s["universes_participated"]),
                CASCADE: _count(
                    lambda s: CASCADE
                    in s["universes_participated"]),
                POST_CANDIDATE: _count(
                    lambda s: POST_CANDIDATE
                    in s["universes_participated"]),
            },
            "pre_cascade_provenance": dict(
                sorted(pre_cascade_provenance.items())),
        },
        "cascade": cascade_metrics,
        "waste": {
            "note": ("adaptive routing's first job: the same "
                     "correctness with less useless work; "
                     "UNKNOWN attempts count in the total, "
                     "conservatively in neither bucket"),
            "wasted_cost_wall_ms": round(wasted, 3),
            "useful_cost_wall_ms": round(useful, 3),
            "unknown_cost_wall_ms": round(unknown, 3),
            "total_mechanism_cost_wall_ms": round(total, 3),
            "waste_ratio": round(waste_ratio, 6)
            if waste_ratio is not None else None,
            "attempts_labeled": len(merged),
        },
        "shadow_data_quality": {
            "note": ("the SA22 rate 0.0 is the SILENT-WRONG-"
                     "MERGE rate — the semantic gate would "
                     "have rejected nothing (enforcement "
                     "unearned); it is NOT the shadow's "
                     "usefulness. THIS block is the cf "
                     "shadow's data-quality view: declines "
                     "teach nothing — the harvest wants rows "
                     "where a different result is plausible"),
            **shadow,
        },
        "cost": cost_totals,
        "unreadable": unreadable,
    }
    return report


def render_report(report: dict) -> str:
    """The canonical serialization — byte-identical on rerun
    by construction (the render is the verifier: no NaN)."""
    return json.dumps(report, sort_keys=True,
                      separators=(",", ":"),
                      allow_nan=False) + "\n"
