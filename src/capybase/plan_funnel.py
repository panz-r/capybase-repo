"""M8 / RP13 (S29-313b/c, M8's evaluation task): the PLANNER
FUNNEL — the telemetry as COMPUTED JOURNAL PROJECTIONS (Gate B's
pattern, the patch-map stats aggregator mirrored): the nine-stage
funnel, the THREE HEADLINE METRICS, and the FOUR SECONDARY.

THE NINE-STAGE FUNNEL (the draft's, verbatim): commits examined ->
obligations extracted -> satisfied -> transported -> transformed ->
jointly planned -> residual -> model-planned -> resolver. The
projection reads what the wiring EMITS — a stage whose events do
not exist yet (jointly planned: the RP4 solver's wiring;
model-planned: the rung jobs') reads 0 HONESTLY, never a guess.

THE HEADLINE METRICS:
- PRE-CONFLICT DISCHARGE RATE — the fraction of extracted
  obligations the planner discharged WITHOUT the resolver
  (satisfied + transported + transformed + resolved + obsolete),
  the pre-conflict promise's number.
- RESIDUAL REDUCTION — 1 - residual/obligations, how much the
  planning shrank the hard problem (the resolver's burden).
- PLAN CORRECTNESS — the clean-Git oracle's rate (RP10's
  plan_correctness payloads; NOT_CLEAN never judged — the oracle's
  own law).

THE FOUR SECONDARY: model calls avoided (every planner-rescued or
-skipped commit is a model-free resolution), validation cost (the
gate runs the journal records), time per commit (the step_started
deltas), and how often series lineage avoids fresh mapping (the
lineage events; 0 until RP17's driver wires them — honest).

DEDUP (the P19 lesson): a session's journal can appear in TWO
copies and a stop can emit twice — commits dedup by the stopped
oid.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

#: the funnel's stage order (rendering; the counts live separately)
FUNNEL_STAGES = (
    "commits_examined", "obligations_extracted", "satisfied",
    "transported", "transformed", "jointly_planned", "residual",
    "model_planned", "resolver",
)

#: the states that discharge an obligation WITHOUT the resolver
_DISCHARGE_STATES = frozenset({
    "already_satisfied", "direct_transport", "transformed",
    "resolved", "obsolete_with_proof",
})


@dataclass
class PlanFunnelStats:
    sessions_scanned: int = 0
    # the nine stages
    commits_examined: int = 0
    obligations_extracted: int = 0
    satisfied: int = 0
    transported: int = 0
    transformed: int = 0
    jointly_planned: int = 0      # the solver's wiring (RP4->RP16)
    residual: int = 0
    model_planned: int = 0        # the rung jobs' wiring (RP8->RP16)
    resolver: int = 0             # commits that fell through
    # the events
    shadow_passes: int = 0
    rescues: int = 0
    skips: int = 0
    declines: dict[str, int] = field(default_factory=dict)
    errors: int = 0
    # the correctness oracle's tallies (RP10 payloads)
    correctness: dict[str, int] = field(default_factory=dict)
    # the secondary inputs
    model_calls: int = 0
    validation_runs: int = 0
    lineage_avoidances: int = 0
    step_seconds: list = field(default_factory=list)
    # dedup: one commit, one funnel row; one ORACLE CASE, one
    # correctness tally (the journal-copies lesson — the Tier-A
    # gate reads these tallies, and a doubled corpus is half the
    # evidence crossing the bar)
    seen_commits: set = field(default_factory=set)
    seen_declines: set = field(default_factory=set)
    seen_rescues: set = field(default_factory=set)
    seen_skips: set = field(default_factory=set)
    seen_shadows: set = field(default_factory=set)
    seen_cases: set = field(default_factory=set)
    seen_lineage: set = field(default_factory=set)

    # -- the headline metrics ------------------------------------------

    @property
    def discharge_rate(self) -> "float | None":
        """Pre-conflict discharge: obligations the planner carried
        without the resolver / extracted. None when nothing was
        extracted (no vacuous 0.0)."""
        if not self.obligations_extracted:
            return None
        discharged = (self.satisfied + self.transported
                      + self.transformed + self._resolved
                      + self._obsolete)
        return discharged / self.obligations_extracted

    @property
    def residual_reduction(self) -> "float | None":
        """1 - residual/obligations: how much the planning shrank
        the hard problem. None when nothing was extracted."""
        if not self.obligations_extracted:
            return None
        return 1.0 - self.residual / self.obligations_extracted

    @property
    def correctness_rate(self) -> "float | None":
        """The clean-Git oracle's rate; NOT_CLEAN never judged (the
        oracle's own law). None when nothing was judged."""
        correct = self.correctness.get("correct", 0)
        mismatch = self.correctness.get("mismatch", 0)
        judged = correct + mismatch
        if not judged:
            return None
        return correct / judged

    # -- the secondary metrics -----------------------------------------

    @property
    def model_calls_avoided(self) -> int:
        """Every planner-rescued or -skipped commit resolved with
        ZERO model calls — each is a call the resolver would have
        made."""
        return self.rescues + self.skips

    @property
    def mean_time_per_commit(self) -> "float | None":
        if not self.step_seconds:
            return None
        return sum(self.step_seconds) / len(self.step_seconds)

    @property
    def lineage_avoidance_rate(self) -> "float | None":
        """How often series lineage avoided fresh mapping; 0.0 (not
        None) when commits ran with the lineage driver absent — the
        honest zero, distinguishable from 'not measured'."""
        if not self.commits_examined:
            return None
        return self.lineage_avoidances / self.commits_examined

    # internal state tallies for the discharge numerator
    _resolved: int = 0
    _obsolete: int = 0

    def summary(self) -> str:
        rate = "n/a" if self.discharge_rate is None else \
            f"{self.discharge_rate:.1%}"
        red = "n/a" if self.residual_reduction is None else \
            f"{self.residual_reduction:.1%}"
        cor = "n/a" if self.correctness_rate is None else \
            f"{self.correctness_rate:.1%}"
        tpc = "n/a" if self.mean_time_per_commit is None else \
            f"{self.mean_time_per_commit:.1f}s"
        lar = "n/a" if self.lineage_avoidance_rate is None else \
            f"{self.lineage_avoidance_rate:.1%}"
        lines = [
            f"sessions: {self.sessions_scanned}",
            ("funnel: "
             f"{self.commits_examined} commits examined -> "
             f"{self.obligations_extracted} obligations -> "
             f"{self.satisfied} satisfied / {self.transported} "
             f"transported / {self.transformed} transformed / "
             f"{self.jointly_planned} jointly planned / "
             f"{self.residual} residual -> "
             f"{self.model_planned} model-planned / "
             f"{self.resolver} resolver"),
            (f"headline: discharge {rate}, residual reduction "
             f"{red}, plan correctness {cor}"),
            (f"secondary: {self.model_calls_avoided} model calls "
             f"avoided, {self.validation_runs} validation runs, "
             f"{tpc}/commit, lineage avoidance {lar}"),
            (f"events: {self.rescues} rescues, {self.skips} skips, "
             f"{self.shadow_passes} shadow passes, "
             f"{self.errors} errors"
             + (f", declines "
                + ", ".join(f"{k}={v}" for k, v in
                            sorted(self.declines.items()))
                if self.declines else "")),
        ]
        return "\n".join(lines)


def _parse_ts(value) -> "float | None":
    """The journal's ISO-8601 timestamps (a corrupt value is None,
    never a crash)."""
    if not value:
        return None
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(value).replace(
            "Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _add(target: dict, counts: dict) -> None:
    for k, v in counts.items():
        target[str(k)] = target.get(str(k), 0) + int(v or 0)


def aggregate_session(session_dir: Path,
                      stats: PlanFunnelStats) -> None:
    """Fold one session dir's journal (tolerant: a corrupt line is
    an error count, never a crash)."""
    journal = session_dir / "journal.jsonl"
    if not journal.is_file():
        return
    # RR37-06: RR18-54's discovery-to-read race tolerance — `capybase
    # clean` sweeps session trees, and the unlink can land between
    # is_file() and read_text(); the consideration folds the session as
    # absent, never a traceback. RR37-24's axis rides along: the journal
    # is one PHYSICAL line per event (splitlines() also cut at U+2028
    # inside payload strings, double-counting one torn event as two
    # errors).
    try:
        text = journal.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    stats.sessions_scanned += 1
    step_started_ts: "float | None" = None
    for line in text.split("\n"):
        if not line.strip():
            continue        # blank physical lines (the trailing "") are
            # not torn events — splitlines() hid them, split("\n") shows
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            stats.errors += 1
            continue
        if not isinstance(ev, dict):
            # a line that PARSES but is not an event object (an
            # array, a scalar) is garbled evidence — counted in
            # the same errors tally, never a crash (the
            # S29-340b note, closed; evidence_replay's guard,
            # mirrored)
            stats.errors += 1
            continue
        et = ev.get("event_type", "")
        payload = ev.get("payload") or {}
        if not isinstance(payload, dict):
            # a TRUTHY non-dict payload (a string, a list) is
            # wrong-shaped evidence — the same errors tally,
            # never a crash at the downstream .get calls (this
            # review's probe: the S29-341 event-level guard
            # stopped one level short; the canonical reader
            # skips these, the funnel counts them)
            stats.errors += 1
            continue
        ts = _parse_ts(ev.get("timestamp"))
        if et in _COMMIT_ROW_EVENTS:
            try:
                _check_row_numbers(payload)
            except (TypeError, ValueError, OverflowError):
                # RR38-89: a wrong-typed row is an error count, never a
                # crash — and it counts BEFORE any tally moves (no
                # commit marked seen, no decline histogrammed), so a
                # later honest event for the same commit still counts
                stats.errors += 1
                continue
        if et == "step_started":
            step_started_ts = ts
        elif et in ("step_continued", "session_completed",
                    "escalated") and step_started_ts is not None:
            # the step's CLOSING bracket — reading only the NEXT
            # step_started (the first draft) silently dropped the
            # run's LAST commit duration
            if ts is not None:
                stats.step_seconds.append(
                    max(0.0, ts - step_started_ts))
            step_started_ts = None
        elif et == "replay_plan_shadow":
            # the RP16 shadow pass: one tally per COMMIT (the
            # journal-copies class) plus the commit's one funnel
            # row (whichever event describes the commit first
            # counts it)
            if _first_tally(stats.seen_shadows, payload):
                stats.shadow_passes += 1
            _count_commit_once(payload, stats)
        elif et == "replay_plan_rescued":
            # the review's catch: the shadow populates
            # seen_commits FIRST, and the old `continue` silently
            # zeroed rescues/skips (and with them
            # model_calls_avoided) on every shadowed commit —
            # event families dedup by their OWN commit keys now
            if _first_tally(stats.seen_rescues, payload):
                stats.rescues += 1
            _count_commit_once(payload, stats)
        elif et == "replay_plan_skip":
            if _first_tally(stats.seen_skips, payload):
                stats.skips += 1
            _count_commit_once(payload, stats)
        elif et == "replay_plan_rescue_declined":
            commit = str(payload.get("commit") or "")
            reason = str(payload.get("reason") or "unknown")[:48]
            # the WHOLE fold dedups by commit — the review's catch:
            # only the resolver count was guarded, so a duplicated
            # decline (the journal-copies class) double-counted
            # obligations, residuals, and the histogram, poisoning
            # both headline metrics' denominators
            key = commit or f"?decline:{reason}"
            if key in stats.seen_declines:
                continue
            stats.seen_declines.add(key)
            stats.declines[reason] = stats.declines.get(reason, 0) + 1
            if commit:
                stats.resolver += 1     # the decline => the resolver
            _count_commit_once(payload, stats)
            if (not payload.get("states")
                    and payload.get("obligations")):
                pass    # _count_commit_once handled it above
        elif et == "plan_correctness":
            case = str(payload.get("case") or "")
            if case:
                if case in stats.seen_cases:
                    continue    # the duplicated-journal class: one
                    # case, one tally
                stats.seen_cases.add(case)
            v = str(payload.get("verdict") or "?")
            stats.correctness[v] = stats.correctness.get(v, 0) + 1
        elif et == "series_lineage_used":
            # RP17: the consult journals per VIEW (the shadow and
            # the acting rescue both consult); the METRIC counts
            # COMMITS whose planning CONSUMED lineage — a hit, not
            # a mere consult (the review's catch: hits=0 consults
            # counted too, inflating 'avoided fresh mapping') —
            # and dedups by the commit the payload names
            if not payload.get("hits"):
                continue
            commit = str(payload.get("commit") or "")
            key = commit or f"?lin:{len(stats.seen_lineage)}"
            if key not in stats.seen_lineage:
                stats.seen_lineage.add(key)
                stats.lineage_avoidances += 1
        elif et == "candidate_generated":
            stats.model_calls += 1
        elif et in ("tests_started", "validation_started"):
            stats.validation_runs += 1
        elif et == "replay_plan_error":
            stats.errors += 1


def _first_tally(seen: set, payload: dict) -> bool:
    """True when THIS payload is the first tally for its commit
    (the journal-copies class) — one event tally per commit,
    independent of the commit-row dedup.

    RR16-63: a commit-less payload keys on its CONTENT, not its
    id() — CPython recycles the memory address of a json.loads dict
    from one loop iteration to the next, and the address-masked key
    aliased DISTINCT events into one (probe pre-fix: 20 distinct
    skip events, 2 tallied). Identical content still dedups (the
    journal-copies class is the point); distinct content counts."""
    commit = str(payload.get("commit") or "")
    if commit:
        key = commit
    else:
        key = f"?hash:{hash(frozenset(
            (k, str(v)) for k, v in payload.items()))}"
    if key in seen:
        return False
    seen.add(key)
    return True


#: The events whose payload carries the commit row's numbers.
_COMMIT_ROW_EVENTS = frozenset({
    "replay_plan_shadow", "replay_plan_rescued", "replay_plan_skip",
    "replay_plan_rescue_declined"})


def _check_row_numbers(payload: dict) -> None:
    """RR38-89: the commit row's numbers parse BEFORE any tally moves.
    The fold coerced them bare — int(["a", "b"]) raised TypeError,
    int("many") ValueError, int(inf) OverflowError — past the header's
    own "a corrupt line is an error count, never a crash" law, and a
    raise mid-fold stranded partial tallies (the commit marked seen,
    commits_examined bumped), deduping a later honest event away.
    Mirrors the fold's own reads exactly; raises on anything it would."""
    states = payload.get("states")
    if states:
        if not isinstance(states, dict):
            raise TypeError("states must be a mapping")
        for v in states.values():
            int(v or 0)
    elif payload.get("obligations"):
        int(payload["obligations"] or 0)


def _count_commit_once(payload: dict,
                       stats: PlanFunnelStats) -> None:
    """The commit's ONE funnel row — whichever event describes it
    first (the shadow, the rescue, the skip, or the decline)
    counts it; later events for the same commit only carry their
    own tallies. An empty commit id counts nothing (honest)."""
    commit = str(payload.get("commit") or "")
    if not commit or commit in stats.seen_commits:
        return
    stats.seen_commits.add(commit)
    if payload.get("states"):
        stats.commits_examined += 1
        _fold_states_no_commit(payload, stats)
    elif payload.get("obligations"):
        # the construction-level decline: examined + extracted,
        # every obligation unclassified => the resolver's. RR18-46:
        # unclassified obligations are RESIDUAL (the terminal
        # still-needs-work state) — extracted-but-never-classified
        # left residual at 0 and residual_reduction read 1.0 (a
        # PERFECT reduction for a commit whose planning completely
        # failed, while discharge read 0.0 — the two headlines
        # contradicting each other).
        n_ob = int(payload["obligations"] or 0)
        stats.commits_examined += 1
        stats.obligations_extracted += n_ob
        stats.residual += n_ob


def _fold_states_no_commit(payload: dict,
                           stats: PlanFunnelStats) -> None:
    """Fold a states dict WITHOUT counting the commit (the caller
    owns the commit dedup/count)."""
    states = payload.get("states") or {}
    if not states:
        return
    total = sum(int(v or 0) for v in states.values())
    stats.obligations_extracted += total
    stats.satisfied += int(states.get("already_satisfied") or 0)
    stats.transported += int(states.get("direct_transport") or 0)
    stats.transformed += int(states.get("transformed") or 0)
    stats.residual += int(states.get("residual") or 0)
    # RR24-61: UNSUPPORTED is a terminal still-needs-work state
    # (the operation kind has NO mechanism — the obligation was
    # abandoned, not resolved); uncounted, an all-unsupported
    # commit contributed its obligations to the extracted total
    # but nothing to any bucket, and residual_reduction read 1.0
    # — a PERFECT reduction for a commit planning abandoned.
    stats.residual += int(states.get("unsupported") or 0)
    stats._resolved += int(states.get("resolved") or 0)
    stats._obsolete += int(states.get("obsolete_with_proof") or 0)
    # (model_planned stays 0 by design: MODEL_PROPOSAL is a plan
    # ORIGIN, not an obligation state — the rung wiring's event
    # (replay_plan_model_job) will feed the stage)


def aggregate_roots(roots: list) -> PlanFunnelStats:
    """Scan roots for retained session journals and fold them all
    (the patch-map aggregator's shape)."""
    stats = PlanFunnelStats()
    seen: set = set()
    for root in roots:
        root = Path(root)
        if (root / "journal.jsonl").is_file():
            candidates = [root]
        else:
            # RR37-06's notes leg: safe_mtime (the routing_dataset
            # sibling policy_replay already sorts by) — an unguarded
            # p.stat() raised on a journal swept between glob and sort
            from capybase.routing_dataset import safe_mtime
            candidates = sorted(root.glob("**/journal.jsonl"),
                                key=safe_mtime, reverse=True)
        for j in candidates:
            session_dir = j.parent
            if session_dir in seen:
                continue
            seen.add(session_dir)
            aggregate_session(session_dir, stats)
    return stats
