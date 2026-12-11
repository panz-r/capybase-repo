"""The shadow statistics aggregator (P7): the patch-map arc's numbers.

Sources: the retained audit bundles' journals — `patch_map` events
(P6a, the up-front target-tip pass) supply the kind DENOMINATORS;
`patch_map_conflict` events (P6b, the at-conflict pass against the
true rebased HEAD) supply THE HEADLINE: of the commits git conflicts
on, what percentage had every edit mapped unambiguously before the
conflict happened.

"Unambiguous" = the conflict report's changes are all in the
transport-grade set {EXACT, TWO_SIDED_ANCHOR} (M2's first rule
requires exactly that), computable from the event's counts alone.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from capybase.patch_map.eligibility import EligibilityKind
from capybase.patch_map.types import MappingKind

#: The kinds that make a conflicted commit "uniquely locatable" — a
#: LOCATABILITY measure, not transport authority (S29-190's hard rule:
#: eligibility is a separate domain). The transport-eligible statistic
#: is the second gate, fed by P8's eligibility_counts. Derived from the
#: enum's values: eligibility.py holds the same kinds as members, and a
#: hand-copied string set could drift from it unseen.
UNIQUELY_LOCATABLE = frozenset({MappingKind.EXACT.value,
                                MappingKind.TWO_SIDED_ANCHOR.value})

#: The eligibility kinds that make a conflicted commit fully
#: transport-eligible — derived from EligibilityKind's values for the
#: same reason UNIQUELY_LOCATABLE derives from MappingKind: a
#: hand-copied string set drifts from the enum unseen and silently
#: voids the headline figure.
TRANSPORT_ELIGIBLE = frozenset({EligibilityKind.APPLY.value,
                                EligibilityKind.SATISFIED.value})


@dataclass
class ShadowStats:
    sessions_scanned: int = 0
    series_commits: int = 0
    series_kinds: dict[str, int] = field(default_factory=dict)
    conflicts: int = 0
    conflicts_unambiguous: int = 0
    conflicts_supported: int = 0
    conflicts_fully_eligible: int = 0
    conflict_kinds: dict[str, int] = field(default_factory=dict)
    conflicts_eligibility_kinds: dict[str, int] = field(default_factory=dict)
    rescues: int = 0
    skip_reasons: dict[str, int] = field(default_factory=dict)
    errors: int = 0
    # the conflict dedup across the scanned journals (a session's
    # journal can appear in TWO copies — the worktree's nested dir and
    # the audit bundle's copy — and a fall-through conflict emits its
    # patch_map_conflict twice); keyed by the stopped commit
    seen_conflict_commits: set = field(default_factory=set)
    # P19: the partial-transport arm — obligation provenance, burden,
    # and the compose verdicts over the bridge's residual triples
    partials: int = 0
    partial_declines: dict[str, int] = field(default_factory=dict)
    obligation_states: dict[str, int] = field(default_factory=dict)
    obligation_via: dict[str, int] = field(default_factory=dict)
    residual_reductions: list = field(default_factory=list)
    compose_verdicts: dict[str, int] = field(default_factory=dict)
    model_calls: int = 0
    seen_partial_commits: set = field(default_factory=set)

    @property
    def residual_reduction_pct(self) -> float | None:
        """Mean residual reduction across installed partials:
        1 - residual_primitives / total_primitives per commit — the
        resolver-burden comparison (a partial that shrinks the hard
        problem is succeeding even when it rescues nothing)."""
        if not self.residual_reductions:
            return None
        return 100.0 * sum(self.residual_reductions) / len(
            self.residual_reductions)

    @property
    def locatable_pct(self) -> float | None:
        """Of the git-conflicted commits, the % UNIQUELY LOCATABLE
        (every change EXACT or TWO_SIDED_ANCHOR) — where, not may."""
        if self.conflicts == 0:
            return None
        return 100.0 * self.conflicts_unambiguous / self.conflicts

    @property
    def supported_pct(self) -> float | None:
        """Of the git-conflicted commits, the % fully SUPPORTED by the
        transport policy (no UNSUPPORTED change) — the scope stage."""
        if self.conflicts == 0:
            return None
        return 100.0 * self.conflicts_supported / self.conflicts

    @property
    def eligible_pct(self) -> float | None:
        """Of the git-conflicted commits, the % fully transport-ELIGIBLE
        (every change APPLY or SATISFIED) — the Milestone-2 opportunity
        number."""
        if self.conflicts == 0:
            return None
        return 100.0 * self.conflicts_fully_eligible / self.conflicts

    def summary(self) -> str:
        lines = [
            f"sessions scanned : {self.sessions_scanned}",
            f"series commits   : {self.series_commits} "
            f"(target-tip pass, denominators)",
        ]
        total_series = sum(self.series_kinds.values())
        for kind in sorted(self.series_kinds, key=self.series_kinds.get,
                           reverse=True):
            n = self.series_kinds[kind]
            pct = 100.0 * n / total_series if total_series else 0.0
            lines.append(f"  {kind:<20} {n:>5}  ({pct:5.1f}%)")
        lines.append(f"git conflicts    : {self.conflicts} "
                         f"(at-conflict pass, exact T)")
        for kind in sorted(self.conflict_kinds, key=self.conflict_kinds.get,
                           reverse=True):
            n = self.conflict_kinds[kind]
            lines.append(f"  {kind:<20} {n:>5}")
        locatable = (f"{self.locatable_pct:.1f}%"
                     if self.locatable_pct is not None else "n/a")
        lines.append(
            f"uniquely locatable: {self.conflicts_unambiguous}/"
            f"{self.conflicts} conflicted commits ({locatable})")
        supported = (f"{self.supported_pct:.1f}%"
                     if self.supported_pct is not None else "n/a")
        lines.append(
            f"transport-supported: {self.conflicts_supported}/"
            f"{self.conflicts} conflicted commits ({supported})")
        eligible = (f"{self.eligible_pct:.1f}%"
                    if self.eligible_pct is not None else "n/a")
        lines.append(
            f"transport-eligible: {self.conflicts_fully_eligible}/"
            f"{self.conflicts} conflicted commits ({eligible})")
        for kind in sorted(self.conflicts_eligibility_kinds,
                           key=self.conflicts_eligibility_kinds.get,
                           reverse=True):
            n = self.conflicts_eligibility_kinds[kind]
            lines.append(f"  eligibility {kind:<18} {n:>5}")
        lines.append(f"rescued          : {self.rescues}")
        for reason, n in sorted(self.skip_reasons.items(),
                                key=lambda kv: -kv[1]):
            lines.append(f"  skipped {reason:<24} {n:>4}")
        # P19: the partial arm + the burden comparisons
        if self.partials or self.partial_declines:
            declines = sum(self.partial_declines.values())
            lines.append(f"partial installs : {self.partials} "
                         f"(declines {declines})")
            for st, n in sorted(self.obligation_states.items(),
                                key=lambda kv: -kv[1]):
                lines.append(f"  obligation {st:<20} {n:>5}")
            for via, n in sorted(self.obligation_via.items(),
                                 key=lambda kv: -kv[1]):
                lines.append(f"  residual via {via:<28} {n:>3}")
            rr = (f"{self.residual_reduction_pct:.1f}%"
                  if self.residual_reduction_pct is not None else "n/a")
            lines.append(f"  residual reduction (mean)     {rr}")
            for reason, n in sorted(self.partial_declines.items(),
                                    key=lambda kv: -kv[1]):
                lines.append(f"  declined {reason:<28} {n:>3}")
        if self.compose_verdicts:
            total_cv = sum(self.compose_verdicts.values())
            lines.append(f"compose verdicts : {total_cv}")
            for v, n in sorted(self.compose_verdicts.items(),
                               key=lambda kv: -kv[1]):
                lines.append(f"  {v:<20} {n:>5}")
        lines.append(f"model calls      : {self.model_calls}")
        if self.errors:
            lines.append(f"errors           : {self.errors}")
        return "\n".join(lines)


def _counts_all_unambiguous(counts: dict[str, int]) -> bool:
    total = sum(counts.values())
    return total > 0 and all(
        kind in UNIQUELY_LOCATABLE and n > 0
        for kind, n in counts.items() if n > 0)


def _counts_all_transport_eligible(counts: dict[str, int]) -> bool:
    total = sum(counts.values())
    return total > 0 and all(
        kind in TRANSPORT_ELIGIBLE and n > 0
        for kind, n in counts.items() if n > 0)


def _add(target: dict[str, int], counts: dict[str, int]) -> None:
    for kind, n in counts.items():
        target[kind] = target.get(kind, 0) + n


def _counts(value) -> "dict[str, int] | None":
    """RR36-08: a nested counts map — the RR23-24 guard checked only the
    event and payload, and `or {}` handles FALSY wrong values only: a
    truthy string/list (version skew, a torn write splicing two lines
    into one valid object) crashed `.items()`/the sum and killed the
    sweep for every session in the tree. Absent/falsy is legal ({});
    a truthy non-dict is a TORN event (None: the caller counts one error
    and skips, never inflating a denominator); non-int counts drop.
    RR41-06 (RF-848): the wall is TYPE and DOMAIN — a NEGATIVE count is
    a torn write too (no producer emits one), and dropping it silently
    kept the event in the sweep with its affirmative gates intact
    (`{"exact": 5, "unsupported": -3}` read as uniquely locatable);
    the whole event folds as torn, never an affirmative headline."""
    if not value:
        return {}
    if not isinstance(value, dict):
        return None
    if any(isinstance(v, int) and not isinstance(v, bool) and v < 0
           for v in value.values()):
        return None
    return {str(k): v for k, v in value.items()
            if isinstance(v, int) and not isinstance(v, bool)}


def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) \
        else 0


def _label(value, default: str) -> str:
    return str(value or default)[:40]


def aggregate_session(session_dir: Path, stats: ShadowStats) -> None:
    """Fold one retained session dir (a `session/` dir holding
    journal.jsonl, optionally patch_map/ reports)."""
    journal = session_dir / "journal.jsonl"
    if not journal.is_file():
        return
    stats.sessions_scanned += 1
    # RR19-25: the dedup domain is THIS SESSION — the same commit may be
    # a legitimate fresh observation in another session (competing
    # strategies replaying one commit range, retained re-runs). Keying
    # the shared accumulator's set dropped later sessions' conflicts
    # while series_commits counted every session's events — numerator
    # and denominator in different domains, the rate halved. The global
    # sets stay as tallies; the DECISION is session-local.
    session_seen_conflicts: set[str] = set()
    session_seen_partials: set[str] = set()
    # RR23-24: the fold is a tolerant reader — a journal the OS
    # refuses (vanished/rotated/permissions between is_file() and
    # the read) counts ONE error and skips the session, and JSON
    # that parses to a NON-DICT (a bare scalar/array line) or a
    # non-dict payload counts per line: json.loads accepts them,
    # and `.get` on a list/str raised AttributeError through the
    # whole stats sweep — one malformed session journal killed
    # aggregation for every session in the tree.
    # RR41-07 (RF-844, the shared reader): the writer's terminator is
    # the record grid — splitlines() also cut at U+2028/U+0085 inside
    # payload strings (the canonical pydantic writer emits U+2028 RAW),
    # tearing one valid event into two "errors" (RR37-24's law, landed
    # at plan_funnel; this seat and the sibling disagreed on the same
    # journal). The review pass dropped the dead pre-read: the reader
    # owns the OSError leg (one error, session skipped — identical to
    # the old fold)
    from capybase.journal import journal_lines
    lines = journal_lines(journal)
    if lines is None:
        stats.errors += 1
        return
    for line in lines:
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            stats.errors += 1
            continue
        if not isinstance(ev, dict):
            stats.errors += 1
            continue
        et = ev.get("event_type", "")
        payload = ev.get("payload") or {}   # absent stays empty (legal)
        if not isinstance(payload, dict):
            # a truthy non-dict payload is a TORN event — counting it
            # as an empty-payload observation would inflate the
            # series_commits denominator with garbage; refuse it
            stats.errors += 1
            continue
        if et == "patch_map":
            kinds = _counts(payload.get("counts"))
            if kinds is None:
                stats.errors += 1
                continue
            stats.series_commits += 1
            _add(stats.series_kinds, kinds)
        elif et == "patch_map_conflict":
            counts = _counts(payload.get("counts"))
            elig = _counts(payload.get("eligibility_counts"))
            if counts is None or elig is None:
                stats.errors += 1
                continue
            commit = str(payload.get("commit") or "")
            if commit in session_seen_conflicts:
                continue  # the rescue's attempt + the shadow pass, and
                # the journal's two copies: ONE conflict
            session_seen_conflicts.add(commit)
            stats.seen_conflict_commits.add(commit)
            stats.conflicts += 1
            _add(stats.conflict_kinds, counts)
            if _counts_all_unambiguous(counts):
                stats.conflicts_unambiguous += 1
            _add(stats.conflicts_eligibility_kinds, elig)
            if elig and not elig.get(EligibilityKind.UNSUPPORTED.value):
                stats.conflicts_supported += 1
            if _counts_all_transport_eligible(elig):
                stats.conflicts_fully_eligible += 1
        elif et == "patch_map_rescued":
            stats.rescues += 1
        elif et == "patch_map_partial":
            obligations = payload.get("obligations") or []
            if not isinstance(obligations, list):
                stats.errors += 1
                continue
            commit = str(payload.get("commit") or "")
            if commit in session_seen_partials:
                continue
            session_seen_partials.add(commit)
            stats.seen_partial_commits.add(commit)
            stats.partials += 1
            for o in obligations:
                if not isinstance(o, dict):
                    continue
                st = str(o.get("state") or "?")
                stats.obligation_states[st] = \
                    stats.obligation_states.get(st, 0) + 1
                via = o.get("via")
                if via:
                    stats.obligation_via[str(via)] = \
                        stats.obligation_via.get(str(via), 0) + 1
            residuals = _count(payload.get("residuals"))
            total = (_count(payload.get("applies"))
                     + _count(payload.get("satisfied")) + residuals)
            if total:
                stats.residual_reductions.append(1.0 - residuals / total)
        elif et == "patch_map_partial_declined":
            reason = _label(payload.get("reason"), "unknown")
            stats.partial_declines[reason] = \
                stats.partial_declines.get(reason, 0) + 1
        elif et == "patch_map_residual":
            v = _label(payload.get("compose_verdict"), "?")
            stats.compose_verdicts[v] = \
                stats.compose_verdicts.get(v, 0) + 1
        elif et == "candidate_generated":
            stats.model_calls += 1
        elif et == "patch_map_transport_skipped":
            reason = _label(payload.get("reason"), "unknown")
            stats.skip_reasons[reason] = \
                stats.skip_reasons.get(reason, 0) + 1
        elif et == "patch_map_error":
            stats.errors += 1


def _mtime_or_zero(p: Path) -> float:
    """RR28-20 (review-pass hardening): the sort key's stat can race
    with pruning/rotation — exists()-then-stat() still TOCTOUs (the
    file can vanish between the two calls); the try collapses the
    whole class. A vanished candidate sorts LAST and the tolerant
    reader below counts the skip as its one error."""
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def aggregate_roots(roots: list[Path]) -> ShadowStats:
    """Scan roots (repo roots, candidates dirs, or direct session dirs)
    for retained session bundles and fold them all."""
    stats = ShadowStats()
    seen: set[Path] = set()
    for root in roots:
        root = Path(root)
        if (root / "journal.jsonl").is_file():
            # RR20-76: candidates are JOURNAL FILES (j.parent is the
            # session dir below) — the old [root] made j.parent step
            # UP into the enclosing dir, where no journal lives, and
            # every direct-session scan came back empty.
            candidates = [root / "journal.jsonl"]
        else:
            # RR28-20: vanished candidates never kill the sweep
            candidates = sorted(
                root.glob("**/journal.jsonl"),
                key=_mtime_or_zero, reverse=True)
        for j in candidates:
            session_dir = j.parent
            if session_dir in seen:
                continue
            seen.add(session_dir)
            aggregate_session(session_dir, stats)
    return stats
