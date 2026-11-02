"""M9 / SA19 (S29-313f, M9-X): HISTORICAL-RESOLUTION
COMPARISON — C != historical H is not automatically wrong:
run the probes against BOTH (C may preserve both sides while
H loses behavior). The evaluator becomes historical similarity
+ build/test + obligation preservation + semantic witnesses —
NOT one golden-file metric.

THE POINT: a historical resolution (the repo's own previous
answer to a similar conflict) is EVIDENCE, never the verdict.
Golden-file comparison — "the candidate differs from the
historical answer, therefore wrong" — fails exactly when this
system is most valuable: the history lost behavior (a
hand-merged drop), and the candidate preserved it. The
comparison runs the SAME probe stream against the same S/R/T
anchors with C on one run and H on the other, and judges the
PAIR:

  C_PRESERVES_H_LOSES   the candidate kept behaviors the
                        history dropped — the golden file
                        would have called this WRONG; the
                        behavioral evidence says the CANDIDATE
                        is better (the registration's headline)
  H_PRESERVES_C_LOSES   the mirror — the history kept what
                        the candidate lost; a real finding
                        against C
  EQUIVALENT            same losses, same keeps — the
                        historical similarity metric is sound
                        here
  BOTH_CLEAN            neither lost anything
  BOTH_LOSE             both dropped the same behaviors —
                        equally wrong, honestly named

Per-probe rows keep the FINDING granular (which behavior,
which shape), and the report carries the evaluator's four rows
verbatim — historical similarity, build/test, obligation
preservation, semantic witnesses — with the semantic row fed
by the probe pairs (the other three ride as caller-supplied
summaries; this module does not pretend to run builds).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from capybase.counterexample import Counterexample
from capybase.differ import (
    LossShape,
    _LOSS_SHAPES,
    differential_run,
)
from capybase.semantic_assurance import BehaviorVersion


class Finding(Enum):
    """The per-probe comparison of C's verdict against H's."""

    C_PRESERVES_H_LOSES = "c_preserves_h_loses"
    H_PRESERVES_C_LOSES = "h_preserves_c_loses"
    EQUIVALENT = "equivalent"       # same loss shape on both
    BOTH_CLEAN = "both_clean"
    BOTH_LOSE = "both_lose"         # differing loss shapes


@dataclass(frozen=True)
class ProbePair:
    """One probe's verdicts on both sides."""

    probe_id: str
    c_shape: LossShape
    h_shape: LossShape

    def to_dict(self) -> dict:
        return {"probe_id": self.probe_id,
                "c": self.c_shape.value,
                "h": self.h_shape.value}

    @classmethod
    def from_dict(cls, d: dict) -> "ProbePair":
        if not isinstance(d, dict):
            raise ValueError(
                f"probe pair must be a dict, got "
                f"{type(d).__name__}")
        for required in ("probe_id", "c", "h"):
            if required not in d:
                raise ValueError(
                    f"probe pair is missing the required field "
                    f"{required!r} — a truncated entry is "
                    f"garbled, not defaulted")
        if not isinstance(d["probe_id"], str):
            raise ValueError("probe pair probe_id must be a "
                             "string")
        shapes = []
        for field in ("c", "h"):
            try:
                shapes.append(LossShape(d[field]))
            except ValueError:
                raise ValueError(
                    f"probe pair {field} {d[field]!r} is not a "
                    f"LossShape value")
        return cls(probe_id=d["probe_id"], c_shape=shapes[0],
                   h_shape=shapes[1])

    @property
    def finding(self) -> Finding:
        c_loss = self.c_shape in _LOSS_SHAPES
        h_loss = self.h_shape in _LOSS_SHAPES
        if not c_loss and not h_loss:
            return Finding.BOTH_CLEAN
        # the names say who PRESERVED and who LOST: C kept the
        # behavior (no C loss) while H dropped it (an H loss)
        # is C_PRESERVES_H_LOSES — the branch the live probe
        # caught inverted
        if h_loss and not c_loss:
            return Finding.C_PRESERVES_H_LOSES
        if c_loss and not h_loss:
            return Finding.H_PRESERVES_C_LOSES
        if self.c_shape is self.h_shape:
            return Finding.EQUIVALENT
        return Finding.BOTH_LOSE


@dataclass(frozen=True)
class ComparisonReport:
    """The pair comparison, granular to the probe, with the
    evaluator's four rows — the registration's point: the
    evaluator is FOUR kinds of evidence, not one golden-file
    metric. The semantic row is computed here; similarity,
    build/test, and obligation preservation ride as the
    caller's summaries."""

    probe_pairs: tuple              # ProbePair, stream order
    counterexamples_c: tuple = ()   # the candidate's losses
    counterexamples_h: tuple = ()   # the history's losses
    similarity: str = ""            # the caller's metric note
    build_test: str = ""            # the caller's gate note
    obligations: str = ""           # the caller's note

    @property
    def findings(self) -> dict:
        out: dict = {}
        for pair in self.probe_pairs:
            key = pair.finding.value
            out[key] = out.get(key, 0) + 1
        return out

    @property
    def golden_file_disagrees(self) -> bool:
        """True when the golden-file metric would flag this
        candidate (C differs from H) but the behavioral
        evidence favors C — the registration's headline
        shape, nameable per report."""
        return any(pair.finding is
                   Finding.C_PRESERVES_H_LOSES
                   for pair in self.probe_pairs)

    def to_dict(self) -> dict:
        return {
            "probes": [
                {"probe_id": p.probe_id,
                 "c": p.c_shape.value,
                 "h": p.h_shape.value,
                 "finding": p.finding.value}
                for p in self.probe_pairs],
            "counterexamples_c": [c.to_dict()
                                  for c in
                                  self.counterexamples_c],
            "counterexamples_h": [c.to_dict()
                                  for c in
                                  self.counterexamples_h],
            "evaluator": {
                "historical_similarity": self.similarity,
                "build_test": self.build_test,
                "obligation_preservation": self.obligations,
                "semantic_witnesses": self.findings,
            },
        }

    @classmethod
    def from_dict(cls, d: dict) -> "ComparisonReport":
        if not isinstance(d, dict):
            raise ValueError(
                f"comparison report must be a dict, got "
                f"{type(d).__name__}")
        probes_raw = d.get("probes")
        if not isinstance(probes_raw, list):
            raise ValueError(
                "comparison report probes must be a list")
        pairs = []
        for entry in probes_raw:
            if not isinstance(entry, dict):
                raise ValueError(
                    f"comparison probe entry must be a dict, "
                    f"got {type(entry).__name__}")
            pair = ProbePair.from_dict(entry)
            # the stored finding must AGREE with the pair — a
            # tampered finding is rejected, not carried
            if entry.get("finding") != pair.finding.value:
                raise ValueError(
                    f"probe pair {pair.probe_id}'s stored "
                    f"finding {entry.get('finding')!r} does "
                    f"not agree with its shapes "
                    f"({pair.finding.value}) — a garbled or "
                    f"tampered row")
            pairs.append(pair)
        cx_c_raw = d.get("counterexamples_c", [])
        cx_h_raw = d.get("counterexamples_h", [])
        if not isinstance(cx_c_raw, list) \
                or not isinstance(cx_h_raw, list):
            raise ValueError(
                "comparison report counterexamples must be "
                "lists")
        evaluator = d.get("evaluator", {})
        if not isinstance(evaluator, dict):
            raise ValueError(
                "comparison report evaluator must be a dict")
        notes = {}
        for field, key in (("similarity",
                            "historical_similarity"),
                           ("build_test", "build_test"),
                           ("obligations",
                            "obligation_preservation")):
            value = evaluator.get(key, "")
            if not isinstance(value, str):
                raise ValueError(
                    f"comparison report evaluator.{key} must "
                    f"be a string")
            notes[field] = value
        return cls(
            probe_pairs=tuple(pairs),
            counterexamples_c=tuple(
                Counterexample.from_dict(x)
                for x in cx_c_raw),
            counterexamples_h=tuple(
                Counterexample.from_dict(x)
                for x in cx_h_raw),
            similarity=notes["similarity"],
            build_test=notes["build_test"],
            obligations=notes["obligations"])


def _one_run(git, probes, versions, candidate_oid,
             top_k, timeout):
    from capybase.semantic_assurance import \
        BehaviorVersion as BV
    run_versions = dict(versions)
    run_versions[BV.CANDIDATE] = candidate_oid
    return differential_run(git, probes,
                            versions=run_versions,
                            top_k=top_k, timeout=timeout)


def compare_with_history(git, probes, *, versions: dict,
                         candidate_oid: str,
                         historical_oid: str,
                         top_k: int = 8,
                         timeout: float = 60.0,
                         similarity: str = "",
                         build_test: str = "",
                         obligations: str = "") \
        -> ComparisonReport:
    """Run the SAME probe stream twice against the same S/R/T
    anchors — once with the candidate as C, once with the
    historical resolution as C — and judge the pair per probe.
    Raises on missing anchors, on a candidate/historical collision
    (comparing a tree to itself teaches nothing), and on degenerate
    top_k/timeout configuration (RR26-33 — loud at the door, never a
    crashed differential run downstream)."""
    # RR26-33: a JSON round-trip hands back STRING keys
    # ({'source': oid, ...}) — the anchor check read them as missing
    # though the caller supplied everything. Tolerant coercion: a
    # parseable enum VALUE rides as its member; anything else keeps
    # its raw key so the anchor error below names what is missing.
    norm_versions = {}
    for k, v in (versions or {}).items():
        if isinstance(k, str):
            try:
                k = BehaviorVersion(k)
            except ValueError:
                pass
        norm_versions[k] = v
    versions = norm_versions
    # RR26-33: misconfiguration is LOUD here (the function's own
    # style — it raises on missing anchors): a non-positive or bool
    # top_k, a non-finite or non-positive timeout, must refuse at
    # the door, not crash a git differential run downstream.
    if (isinstance(top_k, bool) or not isinstance(top_k, int)
            or top_k <= 0):
        raise ValueError(
            f"top_k must be a positive int, got {top_k!r}")
    if (isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or timeout <= 0 or timeout != timeout):
        raise ValueError(
            f"timeout must be a finite positive number, got "
            f"{timeout!r}")
    for anchor in (BehaviorVersion.SOURCE,
                   BehaviorVersion.REPLAY,
                   BehaviorVersion.TARGET):
        if anchor not in versions:
            raise ValueError(
                f"the comparison needs the {anchor.value} "
                f"anchor")
    if candidate_oid == historical_oid:
        raise ValueError(
            "the candidate and the historical resolution are "
            "the same tree — a comparison against itself "
            "teaches nothing")
    # RR16-61: materialize ONCE — a generator/stream input (probe
    # discovery is streaming) exhausted on the first _one_run left
    # the historical run an empty stream and the pair walk below
    # KeyError'd on every probe. The defensive .get rides: a probe
    # that diverges or fails on ONE side yields no record there, and
    # a missing counterpart is a probe without a pair, not a crash
    # that loses the whole comparison's telemetry.
    probe_list = tuple(probes)
    c_run = _one_run(git, probe_list, versions, candidate_oid,
                     top_k, timeout)
    h_run = _one_run(git, probe_list, versions, historical_oid,
                     top_k, timeout)
    h_by_probe = {record.probe_id: record
                  for record in h_run.records}
    c_by_probe = {record.probe_id: record
                  for record in c_run.records}
    # RR20-09: SYMMETRIC pairing — the old inner join driven by
    # c_run.records dropped every unilateral record (a probe that
    # timed out or crashed on ONE side simply vanished from the
    # report): a candidate failing 10 of 50 probes scored 100%
    # parity over the 40 survivors. A missing side rides as
    # NOT_RELATABLE — the SA19 boundary law already gives it its
    # honest verdict (no authority is not a loss; a one-sided loss
    # still names its side), and the pair is now VISIBLE in the
    # telemetry instead of silently truncated away.
    pairs = []
    for pid in sorted(set(c_by_probe) | set(h_by_probe)):
        c_rec = c_by_probe.get(pid)
        h_rec = h_by_probe.get(pid)
        pairs.append(ProbePair(
            probe_id=pid,
            c_shape=(LossShape(c_rec.shape) if c_rec is not None
                     else LossShape.NOT_RELATABLE),
            h_shape=(LossShape(h_rec.shape) if h_rec is not None
                     else LossShape.NOT_RELATABLE)))
    return ComparisonReport(
        probe_pairs=tuple(pairs),
        counterexamples_c=tuple(c_run.candidates),
        counterexamples_h=tuple(h_run.candidates),
        similarity=similarity, build_test=build_test,
        obligations=obligations)
