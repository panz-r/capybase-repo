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
    # RR14-23: a MISSING file is NO lines — (None or "").split("\n")
    # fabricated a phantom blank line that matched any empty
    # postimage and certified deletions satisfied in a file that
    # does not exist in the target tree.
    if text is None:
        return []
    # RR39-87: a CRLF target keeps its "\r" under bare split("\n"),
    # but the postimage rides in from file_lines-normalized patch
    # hunks (endings stripped) — the L2/L3 block equality could
    # never hold on a CRLF repository and every already-applied
    # obligation re-rebased. Only the trailing carriage goes; the
    # count stays split("\n")'s own so target spans keep fitting.
    return [ln.rstrip("\r") for ln in text.split("\n")]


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


#: FU-PH15-5: the adjacency window for a span-LOCAL postimage hit.
#: The mapper's target spans anchor blocks tightly; a hit inside the
#: span or within this many lines of it is the obligation's own site.
_LOCAL_HIT_WINDOW = 5


#: RR18-26: statements whose text is ambient idiom in ANY codebase.
#: A single-line postimage that IS one of these can appear exactly
#: once in a 5,000-line file by pure happenstance (the sole
#: `return False` in an unrelated helper), so its unique occurrence
#: proves nothing. Membership is checked on the stripped line and on
#: the trailing-`;`-stripped form (C-family `return False;`).
_AMBIENT_SINGLE_LINES = frozenset({
    "", "pass", "break", "continue", "return",
    "return True", "return False", "return None", "return null",
    "return true", "return false",
    "return 0", "return 1", "return -1",
    "res = 0", "res = 1", "res = -1", "ret = 0",
    "else", "end", "endif", "}", "{", "]", ")",
})


def _is_ambient_single_line(line: str) -> bool:
    stripped = line.strip()
    if stripped in _AMBIENT_SINGLE_LINES:
        return True
    return stripped.endswith(";") and \
        stripped[:-1].rstrip() in _AMBIENT_SINGLE_LINES


def _postimage_satisfies(hay, block, span, preimage=()) \
        -> "tuple[str, tuple[int, int] | None]":
    """FU-PH15-5: the LOCATION-AWARE containment verdict.

    Returns ``("local", hit)`` when the block appears at/adjacent to
    the obligation's mapped target span — its OWN site, however fuzzy
    the anchor. Returns ``("unique", hit)`` when no usable span exists
    (``(0, 0)``/None) and the block proves presence on its own:
    EXACTLY ONE occurrence in the file, multi-line — or single-line
    WITH a preimage that is GONE (the old form absent = the change
    already happened, wherever the anchor drifted; the whole-commit
    skip's bread and butter). Returns ``("", None)`` otherwise — the
    retired anywhere-in-T form proved five sqlite-0117 obligations by
    lookalike blocks at distant sites (OP_VerifyCookie's ``int iMeta;
    int iGen;`` ~130 lines from OP_Transaction's insert site; two
    ``res = 0;`` obligations by the SAME coincidental line), and the
    five skipped operations were exactly the five buffer defects. A
    span-less single-line INSERT (empty preimage) is unsatisfiable by
    containment: with no site and no old form, one occurrence
    somewhere is precisely the lookalike class.
    """
    block = list(block or ())
    hits = _find_all_blocks(hay, block)
    if not hits:
        return "", None
    lo, hi = span or (0, 0)
    if (lo, hi) != (0, 0):
        # FU-PH15-5 round 2 (the R6 live read): a SINGLE-LINE block
        # gets NO adjacency window — a brace or assignment one line
        # from the site is C's ambient idiom density (both `res = 0;`
        # obligations were proven "local" by the SAME coincidental
        # line inside the ±5 window; the `}` likewise). A multi-line
        # block keeps the anchor fuzz: an exact multi-line match near
        # the span is the same code.
        _w = _LOCAL_HIT_WINDOW if len(block) > 1 else 0
        # RR38-29: the preimage is the discriminator on EVERY path —
        # the fuzz premise ("an exact multi-line match near the span
        # is the same code") is falsified exactly when the span still
        # holds the preimage verbatim (a lookalike elsewhere then
        # certifies nothing; the single-line branch below has required
        # preimage-gone since RR18-26 — the two branches it never
        # reached now carry the same law).
        if preimage and _find_all_blocks(hay, preimage):
            return "", None
        if hi == lo - 1:
            # a pure-insertion span: the site is BETWEEN lo-1 and lo.
            # Satisfied when the block already occupies the insert
            # position (starting at lo) or the slot immediately before
            # it (ending at lo-1) — the one-sided-anchor replace whose
            # preimage is GONE maps to an insert-shaped span, and the
            # effect then sits exactly at lo-1 (the replaced block's
            # slot; the whole-commit-skip shape the gate pinned).
            for hit in hits:
                if ((lo - 1 - _w <= hit[1] <= lo - 1)
                        or (lo <= hit[0] <= lo + _w)):
                    return "local", hit
        else:
            wlo, whi = lo - _w, hi + _w
            for hit in hits:
                a, b = hit
                if not (b < wlo or a > whi):
                    return "local", hit
        return "", None
    if len(hits) == 1 and len(block) > 1:
        # RR38-29: the span-less unique multi-line branch carries the
        # same discriminator — a unique lookalike while the old form
        # is still present verbatim elsewhere proves nothing.
        if preimage and _find_all_blocks(hay, preimage):
            return "", None
        return "unique", hits[0]
    # FU-PH15-5 round 3 (the whole-commit-skip regression the gate
    # caught): the satisfied replace's preimage anchor is often GONE
    # (the effect already happened — why else would it satisfy), so
    # the span is unusable; the unique postimage + the ABSENT old
    # form still proves the change landed.
    # RR18-26: an ambient single line (`return False`, `pass`,
    # `res = 0;` …) is the lookalike class incarnate — unique
    # somewhere by happenstance, proving nothing. The old form being
    # gone only certifies a line specific enough to own its text.
    if (len(hits) == 1 and len(block) == 1
            and preimage and not _find_all_blocks(hay, preimage)
            and not _is_ambient_single_line(block[0])):
        return "unique", hits[0]
    return "", None


def _find_all_blocks(hay: list[str], block) -> "list[tuple[int, int]]":
    """Every contiguous line-wise containment (1-based inclusive);
    multiplicity is the lookalike discriminator."""
    block = list(block or ())
    hits: list[tuple[int, int]] = []
    if not block:
        return hits
    n = len(block)
    for i in range(len(hay) - n + 1):
        if hay[i:i + n] == block:
            hits.append((i + 1, i + n))
    return hits


def _rewrite(lines, old: str, new: str) -> tuple[str, ...]:
    """Word-boundary rewrite (the S29-273 doctrine)."""
    pat = re.compile(rf"\b{re.escape(old)}\b")
    # RR22-04: a template-string replacement parses backslashes —
    # \1 raised re.error (no groups in pat) and \t/\n silently
    # corrupted the text; the callable substitutes LITERALLY.
    return tuple(pat.sub(lambda _m: new, ln) for ln in lines)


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

    # L2 — the exact postimage, verbatim, AT THE OBLIGATION'S OWN
    # SITE. FU-PH15-5: the retired anywhere-in-T containment proved
    # five sqlite-0117 obligations by lookalike blocks at distant
    # sites; the proof is now span-local (or, span-less, a unique
    # multi-line hit) — never bare containment.
    _kind, hit = _postimage_satisfies(
        target_lines, obligation.postimage,
        getattr(obligation, "target_span", None),
        preimage=getattr(obligation, "preimage", ()))
    if hit is not None:
        return UpstreamVerdict(
            oid, True,
            level=UpstreamEvidenceLevel.EXACT_POSTIMAGE,
            via=f"postimage verbatim ({_kind} match) at "
                f"{obligation.path}:{hit[0]}-{hit[1]}",
            where=(obligation.path, hit[0], hit[1]),
            evidence=(f"target {obligation.path} holds the "
                      f"postimage verbatim ({_kind} match, lines "
                      f"{hit[0]}-{hit[1]})",))

    # L3 — the postimage under an accepted old->new rewrite. Only a
    # transformation whose old form the postimage actually uses can
    # adapt it (a bystander rewrite is a no-op, not a mapping).
    # FU-PH15-5: the adapted-block match is location-aware exactly
    # as L2's verbatim match.
    for t in transformations:
        old, new = t.old_symbol, t.new_symbol
        if not _uses_symbol(obligation.postimage, old):
            continue
        adapted = _rewrite(obligation.postimage, old, new)
        _kind3, hit3 = _postimage_satisfies(
            target_lines, adapted,
            getattr(obligation, "target_span", None),
            preimage=getattr(obligation, "preimage", ()))
        if hit3 is not None:
            return UpstreamVerdict(
                oid, True,
                level=UpstreamEvidenceLevel.MAPPED_TRANSFORMATION,
                via=f"mapped {old}->{new} at {obligation.path}:"
                    f"{hit3[0]}-{hit3[1]}",
                where=(obligation.path, hit3[0], hit3[1]),
                symbols=(old, new),
                evidence=(f"target {obligation.path} holds the "
                          f"mapped transformation {old}->{new} "
                          f"(lines {hit3[0]}-{hit3[1]})",))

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
    # RR18-25: a SYMBOL is not \w+ — qualified paths
    # (engine::v2::NewDriver, os.path.exists), and template
    # parameters (std::vector<int>) halted the old capture and the
    # parse returned ('', ''), degrading the verdict's symbols to
    # None for exactly the modern-language shapes L4 exists for.
    _SYM = (r"[A-Za-z_][A-Za-z0-9_]*"
            r"(?:::[A-Za-z0-9_]+|\.[A-Za-z0-9_]+|<[^>]+>)*")
    m = re.search(rf"proven evolution:\s*({_SYM})\s*->\s*({_SYM})",
                  "\n".join(proof or ()))
    return (m.group(1), m.group(2)) if m else ("", "")


def check_commit_upstream(obligations, *, patch_id: str = "",
                          upstream_patch_ids=(), target_texts=None,
                          transformations=(),
                          subsumption_proofs=None,
                          validation_evidence=None) -> UpstreamReport:
    """The commit-level check: L1 once for every obligation, then
    the per-obligation climb. Deterministic (input order)."""
    # RR25-13: materialized ONCE — a generator ``transformations``
    # was exhausted by the first obligation's filter and every
    # later obligation silently climbed without its L3 evidence;
    # a generator ``obligations`` walks one pass here and a second
    # in any caller-side re-check.
    obligations = tuple(obligations or ())
    transformations = tuple(transformations or ())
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
    # RR25-13: walked twice (by_id, then the missing check) — a
    # generator was exhausted by the first pass and ``missing``
    # read [] for a report with NO verdicts at all
    obligations = tuple(obligations or ())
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
            ok, why = _recheck_block(
                target_texts, v.where, o.postimage,
                path=o.path,
                span=getattr(o, "target_span", None),
                preimage=getattr(o, "preimage", ()))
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
            ok, why = _recheck_block(
                target_texts, v.where, adapted,
                path=o.path,
                span=getattr(o, "target_span", None),
                preimage=getattr(o, "preimage", ()))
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


def _recheck_block(target_texts, where, block, *,
                   path: str = "",
                   span=None, preimage=()) \
        -> "tuple[bool, str]":
    """Recompute a containment claim from the texts alone.

    RR25-13: P57 parity — the constructor's L2/L3 enforce
    _postimage_satisfies (span-local or span-less-unique, the
    FU-PH15-5 law); the verifier re-derives the SAME verdict and
    demands the claimed site BE the recomputed admissible hit.
    The old body checked verbatim-at-where only: a claim for an
    obligation in a.py could certify via a block in b.py, and an
    ambient ``return False`` nine lines from the span verified
    clean — the verifier was weaker than the thing it verifies.
    """
    if where is None:
        return False, "no block location claimed"
    wpath, start, end = where
    if path and wpath != path:
        return False, (f"claimed in {wpath}, the obligation "
                       f"lives in {path}")
    if wpath not in target_texts:
        return False, f"target text for {wpath} unavailable"
    hay = _lines(target_texts[wpath])
    want = list(block or ())
    if not want:
        return False, "empty block never proves"
    if start < 1 or end > len(hay) or end - start + 1 != len(want):
        return False, "claimed range does not fit the text"
    if hay[start - 1:end] != want:
        return False, "the block differs from the claim"
    kind, hit = _postimage_satisfies(
        hay, want, span, preimage=preimage)
    if hit is None:
        return False, ("no admissible hit — not span-local and "
                       "not the span-less unique form "
                       "(FU-PH15-5)")
    if hit != (start, end):
        return False, (f"the recomputed admissible hit "
                       f"{path or wpath}:{hit[0]}-{hit[1]} "
                       f"differs from the claim")
    return True, ""
