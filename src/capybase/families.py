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


def _split_args(args: str) -> list[str]:
    """Top-level comma split, respecting nesting and quotes."""
    parts: list[str] = []
    depth = 0
    quote = ""
    cur: list[str] = []
    for ch in args:
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'":
            quote = ch
            cur.append(ch)
        elif ch in "(<[{" or (ch == "[" ):
            depth += 1
            cur.append(ch)
        elif ch in ")>]}" and depth:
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
        if m:
            return m.group("name")
    return None


def family_gate(family: TransformationFamily, graph, candidate_texts,
                *, suggestion: str | None = None, edits=()) \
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
    # identifier is not a migrated site.
    new_text = family.new.strip()
    if new_text:
        site_rx = re.compile(r"(?<![\w.])" + re.escape(new_text))
        sites = []
        for path in sorted(candidate_texts):
            if path in family.source_files:
                continue
            for i, ln in enumerate(candidate_texts[path].splitlines(), 1):
                if site_rx.search(ln):
                    sites.append(f"{path}:{i}")
        if sites:
            corroborators += 1
            ev.append(f"migrated call site(s) {', '.join(sites[:3])}"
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
            if sym_rx.search(body) and                     not any(ln.strip() == new_line
                            for ln in body.splitlines()):
                corroborators += 1
                ev.append(f"'{family.symbol}' is referenced in "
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


def apply_family(text: str, family: TransformationFamily) \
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
        lines = text.splitlines(keepends=True)
        stripped = [ln.strip() for ln in lines]
        if family.new.strip() in stripped:
            return None, (), "the import line already present"
        # the stale (T-side) import line, when present, is replaced;
        # otherwise the new line is injected after the last import
        # (M3's doctrine)
        out: list[str] = []
        changed: list[int] = []
        for i, ln in enumerate(lines, 1):
            if ln.strip() == family.old:
                out.append(family.new
                           if family.new.endswith("\n")
                           else family.new + "\n")
                changed.append(i)
            else:
                out.append(ln)
        if not changed:
            insert_at = 0
            for i, ln in enumerate(out):
                if re.match(r"^\s*(#include|import |use |from )", ln):
                    insert_at = i + 1
            out.insert(insert_at, family.new
                       if family.new.endswith("\n")
                       else family.new + "\n")
            changed = [insert_at + 1]
        return "".join(out), tuple(changed), ""
    # the boundary guard: the shape must not match INSIDE an
    # identifier or after a dot-slot — 'm.old(x)' must not rewrite
    # 'xm.old(x)' (a different receiver) and the bare 'old(x)' must
    # not rewrite 'bold(x)' or the member call 'obj.old(x)' (the
    # family's evidence is about THIS shape, not its substrings)
    pattern = re.compile(r"(?<![\w.])" + re.escape(old))
    if not pattern.search(text):
        return None, (), "the old shape is absent"
    new_text = pattern.sub(family.new.replace("\\", "\\\\"), text)
    if new_text == text:
        return None, (), "no-op"
    lines_with = []
    for i, ln in enumerate(text.splitlines(), 1):
        if pattern.search(ln):
            lines_with.append(i)
    return new_text, tuple(lines_with), ""
