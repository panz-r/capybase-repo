"""Per-mechanism quality metrics (#9 step 9).

Aggregates the experience corpus (which now carries :mod:`provenance` from step 8)
into per-mechanism acceptance + later-failure counts:

    deterministic_structural: 91 accepted, 0 later probe failures
    history_augmented_llm:     17 accepted, 2 future probe failures
    exact_history_reuse:       12 accepted, 0 test failures
    plain_llm:                  8 accepted, 3 escalations

"Later failure" = an accepted experience whose recorded features show a
downstream probe or test failure (already journaled at resolution time; now
aggregated here). This lets capybase tune routing: if history-augmented LLM
isn't outperforming plain LLM on a local 3B model, reduce history prompt weight
or change retrieval examples.

Pure functions of the store — no new persistence. Exposed via the ``capybase
metrics`` CLI subcommand (text table) and as a structured dict for the dry-run
report (#9 step 10).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from capybase.provenance import LEGACY_PROVENANCE, PROVENANCE_VALUES, provenance_label

if TYPE_CHECKING:
    from capybase.memory.store import ExperienceStore


@dataclass(frozen=True)
class MechanismStats:
    """Quality counters for one resolution mechanism."""

    provenance: str
    accepted: int = 0
    rejected: int = 0
    escalated: int = 0
    later_probe_failures: int = 0
    later_test_failures: int = 0
    #: Accepted resolutions done by a human (provenance="manual") — the proxy
    #: for "manual correction" (#idea 11). A manual resolution is one where the
    #: model couldn't do it and a human did.
    manual_corrections: int = 0
    #: Accepted resolutions via exact reuse (#idea 11) — how many conflicts were
    #: solved by replaying a prior accepted resolution verbatim. Distinct from
    #: the total accepted count so you can see reuse's hit rate.
    reuse_hits: int = 0

    @property
    def total(self) -> int:
        # RR15-05: rejected outcomes count — the old accepted+escalated
        # total made a 90%-rejected mechanism read as 100% accepted.
        return self.accepted + self.rejected + self.escalated

    @property
    def accept_rate(self) -> float:
        return (self.accepted / self.total) if self.total else 0.0

    @property
    def reject_rate(self) -> float:
        # RF-20: the rejection ledger beside the acceptance rate — a
        # mechanism's rejects are its repair-loop cost, and RR15-05's
        # honest total deserves the mirror display.
        return (self.rejected / self.total) if self.total else 0.0


@dataclass(frozen=True)
class MetricsReport:
    """Per-mechanism quality metrics over the corpus."""

    by_mechanism: dict[str, MechanismStats] = field(default_factory=dict)
    legacy_count: int = 0  # experiences with no provenance (pre-step-8 data)
    #: RR42-17: rows the store's barrier dropped as unreadable (the
    #: store's count_unreadable(), RR38-50) — rates are computed over
    #: the readable subset, so the report must name the rest
    unreadable: int = 0

    def get(self, provenance: str) -> MechanismStats:
        return self.by_mechanism.get(
            provenance, MechanismStats(provenance=provenance)
        )

    def render_table(self) -> str:
        """A human-readable text table (for the CLI + dry-run report).

        Answers the question: "Is history-augmented LLM actually better than
        plain LLM on this repo?" Compare the accept_rate + failure columns
        between plain_llm and history_augmented_llm rows.
        """
        lines = ["Per-mechanism quality metrics:"]
        # RR20-30: the rejection ledger rides the display — RR15-05
        # added `rejected`/`reject_rate` to the data model ("the mirror
        # display") but the table never carried the columns: a 50%
        # accept rate was indistinguishable between escalations and
        # direct validator rejections (the repair-loop cost).
        header = (
            f"  {'mechanism':<24} {'accept':>7} {'rej':>5} {'esc':>4} "
            f"{'man':>4} {'reuse':>6} {'probe_f':>8} {'test_f':>7} "
            f"{'rate':>6} {'rej%':>6}"
        )
        lines.append(header)
        lines.append("  " + "-" * (len(header) - 2))
        any_row = False
        # RR26-35: STANDARD order first, then every FUTURE/unknown
        # bucket sorted — compute_metrics deliberately buckets unknown
        # provenances ("so it's visible"), but the renderer iterated
        # the closed enumeration only: a custom/future mechanism was
        # INVISIBLE, and a corpus of only-unknown provenances rendered
        # '(no recorded resolutions yet)' with hundreds bucketed.
        _all_provs = list(PROVENANCE_VALUES) + sorted(
            k for k in self.by_mechanism
            if k not in PROVENANCE_VALUES)
        for prov in _all_provs:
            stats = self.by_mechanism.get(prov)
            if stats is None or stats.total == 0:
                continue
            any_row = True
            lines.append(
                f"  {provenance_label(prov):<24} {stats.accepted:>7} "
                f"{stats.rejected:>5} {stats.escalated:>4} "
                f"{stats.manual_corrections:>4} "
                f"{stats.reuse_hits:>6} {stats.later_probe_failures:>8} "
                f"{stats.later_test_failures:>7} {stats.accept_rate:>5.0%} "
                f"{stats.reject_rate:>5.0%}"
            )
        if self.legacy_count:
            lines.append(f"  {'(legacy/unknown)':<24} {self.legacy_count:>7}")
        if not any_row and not self.legacy_count:
            lines.append("  (no recorded resolutions yet)")
        if self.unreadable:
            # RR42-17: count-and-name — a drifted corpus must not read
            # "100% accept rate" over a minority of its rows, silently
            lines.append(
                f"  ({self.unreadable} unreadable row(s) skipped — the "
                f"rates above cover the readable rows only)")
        return "\n".join(lines)


def _is_later_probe_failure(feats: dict) -> bool:
    """An accepted experience whose future-apply probe later failed."""
    # The probe result is journaled on the experience's features when available.
    probe_applies = feats.get("future_apply_probe_applies")
    probe_probed = feats.get("future_apply_probe_probed")
    return probe_probed is True and probe_applies is False


def _is_later_test_failure(feats: dict) -> bool:
    """An accepted experience whose step-level tests later failed."""
    return feats.get("tests_passed") is False


def compute_metrics(store: "ExperienceStore | None") -> MetricsReport:
    """Aggregate the corpus into per-mechanism quality metrics.

    Pure function of the store — reads each experience, buckets by provenance,
    and counts accepts/escalations/later-failures. Returns an empty report when
    the store is None or empty. Never raises.
    """
    if store is None:
        return MetricsReport()
    try:
        by_mech: dict[str, MechanismStats] = {}
        legacy = 0
        for exp in store:
            prov = exp.provenance or LEGACY_PROVENANCE
            feats = exp.validator_features or {}
            if prov == LEGACY_PROVENANCE or prov not in PROVENANCE_VALUES:
                # Unknown/legacy provenance — count separately, don't bucket.
                if prov == LEGACY_PROVENANCE:
                    legacy += 1
                else:
                    # A future unknown value: bucket it too so it's visible.
                    cur = by_mech.get(prov, MechanismStats(provenance=prov))
                    if exp.outcome == "accepted":
                        cur = _bump(cur, "accepted")
                        # RR26-35: later-failure tracking rides the
                        # unknown bucket too — a custom mechanism's
                        # regression rate is exactly the number an
                        # evaluation needs (the manual/reuse counters
                        # stay standard-only: they key on specific
                        # provenances)
                        if _is_later_probe_failure(feats):
                            cur = _bump(cur, "later_probe_failures")
                        if _is_later_test_failure(feats):
                            cur = _bump(cur, "later_test_failures")
                    elif exp.outcome == "rejected":
                        cur = _bump(cur, "rejected")
                    elif exp.outcome == "escalated":
                        cur = _bump(cur, "escalated")
                    by_mech[prov] = cur
                continue
            cur = by_mech.get(prov, MechanismStats(provenance=prov))
            if exp.outcome == "accepted":
                cur = _bump(cur, "accepted")
                if _is_later_probe_failure(feats):
                    cur = _bump(cur, "later_probe_failures")
                if _is_later_test_failure(feats):
                    cur = _bump(cur, "later_test_failures")
                # Manual corrections (#idea 11): accepted resolutions done by a
                # human (provenance="manual") are the proxy for corrections.
                if prov == "manual":
                    cur = _bump(cur, "manual_corrections")
                # Reuse hits (#idea 11): accepted via exact reuse, counted
                # distinctly so the table shows reuse's hit rate.
                if prov == "exact_history_reuse":
                    cur = _bump(cur, "reuse_hits")
            elif exp.outcome == "rejected":
                cur = _bump(cur, "rejected")
            elif exp.outcome == "escalated":
                cur = _bump(cur, "escalated")
            by_mech[prov] = cur
        # RR42-17: the store's barrier drops unreadable rows from
        # __iter__ and counts them for exactly this consumer
        _unreadable = 0
        _count = getattr(store, "count_unreadable", None)
        if callable(_count):
            try:
                _unreadable = int(_count() or 0)
            except Exception:  # noqa: BLE001 — the count is advisory
                _unreadable = 0
        return MetricsReport(by_mechanism=by_mech, legacy_count=legacy,
                             unreadable=_unreadable)
    except ValueError:
        # RR35-26: _bump's DELIBERATELY-loud programming error (a
        # counter name that is not a MechanismStats field — RR26-35)
        # re-raises AHEAD of the advisory blanket: the blanket used
        # to catch it and wipe the whole report to empty — the exact
        # zero-signal failure RR26-35's comment names as the disease
        # the loudness exists to prevent.
        raise
    except Exception:  # noqa: BLE001 - metrics are advisory
        return MetricsReport()


def _bump(stats: MechanismStats, field_name: str) -> MechanismStats:
    """Return a copy of ``stats`` with one counter incremented (frozen dataclass)."""
    vals = {
        "provenance": stats.provenance,
        "accepted": stats.accepted,
        "rejected": stats.rejected,
        "escalated": stats.escalated,
        "later_probe_failures": stats.later_probe_failures,
        "later_test_failures": stats.later_test_failures,
        "manual_corrections": stats.manual_corrections,
        "reuse_hits": stats.reuse_hits,
    }
    # RR26-35: a caller passing a counter name that is not one of
    # the dataclass's own fields is a PROGRAMMING error — the old
    # KeyError fell into compute_metrics' advisory blanket and wiped
    # the whole report to empty (zero signal). Loud, by name, at the
    # unit's own door. (The blueprint's silent skip was rejected: a
    # typo'd counter silently no-opping is data loss without signal.)
    if field_name not in vals:
        raise ValueError(
            f"_bump: {field_name!r} is not a MechanismStats counter "
            f"(known: {sorted(k for k in vals if k != 'provenance')})")
    vals[field_name] = vals[field_name] + 1
    return MechanismStats(**vals)
