"""M14-6 (S30-94): THE FROZEN SIBLING BENCHMARK — the four-way
examples harvested from the real corpus's merges (stable
evaluation truth): per case, the mined repeated sites of the
topic's edit (S0->S1 = base->replayed at the path) correlated
against the evolved target and the AUTHORITATIVE human resolution
(T0 = current, T1 = expected_resolved) — the registration's
FrozenSiblingBenchmarkExample, sharing the runtime schema so M14
evaluates on the same evidence it would build live.

THE BENCHMARK'S TRUTH: the corpus case IS a four-way candidate
per path — the topic's edit (S0->S1), the evolved target (T0),
and the human merge as the OBSERVED realization (T1, adapted or
clean — the human's resolution is the AUTHORITATIVE tier). Sites
in the cleanly-merged regions correlate as clean realizations;
sites inside the conflicted region yield the ADAPTATION evidence
(the human's resolution at a site the machine could not).

NO MODEL CALLS: pure text reads over the loaded corpus. The
harvest is REGENERABLE (the manifest sha-stamps the content; the
corpus is the source of truth).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from capybase.sibling_evidence import (
    CORRELATED,
    correlate_sites,
    mine_repeated_sites,
)

#: the harvest's size bound (lines): difflib is quadratic-ish —
#: the corpus's giant marker files (>48K) would grind for
#: minutes per case (the first unbounded run's find); the SAME
#: class of bound as the harness's size guard, honestly counted
#: in the census as oversized, never silently dropped
MAX_LINES = 20_000


@dataclass
class BenchmarkRow:
    """One frozen four-way example, content-addressed."""

    case_id: str
    path: str
    s0: str
    s1: str
    t0: str
    t1: str
    correspondence: tuple
    row_id: str = ""

    def finalize(self) -> "BenchmarkRow":
        self.row_id = hashlib.sha256(
            "|".join((self.case_id, self.path, self.s0, self.s1,
                      self.t0, self.t1)).encode()).hexdigest()[:16]
        return self


@dataclass
class BenchmarkCensus:
    """The harvest's census — every outcome counted."""

    cases: int = 0
    cases_with_sites: int = 0
    rows: int = 0
    outcomes: dict = field(default_factory=dict)
    cases_without_sites: int = 0


def harvest_case(case) -> "tuple[BenchmarkCensus, list]":
    """One case's harvest: mine the repeated sites of the topic's
    edit (base->replayed at the conflict path), correlate each
    against (current, expected_resolved). The case's shape is the
    loader's (RealWorldCase); the texts are the four-way
    candidate."""
    census = BenchmarkCensus(cases=1)
    if max(len(case.base.splitlines()),
           len(case.replayed.splitlines()),
           len(case.current.splitlines()),
           len(case.expected_resolved.splitlines())) > MAX_LINES:
        census.cases_without_sites = 1
        census.outcomes = {"oversized": 1}
        return census, []
    report = mine_repeated_sites(case.path, case.base,
                                 case.replayed)
    if report.ambiguous or not report.sites:
        census.cases_without_sites = 1
        return census, []
    census.cases_with_sites = 1
    corr = correlate_sites(report, case.current,
                           case.expected_resolved)
    census.outcomes = dict(corr.outcomes)
    census.rows = len(corr.examples)
    rows = []
    for ex in corr.examples:
        rows.append(BenchmarkRow(
            case_id=case.id, path=case.path,
            s0=ex.s0, s1=ex.s1, t0=ex.t0, t1=ex.t1,
            correspondence=tuple(ex.correspondence)).finalize())
    return census, rows


def harvest_corpus(cases, limit: "int | None" = None) -> dict:
    """The full harvest: per-case censuses folded, the rows
    content-addressed, the manifest sha-stamped (REGENERABLE —
    the corpus is the source of truth; the manifest is the frozen
    evaluation truth)."""
    total = BenchmarkCensus()
    rows: list = []
    for case in cases[:limit] if limit else cases:
        c, r = harvest_case(case)
        total.cases += c.cases
        total.cases_with_sites += c.cases_with_sites
        total.cases_without_sites += c.cases_without_sites
        total.rows += c.rows
        for k, v in c.outcomes.items():
            total.outcomes[k] = total.outcomes.get(k, 0) + v
        rows.extend(r)
    rows.sort(key=lambda r: r.row_id)          # stable order
    # THE S30-94b DEDUP (the probe's find: the same four-way
    # CONTENT observed at multiple ordinals — identical
    # six-tuples — rode as repeated rows; the evaluation truth's
    # rows are UNIQUE content, the duplicate observations counted
    # honestly in the manifest)
    seen: dict = {}
    duplicates = 0
    for r in rows:
        if r.row_id in seen:
            duplicates += 1
        else:
            seen[r.row_id] = r
    rows = list(seen.values())
    manifest = {
        "cases": total.cases,
        "cases_with_sites": total.cases_with_sites,
        "cases_without_sites": total.cases_without_sites,
        "rows": total.rows,
        "unique_rows": len(rows),
        "duplicate_rows_dropped": duplicates,
        "outcomes": dict(sorted(total.outcomes.items())),
        "rows_sha": hashlib.sha256(
            json.dumps([r.row_id for r in rows]).encode()
        ).hexdigest()[:16],
    }
    return {"manifest": manifest, "rows": rows}
