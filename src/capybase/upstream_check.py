"""M8 / RP6 (S29-313b, M8-G): ALREADY-UPSTREAM / SUBSUMED DETECTION
as a subsystem — the evidence source behind every ALREADY_SATISFIED
claim and the whole-commit skip ("12/12 ALREADY_SATISFIED -> EMPTY
COMMIT/SKIP").

THE FIVE EVIDENCE LEVELS (the draft's enumeration, verbatim), and
the chain CLIMBS them strongest-first — the first level that proves
wins:

  1. PATCH_ID_EQUIVALENCE — git patch-id equivalence: the commit's
     diff already exists upstream, byte-for-byte (commit-level; it
     proves every obligation at once).
  2. EXACT_POSTIMAGE — T holds the obligation's postimage verbatim
     as a contiguous line block (presence of the exact effect,
     anywhere in the file — upstream may have landed it elsewhere).
  3. MAPPED_TRANSFORMATION — T holds the postimage under an accepted
     old->new rewrite (the transport-plus-transform effect present).
  4. REPOSITORY_EVOLUTION — a proven target evolution subsumes the
     effect; the OBSOLETE_WITH_PROOF strong-evidence bar (RP2's
     meets_obsolete_bar, reused verbatim — proven evolution PLUS
     subsumption, never "failed to locate").
  5. VALIDATION_EVIDENCE — a validation run over T demonstrates the
     effect present (the markers: "validation passed" AND "the
     effect is present").

SATISFIED REQUIRES THE PROOF CHAIN, NEVER ABSENCE-OF-DIFFERENCE
ALONE: an unchanged region, a missing old form, or "no difference
after the change" is NOT a level. The doctrine is structural, not
prose — every level's claim is re-checkable from primitives (the
patch-id set, the target texts, the rewrite, the bars), so a
verdict resting on absence-of-difference cannot be EXPRESSED, let
alone pass :func:`verify_upstream_report`.

P55/P57: construction validates (the checker never claims without
its level's inputs); the verifier re-checks every claim
INDEPENDENTLY from primitives. Unproven is a quiet decline inside
the report (satisfied=False, no level) — the honest fall-through
to the plan's own classification; observability of the decline in
the live flow is RP13's funnel seam, not this layer's.

THE SEAM: ``UpstreamReport.satisfied_oids`` is the evidence-backed
input to RP2's ``satisfied_oids``; the wiring (and the journal
events) is the integration arc's (RP16+), not this module's.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from capybase.replay_plan import meets_obsolete_bar

#: L5's required markers — a validation claim must say the run
#: PASSED and that THE EFFECT IS PRESENT; either alone is a decline.
_VALIDATION_PASSED_MARKER = "validation passed"
_VALIDATION_PRESENT_MARKER = "the effect is present"


class UpstreamEvidenceLevel(Enum):
    """The five levels, strongest (byte-level, cheapest) first."""

    PATCH_ID_EQUIVALENCE = "patch_id_equivalence"
    EXACT_POSTIMAGE = "exact_postimage"
    MAPPED_TRANSFORMATION = "mapped_transformation"
    REPOSITORY_EVOLUTION = "repository_evolution"
    VALIDATION_EVIDENCE = "validation_evidence"


def meets_validation_bar(evidence: tuple[str, ...]) -> bool:
    """L5's bar, one place: both markers present."""
    joined = "\n".join(evidence or ())
    return (_VALIDATION_PASSED_MARKER in joined
            and _VALIDATION_PRESENT_MARKER in joined)


@dataclass(frozen=True)
class UpstreamVerdict:
    """One obligation's upstream check. The structured fields carry
    what the verifier re-checks; ``via`` is prose, never parsed."""

    obligation_id: str
    satisfied: bool
    level: "UpstreamEvidenceLevel | None" = None
    via: str = ""                     # human summary, never parsed
    #: the proven block's location (path, 1-based inclusive range)
    where: "tuple[str, int, int] | None" = None
    #: the evolution pair behind L3/L4 (old, new)
    symbols: "tuple[str, str] | None" = None
    #: L1's matching upstream patch-id
    patch_id: str = ""
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class UpstreamReport:
    """The commit-level result: one verdict per obligation, the
    commit's patch-id context, and the skip decision."""

    verdicts: tuple[UpstreamVerdict, ...]
    patch_id: str = ""
    upstream_patch_ids: frozenset[str] = frozenset()

    @property
    def satisfied_oids(self) -> list[str]:
        """The evidence-backed input to RP2's ``satisfied_oids``."""
        return [v.obligation_id for v in self.verdicts
                if v.satisfied]

    @property
    def skip_commit(self) -> bool:
        """EMPTY COMMIT/SKIP only when EVERY obligation is proven —
        and never for an empty ledger (0/0 skips nothing)."""
        return bool(self.verdicts) and all(
            v.satisfied for v in self.verdicts)

    @property
    def summary(self) -> str:
        """The draft's output phrase, computed never presumed."""
        n = sum(1 for v in self.verdicts if v.satisfied)
        total = len(self.verdicts)
        text = f"{n}/{total} ALREADY_SATISFIED"
        if self.skip_commit:
            return f"{text} -> EMPTY COMMIT/SKIP"
        return text


def _lines(text: str) -> list[str]:
    return (text or "").split("\n")


def _find_block(hay: list[str], block) -> "tuple[int, int] | None":
    """Contiguous line-wise containment; 1-based inclusive range.
    An empty block never proves anything."""
    block = list(block or ())
    if not block:
        return None
    n = len(block)
    for i in range(len(hay) - n + 1):
        if hay[i:i + n] == block:
            return (i + 1, i + n)
    return None


def _rewrite(lines, old: str, new: str) -> tuple[str, ...]:
    """Word-boundary rewrite (the S29-273 doctrine)."""
    pat = re.compile(rf"\b{re.escape(old)}\b")
    return tuple(pat.sub(new, ln) for ln in lines)


def _uses_symbol(lines, symbol: str) -> bool:
    """Word-boundary symbol reference (the S29-273 doctrine)."""
    if not symbol:
        return False
    pat = re.compile(rf"\b{re.escape(symbol)}\b")
    return any(pat.search(ln) for ln in (lines or ()))


def check_obligation_upstream(obligation, *, target_texts,
                              upstream_patch_id: str = "",
                              transformations=(),
                              subsumption_proof=None,
                              validation_evidence=None) \
        -> UpstreamVerdict:
    """Climb the five levels strongest-first for one obligation;
    the first level that proves wins, and an unproven obligation
    declines quietly (no level, no skip weight).

    Scoping conventions (the commit-level wrapper owns both):
    ``upstream_patch_id`` is the ALREADY-MATCHED id (matched-ness
    against the set is check_commit_upstream's job; the verifier
    re-checks it); ``transformations`` are the obligation's OWN
    (the wrapper scopes by obligation_id — the claim itself needs
    only the postimage to use the old form)."""
    oid = obligation.obligation_id
    target_lines = _lines(target_texts.get(obligation.path))

    # L1 — patch-id equivalence (computed once per commit; the
    # caller passes the matching upstream id down)
    if upstream_patch_id:
        return UpstreamVerdict(
            oid, True,
            level=UpstreamEvidenceLevel.PATCH_ID_EQUIVALENCE,
            via=f"patch-id matches upstream "
                f"{upstream_patch_id[:12]}",
            patch_id=upstream_patch_id,
            evidence=(f"commit patch-id equals upstream "
                      f"{upstream_patch_id}",))

    # L2 — the exact postimage, verbatim, anywhere in T's file
    hit = _find_block(target_lines, obligation.postimage)
    if hit is not None:
        return UpstreamVerdict(
            oid, True,
            level=UpstreamEvidenceLevel.EXACT_POSTIMAGE,
            via=f"postimage verbatim at {obligation.path}:"
                f"{hit[0]}-{hit[1]}",
            where=(obligation.path, hit[0], hit[1]),
            evidence=(f"target {obligation.path} holds the "
                      f"postimage verbatim "
                      f"(lines {hit[0]}-{hit[1]})",))

    # L3 — the postimage under an accepted old->new rewrite. Only a
    # transformation whose old form the postimage actually uses can
    # adapt it (a bystander rewrite is a no-op, not a mapping).
    for t in transformations:
        old, new = t.old_symbol, t.new_symbol
        if not _uses_symbol(obligation.postimage, old):
            continue
        adapted = _rewrite(obligation.postimage, old, new)
        hit = _find_block(target_lines, adapted)
        if hit is not None:
            return UpstreamVerdict(
                oid, True,
                level=UpstreamEvidenceLevel.MAPPED_TRANSFORMATION,
                via=f"mapped {old}->{new} at {obligation.path}:"
                    f"{hit[0]}-{hit[1]}",
                where=(obligation.path, hit[0], hit[1]),
                symbols=(old, new),
                evidence=(f"target {obligation.path} holds the "
                          f"mapped transformation {old}->{new} "
                          f"(lines {hit[0]}-{hit[1]})",))

    # L4 — repository-derived evolution subsumption; the
    # OBSOLETE_WITH_PROOF bar (weak proofs decline, never satisfy)
    if subsumption_proof is not None \
            and meets_obsolete_bar(tuple(subsumption_proof)):
        old, new = _symbols_from(subsumption_proof)
        return UpstreamVerdict(
            oid, True,
            level=UpstreamEvidenceLevel.REPOSITORY_EVOLUTION,
            via=f"evolution {old}->{new} subsumes the effect"
            if old else "repository evolution subsumes the effect",
            symbols=(old, new) if old else None,
            evidence=tuple(subsumption_proof))

    # L5 — validation evidence over T (both markers required)
    if validation_evidence is not None \
            and meets_validation_bar(tuple(validation_evidence)):
        return UpstreamVerdict(
            oid, True,
            level=UpstreamEvidenceLevel.VALIDATION_EVIDENCE,
            via="validation demonstrates the effect present",
            evidence=tuple(validation_evidence))

    # unproven: the honest decline — an unchanged region or a
    # missing old form was never a level
    return UpstreamVerdict(oid, False)


def _symbols_from(proof) -> "tuple[str, str]":
    """(old, new) parsed from a subsumption proof's 'proven
    evolution: old -> new' line, when present — display only; the
    verifier's L4 bar is meets_obsolete_bar, never this parse."""
    m = re.search(r"proven evolution:\s*(\w+)\s*->\s*(\w+)",
                  "\n".join(proof or ()))
    return (m.group(1), m.group(2)) if m else ("", "")


def check_commit_upstream(obligations, *, patch_id: str = "",
                          upstream_patch_ids=(), target_texts=None,
                          transformations=(),
                          subsumption_proofs=None,
                          validation_evidence=None) -> UpstreamReport:
    """The commit-level check: L1 once for every obligation, then
    the per-obligation climb. Deterministic (input order)."""
    target_texts = dict(target_texts or {})
    upstream = frozenset(upstream_patch_ids or ())
    subsumption_proofs = dict(subsumption_proofs or {})
    validation_evidence = dict(validation_evidence or {})
    # L1 is commit-scoped: one match proves every obligation at
    # once (the whole commit already exists upstream)
    matched = patch_id if patch_id and patch_id in upstream else ""
    verdicts = tuple(
        check_obligation_upstream(
            o, target_texts=target_texts,
            upstream_patch_id=matched,
            transformations=[t for t in transformations
                             if t.obligation_id == o.obligation_id],
            subsumption_proof=subsumption_proofs.get(
                o.obligation_id),
            validation_evidence=validation_evidence.get(
                o.obligation_id))
        for o in obligations)
    return UpstreamReport(verdicts=verdicts, patch_id=patch_id,
                          upstream_patch_ids=upstream)


def verify_upstream_report(report: UpstreamReport, obligations, *,
                           target_texts=None,
                           upstream_patch_ids=None) -> list[str]:
    """The P57 judge: every SATISFIED claim re-checked
    INDEPENDENTLY from primitives — the level's structural
    evidence, recomputed, never the prose. One reason rejects the
    whole report."""
    reasons: list[str] = []
    target_texts = dict(target_texts or {})
    upstream = (frozenset(upstream_patch_ids)
                if upstream_patch_ids is not None
                else report.upstream_patch_ids)
    by_id = {o.obligation_id: o for o in obligations}
    seen: set[str] = set()

    for v in report.verdicts:
        oid = v.obligation_id
        if oid in seen:
            reasons.append(f"{oid}: duplicate verdict")
        seen.add(oid)
        if oid not in by_id:
            reasons.append(f"{oid}: verdict for an unknown "
                           f"obligation")
            continue
        o = by_id[oid]
        if not v.satisfied:
            if v.level is not None or v.via or v.evidence:
                reasons.append(f"{oid}: declined verdict carries "
                               f"proof-shaped residue")
            continue
        if v.level is None or not v.evidence:
            reasons.append(f"{oid}: satisfied without a level's "
                           f"evidence — absence-of-difference is "
                           f"not a level")
            continue
        # the independent per-level re-check, from primitives
        if v.level is UpstreamEvidenceLevel.PATCH_ID_EQUIVALENCE:
            if not v.patch_id or v.patch_id not in upstream:
                reasons.append(f"{oid}: patch-id {v.patch_id!r} "
                               f"not in the upstream set")
        elif v.level is UpstreamEvidenceLevel.EXACT_POSTIMAGE:
            ok, why = _recheck_block(target_texts, v.where,
                                     o.postimage)
            if not ok:
                reasons.append(f"{oid}: postimage not verbatim at "
                               f"{v.where} ({why})")
        elif v.level is \
                UpstreamEvidenceLevel.MAPPED_TRANSFORMATION:
            if not v.symbols:
                reasons.append(f"{oid}: mapped claim without its "
                               f"old->new pair")
                continue
            old, new = v.symbols
            # applicability re-checked, not trusted: a symbol the
            # postimage does not use makes the rewrite a NO-OP —
            # a relabeled L2 fact, not a mapped transformation
            if not _uses_symbol(o.postimage, old):
                reasons.append(f"{oid}: mapped claim whose old "
                               f"form {old!r} the postimage does "
                               f"not use — a no-op mapping is "
                               f"not a mapping")
                continue
            adapted = _rewrite(o.postimage, old, new)
            ok, why = _recheck_block(target_texts, v.where,
                                     adapted)
            if not ok:
                reasons.append(f"{oid}: mapped {v.symbols[0]}->"
                               f"{v.symbols[1]} not verbatim at "
                               f"{v.where} ({why})")
        elif v.level is \
                UpstreamEvidenceLevel.REPOSITORY_EVOLUTION:
            if not meets_obsolete_bar(v.evidence):
                reasons.append(f"{oid}: evolution claim below the "
                               f"strong-evidence bar")
        elif v.level is UpstreamEvidenceLevel.VALIDATION_EVIDENCE:
            if not meets_validation_bar(v.evidence):
                reasons.append(f"{oid}: validation claim without "
                               f"both markers")
    missing = [o.obligation_id for o in obligations
               if o.obligation_id not in seen]
    if missing:
        reasons.append(f"{missing}: obligations without verdicts")
    return reasons


def _recheck_block(target_texts, where, block) \
        -> "tuple[bool, str]":
    """Recompute a containment claim from the texts alone."""
    if where is None:
        return False, "no block location claimed"
    path, start, end = where
    if path not in target_texts:
        return False, f"target text for {path} unavailable"
    hay = _lines(target_texts[path])
    want = list(block or ())
    if not want:
        return False, "empty block never proves"
    if start < 1 or end > len(hay) or end - start + 1 != len(want):
        return False, "claimed range does not fit the text"
    if hay[start - 1:end] != want:
        return False, "the block differs from the claim"
    return True, ""
