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

#: The kinds that make a conflicted commit "uniquely locatable" — a
#: LOCATABILITY measure, not transport authority (S29-190's hard rule:
#: eligibility is a separate domain). The transport-eligible statistic
#: is the second gate, fed by P8's eligibility_counts.
UNIQUELY_LOCATABLE = frozenset({"exact", "two_sided_anchor"})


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
        kind in ("apply", "satisfied") and n > 0
        for kind, n in counts.items() if n > 0)


def _add(target: dict[str, int], counts: dict[str, int]) -> None:
    for kind, n in counts.items():
        target[kind] = target.get(kind, 0) + n


def aggregate_session(session_dir: Path, stats: ShadowStats) -> None:
    """Fold one retained session dir (a `session/` dir holding
    journal.jsonl, optionally patch_map/ reports)."""
    journal = session_dir / "journal.jsonl"
    if not journal.is_file():
        return
    stats.sessions_scanned += 1
    for line in journal.read_text(encoding="utf-8",
                                  errors="replace").splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            stats.errors += 1
            continue
        et = ev.get("event_type", "")
        payload = ev.get("payload") or {}
        if et == "patch_map":
            stats.series_commits += 1
            _add(stats.series_kinds, payload.get("counts") or {})
        elif et == "patch_map_conflict":
            commit = str(payload.get("commit") or "")
            if commit in stats.seen_conflict_commits:
                continue  # the rescue's attempt + the shadow pass, and
                # the journal's two copies: ONE conflict
            stats.seen_conflict_commits.add(commit)
            stats.conflicts += 1
            counts = payload.get("counts") or {}
            _add(stats.conflict_kinds, counts)
            if _counts_all_unambiguous(counts):
                stats.conflicts_unambiguous += 1
            elig = payload.get("eligibility_counts") or {}
            _add(stats.conflicts_eligibility_kinds, elig)
            if elig and not elig.get("unsupported"):
                stats.conflicts_supported += 1
            if _counts_all_transport_eligible(elig):
                stats.conflicts_fully_eligible += 1
        elif et == "patch_map_rescued":
            stats.rescues += 1
        elif et == "patch_map_transport_skipped":
            reason = (payload.get("reason") or "unknown")[:40]
            stats.skip_reasons[reason] = \
                stats.skip_reasons.get(reason, 0) + 1
        elif et == "patch_map_error":
            stats.errors += 1


def aggregate_roots(roots: list[Path]) -> ShadowStats:
    """Scan roots (repo roots, candidates dirs, or direct session dirs)
    for retained session bundles and fold them all."""
    stats = ShadowStats()
    seen: set[Path] = set()
    for root in roots:
        root = Path(root)
        if (root / "journal.jsonl").is_file():
            candidates = [root]
        else:
            candidates = sorted(root.glob("**/journal.jsonl"),
                                key=lambda p: p.stat().st_mtime,
                                reverse=True)
        for j in candidates:
            session_dir = j.parent
            if session_dir in seen:
                continue
            seen.add(session_dir)
            aggregate_session(session_dir, stats)
    return stats
