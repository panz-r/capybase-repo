"""M12-6 (S30-46): THE OVERSIZED DECOMPOSITION — the runtime splitter.

An oversized conflict unit (few-large-units anatomy, S30-45) splits at
its INTERIOR entity-components: the def-use graph over the structural
entities closes into components of independently-solvable size
(measured 1.6-7.1K bytes on the three persistent duckdb targets). The
decomposed resolve solves each component separately (one
component-scoped merge), and the reassembly splices the merged bodies
back into the CURRENT frame — entities whose sides are byte-identical
are untouched (the untouched-bytes law), and the glue (non-entity
text) rides the current frame (the v1 boundary, registered: replayed
glue edits are a residual the whole-file repair loop owns).

Deterministic only: the same unit decomposes and reassembles to the
same bytes given the same component resolutions. No oracle, ever.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

#: entities shorter than this are not symbols worth graphing
_MIN_NAME = 3


@dataclass
class EntityRegion:
    """One entity's occurrence in ONE side's text: the exact body and
    its (start, end) byte span in that side."""

    name: str
    kind: str
    body: str
    span: tuple[int, int]


@dataclass
class Component:
    """A closed set of entities (def-use connected) with per-side
    regions. ``identical`` marks components whose current and
    replayed bodies match byte-for-byte — the model is never billed
    for them (the untouched-bytes law)."""

    entities: list[str] = field(default_factory=list)
    current: list[EntityRegion] = field(default_factory=list)
    replayed: list[EntityRegion] = field(default_factory=list)
    identical: bool = False
    spliceable: bool = True


def _entities(text: str, language: str):
    from capybase.adapters import structural
    ents = structural.enumerate_entities(text, language) or []
    return [e for e in ents if len(e.name) >= _MIN_NAME]


def _dedup_longer(ents):
    by: dict = {}
    for e in ents:
        k = (e.kind, e.name)
        if k not in by or len(getattr(e, "body", "") or "") > len(
                getattr(by[k], "body", "") or ""):
            by[k] = e
    return list(by.values())


def _regions_of(ents, side_text: str) -> dict[str, EntityRegion]:
    """Each entity's exact-body span in the side text.

    RR6-33: DISTINCT OCCURRENCES for identical bodies — the old
    find-from-0 handed every duplicate body (multi-field declarations,
    stub methods) the FIRST occurrence's span, so two entities shared
    one span and reassembly spliced both components into the same
    bytes. Each successive duplicate body consumes the NEXT
    occurrence; a body with fewer occurrences than claimants declines
    its extras (no span rather than a wrong span)."""
    out: dict[str, EntityRegion] = {}
    occurrences: dict[str, int] = {}
    for e in ents:
        body = getattr(e, "body", "") or ""
        if not body:
            continue
        nth = occurrences.get(body, 0)
        i = -1
        for _ in range(nth + 1):
            i = side_text.find(body, i + 1)
            if i < 0:
                break
        if i < 0:
            continue
        occurrences[body] = nth + 1
        out[e.name] = EntityRegion(
            name=e.name, kind=e.kind, body=body, span=(i, i + len(body)))
    return out


def decompose_unit(current_text: str, replayed_text: str,
                   language: str) -> list[Component]:
    """The interior components of one unit, def-use closed, with
    per-side regions. Deterministic; [] when not decomposable."""
    cur_ents = _dedup_longer(_entities(current_text, language))
    rep_ents = _dedup_longer(_entities(replayed_text, language))
    if not cur_ents or not rep_ents:
        return []
    cur_reg = _regions_of(cur_ents, current_text)
    rep_reg = _regions_of(rep_ents, replayed_text)
    names = sorted(set(cur_reg) & set(rep_reg))
    if len(names) < 2:
        return []  # a single entity is not a decomposition
    # the def-use graph: an entity's OWN bodies (current + replayed —
    # conservative) are its mention surface; a mention of another
    # entity's name keeps them together
    idx = {n: i for i, n in enumerate(names)}
    adj: dict[int, set] = {i: set() for i in range(len(names))}
    for n in names:
        own = ((cur_reg[n].body if n in cur_reg else "")
               + "\n"
               + (rep_reg[n].body if n in rep_reg else ""))
        for m in re.findall(
                r"\b[A-Za-z_][A-Za-z0-9_]{%d,}\b" % (_MIN_NAME - 1), own):
            j = idx.get(m)
            if j is not None and j != idx[n]:
                adj[idx[n]].add(j)
                adj[j].add(idx[n])
    seen, groups = set(), []
    for i in range(len(names)):
        if i in seen:
            continue
        stack, comp = [i], []
        seen.add(i)
        while stack:
            k = stack.pop()
            comp.append(names[k])
            for j in adj[k]:
                if j not in seen:
                    seen.add(j)
                    stack.append(j)
        groups.append(sorted(comp))
    out = []
    for g in groups:
        c = Component(entities=g)
        c.current = [cur_reg[n] for n in g if n in cur_reg]
        c.replayed = [rep_reg[n] for n in g if n in rep_reg]
        cur_bodies = "".join(r.body for r in c.current)
        rep_bodies = "".join(
            rep_reg[n].body for n in g if n in rep_reg)
        c.identical = cur_bodies == rep_bodies
        # THE SPLICEABILITY LAW (S30-46b): the merged body replaces the
        # component's full current-side byte range — that range may
        # contain ONLY the component's own, pairwise non-overlapping
        # regions separated by whitespace. Any foreign entity, comment,
        # or directive inside the range would be DELETED by the splice
        # (the no-changed-region-disappears law) — such a component is
        # residual, never spliced.
        regs = sorted(c.current, key=lambda r: r.span)
        # RR24-67: an EMPTY current side is not vacuously
        # spliceable — all([]) is True, reassemble then min()'d an
        # empty span set and crashed; an empty-side component is a
        # residual, never a splice.
        c.spliceable = bool(regs) and all(
            regs[i].span[1] <= regs[i + 1].span[0]
            for i in range(len(regs) - 1))
        if c.spliceable and len(regs) >= 2:
            for i in range(len(regs) - 1):
                # RR40-22: the frame is the call's own argument — the
                # module-level cache was a docstring-destroying
                # (the assignment preceded the triple-quoted string,
                # so decompose_unit.__doc__ was None) re-entrant
                # cross-call leak for zero benefit.
                gap = current_text[regs[i].span[1]:
                                   regs[i + 1].span[0]]
                if gap.strip():
                    c.spliceable = False
                    break
        out.append(c)
    # deterministic order: by first current-side span
    # RR24-67: the fallback must be the SAME SHAPE as the key —
    # an int beside tuple spans raised TypeError the moment any
    # empty-current component joined the sort.
    out.sort(key=lambda c: c.current[0].span if c.current
             else ((1 << 30), (1 << 30)))
    return out


def one_sided_replayed_bytes(current_text: str, replayed_text: str,
                             language: str) -> int:
    """Bytes of REPLAYED-side entities with no current-side counterpart
    — replay obligations the current-frame reassembly cannot carry
    (they would vanish silently). The rung declines when this is
    substantial (S30-46b: no changed source region disappears).

    RR17-41: the counterpart test is BODY-granular within the name.
    Overload sets (C++/Java/C#/TS) share a name while being DISTINCT
    functions, and the decomposition's representative model (the
    longest same-name body) carries only the representative through
    the merge — a replayed edit to a sibling overload whose new body
    exists nowhere on the current side would vanish into glue (the
    name-keyed test read the name as 'present' and counted nothing).
    A sibling IDENTICAL to its current twin counts nothing (glue
    preserves it byte-for-byte — reassemble never touches it).

    RR28-25: ARRANGEMENT drift counts too. A replayed-side
    REARRANGEMENT of byte-identical entities (bodies match by name,
    positions swapped) passed the body test with zero: every swapped
    entity has a current-side counterpart, every component reads
    identical, and the glue is byte-identical — yet the reassembly
    splices into the CURRENT arrangement, so the replayed commit's
    reorder silently vanishes from a shipped, compiling candidate
    (whole-file verification cannot see an arrangement change). The
    matched entities' replayed ORDER must be a subsequence of their
    current order (current-side insertions are legitimate; a swap is
    not); on drift, the matched entities' bytes count as one-sided —
    the same conservative-decline character as the body test."""
    cur_entities = _entities(current_text, language) or ()
    rep_entities = _entities(replayed_text, language) or ()
    cur_bodies_by_name: dict[str, set] = {}
    for e in cur_entities:
        cur_bodies_by_name.setdefault(e.name, set()).add(
            getattr(e, "body", "") or "")
    one_sided = sum(len(getattr(e, "body", "") or "")
                    for e in rep_entities
                    if (getattr(e, "body", "") or "")
                    not in cur_bodies_by_name.get(e.name, set()))
    # RR28-25: the arrangement leg (see docstring)
    cur_seq = [(e.name, getattr(e, "body", "") or "") for e in cur_entities]
    rep_matched = [(e.name, getattr(e, "body", "") or "")
                   for e in rep_entities
                   if (getattr(e, "body", "") or "")
                   in cur_bodies_by_name.get(e.name, set())]
    if rep_matched:
        from collections import Counter
        matched_keys = set(rep_matched)
        cur_matched_seq = [k for k in cur_seq if k in matched_keys]
        # RR29-37: multiset CONTAINMENT, not equality — a current-side
        # duplicate of one matched entity made the multisets differ
        # and the whole arrangement leg counted zero, letting the
        # compound "replay reorder + current duplicate" shape vanish
        # exactly as RR28-25 describes. A current-side surplus is a
        # legitimate current insertion; only order inversion is drift.
        # (A REPLAY-side surplus still declines the leg — conservative:
        # the duplicated replayed body already rides the body-count
        # leg above.)
        _rep_mc = Counter(rep_matched)
        _cur_mc = Counter(cur_matched_seq)
        if all(_cur_mc[k] >= c for k, c in _rep_mc.items()):
            # RR31-07/RR32-19: the ORDER test runs over
            # OCCURRENCE-LABELED keys — the k-th occurrence of a
            # key in the replayed order must map to the k-th
            # occurrence in current. The raw consuming iterator
            # accepted any embedding (a duplicate in front of a
            # swap supplied a second occurrence to embed through);
            # the first-occurrence dedup that replaced it erased
            # duplicate-position drift (cur [X,Y,X] vs rep [X,X,Y]
            # both reduced to [X,Y] and passed). Labeling subsumes
            # both laws: a swap before a duplicate fails (its
            # first occurrence is spent), a duplicate-boundary
            # reorder fails (the k-th occurrence has no k-th
            # counterpart after the anchor), a legitimate current
            # duplicate insertion passes (extra later occurrences
            # are never demanded).
            def _labeled(seq):
                _n: dict = {}
                _out = []
                for _k in seq:
                    _n[_k] = _n.get(_k, 0) + 1
                    _out.append((_k, _n[_k]))
                return _out
            it = iter(_labeled(cur_matched_seq))
            ordered = all(want in it for want in _labeled(rep_matched))
            if not ordered:
                one_sided += sum(len(b) for _, b in rep_matched)
    return one_sided


def reassemble(current_text: str, components: list[Component],
               merged_bodies: dict[str, str]) -> str:
    """The deterministic reassembly: the CURRENT frame, each
    non-identical component's CURRENT regions replaced (in reverse
    span order — no shift) by its merged body. Identical components
    and all glue untouched — byte-for-byte.

    ``merged_bodies`` maps a component's canonical key (its
    comma-joined entity names) to the merged text; a missing key
    leaves that component untouched (the residual law: unresolved
    components stay residual rather than guessed)."""
    edits: list[tuple[int, int, str]] = []
    for c in components:
        if c.identical or not c.spliceable:
            continue
        # RR24-67: the seam's own guard — decompose cannot BUILD an
        # empty-current component (its names are the intersection
        # of both sides' region maps), but reassemble is public and
        # hand-built components reach the min() below; an empty
        # side has no span to splice (the residual law, not a
        # crash).
        if not c.current:
            continue
        key = ",".join(c.entities)
        body = merged_bodies.get(key)
        if body is None:
            continue
        # a component's regions are contiguous-ordered; splice each
        # region's share: v1 maps the merged body onto the component's
        # full current-side byte range (first start to last end)
        start = min(r.span[0] for r in c.current)
        end = max(r.span[1] for r in c.current)
        edits.append((start, end, body))
    # RR6-33: reassembly NEVER splices overlapping spans — sequential
    # application at already-spliced coordinates corrupts the file (two
    # components claiming the same bytes, the duplicate-body disease's
    # downstream). Sorted reverse, an edit is accepted only when it
    # does not overlap an already-accepted one; the declined component
    # stays residual (the residual law: unresolved rather than guessed).
    accepted: list[tuple[int, int, str]] = []
    for start, end, body in sorted(edits, reverse=True):
        if any(start < a_end and a_start < end
               for a_start, a_end, _ in accepted):
            continue
        accepted.append((start, end, body))
    for start, end, body in accepted:
        current_text = current_text[:start] + body + current_text[end:]
    return current_text
