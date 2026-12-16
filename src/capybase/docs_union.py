"""Deterministic docs-union for changelog-shaped conflicts (sprint-27).

Changelogs, whats-new files, and release notes are append-only logs:
both sides' entries are additive, and the human merge is almost always
the UNION of both sides' additions (corpus-measured: 48/51 = 94% of
changelog conflicts with both sides adding resolve to the union; the
other 3 pick one side — see PLAN-LEDGER S27-08). This module detects
changelog-shaped conflicts and proposes the ordered union as a
deterministic candidate.

Shape detection is conservative on two axes: the path must name a
changelog (whats_new/changelog/changes/news/history/release-notes +
.rst/.md/.txt), and the content must show heading/underline or
entry-list structure. A random .rst how-to is NOT an append-only log.

The union: the current side is the canonical sequence (the trunk's
file); each replayed-side addition is spliced after the last
occurrence of its ANCHOR — the nearest preceding base line in the
replayed file — so entries land in their section. Additions with no
base anchor (new sections) append at the end. Duplicates (entries both
sides added) are skipped. The result runs the standard validation
pipeline; nothing bypasses it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from capybase.union_text import file_eol, file_lines, join_lines

#: Path-shape gate: filename says changelog + docs extension.
_CHANGELOG_PATH = re.compile(
    r"(whats_?new|change_?log|changes|news|history|release[_-]?notes)",
    re.IGNORECASE,
)
_DOCS_EXT = (".rst", ".md", ".txt")

#: Content-shape gate: RST section underline, Markdown ATX heading, or
#: a bulleted/numbered/directive entry line.
_RST_UNDERLINE = re.compile(r"^[=\-~^\"']{3,}\s*$")
#: RR20-45: the RST adornment hierarchy's conventional depth order
#: (a document may override it, but the convention is the default
#: reading and far better than every heading reading as a peer).
_RST_LEVELS = {"=": 1, "-": 2, "~": 3, "^": 4, "'": 5, '"': 5}
_MD_HEADING = re.compile(r"^#{1,6}\s+\S")
_ENTRY_LINE = re.compile(r"^\s*(?:[-*+]\s+\S|\d+\.\s+\S|\.\. \S)")


def _opens_section(rep_lines: list[str], rep_norm: list[str], j: int) -> bool:
    """Whether line ``j`` of the replayed file opens a section: a markdown
    heading, or the text line of an RST heading — its underline stands on
    the next line. The one heading test for the run builder's underline
    clause and the block's anchor."""
    if not rep_norm[j]:
        return False
    return bool(_MD_HEADING.match(rep_lines[j])
                or (j + 1 < len(rep_lines)
                    and _RST_UNDERLINE.match(rep_lines[j + 1])))


def is_changelog_path(path: str) -> bool:
    """True when the path names a changelog-ish docs file.

    Extensionless basenames (libuv's ``ChangeLog``, ``CHANGELOG``,
    ``NEWS``) count: the path gate's extension requirement was added
    for prusaslicer's .mo binaries, but those carry extensions — an
    extensionless CHANGELOG-named file is always the log (S27-30).
    """
    p = (path or "").lower()
    if not _CHANGELOG_PATH.search(p):
        return False
    if p.endswith(_DOCS_EXT):
        return True
    # extensionless: the basename itself must BE the changelog word
    # (not a directory segment) — e.g. "ChangeLog", "CHANGELOG.mkdocs"
    # still has an extension; pure "ChangeLog" and "NEWS" qualify.
    base = p.rsplit("/", 1)[-1]
    return "." not in base and bool(_CHANGELOG_PATH.fullmatch(base))


def _looks_like_changelog(text: str) -> bool:
    """Content gate: heading/underline AND entry-list structure present."""
    # file_lines: the family's line axis — a form-feed page separator
    # or U+2028 stays inside its line instead of becoming two blank
    # "lines" (splitlines' extended axis, REPORT-21 §3.4's family RF).
    lines = file_lines(text)
    headings = entries = 0
    for i, ln in enumerate(lines):
        if _MD_HEADING.match(ln):
            headings += 1
        elif _RST_UNDERLINE.match(ln) and i > 0 and lines[i - 1].strip():
            headings += 1
        elif _ENTRY_LINE.match(ln):
            entries += 1
    return headings >= 1 and entries >= 1


def _norm(line: str) -> str:
    return " ".join(line.split())


@dataclass(frozen=True)
class DocsUnionResult:
    """The deterministic docs-union proposal, or the decline reason.

    ``text`` is None on decline (``reason`` explains); non-None text is a
    candidate for the standard validation pipeline — accepted only if it
    passes (markers/syntax/splice checks apply as usual).
    """

    text: str | None
    reason: str | None = None
    #: entries taken from each side (for journaling).
    current_entries: int = 0
    replayed_entries: int = 0

    @property
    def resolved(self) -> bool:
        return self.text is not None


def propose_docs_union(
    path: str,
    base: str,
    current: str,
    replayed: str,
) -> DocsUnionResult:
    """Propose the ordered union for one changelog-shaped conflict.

    Declines (text=None) when: the path isn't changelog-shaped; the
    content doesn't look like an append-only log; either side removed
    existing entries (a changelog edit that rewrites history is not a
    union); or a side adds nothing (the union degenerates to the other
    side — the source portfolio's job, not ours).
    """
    if not is_changelog_path(path):
        return DocsUnionResult(None, "path is not changelog-shaped")
    if not (_looks_like_changelog(current) or _looks_like_changelog(replayed)):
        return DocsUnionResult(None, "content is not changelog-shaped")

    base_lines = file_lines(base)
    cur_lines = file_lines(current)
    rep_lines = file_lines(replayed)

    base_set = {_norm(l) for l in base_lines if _norm(l)}
    cur_set = {_norm(l) for l in cur_lines if _norm(l)}
    rep_set = {_norm(l) for l in rep_lines if _norm(l)}

    # A side that REMOVES base entries is rewriting, not appending.
    removed_by_cur = base_set - cur_set
    removed_by_rep = base_set - rep_set
    if removed_by_cur or removed_by_rep:
        return DocsUnionResult(
            None,
            f"side removes existing entries "
            f"(cur -{len(removed_by_cur)}, rep -{len(removed_by_rep)})",
        )

    # Additions per side (order-preserving), keyed by normalized text.
    rep_norm = [_norm(l) for l in rep_lines]
    cur_adds = [l for l in cur_lines if _norm(l) and _norm(l) not in base_set]
    rep_adds = [
        (i, l) for i, l in enumerate(rep_lines)
        if rep_norm[i] and rep_norm[i] not in base_set
    ]
    if not cur_adds and not rep_adds:
        return DocsUnionResult(None, "no additions on either side")
    if not cur_adds or not rep_adds:
        return DocsUnionResult(None, "one-sided additions (source portfolio's job)")

    # RR11-49: additions place as CONTIGUOUS RUNS, never as isolated
    # lines — the per-line loop dropped every blank separator (jamming
    # the last bullet against the next heading) and skipped structural
    # lines (an RST underline of the same length, a `### Fixed`
    # subheading, a closing fence) whose NORMALIZED text matched an
    # existing line. A run is the added lines plus the blanks and
    # structural lines interleaved among them; it rides whole, placed
    # at its FIRST entry's anchor. An ANCHOR whose normalized text
    # appears more than once in the replayed file is ambiguous (the
    # duplicated `### Fixed` under two sections misanchored an entry
    # into the WRONG section) — the walk continues to an unambiguous
    # one. A run whose every ENTRY line is already present is the true
    # duplicate (structural lines never decide duplication).
    from collections import Counter
    rep_norm_count = Counter(n for n in rep_norm if n)
    added_idx = [i for i, l in enumerate(rep_lines)
                 if rep_norm[i] and rep_norm[i] not in base_set]
    # RR13-17: runs absorb their INTERLEAVED BLANKS at build time —
    # added_idx skips blanks, so each blank split the additions into
    # separate runs, and BOTH neighbors' widening claimed the SAME
    # blank (every separator spliced twice).
    # RR14-19: a base-identical ENTRY line STRICTLY BETWEEN two
    # additions of one run rides the run — rep RE-USED the phrase in
    # its new list (added_idx's base-set exclusion left it behind and
    # the entry silently vanished from the new section). Only ENTRY
    # lines: a structural line between additions (a section heading)
    # still splits — absorbing it would duplicate the heading.
    # A NEW section's RST underline is the one carve-out: it is
    # base-identical by construction (a run of one character the
    # base file already carries), and it split the heading from its
    # entries — the heading's own run held no entry line and was
    # skipped, and the entries' run anchored above the new section
    # and filed it under the old one. The underline rides when the
    # line directly above it opens a section the replayed side
    # added — one cur carries too: the section is then both
    # sides', its heading and underline drop from the block, and
    # the entries anchor on the heading the output carries (a
    # heading-only run was skipped, and the entries' run was
    # filed under the previous section). Every other
    # base-identical structural line still splits a run.
    runs: list[list[int]] = []
    for i in added_idx:
        if runs and all(
                not rep_norm[j]
                or (rep_norm[j] in base_set
                    and _ENTRY_LINE.match(rep_lines[j]))
                or (rep_norm[j] in base_set
                    and _RST_UNDERLINE.match(rep_lines[j])
                    and j > 0
                    and rep_norm[j - 1] not in base_set
                    and _opens_section(rep_lines, rep_norm, j - 1))
                for j in range(runs[-1][-1] + 1, i)):
            runs[-1].extend(range(runs[-1][-1] + 1, i + 1))
        else:
            runs.append([i])
    # widen each run over its interleaved blanks (blanks ONLY: the
    # adjacent-underline case is the gap test's new-section clause
    # above; every other structural line still splits a run)
    widened: list[list[int]] = []
    for run in runs:
        lo, hi = run[0], run[-1]
        while lo - 1 >= 0 and not rep_norm[lo - 1]:
            lo -= 1
        while hi + 1 < len(rep_lines) and not rep_norm[hi + 1]:
            hi += 1
        widened.append(list(range(lo, hi + 1)))

    out = list(cur_lines)
    out_norm = [_norm(l) for l in out]
    # RR14-19: the block filter dedups against what CURRENT ADDED in
    # THIS conflict (the both-sides law) — never against the whole
    # historical file, where a release note reused years later was
    # silently stripped from the new section. A heading cur added too
    # drops (one section, not two); an underline never does — it is a
    # run of one punctuation character every section of the same level
    # shares, cannot stand for a section, and dropping it on current's
    # account shipped the replayed heading with no adornment.
    cur_add_norms = {_norm(l) for l in cur_adds}
    inserted = 0
    for run in widened:
        raw_block = [rep_lines[i] for i in run]
        entry_norms = [
            rep_norm[i] for i in run
            if rep_norm[i] and rep_norm[i] not in base_set
            and _ENTRY_LINE.match(rep_lines[i])]
        if not entry_norms:
            continue            # structural-only run — nothing to place
        # RR24-26: replayed_entries counts ENTRY lines, matching the
        # current_entries metric's own definition (len(cur_adds) —
        # added non-base entry lines) — the old len(block) swelled
        # the journal with headings, underlines, and blank
        # separators (probe pre-fix: 2 real entries reported as 4).
        actual_entries = len(entry_norms)
        if all(n in out_norm for n in entry_norms):
            continue            # every entry already present
        # lines already present in the output ride OUT of the block
        # (both sides added the same section heading — one section,
        # not two); blanks always ride; an underline rides with the
        # heading it adorns (it dedups against nothing — see above)
        # and drops with it when the heading is one cur carried too:
        # the output already holds the adornment under its own copy,
        # and an underline alone is a transition at best; a
        # block-leading blank drops when the output already ends in one
        # (no doubled separators).
        block = []
        _dropped_heading = False     # the nearest non-blank line above
        for i, l in zip(run, raw_block):
            _n = _norm(l)
            if not _n:
                block.append(l)
                continue
            if _RST_UNDERLINE.match(l):
                if not _dropped_heading:
                    block.append(l)
                continue
            if _n not in cur_add_norms:
                block.append(l)
                _dropped_heading = False
            else:
                _dropped_heading = _opens_section(rep_lines, rep_norm, i)
        # Anchor: nearest preceding UNAMBIGUOUS base line in rep —
        # unless the run opens a section BOTH sides added: the heading
        # dropped from the block and the entries belong under it, where
        # the output carries it.
        anchor = None
        first = next((i for i in run if rep_norm[i]), None)
        if (first is not None and rep_norm[first] not in base_set
                and rep_norm[first] in cur_add_norms
                and _opens_section(rep_lines, rep_norm, first)):
            anchor = rep_norm[first]
        else:
            for j in range(run[0] - 1, -1, -1):
                _n = rep_norm[j]
                if _n and _n in base_set and rep_norm_count[_n] == 1:
                    anchor = _n
                    break
        if anchor is not None and anchor in out_norm:
            # Insert after the LAST occurrence of the anchor, extended
            # past any contiguous non-base lines already following it
            # (groups a side's entries under one anchor). A BASE line
            # that is ambiguous in the replayed file (the `### Fixed`
            # subheading under two sections) is TRANSPARENT here — it
            # is this section's own furniture, not a boundary.
            # RR16-22: the anchor's LAST occurrence in the output can
            # be a years-old HISTORICAL section — a subheading like
            # '### Bug Fixes' exists in every release, and the anchor
            # (unique in the replayed file, whose copy sits in the new
            # release) spliced into the OLDEST section at the bottom.
            # Scope by the anchor's enclosing SECTION in the replayed
            # file (nearest preceding heading): the anchor's first
            # occurrence inside that section of the output; without the
            # section header, the FIRST occurrence (changelogs run
            # newest-first).
            occ = [k for k, n in enumerate(out_norm) if n == anchor]
            if len(occ) > 1:
                # RR18-48: the enclosing section identifies the right
                # occurrence — but the NEAREST heading may itself
                # repeat in the output (subheadings recur in every
                # release), and out_norm.index() bound the FIRST one:
                # a 2.0.0 backport spliced into 2.1.0 when the anchor
                # was a phrase cur reused years later. Walk up to the
                # nearest heading UNIQUE in rep (the release
                # identity) — a markdown '#' heading, or an RST
                # underline heading (the TEXT LINE above the underline
                # is its identity; the underline itself repeats by
                # construction). None found -> the first occurrence
                # (changelogs run newest-first).
                section = None
                for j in range(run[0] - 1, -1, -1):
                    if _MD_HEADING.match(rep_lines[j]):
                        cand = rep_norm[j]
                    elif (j > 0 and rep_lines[j - 1].strip()
                          and _RST_UNDERLINE.match(rep_lines[j])):
                        cand = rep_norm[j - 1]
                    else:
                        continue
                    # RR38-73: unique in REP is not enough — the
                    # re-bind runs in the OUTPUT view, where CUR may
                    # have re-used the subheading (a new release
                    # carrying the same '### Bug fixes': unique in
                    # rep's single section, duplicated in out) and
                    # out_norm.index() bound cur's NEW copy, splicing
                    # the entry under the WRONG release. The section
                    # must be unique in BOTH views; a re-used heading
                    # keeps the walk climbing to the release
                    # identity.
                    if rep_norm_count.get(cand, 0) == 1 \
                            and out_norm.count(cand) == 1:
                        section = cand
                        break
                if section and section in out_norm:
                    s2 = out_norm.index(section)
                    later = [k for k in occ if k > s2]
                    if later:
                        i2 = later[0]
                    else:
                        i2 = occ[0]
                else:
                    i2 = occ[0]
            else:
                i2 = occ[0]
            k = i2 + 1
            # RR16-22: the extension must stop at the next SECTION
            # boundary — a heading at or above the anchor's own level.
            # The old base-membership stop never fired when the next
            # section was NEW in both sides (not in base): the walk
            # sailed through the entire historical section and the
            # block appended at the file's bottom. Subheadings BELOW
            # the anchor's level are the section's own furniture (the
            # RR11-49 transparency law) and still walk through.
            _anchor_lvl = (len(anchor) - len(anchor.lstrip("#"))
                           if anchor.lstrip().startswith("#") else 99)
            # RR20-45: the anchor's own RST adornment level (an
            # underline char in the anchor block), for the same
            # at-or-above stop the MD levels carry. None = the anchor
            # is not RST-underlined (an MD heading or plain text) and
            # every RST heading stays a hard boundary (RR18-48's law).
            _anchor_rst = None
            m = _RST_UNDERLINE.match(anchor)
            if m:
                _anchor_rst = _RST_LEVELS.get(m.group(0)[0], 6)
            # RR23-30: the anchor IS ONE LINE (anchors are normalized
            # lines, so the adornment match above can only hit when
            # the anchor string is itself an underline — an empty
            # section anchored on its own adornment). For a TITLE
            # anchor the adornment lives on
            # the NEXT line: out[i2+1]. Without this check every
            # title anchor fell to the backwards scan, which binds
            # the PRECEDING section's underline — the wrong level,
            # and a deeper-than-preceding anchor then spilled its
            # block past sibling sections at its own level (probe
            # pre-fix: the block landed after the following
            # sibling section, entries divorced from their
            # section). In RST an underline directly below a text
            # line adorns THAT line (sections are blank-line
            # separated), so i2+1 is the anchor's own underline.
            # The blueprint's i2-1 (over-and-under) leg is REJECTED:
            # a lone preceding underline belongs to the PREVIOUS
            # title (exactly the mis-bind this fixes), and a true
            # over-and-under carries its under line at i2+1 anyway.
            if (_anchor_rst is None and i2 >= 0
                    and i2 + 1 < len(out)):
                m = _RST_UNDERLINE.match(out[i2 + 1])
                if m:
                    _anchor_rst = _RST_LEVELS.get(
                        m.group(0)[0], 6)
                    # the anchor's own adornment is its FURNITURE,
                    # not a boundary: the walk must start PAST it
                    # (k = i2+1 would break on the anchor's own
                    # underline and splice between the title and
                    # its adornment)
                    k = i2 + 2
            if _anchor_rst is None and i2 >= 0:
                # a plain-text anchor inside a section: the ENCLOSING
                # section's underline (the nearest one above the
                # anchor) carries the level — its subheadings are the
                # section's furniture, at-or-above it is a boundary.
                for _bk in range(min(i2, len(out) - 1), -1, -1):
                    m = _RST_UNDERLINE.match(out[_bk])
                    if m:
                        _anchor_rst = _RST_LEVELS.get(
                            m.group(0)[0], 6)
                        break
            while k < len(out_norm) and (
                    out_norm[k] not in base_set
                    or rep_norm_count.get(out_norm[k], 0) > 1):
                if _MD_HEADING.match(out[k]):
                    _lvl = (len(out_norm[k])
                            - len(out_norm[k].lstrip("#")))
                    if _lvl <= _anchor_lvl:
                        break
                elif ((k > 0 and out[k - 1].strip()
                        and _RST_UNDERLINE.match(out[k]))
                        or (out[k].strip() and k + 1 < len(out)
                            and _RST_UNDERLINE.match(out[k + 1]))):
                    # RR18-48: an RST underline heading is a section
                    # boundary too — invisible to _MD_HEADING, the
                    # walk sailed past it and appended the block at
                    # the file's bottom. Both halves break: the TEXT
                    # line (a non-empty line whose next line is an
                    # underline) so the splice never splits a heading
                    # from its underline, and the underline itself.
                    # RR20-45: with an RST-underlined anchor, the
                    # adornment hierarchy decides — a DEEPER heading
                    # is the section's own furniture (the RR11-49
                    # transparency law, now speaking RST) and walks
                    # through; at-or-above the anchor's level breaks.
                    _u = (out[k] if _RST_UNDERLINE.match(out[k])
                          else out[k + 1])
                    _lvl_rst = _RST_LEVELS.get(_u.strip()[0], 6)
                    if _anchor_rst is None or _lvl_rst <= _anchor_rst:
                        break
                k += 1
            # RR13-17: place-aware leading-blank trim — the join
            # point is out[k-1], not the array end (a block-leading
            # blank doubled the separator when the splice followed
            # cur's own trailing blank).
            while (block and not _norm(block[0]) and k > 0
                   and not _norm(out[k - 1])):
                block.pop(0)
            out[k:k] = block
            out_norm[k:k] = [_norm(l) for l in block]
        else:
            # No anchor in the output (a brand-new section): append.
            out.extend(block)
            out_norm.extend(_norm(l) for l in block)
        inserted += actual_entries

    # RR33-16: RR24-41's family law, ported from list_union —
    # splitlines strips BOTH endings and the bare-LF join rewrote
    # every CRLF changelog whole-file (docs has no syntax gate, so
    # the churn shipped as the merge). Either side speaking CRLF
    # sets the convention (union_text.file_eol — the shared form of
    # the §3.4 RF).
    _nl = file_eol(current, replayed)
    # RR57-49: the RR22-06 either-side law, ported to the sibling —
    # the trailing terminator follows EITHER side's ending (current
    # == "" with replayed carrying one shipped the changelog with its
    # newline silently dropped; list_union has carried the law since
    # RR22-06).
    return DocsUnionResult(
        join_lines(out, _nl) + (_nl if (
            current.endswith("\n") or replayed.endswith("\n")) else ""),
        None,
        # RR37-19: the METRIC counts added non-base ENTRY lines —
        # the RR24-26 comment's own definition, which len(cur_adds)
        # contradicted (a cur-added heading or separator swelled it);
        # the union ALGEBRA keeps the unfiltered cur_adds
        current_entries=sum(
            1 for l in cur_adds if _ENTRY_LINE.match(l)),
        replayed_entries=inserted,
    )
