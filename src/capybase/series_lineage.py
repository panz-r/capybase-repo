"""M8 / RP7 (S29-313b, M8-F): SERIES LINEAGE — the per-series,
cross-commit correspondence store (P66's root lineage is per-repair;
this is per-SERIES). A stacked branch's commits replay onto
successive trees; each accepted replay records where an entity
ORIGINALLY lived and where it lives in the CURRENT rebased tree, so
the next commit in the series starts with high-quality
correspondence instead of a fresh mapping (RP13's secondary metric:
how often series lineage avoids fresh mapping).

THE FIELDS (the draft's, verbatim): original entity/region, current
rebased entity/region, evidence, last_verified_tree.

VERIFICATION BEFORE AUTHORITATIVE USE — the mapped spans must still
bracket their entities in BOTH trees (the original texts anchor the
entity; the current texts anchor its rebased site). An entry last
verified against a DIFFERENT tree is RE-VERIFIED against the
current tree's texts: matching spans PROMOTE it (a fresh copy
carrying the new last_verified_tree — the store is append-only;
persisting the promotion is the caller's append); failing spans
leave it STALE — recomputed by the caller, never trusted.

THE STORE (the P73 pattern): append-only JSONL, schema-versioned,
tolerant readers — a corrupt line skips, never fails (lineage must
never be worth breaking a run over). Tolerant is not accepting: a
record without its identity fields is junk, not lineage. The
append-only history means successive states of one entity coexist;
:func:`latest_lineages` is the last-wins view keyed on the
ORIGINAL side (the newest current region supersedes).

THE SEAMS: writing at replay time (from the mapper's
correspondence) is RP17's driver; RP14's accepted-replay store is
the sibling record with plan provenance. This module is the store +
the verification, nothing else.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1


@dataclass
class EntityRegion:
    """One side of the correspondence: an entity (a symbol/member
    name; ``""`` for a region-only entry that anchors span
    correspondence without an entity claim) and its region (path +
    1-based inclusive line span)."""

    entity: str
    path: str
    span: tuple[int, int]

    def to_dict(self) -> dict:
        return {"entity": self.entity, "path": self.path,
                "span": [self.span[0], self.span[1]]}

    @classmethod
    def from_dict(cls, d: dict) -> "EntityRegion | None":
        if not isinstance(d, dict):
            return None
        span = d.get("span")
        if not isinstance(span, (list, tuple)) or len(span) != 2:
            return None
        try:
            a, b = int(span[0]), int(span[1])
        except (TypeError, ValueError):
            return None
        path = str(d.get("path") or "")
        if not path or a < 1 or b < a:
            return None
        return cls(entity=str(d.get("entity") or ""), path=path,
                   span=(a, b))


@dataclass
class SeriesLineage:
    """One entity's cross-commit correspondence within a series."""

    series_id: str
    original: EntityRegion
    current: EntityRegion
    evidence: tuple[str, ...] = ()
    last_verified_tree: str = ""
    created_at: str = ""
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self):
        if not self.created_at:
            self.created_at = datetime.now(timezone.utc).isoformat(
                timespec="seconds")

    @property
    def key(self) -> tuple:
        """The lineage identity: the ORIGINAL side within the
        series — successive states of one entity share it."""
        return (self.series_id, self.original.entity,
                self.original.path, self.original.span)

    def to_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "series_id": self.series_id,
            "original": self.original.to_dict(),
            "current": self.current.to_dict(),
            "evidence": list(self.evidence),
            "last_verified_tree": self.last_verified_tree,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "SeriesLineage | None":
        if not isinstance(d, dict):
            return None
        series_id = str(d.get("series_id") or "")
        original = EntityRegion.from_dict(d.get("original"))
        current = EntityRegion.from_dict(d.get("current"))
        # tolerant is not accepting: a record without its identity
        # (series, both sides) is junk, not lineage
        if not series_id or original is None or current is None:
            return None
        # RR27-06: a SINGLE evidence string (a hand-written or
        # foreign payload) shredded into per-character tuples by the
        # bare comprehension — one tag became 19 letters; and int(0
        # or 1) erased schema version 0 (0 is falsy). The string
        # wraps; the version reads when PRESENT, whatever its value.
        _ev = d.get("evidence")
        if isinstance(_ev, str):
            evidence: tuple = (_ev,)
        else:
            evidence = tuple(str(x) for x in (_ev or ()))
        _sv = d.get("schema_version")
        return cls(
            series_id=series_id, original=original, current=current,
            evidence=evidence,
            last_verified_tree=str(
                d.get("last_verified_tree") or ""),
            created_at=str(d.get("created_at") or ""),
            schema_version=(int(_sv) if _sv is not None
                            else SCHEMA_VERSION),
        )


def latest_lineages(entries) -> list[SeriesLineage]:
    """The last-wins view over the append-only history: for each
    original-side key, the NEWEST record (the most recent current
    region supersedes — successive states of one entity coexist by
    design). Deterministic: file order, last occurrence wins."""
    out: dict[tuple, SeriesLineage] = {}
    for e in entries:
        out[e.key] = e
    return list(out.values())


class SeriesLineageStore:
    """Append-only JSONL (the P73 pattern), one file per series —
    the per-series layout is the caller's (the store takes the
    path)."""

    def __init__(self, path: Path | str):
        self.path = Path(path)

    def append(self, lineage: SeriesLineage) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            # RR60-04: ensure_ascii — the JSON escape round-trips losslessly
            # through this store's own tolerant loader (whose read is
            # replace-decoded); a raw carrier byte raised at the
            # strict-encoding handle and the lineage entry silently
            # never landed for the carrier class.
            fh.write(json.dumps(lineage.to_dict(),
                                ensure_ascii=True) + "\n")

    def load(self) -> list[SeriesLineage]:
        """Tolerant read: a corrupt line skips, never fails."""
        if not self.path.exists():
            return []
        # RR22-16: the read itself is raced (exists() then read_text()
        # — a concurrent scratch sweep can unlink between them; the
        # RR18-54 OSError tolerance, this store's own doctrine) and
        # from_dict's coercions (int(schema_version), the evidence
        # tuple comprehension) raise on schema-deviant VALID JSON —
        # one foreign debug line must never take the good records
        # down with it.
        try:
            content = self.path.read_text(encoding="utf-8",
                                          errors="replace")
        except OSError:
            return []
        out: list[SeriesLineage] = []
        for line in content.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
                if not isinstance(d, dict):
                    continue
                entry = SeriesLineage.from_dict(d)
            except (json.JSONDecodeError, TypeError, ValueError,
                    KeyError, AttributeError):
                continue
            if entry is not None:
                out.append(entry)
        return out


def _lines(text: str) -> list[str]:
    """Real lines, 1-based-inclusive — the convention every span
    writer in this flow uses (the planner's op.span, the region
    finders). RR16-43: the old split("\\n") semantics (RR14-23's
    disease, second site): a newline-terminated N-line text counted
    N+1 lines, so the out-of-bounds span (N+1, N+1) FIT and a stale
    lineage entry certified verified; an empty text counted one
    phantom line, fitting span (1, 1). Empty/None is NO lines — a
    missing file fits nothing. (The RR38-56 axis note below
    supersedes this docstring's original splitlines() wording:
    splitlines() TEARS at \f/U+2028 and is the disease here, not
    the cure.)"""
    if not text:
        return []
    # RR38-56: the WRITER's axis — split("\n") with the trailing
    # phantom popped (the digests and spans are produced in the
    # planner's split("\n") space; splitlines tears at \f/U+2028,
    # inflating the count and shifting every span below the
    # separator: the digest belt mismatches for content that never
    # moved, the entry PERMANENTLY stale, lineage_avoidances dead for
    # that file class). Out-of-bounds spans are a FIT-CHECK concern,
    # handled where the check runs — never by the splitter.
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _brackets_entity(lines: list[str], span: tuple[int, int],
                     entity: str) -> bool:
    """The span still brackets the entity: the name appears
    word-boundary within the span's lines (S29-273 — 'send' never
    matches 'sender_note')."""
    if span[0] < 1 or span[1] > len(lines):
        return False
    # RR14-33: lookaround boundaries — a trailing \b after a
    # punctuation-terminated entity (operator+, operator[]) demands a
    # WORD character where the grammar has whitespace/parens, and no
    # operator declaration ever matched. (?<!\w)...(?!\w) keeps the
    # word-boundary discipline without that demand.
    # RR21-17: an OPERATOR-tailed entity needs more — (?!\w) rejects
    # only word characters, so 'operator+' verified against the
    # COMPOUNDS 'operator+=' / 'operator++' ('=' and '+' are not
    # \w) and a deleted operator's span passed as intact. The tail
    # now also refuses the operator-continuation characters (the
    # same law plan_adapt's rewrite tail applies).
    # RR27-06: RAW string (the \- escape is invalid in a non-raw
    # literal) and the BRACKET/CALL tails join the operator set —
    # 'operator[]' verified against the compound 'operator[]='
    # ('=' is not \w and not in the old set) and a deleted
    # operator's span passed as intact. The MEMBERSHIP set carries
    # "[]" and "()" (an operator-tailed entity ends in ] or )); the
    # REFUSAL tail excludes "(" — a parameter list legitimately
    # follows every real operator declaration (operator[](int i)),
    # and refusing it broke every positive match (caught by probing
    # real declarations against my first cut before commit).
    _op_chars = r"=+\-*/%&|^!<>~[]()"
    _tail_refuse = _op_chars.replace("(", "")
    if entity and entity[-1] in _op_chars:
        pat = re.compile(
            rf"(?<!\w){re.escape(entity)}"
            rf"(?![{re.escape(_tail_refuse)}\w])")
    else:
        pat = re.compile(rf"(?<!\w){re.escape(entity)}(?!\w)")
    return any(pat.search(ln)
               for ln in lines[span[0] - 1:span[1]])


def verify_lineage(entry: SeriesLineage, *, original_texts,
                   current_texts) -> list[str]:
    """The P57 per-entry judge: the mapped spans must still bracket
    their entities in BOTH trees. Region-only sides (entity "")
    check fit alone — no entity claim to falsify. One reason is
    enough to declare the entry stale."""
    reasons: list[str] = []
    for side, region, texts in (
            ("original", entry.original, original_texts),
            ("current", entry.current, current_texts)):
        if region.path not in texts:
            reasons.append(f"{side}: {region.path} absent from the "
                           f"{side} texts — cannot verify")
            continue
        lines = _lines(texts[region.path])
        # RR20-78: order is part of fit — an inverted span (start >
        # end, e.g. (20, 10)) satisfies both boundary tests and, on a
        # region-only entry (entity "" — no bracket claim to
        # falsify), sailed through as "verified" while every
        # downstream slice lines[span[0]-1:span[1]] came back EMPTY.
        # from_dict already rejects the shape at load; the judge
        # must distrust its in-memory inputs the same way.
        if (region.span[1] > len(lines) or region.span[0] < 1
                or region.span[0] > region.span[1]):
            reasons.append(f"{side}: span {region.span} no longer "
                           f"fits {region.path} "
                           f"({len(lines)} lines) — the region "
                           f"drifted")
            continue
        if region.entity and not _brackets_entity(
                lines, region.span, region.entity):
            reasons.append(f"{side}: span {region.span} no longer "
                           f"brackets entity {region.entity!r} in "
                           f"{region.path} — the entity moved or "
                           f"was renamed")
    return reasons


def verify_series_lineage(entries, *, tree: str, original_texts,
                          current_texts):
    """Verification before authoritative use, over a series'
    entries: (verified, stale).

    The input is DEDUPED BY KEY FIRST (last occurrence wins) — the
    documented flow persists promotions by appending, so the raw
    store's history carries superseded states of one entity; those
    are not verified, not reported stale, simply superseded (pass
    ``latest_lineages(store.load())`` or the raw list — both are
    safe).

    verified — fresh copies carrying ``last_verified_tree=tree``
    (promotion; the inputs are never mutated — the store is
    append-only and persisting the promotion is the caller's
    append). The span re-check runs EVEN when the entry already
    claims this tree — the belt catches corrupted or forged
    records, not just drift.

    stale — (entry, reason) pairs, EXCLUDED from authoritative use:
    the caller recomputes the correspondence, never trusts the
    record. An EMPTY ``tree`` stalenesses every entry: promotion to
    a meaningless identity is worse than no verification."""
    verified: list[SeriesLineage] = []
    stale: list[tuple[SeriesLineage, str]] = []
    current = latest_lineages(entries)
    if not tree:
        return [], [(e, "empty tree identity — verification "
                        "requires the tree being verified against")
                    for e in current]
    for e in current:
        reasons = verify_lineage(e, original_texts=original_texts,
                                 current_texts=current_texts)
        if reasons:
            stale.append((e, "; ".join(reasons)))
        else:
            verified.append(replace(e, last_verified_tree=tree))
    return verified, stale
