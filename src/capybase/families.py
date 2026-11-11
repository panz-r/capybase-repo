"""P61 (S29-253's M6-B): the transformation FAMILIES — the draft's
twelve, each evidence-gated, mined from the branches' own edits.

A family is a CONCRETE transformation mined from the candidate's
attributed edits (T-side before-line -> C-side after-line): the exact
old shape and the exact new shape, with the evidence ledger retained.
Application is exact-text replacement — the generalization of shapes
into typed patterns ($recv, $x) is P62's anti-unification, NOT here.

THE EVIDENCE LAW (carries over verbatim): a family is never inferred
from lexical similarity alone. The gate requires the kind's structural
core PLUS at least one independent corroborator — multiple consistent
exemplars, migrated call sites, or (rename kinds) the compiler's
suggestion. The suggestion ALONE stays insufficient. Conflicting
exemplars (the same old shape migrating to two different news) DECLINE
the shape entirely."""

from __future__ import annotations

import re
from dataclasses import dataclass

# --- the twelve (the draft's list verbatim) --------------------------------

MEMBER_SUBSTITUTION = "MEMBER_SUBSTITUTION"      # obj.old(x) -> obj.new(x)
CALL_RENAME = "CALL_RENAME"                      # old(x) -> new(x), args kept
ARGUMENT_ADDITION = "ARGUMENT_ADDITION"          # f(x) -> f(x, y)
ARGUMENT_DELETION = "ARGUMENT_DELETION"          # f(x, y) -> f(x)
ARGUMENT_REORDERING = "ARGUMENT_REORDERING"      # f(a, b) -> f(b, a)
DEFAULT_ARG_INTRODUCTION = "DEFAULT_ARG_INTRODUCTION"  # added literal arg
WRAPPER = "WRAPPER"                              # old(x) -> new(w(x))
DECLARATION_SYNC = "DECLARATION_SYNC"            # def-site signature sync
SIGNATURE_PROPAGATION = "SIGNATURE_PROPAGATION"  # the change reaches uses
FIELD_TO_ACCESSOR = "FIELD_TO_ACCESSOR"          # obj.fld -> obj.get_fld()
IMPORT_UPDATE = "IMPORT_UPDATE"                  # the import/include line
OWNERSHIP_MOVE = "OWNERSHIP_MOVE"                # A.f(x) -> B.f(x)

FAMILY_KINDS = (MEMBER_SUBSTITUTION, CALL_RENAME, ARGUMENT_ADDITION,
                ARGUMENT_DELETION, ARGUMENT_REORDERING,
                DEFAULT_ARG_INTRODUCTION, WRAPPER, DECLARATION_SYNC,
                SIGNATURE_PROPAGATION, FIELD_TO_ACCESSOR,
                IMPORT_UPDATE, OWNERSHIP_MOVE)

#: A mined shape beyond this length is not a transformation — it is a
#: whole-line rewrite wearing the vocabulary. Cap declines the shape.
MAX_SHAPE_LEN = 120

_IDENT = r"[A-Za-z_]\w*"
# a member call with a receiver: recv.old(args) — receiver kept simple
# (identifiers, dots, brackets) so the classifier stays honest
_MEMBER_CALL_RE = re.compile(
    rf"^(?P<pre>[^()]*?)(?P<recv>[\w\].\[]+)\.(?P<name>{_IDENT})"
    rf"\((?P<args>.*)\)(?P<post>\S*)\s*$")
_BARE_CALL_RE = re.compile(
    rf"^(?P<pre>[^()]*?)(?P<name>{_IDENT})\((?P<args>.*)\)(?P<post>\S*)"
    rf"\s*$")
_DEF_LINE_RE = re.compile(
    rf"^\s*(?:def|fn|func)\s+(?P<name>{_IDENT})\s*\((?P<args>.*)\)")
_IMPORT_LINE_RE = re.compile(
    r"^\s*(?:#\s*include|from\s+|import\s+|use\s+)")
_FIELD_ACCESS_RE = re.compile(
    rf"^(?P<pre>[^()]*?)(?P<recv>[\w\].\[]+)\.(?P<fld>{_IDENT})"
    rf"(?P<post>\S*)\s*$")
_LITERAL_ARG_RE = re.compile(
    r"^(?:"                                             # a literal:
    r"[-+]?\d[\d_]*(?:\.\d+)?(?:[eE][-+]?\d+)?[a-zA-Z]*"  # number
    r"|\"[^\"]*\"|'[^']*'"                              # string
    r"|True|False|None|true|false|null|nullptr|nullptr_t"
    r")$")

#: P68 rung 2: the template-fill's grammar — an identifier/dotted/
#: indexed expression with at most one simple call; no newlines,
#: semicolons, commas, or assignment operators (the fill becomes part
#: of the new shape verbatim, so the grammar IS the guard).
# RR18-06: fullmatch (the old '$' anchor also matched before a
# final newline — 'cfg\n' passed) and the call interior excludes
# , ; = (the old [^()\n]* admitted 'cfg(a, b)', 'g(x; y)',
# 'f(a=1)' — multi-argument and keyword payloads, contradicting
# the documented grammar the guard claims to be).
_FILL_VALUE_RE = re.compile(
    r"[A-Za-z_][\w.\[\]]*(?:\([^()\n,;=]*\))?")


def import_insert_at(lines: list[str]) -> int:
    """The insertion line index for a declaration/import statement
    (RR-N-53 — member_lookup.py's leading-meta law, ONE law for both
    call sites): after the LAST import/include line; when the file has
    none, after the leading META region — ``#``-prefixed lines
    (shebangs, coding pragmas, inner attributes ``#![...]``, C header
    guards ``#ifndef``/``#define``, pragmas), ``//``/``/*`` comments,
    and blanks. The old fallback was line 0, displacing the shebang
    (breaking kernel resolution and the coding pragma), landing before
    ``#![no_std]`` (rustc E0753 — inner attributes not permitted after
    items) and outside C include guards (duplicate definitions on
    re-inclusion). An OUTER attribute (``#[...]``) or any item BREAKS
    the scan (S30-114b: inserting between an attribute and its item
    orphans it) — the insertion lands before it, never between."""
    insert_at = 0
    # RR12-55: matches only at TOP-LEVEL brace depth (a `use` inside
    # `#[cfg(test)] mod tests` is nested scope), and a MULTILINE
    # import (`from typing import (` / `use x::{`) extends the match
    # to its CLOSING line — the insertion lands after the block, never
    # inside the unclosed delimiter list.
    # RR28-17 (RF-685): the depth/opens counts run on MASKED lines —
    # the member_lookup twin's RR17-40 law ("ONE law for both call
    # sites", RR-N-53's own claim). An unbalanced brace in a comment
    # or string above the import block used to hold depth >= 1 for the
    # rest of the file (no depth==0 anchor: the fallback landed the
    # injection at the top of the file), and a comment inside a
    # multiline import group kept opens > 0 and walked the insertion
    # to EOF. "php" selects the masker's BOTH-comment-styles mode
    # (# and //) — the seat is language-agnostic. The import regex and
    # the meta scan below read the RAW lines (they must SEE #include,
    # #[...], and docstrings); only the counting rides the mask.
    from capybase.brace_utils import masked_lines as _masked_lines
    # RR34-14: the masks align with THIS function's `lines` 1:1 —
    # masked_lines indexes text.split("\n"), and a caller handing
    # newline-TERMINATED lines (apply_family's out) doubled the
    # join's cells, so mlines[i] read the WRONG line (the depth
    # gate and the meta region both drifted). Strip each line's own
    # terminator before the join; the mask keeps cross-line state.
    _joined = "\n".join(l[:-1] if l.endswith("\n") else l
                        for l in lines)
    mlines = _masked_lines(_joined, "php")
    # the include arm reads the CPP mask — php masks '#' comments,
    # so a REAL '#include' went blank and the anchor arm never fired
    # (the insert fell to the meta region, past trailing blanks);
    # cpp masks /* */ and // interiors only: a decorative include
    # inside a block comment is blank, a real one survives.
    _cpplines = _masked_lines(_joined, "cpp")
    depth = 0
    for i, ln in enumerate(lines):
        mln = mlines[i] if i < len(mlines) else ln
        delta = mln.count("{") - mln.count("}")
        # RR18-09: python has no braces — indentation IS the scope
        # signal, and the old ^\s* pattern made every indented
        # import/from inside a function, try:, or TYPE_CHECKING
        # block count as top-level: the insertion landed mid-body
        # (an IndentationError the injection's own verifier then
        # rejected, losing the repair). import/use/from must sit at
        # column 0; #include keeps tolerant leading whitespace (the
        # C preprocessor allows it, and braced languages carry
        # scope in depth, not indent).
        # RR34-14: the anchor arms read the MASKS — a decorative
        # include inside a block comment (cpp-masked blank) or an
        # import named inside a comment/string (php-masked blank)
        # never binds the anchor (the insert landed INSIDE the
        # comment; the reparse rejects, the ladder cites the wrong
        # root); the include spelling takes the membership law's
        # tolerant form ('#  include' is legal C).
        _cpp = _cpplines[i] if i < len(_cpplines) else ln
        if depth == 0 and (re.match(r"^(import |use |from )", mln)
                           or re.match(r"^\s*#\s*include", _cpp)):
            insert_at = i + 1
            opens = (mln.count("(") - mln.count(")")
                     + mln.count("{") - mln.count("}"))
            j = i
            while opens > 0 and j + 1 < len(lines):
                j += 1
                nxt = mlines[j] if j < len(mlines) else lines[j]
                opens += (nxt.count("(") - nxt.count(")")
                          + nxt.count("{") - nxt.count("}"))
                insert_at = j + 1
        depth += delta
    if insert_at > 0:
        return insert_at
    for i, ln in enumerate(lines):
        s = ln.lstrip()
        # RR18-09: a leading module docstring rides the META
        # region (delimiter-parity: a same-line open+close nets
        # out) — the old scan stopped AT it and the insertion
        # landed ABOVE it, silently turning __doc__ into None.
        if s.startswith('"""') or s.startswith("'''"):
            # walk to this docstring's CLOSING delimiter line;
            # the opener's own parity tells whether it already
            # closed on the same line. RR34-14: the leg is
            # TERMINAL — insert right after the closer (the
            # masked-blank meta lines below would otherwise walk
            # the region past it into the trailing blanks).
            # RR37-60: the delimiter comes from the OPENER the branch
            # already tested — choosing by the docstring's CONTENT let a
            # '''-docstring mentioning """ walk the anchor past its own
            # closer and bind to a later raw line, landing the injection
            # INSIDE a string literal
            q = '"""' if s.startswith('"""') else "'''"
            if s.count(q) >= 2:
                insert_at = i + 1   # one-line docstring
            else:
                for k in range(i + 1, len(lines)):
                    if q in lines[k]:
                        insert_at = k + 1
                        break
            break
        # ``#``-prefixed metadata — but an OUTER attribute (``#[...``)
        # belongs to the FIRST ITEM and breaks the scan (S30-114b:
        # inserting between an attribute and its item orphans it).
        # RR34-14: the region reads the MASK — a block-comment
        # interior/closer line ('#include "old.h"' or ' */' inside a
        # /* */) is masked blank and rides the region (the raw scan
        # stopped AT the interior's '#', landing the insert inside
        # the comment); a masked-blank line that is real code does
        # not exist before the first item (strings there are the
        # docstring leg above).
        _mln = mlines[i] if i < len(mlines) else ln
        # S30-114b preserved: a '#[' outer attribute BREAKS the scan
        # — its php-masked blank must not ride the meta region (the
        # masked-blank leg defers to the raw '#' law, which excludes
        # '#[').
        if ((s.startswith("#") and not s.startswith("#["))
                or s.startswith("//") or s.startswith("/*")
                or not s or (not _mln.strip()
                             and not s.startswith("#"))):
            insert_at = i + 1
            continue
        break
    return insert_at


def _split_args(args: str) -> list[str]:
    """Top-level comma split, respecting nesting and quotes."""
    parts: list[str] = []
    depth = 0
    quote = ""
    cur: list[str] = []
    # RR18-08: quotes honor ESCAPES ('a\\"b, c' ended at the
    # escaped quote and the literal's comma split the argument),
    # and the bracket set is BRACKETS ONLY — '<'/'>' as brackets
    # made every comparison/shift argument (a < b, c) open a
    # phantom depth that never closed, collapsing two arguments
    # into one and mis-aligning every mined family downstream.
    # Generic angle brackets (map<K, V>) are the documented
    # residual — the same stance as the call-depth walker
    # (RR17-63): a language-agnostic splitter declines to guess
    # the comparison/generic ambiguity and errs on the common
    # case.
    esc = False
    for ch in args:
        if quote:
            cur.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == quote:
                quote = ""
            continue
        if ch in "\"'":
            quote = ch
            cur.append(ch)
        elif ch in "([{":
            depth += 1
            cur.append(ch)
        elif ch in ")]}" and depth:
            depth -= 1
            cur.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    last = "".join(cur).strip()
    if last or parts:
        parts.append(last)
    return parts if not (len(parts) == 1 and parts[0] == "") else (
        [] if args.strip() == "" else parts)


def _same_multiset(a: list[str], b: list[str]) -> bool:
    return sorted(a) == sorted(b)


def classify_transformation(before: str, after: str) -> str | None:
    """Classify ONE before/after line pair into a family kind — the
    pure heart of the miner. None when the pair is no transformation
    the vocabulary covers (or is too large to be one)."""
    b = before.strip()
    a = after.strip()
    if not b or not a or b == a:
        return None
    if len(b) > MAX_SHAPE_LEN or len(a) > MAX_SHAPE_LEN:
        return None
    # imports/includes: the line IS the import change
    if _IMPORT_LINE_RE.match(a) or _IMPORT_LINE_RE.match(b):
        return IMPORT_UPDATE if (b and a) else None
    # wrapper: the ENTIRE before shape reappears nested inside one
    # wrapping call (checked before the member/bare comparisons so
    # the changed callee does not mask it)
    if b.rstrip().endswith(")") and b in a:
        idx = a.index(b)
        prefix, suffix = a[:idx], a[idx + len(b):]
        if prefix.rstrip().endswith("(") and \
                (suffix == ")" or suffix.startswith(")")):
            return WRAPPER
    # definition-shaped lines sync the declaration
    mb, ma = _DEF_LINE_RE.match(b), _DEF_LINE_RE.match(a)
    if mb and ma and mb.group("name") == ma.group("name"):
        return DECLARATION_SYNC
    # field/property -> accessor: attribute access becomes a call
    # (the before side must NOT already be a call)
    fb, fa = _FIELD_ACCESS_RE.match(b), _MEMBER_CALL_RE.match(a)
    if fb and fa and not fb.group("post").startswith("(") and \
            fb.group("recv") == fa.group("recv") and \
            not fb.group("fld").startswith(("get_", "set_")) and \
            fb.group("fld") in fa.group("name") and \
            _split_args(fa.group("args")) in ([], [""]):
        return FIELD_TO_ACCESSOR
    # member call: receiver preserved, member/args compared
    mb2, ma2 = _MEMBER_CALL_RE.match(b), _MEMBER_CALL_RE.match(a)
    if mb2 and ma2:
        if mb2.group("pre") == ma2.group("pre") and \
                mb2.group("recv") == ma2.group("recv") and \
                mb2.group("post") == ma2.group("post"):
            if mb2.group("name") != ma2.group("name") and \
                    mb2.group("args") == ma2.group("args"):
                return MEMBER_SUBSTITUTION
            if mb2.group("name") == ma2.group("name"):
                ba = _split_args(mb2.group("args"))
                aa = _split_args(ma2.group("args"))
                if ba != aa:
                    return _classify_arg_shape(ba, aa)
    # ownership move: same member and args, different receiver
    if mb2 and ma2 and mb2.group("name") == ma2.group("name") and \
            mb2.group("args") == ma2.group("args") and \
            mb2.group("recv") != ma2.group("recv") and \
            mb2.group("pre") == ma2.group("pre"):
        return OWNERSHIP_MOVE
    # bare call: name/args compared
    bb, ba2 = _BARE_CALL_RE.match(b), _BARE_CALL_RE.match(a)
    if bb and ba2 and bb.group("pre") == ba2.group("pre") and \
            bb.group("post") == ba2.group("post"):
        if bb.group("name") != ba2.group("name") and \
                bb.group("args") == ba2.group("args"):
            return CALL_RENAME
        if bb.group("name") == ba2.group("name"):
            ba3 = _split_args(bb.group("args"))
            aa3 = _split_args(ba2.group("args"))
            if ba3 != aa3:
                return _classify_arg_shape(ba3, aa3)
    return None


def _classify_arg_shape(ba: list[str], aa: list[str]) -> str | None:
    """Same callee, different argument lists — which arg family?"""
    if not ba and not aa:
        return None
    # addition: the new list is the old with ONE argument appended or
    # prepended
    if len(aa) == len(ba) + 1 and (aa[:-1] == ba or aa[1:] == ba):
        added = aa[-1] if aa[:-1] == ba else aa[0]
        return DEFAULT_ARG_INTRODUCTION if _LITERAL_ARG_RE.match(added) \
            else ARGUMENT_ADDITION
    # deletion: one argument dropped (first or last — the KIND does
    # not care which position)
    if len(ba) == len(aa) + 1 and (aa == ba[:-1] or aa == ba[1:]):
        return ARGUMENT_DELETION
    if len(ba) == len(aa) and _same_multiset(ba, aa) and ba != aa:
        return ARGUMENT_REORDERING
    # wrapper: every before-arg now nested inside one wrapping call
    if len(aa) == 1 and "(" in aa[0] and aa[0].endswith(")"):
        w = _BARE_CALL_RE.match(aa[0].strip())
        if w and _split_args(w.group("args")) == ba:
            return WRAPPER
    return None


@dataclass(frozen=True)
class TransformationFamily:
    """A concrete, evidence-gated transformation: the EXACT old shape
    replaced by the EXACT new shape. ``symbol`` is the stale symbol
    the family migrates away from (diagnostic matching); evidence and
    exemplars are RETAINED verbatim; ``sightings`` counts how many
    independent edits agree on this exact transformation (the
    multiple-consistent-exemplars corroborator)."""

    kind: str
    old: str
    new: str
    symbol: str
    evidence: tuple[str, ...]
    exemplars: tuple[tuple[str, str], ...]
    source_files: tuple[str, ...]
    sightings: int = 1


def _family_symbol(kind: str, old: str, new: str) -> str:
    """The stale symbol a family migrates away from — the word the
    diagnostic must name for the family to be relevant."""
    if kind in (MEMBER_SUBSTITUTION, OWNERSHIP_MOVE, FIELD_TO_ACCESSOR):
        m = _MEMBER_CALL_RE.match(old) or _FIELD_ACCESS_RE.match(old)
        if m:
            return (m.group("name") if "name" in m.groupdict()
                    else m.group("fld"))
    if kind in (CALL_RENAME, ARGUMENT_ADDITION, ARGUMENT_DELETION,
                ARGUMENT_REORDERING, DEFAULT_ARG_INTRODUCTION, WRAPPER,
                SIGNATURE_PROPAGATION, DECLARATION_SYNC):
        m = _BARE_CALL_RE.search(old) or _DEF_LINE_RE.search(old)
        if m:
            return m.group("name")
    if kind == IMPORT_UPDATE:
        m = re.search(rf"import\s+.*?\b({_IDENT})\s*$", new) or \
            re.search(rf"from\s+[\w.]+\s+import\s+({_IDENT})", new) or \
            re.search(r'#\s*include\s+"([^"]+)"', new) or \
            re.search(rf"\buse\s+[\w:]*({_IDENT})\b", new)
        if m:
            return m.group(1).split(".")[-1].split("/")[-1]
    # fallback: the last identifier in the old shape
    ids = re.findall(_IDENT, old)
    return ids[-1] if ids else ""


def mine_families(edits) -> tuple[list[TransformationFamily], list[str]]:
    """Mine families from the attributed edits' single-line before/
    after pairs. Returns (families, conflicts) — conflicts are the
    declined (kind, old) shapes whose exemplars disagree (the law:
    conflicting exemplars decline). Dedup by (kind, old, new); each
    agreeing edit counts as one sighting."""
    acc: dict[tuple[str, str, str], dict] = {}
    for e in edits or ():
        blines = [ln for ln in (e.before or "").splitlines() if ln.strip()]
        alines = [ln for ln in (e.after or "").splitlines() if ln.strip()]
        if len(blines) != 1 or len(alines) != 1:
            continue          # v1 mines single-line transformations
        kind = classify_transformation(blines[0], alines[0])
        if kind is None:
            continue
        old, new = blines[0].strip(), alines[0].strip()
        slot = acc.setdefault((kind, old, new), {
            "sightings": 0, "evidence": [], "files": set()})
        slot["sightings"] += 1
        slot["evidence"].append(
            f"exemplar from attributed edit {e.id} "
            f"({e.file}): {old!r} -> {new!r}")
        slot["files"].add(e.file)
    # the conflict pass: one (kind, old) -> many news declines ALL
    by_shape: dict[tuple[str, str], set[str]] = {}
    for (kind, old, new) in acc:
        by_shape.setdefault((kind, old), set()).add(new)
    conflicts: list[str] = []
    for (kind, old), news in by_shape.items():
        if len(news) > 1:
            conflicts.append(
                f"{kind}: {old!r} migrates to {len(news)} different "
                f"shapes ({', '.join(sorted(n[:40] for n in news))})")
    families: list[TransformationFamily] = []
    for (kind, old, new), slot in acc.items():
        if len(by_shape[(kind, old)]) > 1:
            continue          # conflicting shape: declined above
        # a DECLARATION_SYNC pair is also the propagation evidence —
        # the def-site change reaches the uses; emit BOTH kinds
        emitted = [(kind, old, new)]
        if kind == DECLARATION_SYNC:
            emitted.append((SIGNATURE_PROPAGATION, old, new))
        for k2, o2, n2 in emitted:
            families.append(TransformationFamily(
                kind=k2, old=o2, new=n2,
                symbol=_family_symbol(k2, o2, n2),
                evidence=tuple(slot["evidence"]),
                exemplars=((o2, n2),),
                source_files=tuple(sorted(slot["files"])),
                sightings=slot["sightings"]))
    return families, conflicts


def _introduced_symbol(family: TransformationFamily) -> str | None:
    """The API symbol the NEW shape introduces — the new callee,
    member, accessor, or wrapper name; the new owner for an ownership
    move. None when the family introduces no new symbol (arg-shape
    and signature families keep the same callee) — those gate purely
    on corroborators."""
    k = family.kind
    m = None
    if k in (MEMBER_SUBSTITUTION, CALL_RENAME, FIELD_TO_ACCESSOR,
             OWNERSHIP_MOVE):
        m = _MEMBER_CALL_RE.match(family.new.strip()) or \
            _BARE_CALL_RE.match(family.new.strip())
        if m and k == OWNERSHIP_MOVE:
            recv = m.group("recv")
            return recv.split(".")[-1].split("[")[0] or None
        if m:
            return m.group("name")
    if k == WRAPPER:
        m = _BARE_CALL_RE.match(family.new.strip())
        mo = _BARE_CALL_RE.match(family.old.strip())
        # RR24-74: an ARGUMENT-wrapped wrapper keeps the outer
        # callee — the introduced symbol is the INNER wrapper's
        # name (the gate then demands the wrapper exists in the
        # candidate; the unchanged outer callee always exists and
        # gated nothing).
        if m and mo and mo.group("name") == m.group("name"):
            for an_ in _split_args(m.group("args")):
                w = _BARE_CALL_RE.match(an_.strip())
                if w:
                    return w.group("name")
        if m:
            return m.group("name")
    return None


def family_gate(family: TransformationFamily, graph, candidate_texts,
                *, suggestion: str | None = None, edits=(),
                language_for_path=None) \
        -> tuple[bool, list[str]]:
    """THE EVIDENCE LAW for one family: (proven, evidence_additions).

    The kind's structural core PLUS at least one INDEPENDENT
    corroborator. The compiler's suggestion is a corroborator for the
    rename-like kinds only, and NEVER sufficient alone. Lexical
    similarity authorizes nothing — only these structural signals."""
    ev: list[str] = [f"family {family.kind}: {family.old!r} -> "
                     f"{family.new!r}"]
    rename_kind = family.kind in (MEMBER_SUBSTITUTION, CALL_RENAME,
                                  FIELD_TO_ACCESSOR)
    # core: whatever API symbol the new shape INTRODUCES must exist
    # C-side (imports excepted — the exemplar IS a candidate line)
    intro = _introduced_symbol(family)
    if intro:
        if not graph.files_defining_in_candidate(intro):
            ev.append(f"'{intro}' from the new shape is not defined "
                      f"in the candidate — core fails")
            return False, ev
        ev.append(f"'{intro}' is defined in the candidate")
    # core (rename-like): the stale symbol is GONE from the candidate
    if rename_kind and family.symbol:
        if graph.files_defining_in_candidate(family.symbol):
            ev.append(f"'{family.symbol}' is still defined in the "
                      f"candidate — core fails (the shared-name guard)")
            return False, ev
        ev.append(f"'{family.symbol}' is gone from the candidate")
    if family.kind == IMPORT_UPDATE:
        ev.append("the import exemplar is itself a candidate-side line")
    # --- corroborators (>= 1 required) ---------------------------------
    corroborators = 0
    # (1) multiple consistent edits agreeing on the transformation
    if family.sightings >= 2:
        corroborators += 1
        ev.append(f"{family.sightings} consistent exemplars")
    # (2) migrated call sites: the new shape appears C-side OUTSIDE
    # the exemplar sources — the branch already uses it. The boundary
    # regex matches the applier's: a substring inside another
    # identifier is not a migrated site. RR41-02: the scan runs on the
    # MASKED text (RR39-53's law at cluster_repair, unfixed here — a
    # docstring mention certified a rename family and the applier
    # rewrote the stale shape inside string content), and the evidence
    # entry names WHAT was seen (a code use — a prose mention matches
    # nothing and never corroborates).
    new_text = family.new.strip()
    if new_text:
        site_rx = re.compile(r"(?<![\w.])" + re.escape(new_text))
        sites = []
        for path in sorted(candidate_texts):
            if path in family.source_files:
                continue
            _lang = (language_for_path(path)
                     if language_for_path else None)
            body = candidate_texts[path]
            _seen: set[int] = set()
            for m in _code_matches(site_rx, body, _code_mask(body, _lang)):
                ln = body.count("\n", 0, m.start()) + 1
                if ln not in _seen:
                    _seen.add(ln)
                    sites.append(f"code use at {path}:{ln}")
        if sites:
            corroborators += 1
            ev.append(f"migrated {', '.join(sites[:3])}"
                      + (f" (+{len(sites) - 3} more)" if len(sites) > 3
                         else ""))
    # (2b) the import family's structural corroboration: the API
    # symbol is ALREADY referenced in a non-source file that lacks
    # the new import line — the branch transformed the API and this
    # file still stands on the old one
    if family.kind == IMPORT_UPDATE and family.symbol:
        sym_rx = re.compile(rf"\b{re.escape(family.symbol)}\b")
        new_line = family.new.strip()
        for path in sorted(candidate_texts):
            if path in family.source_files:
                continue
            body = candidate_texts[path]
            # RR41-02: the reference is a CODE reference (masked) —
            # prose is not a use
            _lang = (language_for_path(path)
                     if language_for_path else None)
            if _code_matches(sym_rx, body, _code_mask(body, _lang)) and \
                    not any(ln.strip() == new_line
                            for ln in body.split("\n")):
                corroborators += 1
                ev.append(f"'{family.symbol}' is code-referenced in "
                          f"{path} without the transformed import")
                break
    # (3) the compiler's suggestion — rename kinds only, bundled with
    # the core above; NEVER sufficient alone (it is just one vote)
    if rename_kind and suggestion and \
            suggestion in re.findall(_IDENT, family.new):
        corroborators += 1
        ev.append("suggestion corroborates the new shape")
    # (4) the declaration diff: the symbol's C-side definition sites
    # were touched by the branch's own edits — the family's exemplar
    # sources or any other attributed edit (the def itself changed)
    if family.symbol:
        def_files = graph.files_defining_in_candidate(family.symbol)
        overlap = def_files & set(family.source_files)
        touched = {e.file for e in (edits or ())} & def_files
        if overlap or touched:
            corroborators += 1
            sites = sorted(overlap | touched)
            ev.append(f"the declaration diff: {family.symbol} is "
                      f"defined in an edited file "
                      f"({', '.join(sites[:3])})")
    if corroborators < 1:
        ev.append("no independent corroborator — the law declines")
        return False, ev
    return True, ev


def _code_mask(text: str, language: str | None) -> str | None:
    """The text with every string/comment character (delimiters
    included) NULed — length- and offset-preserving — or None when no
    language is known (the caller then keeps the raw contract).
    RR41-02: the gate's corroborators and the appliers must agree on
    WHAT counts as a use — a raw scan counts a docstring mention
    (RR39-53's law at cluster_repair, ported to the seats it named but
    never fixed). Matches still run on the RAW text (a shape carrying
    its own string literal must keep matching); a match whose START
    sits inside a string or comment is not a use.
    The review pass: an f-string's ``{...}`` interpolation is LIVE
    CODE (the validator path's own law) — masking it made a rename's
    applier SKIP the interpolation site and ship a PARTIAL rewrite
    (`f"got {fetch_data(url)} rows"` kept the stale symbol in
    executing code); the interpolation rides verbatim now (JS/TS
    template literals have no preserve flag yet — the lexer blanks
    ``${...}`` whole, a registered corner)."""
    if not language:
        return None
    from capybase.adapters.string_lexer import blank_strings_and_comments
    return blank_strings_and_comments(
        text, language, string_char="\x00", comment_char="\x00",
        preserve_fstring_interpolation=True)


def _code_matches(rx, text: str, mask: str | None) -> list:
    """``rx``'s matches in ``text`` that START in code."""
    return [m for m in rx.finditer(text)
            if mask is None or mask[m.start()] != "\x00"]


def apply_family(text: str, family: TransformationFamily,
                 language: str | None = None) \
        -> tuple[str | None, tuple[int, ...], str]:
    """(new_text, changed_lines, reason). EXACT-text replace-all of
    the old shape — occurrence semantics are the M1 doctrine (every
    occurrence; the family IS the proven transformation). No-op and
    absent shapes decline honestly. IMPORT_UPDATE applies as an
    injection after the last import line (M3's doctrine)."""
    old = family.old
    if not old or old == family.new:
        return None, (), "empty or identity shape"
    if family.kind == IMPORT_UPDATE:
        # RR41-08's one-grid law covers this branch too: the old
        # splitlines(keepends=True) enumerate counted a form feed (or
        # U+2028/U+0085) as a line boundary and reported changed_lines
        # off by the count of those — the shape branch and
        # apply_pattern speak split("\n")
        lines = text.split("\n")
        stripped = [ln.strip() for ln in lines]
        if family.new.strip() in stripped:
            return None, (), "the import line already present"
        # the stale (T-side) import line, when present, is replaced;
        # otherwise the new line is injected after the last import
        # (M3's doctrine)
        out: list[str] = []
        changed: list[int] = []
        n = len(lines)
        for i, ln in enumerate(lines, 1):
            if ln.strip() == family.old:
                # RR37-59 (RR24-44's law, member_lookup's form): the
                # replacement speaks the FILE's convention — the stored
                # sides are stripped, and a bare "+ \"\\n\"" re-terminated
                # the replaced CRLF line (and its \r) as the file's only
                # LF line; the matched line's OWN ending is strictly
                # better on mixed files (the item keeps its CRLF "\r",
                # the join supplies the "\n")
                if i == n and not text.endswith("\n"):
                    # the file's last line, unterminated: the replaced
                    # import line still ends with a line ending (the
                    # keepends form's own law)
                    out.append(family.new.rstrip("\r\n") +
                               ("\r\n" if ln.endswith("\r") else "\n"))
                else:
                    out.append(family.new.rstrip("\r\n") +
                               ("\r" if ln.endswith("\r") else ""))
                changed.append(i)
            else:
                out.append(ln)
        if not changed:
            _eol = "\r\n" if "\r\n" in text else "\n"
            insert_at = import_insert_at(out)
            if insert_at >= len(out):
                out.append(family.new.rstrip("\r\n") + _eol)
            else:
                out.insert(insert_at,
                           family.new.rstrip("\r\n") +
                           ("\r" if _eol == "\r\n" else ""))
            changed = [insert_at + 1]
        return "\n".join(out), tuple(changed), ""
    # the boundary guard: the shape must not match INSIDE an
    # identifier or after a dot-slot — 'm.old(x)' must not rewrite
    # 'xm.old(x)' (a different receiver) and the bare 'old(x)' must
    # not rewrite 'bold(x)' or the member call 'obj.old(x)' (the
    # family's evidence is about THIS shape, not its substrings).
    # RR41-02: the MATCH runs on the MASKED text (a string-literal or
    # comment mention is not a use — the raw sub rewrote the stale
    # shape inside string content) and the replacement is spliced at
    # the masked spans, never re-substituted into raw text.
    pattern = re.compile(r"(?<![\w.])" + re.escape(old))
    matches = _code_matches(pattern, text, _code_mask(text, language))
    if not matches:
        return None, (), "the old shape is absent (in code)"
    out: list[str] = []
    last = 0
    lines_with: list[int] = []
    for m in matches:
        out.append(text[last:m.start()])
        out.append(family.new)
        last = m.end()
        ln = text.count("\n", 0, m.start()) + 1
        if ln not in lines_with:
            lines_with.append(ln)
    out.append(text[last:])
    new_text = "".join(out)
    if new_text == text:
        return None, (), "no-op"
    # RR41-08: the SAME split("\n") grid apply_pattern's _line_of
    # speaks (the old splitlines() here disagreed on \x0c-bearing
    # text)
    return new_text, tuple(lines_with), ""


# ---------------------------------------------------------------------------
# P62 (S29-253's M6-B): ANTI-UNIFICATION MINING — generalize a proven
# family's exemplar into a TYPED PATTERN ($recv.old($a1) ->
# $recv.new($a1); connect($a1) -> connect($a1, 5432)) so the exact-text
# doctrine stops where the site's own argument text differs. The
# API-DETERMINED tokens stay literal (the new callee/member name, the
# added literal value, the deleted argument, the new parameter name);
# the SITE-DETERMINED tokens become capture variables (the receiver,
# the shared arguments). Discovery is deterministic per-kind structural
# generalization; the model may aid DISCOVERY later only by proposing
# pairs that enter through this same mine -> gate -> generalize path.
# DEPLOYED EXECUTION IS ALWAYS DETERMINISTIC (match + substitute).
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TransformationPattern:
    """A generalized transformation with capture variables. ``old``/
    ``new`` are pattern texts ($recv, $a1, $a2, ...); ``variables``
    lists them; ``source`` names the family that evidenced the
    pattern."""

    kind: str
    old: str
    new: str
    symbol: str
    variables: tuple[str, ...]
    source: str
    family_old: str
    family_new: str


_VAR_TOKEN_RE = re.compile(r"\$([A-Za-z_]\w*)")


def _generalize_call(shape: str) -> tuple[str, list[str]] | None:
    """`f(x, y)` / `m.f(x)` -> the shape with its arguments replaced by
    $aN (names and receivers kept literal), plus the variable list."""
    m = _MEMBER_CALL_RE.match(shape) or _BARE_CALL_RE.match(shape)
    if not m:
        return None
    gd = m.groupdict()
    args = _split_args(gd.get("args") or "")
    names = [f"$a{i}" for i in range(1, len(args) + 1)]
    recv = gd.get("recv")
    recv_part = f"$recv." if recv else ""
    pre = gd.get("pre") or ""
    post = gd.get("post") or ""
    return f"{pre}{recv_part}{gd['name']}({', '.join(names)}){post}", names


def _align_gen(oa: list[str], na: list[str], *, literal_check: bool,
               fill: str | None = None) -> tuple[str, str] | None:
    """Position-wise generalization of two argument lists: shared
    tokens become $aN; an extra token in ``na`` stays literal (the
    API's new value — checked against the literal grammar for CALL
    arguments, allowed as a parameter name for definitions); an extra
    token in ``oa`` stays literal (the API dropped it). None when the
    shapes cannot be safely aligned."""
    # the permutation check FIRST: an equal-length list whose tokens
    # are the same multiset in a different order is a REORDERING — the
    # position-wise branch below would otherwise bake the exemplar's
    # own tokens into the new pattern as literals
    if len(oa) == len(na) and len(oa) > 1 and \
            sorted(oa) == sorted(na) and oa != na:
        # RR13-11: occurrence-aware mapping — oa.index(t) returns the
        # FIRST occurrence for duplicated argument names, collapsing
        # every duplicate onto one capture variable and dropping the
        # others.
        _seen: dict[str, int] = {}
        _map = []
        for t in na:
            _k = _seen.get(t, 0)
            _starts = [i for i, x in enumerate(oa) if x == t]
            _map.append(_starts[min(_k, len(_starts) - 1)] + 1)
            _seen[t] = _k + 1
        return (", ".join(f"$a{i + 1}" for i in range(len(oa))),
                ", ".join(f"$a{i}" for i in _map))
    if len(oa) == len(na):
        # differing tokens at equal counts would generalize the OLD
        # token but literalize the NEW one — for definitions that is
        # a PARAM RENAME (the site's body still uses its own name);
        # unsafe, the family stays exact-text
        if any(a != b for a, b in zip(oa, na)):
            return None
        return (", ".join(f"$a{i + 1}" for i in range(len(oa))),
                ", ".join(f"$a{i + 1}" for i in range(len(oa))))
    if len(na) == len(oa) + 1:
        if na[1:] == oa:
            extra, front = na[0], True
        elif na[:-1] == oa:
            extra, front = na[-1], False
        else:
            return None
        if literal_check and not _LITERAL_ARG_RE.match(extra):
            # never INVENT a call argument — P68 rung 2 lets the model
            # FILL the template's parameter, but only with a validated
            # simple expression
            if fill is None or not _FILL_VALUE_RE.fullmatch(fill) or \
                    len(fill) > MAX_SHAPE_LEN:
                return None
            extra = fill
        vars_ = [f"$a{i + 1}" for i in range(len(oa))]
        new_parts = ([extra] + vars_) if front else (vars_ + [extra])
        return ", ".join(vars_), ", ".join(new_parts)
    if len(oa) == len(na) + 1:
        if oa[1:] == na:
            extra, front = oa[0], True
        elif oa[:-1] == na:
            extra, front = oa[-1], False
        else:
            return None
        vars_ = [f"$a{i + 1}" for i in range(len(na))]
        old_parts = ([extra] + vars_) if front else (vars_ + [extra])
        return ", ".join(old_parts), ", ".join(vars_)
    return None


def pattern_from_family(family: TransformationFamily, *,
                        fill: str | None = None) \
        -> TransformationPattern | None:
    """Generalize a family's exemplar into a typed pattern — per-kind
    structural anti-unification. None when the kind is exact-only
    (imports) or the generalization would have to INVENT a value the
    evidence does not determine (a non-literal added call argument)."""
    k, o, n = family.kind, family.old.strip(), family.new.strip()
    if k == IMPORT_UPDATE:
        return None
    # RR44-24 (RF-912, apply_family's law at its third layer): an
    # IDENTITY family (o == n after the strip) never mints — the miner
    # mines nothing from an identical edit, but a hand-built family or
    # a coincidental identical changed-line pair reached the minter
    # and materialized an identity pattern.
    if o == n:
        return None
    built: tuple[str, str] | None = None

    if k in (ARGUMENT_ADDITION, DEFAULT_ARG_INTRODUCTION,
             ARGUMENT_DELETION, ARGUMENT_REORDERING,
             DECLARATION_SYNC, SIGNATURE_PROPAGATION):
        do_, dn = _DEF_LINE_RE.match(o), _DEF_LINE_RE.match(n)
        if do_ and dn and do_.group("name") == dn.group("name"):
            gen = _align_gen(_split_args(do_.group("args")),
                             _split_args(dn.group("args")),
                             literal_check=False)
            if gen:
                # RR13-11: VERBATIM prefix/suffix reconstruction —
                # each line keeps its OWN keyword and tail; the old
                # hardcoded `def ...():` synthesized PYTHON signatures
                # into Rust/Go files (a fn foo(x: i32) sync emitted
                # `def foo(...):` — broken syntax in the target).
                built = (o[:do_.start("args")] + gen[0] + o[do_.end("args"):],
                         n[:dn.start("args")] + gen[1] + n[dn.end("args"):])
        else:
            mo, mn = _MEMBER_CALL_RE.match(o), _MEMBER_CALL_RE.match(n)
            bo, bn = _BARE_CALL_RE.match(o), _BARE_CALL_RE.match(n)
            if mo and mn and mo.group("pre") == mn.group("pre") and \
                    mo.group("recv") == mn.group("recv") and \
                    mo.group("name") == mn.group("name") and \
                    mo.group("post") == mn.group("post"):
                gen = _align_gen(_split_args(mo.group("args")),
                                 _split_args(mn.group("args")),
                                 literal_check=True, fill=fill)
                if gen:
                    built = (f"{mo.group('pre')}{mo.group('recv')}."
                             f"{mo.group('name')}({gen[0]})"
                             f"{mo.group('post')}",
                             f"{mn.group('pre')}{mn.group('recv')}."
                             f"{mn.group('name')}({gen[1]})"
                             f"{mn.group('post')}")
            elif bo and bn and bo.group("pre") == bn.group("pre") and \
                    bo.group("name") == bn.group("name") and \
                    bo.group("post") == bn.group("post"):
                gen = _align_gen(_split_args(bo.group("args")),
                                 _split_args(bn.group("args")),
                                 literal_check=True, fill=fill)
                if gen:
                    built = (f"{bo.group('pre')}{bo.group('name')}"
                             f"({gen[0]}){bo.group('post')}",
                             f"{bn.group('pre')}{bn.group('name')}"
                             f"({gen[1]}){bn.group('post')}")
    elif k == MEMBER_SUBSTITUTION:
        gen = _generalize_call(o)
        gen2 = _generalize_call(n)
        if gen and gen2 and gen[1] == gen2[1]:
            built = (gen[0], gen2[0])
    elif k == CALL_RENAME:
        gen = _generalize_call(o)
        gen2 = _generalize_call(n)
        if gen and gen2 and gen[1] == gen2[1]:
            built = (gen[0], gen2[0])
    elif k == WRAPPER:
        idx = n.find(o)
        gen = _generalize_call(o) if idx >= 0 else None
        if gen:
            built = (gen[0], n[:idx] + gen[0] + n[idx + len(o):])
        else:
            # RR24-74: ARGUMENT-wrapped wrappers — o is not a
            # contiguous substring of n (the wrap sits INSIDE the
            # argument list). Same callee, one position wrapped:
            # old gets $aN at the slot, new gets W($aN); every
            # other position stays the shared literal.
            mo = _BARE_CALL_RE.match(o.strip())
            mn2 = _BARE_CALL_RE.match(n.strip())
            if mo and mn2 and mo.group("name") == mn2.group("name"):
                oa = _split_args(mo.group("args"))
                na = _split_args(mn2.group("args"))
                if len(oa) == len(na):
                    for i, (ob, an_) in enumerate(zip(oa, na)):
                        if ob == an_:
                            continue
                        _an = an_.strip()
                        w = _BARE_CALL_RE.match(_an)
                        if w and _split_args(w.group("args")) == [ob]:
                            var = f"$a{i + 1}"
                            old_args = [var if j == i else a
                                        for j, a in enumerate(oa)]
                            # RR41-01: mint from the SPAN the guard
                            # located — a first-occurrence
                            # replace(ob, var, 1) landed inside the
                            # wrap callee's own name when it contains
                            # the token (exp ⊃ p: foo(ex$a1(p)))
                            new_arg = (_an[:w.start("args")] + var
                                       + _an[w.end("args"):])
                            new_args = [new_arg if j == i else a
                                        for j, a in enumerate(na)]
                            built = (
                                f"{mn2.group('name')}({', '.join(old_args)})",
                                f"{mn2.group('name')}({', '.join(new_args)})")
                            break
    elif k == FIELD_TO_ACCESSOR:
        fo = _FIELD_ACCESS_RE.match(o)
        fn = _MEMBER_CALL_RE.match(n)
        if fo and fn and fo.group("recv").split(".")[-1] == \
                fn.group("recv").split(".")[-1] and \
                fo.group("fld") in fn.group("name"):
            built = (f"$recv.{fo.group('fld')}",
                     f"$recv.{fn.group('name')}()")
    elif k == OWNERSHIP_MOVE:
        # the receivers ARE the transformation (A.f -> B.f): literal
        # on both sides; only the arguments generalize
        mo, mn = _MEMBER_CALL_RE.match(o), _MEMBER_CALL_RE.match(n)
        if mo and mn and mo.group("name") == mn.group("name") and                 mo.group("recv") != mn.group("recv"):
            gen = _align_gen(_split_args(mo.group("args")),
                             _split_args(mn.group("args")),
                             literal_check=True)
            if gen:
                built = (f"{mo.group('pre')}{mo.group('recv')}."
                         f"{mo.group('name')}({gen[0]})"
                         f"{mo.group('post')}",
                         f"{mn.group('pre')}{mn.group('recv')}."
                         f"{mn.group('name')}({gen[1]})"
                         f"{mn.group('post')}")
    if not built:
        return None
    old_pat, new_pat = built
    old_vars = set(_VAR_TOKEN_RE.findall(old_pat))
    new_vars = set(_VAR_TOKEN_RE.findall(new_pat))
    if not old_vars - {"recv"} and "$recv" not in old_pat:
        return None                    # a pattern needs a literal anchor
    if new_vars - old_vars:
        return None                    # a var with no capture source
    return TransformationPattern(
        kind=k, old=old_pat, new=new_pat, symbol=family.symbol,
        variables=tuple(sorted(old_vars)),
        source=f"family {family.kind} {family.old!r} -> "
               f"{family.new!r} ({family.sightings} sighting(s))",
        family_old=family.old, family_new=family.new)


def _pattern_rx(pattern_text: str) -> re.Pattern:
    """The pattern's matching regex: literals escaped, $recv capturing
    a receiver expression, $aN capturing a simple (comma/paren-free)
    argument — and the P61 boundary guard (no match inside an
    identifier or after a dot-slot)."""
    out: list[str] = ["(?<![\\w.])"]
    i = 0
    for m in _VAR_TOKEN_RE.finditer(pattern_text):
        out.append(re.escape(pattern_text[i:m.start()]))
        if m.group(1) == "recv":
            out.append("(?P<recv>[\\w\\].\\[]+)")
        else:
            out.append(f"(?P<{m.group(1)}>[^,()\\n]*)")
        i = m.end()
    out.append(re.escape(pattern_text[i:]))
    return re.compile("".join(out))


def apply_pattern(text: str, pattern: TransformationPattern,
                  language: str | None = None) \
        -> tuple[str | None, tuple[int, ...],
                 tuple[tuple[str, str], ...], str]:
    """(new_text, changed_lines, concrete_pairs, reason). Deterministic
    execution: every match must capture NON-EMPTY, CONSISTENT values
    (one invalid site declines the WHOLE application — no partial
    transformations); the concrete (matched, replacement) pairs ride
    for the obligation guard."""
    try:
        rx = _pattern_rx(pattern.old)
    except re.error:
        # a hand-built pattern repeating a variable cannot compile
        # (duplicate group names) — decline honestly, never crash
        return None, (), (), ("the pattern repeats a variable and "
                              "cannot compile")
    # RR41-02: a match starting inside a string or comment is not a
    # site (the exact applier's law)
    matches = _code_matches(rx, text, _code_mask(text, language))
    if not matches:
        return None, (), (), "the pattern matches nothing (in code)"
    pairs: list[tuple[str, str]] = []
    for m in matches:
        caps: dict[str, str] = {}
        for name, val in m.groupdict().items():
            # the strip is the EMPTINESS test only; the substitution
            # uses the capture VERBATIM — a site's interior spacing
            # is preserved (the transformation adds exactly the
            # pattern's tokens and never normalizes the rest)
            if not (val or "").strip():
                return None, (), (), (f"empty capture ${name} — the "
                                      f"site is not a transformation "
                                      f"instance")
            caps[name] = val or ""
        missing = set(_VAR_TOKEN_RE.findall(pattern.new)) - set(caps)
        if missing:
            # defense-in-depth for hand-built patterns: a variable
            # with no capture source is not substitutable
            return None, (), (), (f"no capture source for "
                                  f"${sorted(missing)[0]} — declining")
        replacement = _VAR_TOKEN_RE.sub(
            lambda mm: caps[mm.group(1)], pattern.new)
        pairs.append((m.group(0), replacement))
    out: list[str] = []
    last = 0
    lines_with: list[int] = []

    def _line_of(offset: int) -> int:
        return text.count("\n", 0, offset) + 1
    for m, (_o, rep) in zip(matches, pairs):
        out.append(text[last:m.start()])
        out.append(rep)
        last = m.end()
        ln = _line_of(m.start())
        if ln not in lines_with:
            lines_with.append(ln)
    out.append(text[last:])
    new_text = "".join(out)
    if new_text == text:
        return None, (), (), "no-op"
    return new_text, tuple(lines_with), tuple(pairs), ""
