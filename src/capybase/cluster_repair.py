"""P34 (S29-235's order): the EXISTING deterministic machinery over the
cluster FIRST — no new resolver, no model.

Given a RepairCluster (P33) and its graph, attempt repairs from
evidence the system already holds:

M1 diagnostic-suggested substitution — the compiler's own ``did you
   mean 'X'`` (gcc/clang) or rustc's similar-name/consider hints, GUARDED
   by the graph: the missing symbol was defined on the target side (the
   edit removed it), the suggested symbol is defined in the CANDIDATE
   (the replacement is real), and exactly one candidate exists.
M2 edit-derived rename propagation — the top attributed edit IS a
   single-identifier rename (before vs after differ by exactly the
   identifier); propagate it to the cluster's reference sites.
   M1 and M2 agreeing is the strongest signal; disagreeing declines.
M3 declaration injection (the micro-CEGIS C1 doctrine, cluster-scoped):
   an undeclared identifier whose injectable declaration exists in the
   cluster's target-side or sibling texts gets the declaration inserted.
M4 evidence-gated transformation families (P61/P62) — the candidate's
   OWN attributed edits demonstrate the transformation the stale site
   needs; proven families (or their generalized patterns) apply.
M5 the promoted registry (CX1) — rules the mining pipeline promoted
   from accumulated repair experience apply through the same pattern
   layer; the flywheel's consumer side (the obligation guard and the
   plan verifier still judge).

Every application is typed (file, new_text, mechanism, evidence,
changed sites), conservative (whole-word, unambiguous, cluster files
ONLY — outside-cluster edits are the accounting verifier's rejection
class), and journaled upstream by the caller (P37's loop).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from capybase.repair_graph import RepairCluster, language_for

MECH_SUBSTITUTION = "diagnostic_suggested_substitution"
MECH_RENAME = "edit_rename_propagation"
MECH_INJECTION = "declaration_injection"

#: CX1: the registry stage consults at most this many promoted entries
#: per cluster (a pathological registry must not become a scan cost —
#: entries load in file order, the cap is deterministic).
REGISTRY_MAX_ENTRIES = 64

#: gcc/clang ("did you mean 'X';?") and python's runtime form
#: ("Did you mean: 'X'?") — capital, colon, optional spacing.
_DID_YOU_MEAN_RE = re.compile(
    r"[Dd]id you mean\s*:?\s*[.`'\"]*(?P<sym>[A-Za-z_]\w*)[.`'\"]?")
_RUSTC_SIMILAR_RE = re.compile(
    r"(?:a method|an? item|a variant) with a similar name exists: "
    r"[`'\"](?P<sym>[A-Za-z_]\w*)[`'\"]")
_RUSTC_CONSIDER_RE = re.compile(
    r"consider (?:using|importing|calling) [`'\"]?(?P<sym>[A-Za-z_]\w*)")
_UNDECLARED_RE = re.compile(
    r"(?:'(?P<q>[A-Za-z_]\w*)' undeclared|cannot find (?:value|function|"
    r"struct) `(?P<b>[A-Za-z_]\w*)`|undeclared identifier "
    r"'?(?P<c>[A-Za-z_]\w*)'?)")
_IDENT_LINE_RE = re.compile(r"[A-Za-z_]\w*")


def parse_suggestion(message: str) -> str | None:
    """The tool's own suggested replacement, when it names exactly one."""
    for rx in (_DID_YOU_MEAN_RE, _RUSTC_SIMILAR_RE, _RUSTC_CONSIDER_RE):
        m = rx.search(message or "")
        if m:
            return m.group("sym")
    return None


def derive_rename(edit) -> tuple[str, str] | None:
    """(old, new) when the edit IS a single-identifier rename — the
    before/after lines differ by exactly one identifier each side."""
    if edit is None:
        return None
    # RR39-73: masked — a rename edit that also touched a comment or
    # string pulled the prose's words into the identifier sets,
    # len(removed) exceeded 1, and the rename relation was never
    # derived (the module's own rewrite layer masks for exactly this
    # reason).
    from capybase.adapters.string_lexer import blank_strings_and_comments
    from capybase.conflict_extractor import detect_language
    _lang = detect_language(getattr(edit, "file", "") or "")
    _before = blank_strings_and_comments(edit.before or "", _lang)
    _after = blank_strings_and_comments(edit.after or "", _lang)
    old_ids = set(_IDENT_LINE_RE.findall(_before))
    new_ids = set(_IDENT_LINE_RE.findall(_after))
    removed = old_ids - new_ids
    added = new_ids - old_ids
    if len(removed) == 1 and len(added) == 1:
        return removed.pop(), added.pop()
    return None


@dataclass(frozen=True)
class RepairApplication:
    file: str
    new_text: str
    mechanism: str
    evidence: tuple[str, ...]
    changed_lines: tuple[int, ...]      # 1-based lines touched
    # the (old, new) rewrites this application performs — the
    # obligation guard transforms an edit's after-text by them before
    # its containment check, so a CORRECT repair whose rewrite touches
    # the edit's own lines (the stale call inside the merged region)
    # is not falsely declined
    rewrites: tuple[tuple[str, str], ...] = ()


def _string_spans(ln: str, *, rust: bool = False) -> list[tuple[int, int]]:
    """Spans of ``ln`` inside string literals (quote-aware, escapes
    honored; an unterminated quote masks to end-of-line — the
    conservative direction, it only declines a rewrite).

    RR20-07: with ``rust``, a LIFETIME quote (``'a`` / ``'static``)
    is code, not a string opener — the lexical rule mirrors the
    string_lexer's Family-A lifetime guard (an identifier char
    follows, no closing quote after one char, no identifier char
    precedes). The old scan paired lifetime quotes with each other
    and the last one masked to end-of-line, hiding every identifier
    after it from the renamer. ``rust=False`` (the default) keeps
    today's behavior for every other language — python's multi-char
    single-quoted strings stay masked."""
    spans: list[tuple[int, int]] = []
    i, n = 0, len(ln)
    while i < n:
        ch = ln[i]
        if ch == "'" and rust:
            nxt1 = ln[i + 1] if i + 1 < n else ""
            nxt2 = ln[i + 2] if i + 2 < n else ""
            prev = ln[i - 1] if i > 0 else ""
            if ((nxt1.isalpha() or nxt1 == "_") and nxt2 != "'"
                    and not (prev.isalnum() or prev == "_")):
                # Rust lifetime — code, not a string. Skip the quote
                # only; the identifier chars scan as code.
                i += 1
                continue
            # a char literal ('X' / '\\n') or an unterminated quote
            # falls through to the ordinary scan below.
        if ch in ('"', "'"):
            j = i + 1
            while j < n:
                if ln[j] == "\\":
                    j += 2
                    continue
                if ln[j] == ch:
                    break
                j += 1
            # RR39-72: the span INCLUDES the closing quote — the old
            # (i, j) left it OUT, so _rewrite_identifier's next code
            # slice began with the quote and token boundaries
            # corrupted.
            spans.append((i, min(j + 1, n)))
            i = min(j, n - 1) + 1
        else:
            i += 1
    return spans


def _rewrite_identifier(text: str, old: str, new: str,
                        target_lines: "set[int] | None" = None,
                        language: str | None = None):
    """Whole-word replace; returns (new_text, changed 1-based lines).
    Substring occurrences inside longer identifiers are NOT touched.
    RR14-15: comment-LED lines are never rewritten, occurrences
    inside string literals are masked, and ``target_lines`` (a
    relation's applicability) scopes the rewrite to the stale uses
    the relation itself attests — an evolution relation for
    client.py:84 must not touch log_utils.py's strings or models.py's
    fields."""
    # RR38-42: the LOOKAROUND boundary class — the evolution miner
    # attests punctuation-tailed stale uses with (?<!\w)...(?!\w)
    # (RR27-09's own pinned reason: a trailing \b after `operator->`
    # demands a word char where the grammar has none and never fires);
    # \b here made the rewriter pass over exactly the uses the
    # relation's applicability attests.
    rx = re.compile(rf"(?<!\w){re.escape(old)}(?!\w)")
    lines_out: list[str] = []
    changed: list[int] = []
    for i, ln in enumerate(text.splitlines(keepends=True), start=1):
        if target_lines is not None and i not in target_lines:
            lines_out.append(ln)
            continue
        stripped = ln.lstrip()
        if rx.search(ln) and not stripped.startswith(
                ("#", "//", "/*", "*", "<!--")):
            # substitute only OUTSIDE string literals
            masked = _string_spans(ln, rust=(language == "rust"))
            segs: list[str] = []
            pos = 0
            hit = False
            for s, e in masked:
                code = ln[pos:s]
                if rx.search(code):
                    hit = True
                    # RR22-04: literal replacement — a template parses
                    # backslashes in `new` (crash or silent corrupt)
                    code = rx.sub(lambda _m: new, code)
                segs.append(code)
                segs.append(ln[s:e])
                pos = e
            tail = ln[pos:]
            if rx.search(tail):
                hit = True
                tail = rx.sub(lambda _m: new, tail)
            segs.append(tail)
            if hit:
                changed.append(i)
                lines_out.append("".join(segs))
                continue
        lines_out.append(ln)
    return "".join(lines_out), changed


def _rewrite_substring(text: str, old: str, new: str,
                       target_lines: "set[int] | None" = None
                       ) -> tuple[str, list[int]]:
    """Exact-substring rewrite, occurrence-wise: an occurrence rewrites
    when its line span touches a line the scope names — the applier's
    own rule for call texts (a multi-line occurrence is one unit). A
    ``None`` scope rewrites every occurrence, as ``str.replace`` does.
    Lines are the text's own, 1-based. Answers the rewritten text and
    the lines of ``text`` the rewritten occurrences span, sorted — the
    applier's and the projection's one walk (a non-empty ``old`` is the
    callers' own guard)."""
    parts: list[str] = []
    changed: set[int] = set()
    last = 0
    pos = text.find(old)
    while pos != -1:
        start_line = text.count("\n", 0, pos) + 1
        end_line = start_line + old.count("\n")
        if target_lines is None or any(
                ln in target_lines for ln in range(start_line, end_line + 1)):
            parts.append(text[last:pos])
            parts.append(new)
            last = pos + len(old)
            changed.update(range(start_line, end_line + 1))
        pos = text.find(old, pos + len(old))
    parts.append(text[last:])
    return "".join(parts), sorted(changed)


def _substitution_candidates(cluster: RepairCluster, graph,
                             diagnostics: list, old: str, relations=()) \
        -> list[tuple[str, list[str], "set[tuple[str, int]] | None"]]:
    """ALL viable successors for a stale symbol — the portfolio's
    rename hypotheses (P63 retains every admissible hypothesis; the
    ambiguity verdict belongs to resolve_portfolio, not here).
    (candidate, evidence, applicability) sorted by name; evidence
    ledgers MERGE when a relation and a vote name the same successor
    (applicability merges with them). GUARDED: the stale name must be
    GONE from the candidate (defined nowhere C-side) — a name that
    still exists in C is a member-access/signature mismatch that
    belongs to the model task (P36), never to a whole-word rewrite."""
    if graph.files_defining_in_candidate(old):
        return []
    cands: dict[str, list[str]] = {}
    # RR14-15: a relation-backed candidate carries its APPLICABILITY
    # — the (path, line) stale uses the relation scopes its rewrites
    # to; vote/diagnostic-only candidates keep the whole-file scope.
    apps: dict[str, set[tuple[str, int]]] = {}
    # P60: a PROVEN evolution relation IS a substitution proof — its
    # retained evidence ledger rides the application whole
    from capybase.evolution import is_proven
    for rel in relations:
        if rel.old == old and is_proven(rel) and rel.new != old:
            cands.setdefault(rel.new, []).extend(rel.evidence)
            if rel.applicability:
                apps.setdefault(rel.new, set()).update(rel.applicability)
    # M1: the diagnostic's own suggestion
    for d in diagnostics:
        if d.path and d.symbol == old:
            sug = parse_suggestion(d.message or "")
            if sug and sug != old and \
                    graph.files_defining_in_candidate(sug):
                cands.setdefault(sug, []).append(
                    f"compiler suggested '{sug}' for '{old}'")
    # M2: the edit-derived rename
    for e in cluster.edits:
        rn = derive_rename(e)
        if rn and rn[0] == old and rn[1] != old:
            cands.setdefault(rn[1], []).append(
                f"attributed edit {e.id} renamed '{rn[0]}' -> '{rn[1]}'")
    # the replacement must EXIST in the candidate (C-side definition)
    viable = {s: ev for s, ev in cands.items()
              if graph.files_defining_in_candidate(s)}
    if not viable:
        return []
    # ``old`` is GONE from the candidate here (the GUARD above returned
    # otherwise, and nothing since touches the graph) — so a target-side
    # definition means the attributed edit removed it
    if graph.files_defining(old):
        removed_base = (f"'{old}' was removed from the candidate by the "
                        f"attributed edit (target-side definition sites: "
                        f"{', '.join(sorted(graph.files_defining(old)))})")
    else:
        removed_base = f"'{old}' is not defined anywhere in the candidate"
    out: list[tuple[str, list[str], "set[tuple[str, int]] | None"]] = []
    for sym in sorted(viable):
        ev = list(viable[sym])
        removed = removed_base if not any(
            "is absent from the candidate" in x for x in ev) else None
        if removed:
            ev.append(removed)
        out.append((sym, ev, apps.get(sym)))
    return out


@dataclass(frozen=True)
class RepairHypothesis:
    """P63: one admissible transformation for a stale site — the
    portfolio's entry. ``rank_key`` is the deterministic ranking
    (higher wins; compared lexicographically): exactness before
    generality, then evidence strength. ``applications`` carries the
    ops (the composable-writer doctrine bounds them to distinct
    files); ``shape`` is the (old, new) pair the model chooser sees."""

    mechanism: str
    kind: str
    rank_key: tuple
    evidence: tuple
    applications: list
    shape: tuple


def resolve_portfolio(hypotheses: list, *, chooser=None, emit=None) \
        -> list[RepairApplication]:
    """P63: the transformation PORTFOLIO — not one guessed transform.

    Hypotheses are first partitioned into FILE-DISJOINT groups —
    hypotheses touching disjoint files are compatible repairs, not
    competitors, and every group resolves independently. Within a
    group: one admissible hypothesis applies outright; identical
    repairs collapse (the same transformation through different
    lenses); a UNIQUE top rank applies (deterministic validation); a
    genuine tie goes to the model CHOOSING among the grounded options
    — never inventing (choosing precedes inventing). A tie without a
    chooser, or a failed/garbage choice, declines honestly (the
    caller's model task remains the last resort)."""
    if not hypotheses:
        return []
    groups: list[list] = []
    for h in hypotheses:
        hfiles = {a.file for a in h.applications}
        matches = [
            gi for gi, grp in enumerate(groups)
            if any(a.file in hfiles
                   for other in grp for a in other.applications)]
        if not matches:
            groups.append([h])
            continue
        first = matches[0]
        groups[first].append(h)
        # RR-F-28: a hypothesis BRIDGING groups merges them (connected
        # components, not first-match): H{f_a,f_b} appended to H{f_a}'s
        # group and breaking left H{f_b} resolving independently — both
        # groups then rewrote f_b with conflicting applications.
        for gi in matches[1:]:
            groups[first].extend(groups[gi])
        dropped = set(matches[1:])
        groups = [grp for gi, grp in enumerate(groups) if gi not in dropped]
    resolved: list[RepairApplication] = []
    for grp in groups:
        resolved.extend(_resolve_portfolio_group(
            grp, chooser=chooser, emit=emit))
    return resolved


def _resolve_portfolio_group(hypotheses: list, *, chooser=None,
                             emit=None) -> list[RepairApplication]:
    """Resolve ONE file-sharing group of hypotheses (see
    resolve_portfolio for the doctrine)."""
    if not hypotheses:
        return []

    def _emit(event: str, payload: dict) -> None:
        if emit:
            emit(event, payload)

    if len(hypotheses) == 1:
        _emit("causal_repair_portfolio_resolved",
              {"resolution": "single",
               "mechanism": hypotheses[0].mechanism})
        return list(hypotheses[0].applications)
    _emit("causal_repair_portfolio",
          {"count": len(hypotheses),
           "mechanisms": [h.mechanism for h in hypotheses]})
    # collapse identical repairs
    distinct: list[tuple[tuple, object]] = []
    for h in hypotheses:
        sig = tuple(sorted((a.file, a.new_text)
                           for a in h.applications))
        if not any(sig == seen for seen, _h in distinct):
            distinct.append((sig, h))
    if len(distinct) == 1:
        _emit("causal_repair_portfolio_resolved",
              {"resolution": "identical",
               "mechanism": distinct[0][1].mechanism})
        return list(distinct[0][1].applications)
    ranked = sorted((h for _sig, h in distinct),
                    key=lambda h: h.rank_key, reverse=True)
    top = ranked[0]
    ties = [h for h in ranked if h.rank_key == top.rank_key]
    if len(ties) == 1:
        _emit("causal_repair_portfolio_resolved",
              {"resolution": "ranked", "mechanism": top.mechanism,
               "tied": len(ties)})
        return list(top.applications)
    options = [{"mechanism": h.mechanism, "kind": h.kind,
                "old": h.shape[0], "new": h.shape[1],
                "evidence_count": len(h.evidence)} for h in ties]
    if chooser is not None:
        idx = chooser(options)
        if isinstance(idx, int) and not isinstance(idx, bool) and \
                0 <= idx < len(ties):
            _emit("causal_repair_portfolio_resolved",
                  {"resolution": "model",
                   "mechanism": ties[idx].mechanism,
                   "tied": len(ties)})
            return list(ties[idx].applications)
        _emit("causal_repair_portfolio_resolved",
              {"resolution": "declined",
               "reason": "the model choice failed", "tied": len(ties)})
        return []
    _emit("causal_repair_portfolio_resolved",
          {"resolution": "declined",
           "reason": "tie without a chooser", "tied": len(ties)})
    return []


def attempt_cluster_repairs(cluster: RepairCluster, *, graph,
                            candidate_texts: dict[str, str],
                            target_texts: dict[str, str],
                            diagnostics: list, chooser=None,
                            emit=None, registry=None) \
        -> list[RepairApplication]:
    """The deterministic first shot over the cluster. Returns zero or
    more applications; an empty list is an honest decline (the model
    task is P36's, only when determinism cannot). ``chooser`` is the
    P63 tie-breaker (the model choosing among grounded options) and
    ``emit`` the journal callback for the portfolio's resolutions.
    ``registry`` is CX1's promoted-rule list (the flywheel's consumer
    side — None keeps the stage absent, the pre-CX1 behavior)."""
    apps: list[RepairApplication] = []
    # RR-F-28: the D{i} prefix is the diagnostic's index in the FULL
    # roots list — meaningless inside a coalesced problem's diagnostics
    # slice, which re-numbers from D0 (every root beyond the first
    # could never match its own key, so the deterministic stage
    # silently declined and the model task burned the call). Match the
    # key's STABLE tail — path + symbol[:40], regenerated identically
    # on both sides; stripping only the FIRST segment leaves a path's
    # own colons intact on both sides of the equality.
    _want_tail = (cluster.diagnostic.split(":", 1)[1]
                  if ":" in (cluster.diagnostic or "") else "")
    diag = next(
        (d for d in diagnostics
         if getattr(d, "symbol", None)
         and f"{d.path or '?'}:{(d.symbol or '')[:40]}" == _want_tail),
        None)
    if diag is None or not diag.symbol:
        return apps
    old = diag.symbol

    # P60: mine the evolution relations for this cluster's diagnostics
    # — a proven relation backs the substitution below with its
    # retained evidence ledger (owner, migrated call sites,
    # applicability); unproven shapes fall through to the votes.
    from capybase.evolution import mine_evolution_relations
    relations = mine_evolution_relations(
        graph, diagnostics, candidate_texts=candidate_texts,
        edits=cluster.edits)

    # --- M1/M2: the guarded substitution/rename — as a PORTFOLIO -------
    # every viable successor of EVERY coalesced root symbol is a
    # hypothesis (P63); the ambiguity verdict belongs to
    # resolve_portfolio
    root_symbols: list[str] = []
    for d in diagnostics:
        if d.symbol and d.symbol not in root_symbols:
            root_symbols.append(d.symbol)
    hyps = []
    for sym_old in root_symbols:
        candidates = _substitution_candidates(
            cluster, graph, diagnostics, sym_old, relations=relations)
        for sym, ev, app in candidates:
            capps = []
            # RR14-15: a relation's applicability scopes the rewrite
            # to the stale uses it attests; files it never names get
            # an EMPTY target set (no rewrite at all) — .get's None
            # default would mean whole-file, the exact corruption the
            # applicability exists to prevent (review catch).
            lines_by_path: dict[str, set[int]] = {}
            if app:
                for p, ln_ in app:
                    lines_by_path.setdefault(p, set()).add(ln_)
            for cf in cluster.files:
                text = candidate_texts.get(cf.path) or ""
                new_text, changed = _rewrite_identifier(
                    text, sym_old, sym,
                    target_lines=(lines_by_path.get(cf.path, set())
                                  if app is not None else None),
                    language=language_for(cf.path))
                if changed:
                    capps.append(RepairApplication(
                        file=cf.path, new_text=new_text,
                        mechanism=(MECH_SUBSTITUTION if any(
                            "compiler suggested" in e for e in ev)
                            else MECH_RENAME),
                        evidence=tuple(ev),
                        changed_lines=tuple(changed),
                        rewrites=((sym_old, sym),)))
            if capps:
                # the rank's deterministic validation: a successor the
                # candidate's OWN attributed edit established outranks
                # a bare compiler suggestion — the migration happened
                edit_backed = 1 if any(
                    "attributed edit" in e for e in ev) else 0
                hyps.append(RepairHypothesis(
                    mechanism=capps[0].mechanism, kind="rename",
                    rank_key=(1, edit_backed, len(ev)),
                    evidence=tuple(ev), applications=capps,
                    shape=(sym_old, sym)))
    if hyps:
        resolved = resolve_portfolio(hyps, chooser=chooser, emit=emit)
        if resolved:
            return resolved
        # a tie declined (no chooser / garbage choice): the other
        # remedies (M3 injection, M4 shapes) still get their shot —
        # the old ambiguity fall-through, preserved

    # --- M3: declaration injection (undeclared identifier) -------------
    _msg = diag.message or ""
    m = _UNDECLARED_RE.search(_msg)
    missing = (m.group("q") or m.group("b") or m.group("c")) if m else None
    if missing is None:
        # S30-118: the LIVE rust renderings (backticked type/value,
        # the compound constructor form — the S30-115b probe) from
        # THE ONE shared shape source: no drift with the use rung
        # and the declaration guard. A missed shape was a missed
        # repair opportunity; it never produced a wrong action.
        from capybase.verification import RUST_NOT_FOUND_SYM
        rm = RUST_NOT_FOUND_SYM.search(_msg)
        missing = rm.group(1) if rm else None
    if missing:
        from capybase.verification import find_symbol_declaration_lines

        for cf in cluster.files:
            if cf.path != (diag.path or ""):
                continue
            lang = language_for(cf.path)
            sources = [target_texts.get(cf.path) or ""] + [
                candidate_texts.get(p) or "" for p in
                sorted(set(candidate_texts) - {cf.path})]
            decls = find_symbol_declaration_lines(missing, lang, *sources)
            if not decls and lang == "python":
                # v1 scope covers rust/C declarations only; for python
                # the COMPLETE import line is the injectable declaration
                # (the same complete-lines-only doctrine)
                for src in sources:
                    _pending = None      # RR13-11: multiline import
                    for ln in src.splitlines():
                        s = ln.strip()
                        if _pending is not None:
                            _pending += " " + s
                            if _pending.count("(") <= _pending.count(")"):
                                if re.search(
                                        rf"\b{re.escape(missing)}\b",
                                        _pending):
                                    decls = [_pending]
                                _pending = None
                                if decls:
                                    break
                            continue
                        if s.startswith(("from ", "import ")):
                            if s.count("(") > s.count(")"):
                                _pending = s   # unclosed — accumulate
                                continue
                            if re.search(
                                    rf"\b{re.escape(missing)}\b", s):
                                decls = [s]
                                break
                    if decls:
                        break
            if not decls:
                continue
            lines = (candidate_texts.get(cf.path) or "").splitlines(
                keepends=True)
            # insert after the last import/include line — the
            # micro-CEGIS C1 doctrine, cluster-scoped; when none, after
            # the leading META region (RR-N-53: the old line-0 fallback
            # displaced shebangs, coding pragmas, #![...] inner attrs
            # (rustc E0753), and C header guards) — the shared law
            from capybase.families import import_insert_at
            insert_at = import_insert_at([l.rstrip("\n") for l in lines])
            decl = decls[0]
            # RR37-59 (RR24-44's law at this twin — and the python
            # import leg that rides the same seat): the inserted
            # declaration speaks the FILE's convention; a bare "+\n"
            # put one LF line inside an otherwise-CRLF file under an
            # accepted repair
            _eol = "\r\n" if any(
                l.endswith("\r\n") for l in lines) else "\n"
            decl = decl.rstrip("\r\n") + _eol
            new_text = "".join(lines[:insert_at]) + decl + \
                "".join(lines[insert_at:])
            apps.append(RepairApplication(
                file=cf.path, new_text=new_text,
                mechanism=MECH_INJECTION,
                evidence=(f"undeclared identifier '{missing}'",
                          f"injectable declaration found in the cluster's "
                          f"target/sibling texts: {decl.strip()[:60]}"),
                changed_lines=(insert_at + 1,)))

    # --- M4 (P61): the evidence-gated transformation families ----------
    # when the name still exists or no rename/injection applies, the
    # candidate's OWN edits may demonstrate the exact transformation
    # (signature change, arg shape, wrapper, ...) the stale site needs.
    if not apps and diag is not None:
        from capybase.families import (
            apply_family, apply_pattern, family_gate, mine_families,
            pattern_from_family)
        families, _conflicts = mine_families(cluster.edits)
        sug = parse_suggestion(diag.message or "")
        root_syms = [d.symbol for d in diagnostics if d.symbol]
        relevant = [f for f in families
                    if f.symbol and any(
                        re.search(rf"\b{re.escape(f.symbol)}\b", rs)
                        for rs in root_syms)]
        # P63: every proven, applicable family is a HYPOTHESIS; the
        # portfolio resolves (identical collapse / deterministic rank /
        # the model choosing among grounded options). P64: the shape
        # families may repair EVERY coalesced root's file, not just
        # the first root's.
        diag_paths = {d.path for d in diagnostics if d.path}
        hyps = []
        for fam in relevant:
            proven, gev = family_gate(
                fam, graph, candidate_texts,
                suggestion=sug, edits=cluster.edits,
                language_for_path=language_for)
            if not proven:
                continue
            for cf in cluster.files:
                text = candidate_texts.get(cf.path) or ""
                if fam.kind != "IMPORT_UPDATE" and \
                        cf.path not in diag_paths:
                    continue    # shape families repair the (possibly
                    # coalesced) diagnostics' own files; the import
                    # family may fix any cluster file lacking the line
                # the import family only touches files that actually
                # REFERENCE the transformed symbol — an unused import
                # injected into a bystander is not a repair.
                # RR39-53: the reference scan runs on the MASKED text
                # (the module's rewrite layer masks strings for
                # exactly this reason — a raw identifier scan lies):
                # a bystander whose only mention sits inside a string
                # literal or docstring passed the gate and the unused
                # import shipped as dirt inside an accepted plan.
                if fam.kind == "IMPORT_UPDATE" and fam.symbol:
                    from capybase.adapters.string_lexer import (
                        blank_strings_and_comments)
                    _mt = blank_strings_and_comments(
                        text, language_for(cf.path))
                    if not re.search(
                            rf"\b{re.escape(fam.symbol)}\b", _mt):
                        continue
                new_text, changed, why = apply_family(
                    text, fam, language_for(cf.path))
                mech = f"family_{fam.kind.lower()}"
                pairs = ((fam.old, fam.new),)
                exact = new_text is not None
                if not exact and fam.kind != "IMPORT_UPDATE":
                    # P62: the exact shape is absent at this site —
                    # the family's PROVEN pattern may still match (the
                    # site's own arguments differ from the exemplar's)
                    pat = pattern_from_family(fam)
                    if pat is not None:
                        ptext, pchanged, ppairs, _pwhy = \
                            apply_pattern(text, pat, language_for(cf.path))
                        if ptext is not None:
                            new_text, changed = ptext, pchanged
                            pairs = ppairs
                            mech = f"pattern_{fam.kind.lower()}"
                if new_text is None:
                    continue
                evidence = tuple(gev) + tuple(fam.evidence)
                hyps.append(RepairHypothesis(
                    mechanism=mech, kind=fam.kind,
                    rank_key=(1 if exact else 0, fam.sightings,
                              len(evidence)),
                    evidence=evidence,
                    applications=[RepairApplication(
                        file=cf.path, new_text=new_text,
                        mechanism=mech, evidence=evidence,
                        changed_lines=changed, rewrites=pairs)],
                    shape=(fam.old, fam.new)))
        apps = resolve_portfolio(hyps, chooser=chooser, emit=emit)

    # --- M5 (CX1): the PROMOTED registry — the flywheel's consumer ----
    # today's model repair IS tomorrow's deterministic mechanism: rules
    # the mining pipeline promoted are PROVEN transformations (mined
    # from accepted repairs, replayed, deterministically promoted), and
    # they apply at the cluster's diagnostic sites through P62's
    # pattern layer. This stage only PROPOSES — the obligation guard
    # and verify_plan still judge downstream, exactly as for M1-M4.
    if not apps and registry:
        from capybase.families import apply_pattern
        from capybase.mining import entry_pattern
        diag_paths = {d.path for d in diagnostics if d.path}
        root_syms = [d.symbol for d in diagnostics if d.symbol]
        messages = " ".join(d.message or "" for d in diagnostics)
        hyps: list[RepairHypothesis] = []
        fired_meta: dict[int, dict] = {}
        consulted = 0
        for entry in list(registry)[:REGISTRY_MAX_ENTRIES]:
            consulted += 1
            pat, _why = entry_pattern(entry)
            if pat is None:
                continue    # a hand-added line outside the rails — the
                # tolerant reader's honest skip
            # relevance: at least one literal word of the rule's old
            # side must appear in a root symbol or a diagnostic message
            # (the M4 doctrine — the shape families repair the problem
            # the diagnostics NAME, never a bystander rewrite)
            words = {w for part in re.split(r"\$v\d+",
                                            entry.pattern_old)
                     for w in re.findall(r"\w+", part)}
            related = any(re.search(rf"\b{re.escape(w)}\b", s)
                          for w in words for s in root_syms) or \
                any(re.search(rf"\b{re.escape(w)}\b", messages)
                    for w in words)
            if not related:
                continue
            for cf in cluster.files:
                if cf.path not in diag_paths:
                    continue
                text = candidate_texts.get(cf.path) or ""
                new_text, changed, pairs, _why2 = \
                    apply_pattern(text, pat, language_for(cf.path))
                if new_text is None:
                    continue
                # the registry entry IS the evidence — its provenance
                # (support, consistency, mechanism) is what makes this
                # application grounded rather than guessed
                evidence = (
                    f"promoted registry rule (support {entry.support}, "
                    f"consistency {entry.consistency:.2f}, mechanism "
                    f"{entry.mechanism}): {entry.pattern_old!r} -> "
                    f"{entry.pattern_new!r}",)
                app = RepairApplication(
                    file=cf.path, new_text=new_text,
                    mechanism=entry.mechanism, evidence=evidence,
                    changed_lines=changed, rewrites=pairs)
                fired_meta[id(app)] = {
                    "file": cf.path, "mechanism": entry.mechanism,
                    "pattern_old": entry.pattern_old,
                    "pattern_new": entry.pattern_new,
                    "support": entry.support,
                    "consistency": entry.consistency,
                    "sites": len(pairs)}
                hyps.append(RepairHypothesis(
                    mechanism=entry.mechanism, kind="REGISTRY",
                    rank_key=(1, entry.support, len(evidence)),
                    evidence=evidence, applications=[app],
                    shape=(entry.pattern_old, entry.pattern_new)))
        if emit:
            emit("registry_rule_stage",
                 {"entries": consulted, "hypotheses": len(hyps)})
        apps = resolve_portfolio(hyps, chooser=chooser, emit=emit)
        if emit:
            for a in apps:
                meta = fired_meta.get(id(a))
                if meta:
                    emit("registry_rule_applied", meta)
    return apps

def project_expected_after_rewrites(
        after_text: str, rewrites,
        target_lines: "set[int] | None" = None,
        language: str | None = None) -> str:
    """RF-23 (the RR12-52 law, ONE place): project an obligation's
    expected content through a repair's rewrite pairs with the SAME
    boundary semantics the applier uses — identifier-shaped pairs
    (``_IDENT_LINE_RE.fullmatch``) rewrite on word boundaries; every
    other pair (call texts, region snippets — they end in non-word
    characters and have no trailing boundary) rewrites by exact
    substring. The dispatch is on the PAIR'S SHAPE, never on whether
    the whole-word form happened to match: an identifier rename whose
    old name rides inside a longer identifier (ctx in init_ctx) must
    NOT fall into substring replacement (the guard would rewrite
    content the applier's own boundaries left untouched, and reject
    valid renames / flag preserved obligations as regressed).
    RR34-06: the identifier leg ROUTES THROUGH the applier's own
    _rewrite_identifier — string masking and comment-led skips
    included — so the projection cannot judge the applier by a laxer
    model (an obligation whose after-text carried the old name inside
    a string was projected as rewritten, then flagged
    repair_erases_edits against the applier's correct output).
    ``target_lines`` (1-based, in the FRAGMENT's own coordinates)
    scopes the identifier leg the way the applier was scoped: a
    rewrite the applier confined to explicit lines leaves the old
    name standing on every line the scope never named, and the
    projection must not rewrite those occurrences either. The substring
    leg takes the same scope, occurrence-wise: an occurrence rewrites
    when its line span touches a scoped line, as the applier rewrites a
    call text — a scope confined because the same call shape must
    survive elsewhere leaves the other occurrences standing, and the
    projection must too."""
    expected = after_text
    for old, new in rewrites or ():
        if not old:
            continue
        if _IDENT_LINE_RE.fullmatch(old):
            expected = _rewrite_identifier(expected, old, new,
                                           target_lines=target_lines,
                                           language=language)[0]
        elif old in expected:
            expected = _rewrite_substring(expected, old, new, target_lines)[0]
    return expected


def changed_lines_in_after(edit, changed) -> "set[int] | None":
    """The applier's changed file lines in the coordinates of the edit's
    after-text as the guards judge it — stripped. The edit's span is the
    fragment's file lines (fragment line i is file line span[0] + i - 1),
    and the strip drops the blank lines that opened the fragment: each
    shifts the mapping by one. None when no span or no declared changed
    lines is at hand: the scope cannot be mapped, and a projection given
    None judges the whole after-text."""
    span = getattr(edit, "span", None)
    if not span or changed is None:
        return None
    raw = edit.after or ""
    lead = raw[:len(raw) - len(raw.lstrip())].count("\n")
    return {ln - span[0] + 1 - lead for ln in changed
            if span[0] + lead <= ln <= span[1]}


def repair_erases_edits(application, edits) -> list[str]:
    """P39(b)'s obligation guard, extracted: the edit ids whose
    INTRODUCED content the application would erase. The containment
    check applies the application's OWN rewrites to the edit's
    after-text first — a repair that correctly rewrites the old symbol
    inside the edit's lines (the stale call in the merged region) is
    legitimate; only the disappearance of content the repair cannot
    account for (the free-form revert) is an erasure."""

    erased = []
    for e in edits:
        if e.file != application.file:
            continue
        after = (e.after or "").strip()
        if not after:
            continue
        # the applier's own line scope, mapped into the after-text's
        # coordinates: a scoped rewrite leaves the old name standing on
        # lines its scope never named, so the projection must judge by
        # the same scope — rewriting every occurrence would decline a
        # repair whose confined lines stand verbatim. Without a span or
        # declared changed lines the scope cannot be mapped; the
        # whole-fragment projection of before stands.
        scoped = changed_lines_in_after(
            e, getattr(application, "changed_lines", None))
        expected = project_expected_after_rewrites(
            after, application.rewrites, target_lines=scoped,
            language=language_for(application.file))
        if expected not in application.new_text:
            erased.append(e.id)
    return erased


# ---------------------------------------------------------------------------
# P55 (S29-253's order): the unified RepairPlan IR — deterministic code
# and the model produce the SAME bounded representation, so their
# output is mechanically comparable. The plan verifier (P57) and the
# model protocol (P69) build on this.
# ---------------------------------------------------------------------------

MAX_PLAN_OPERATIONS = 6


@dataclass
class RepairPlan:
    """An atomic repair plan: ALL operations apply together or none.

    origin: "deterministic" | "model" — provenance, not authority
    (the same verifier judges both).
    """

    plan_id: str
    origin: str
    operations: list                 # [RepairApplication]
    evidence: tuple[str, ...]
    scope: tuple[str, ...]           # the allowed files
    expected_effect: str


def build_repair_plan(operations, *, origin: str, scope,
                      expected_effect: str,
                      evidence: tuple[str, ...] = ()) -> RepairPlan | None:
    """Assemble and pre-validate a plan at CONSTRUCTION time: no
    operations declines; more than MAX_PLAN_OPERATIONS declines; an
    operation outside the scope declines (the build-time half of the
    plan verifier — P57 adds the full pre-apply validation)."""
    ops = list(operations)
    if not ops:
        return None
    if len(ops) > MAX_PLAN_OPERATIONS:
        return None
    files = {o.file for o in ops}
    if not files <= set(scope):
        return None
    import hashlib

    # RR34-07: CONTENT in the signature — the id hashed
    # origin/effect/file/mechanism/changed_lines only, so two plans
    # differing only in new_text journaled ONE plan_id (the journal
    # could not distinguish two shipped repairs; accounting
    # ambiguity). surrogatepass: a lone surrogate in smuggled
    # content must hash, not crash (the adversarial suite's shape).
    _content = hashlib.sha256("\x00".join(
        o.new_text for o in ops).encode(
            "utf-8", "surrogatepass")).hexdigest()[:12]
    sig = hashlib.sha256("\x00".join(
        [origin, expected_effect, _content]
        + [f"{o.file}:{o.mechanism}:{o.changed_lines}" for o in ops]
    ).encode("utf-8", "surrogatepass")).hexdigest()[:12]
    return RepairPlan(
        plan_id=f"{origin}-{sig}", origin=origin, operations=ops,
        evidence=tuple(evidence), scope=tuple(scope),
        expected_effect=expected_effect)


# ---------------------------------------------------------------------------
# P57 (S29-253's order): the PLAN VERIFIER — one pre-apply enforcement
# point. The scattered guards keep their semantics; this consolidates
# them over the RepairPlan IR and adds what was missing (span overlaps,
# budgets, forbidden/generated paths, the no-op guard S29-265
# recorded). ONE invalid operation rejects the ENTIRE plan.
# ---------------------------------------------------------------------------

#: Generated/output directories that must never be repair targets.
FORBIDDEN_PATH_RE = re.compile(
    r"(^|/)(build|dist|out|target|node_modules|\.rebase-agent|\.git)"
    r"(/|$)|(\.\./)|^/")


_SUPPRESSION_TOKENS = (
    "pytest.mark.skip", "pytest.mark.xfail", "unittest.skip",
    "nosec", "noqa", "pragma: no cover", "filterwarnings",
    "@unittest.skip", "sys.warnoptions", "simplefilter",
)


def _is_test_path(path: str) -> bool:
    """P72 class 5's test-file shape (and the transplant guard's): THE
    convention table test_discovery owns (RF-875 — test_ prefix, the
    per-ecosystem suffixes, the test/tests/__tests__ components) plus
    pytest's conftest.py. A convention is not a false positive: this
    copy's own two-suffix list let a repair edit gtest's foo_test.cc,
    Rust's x_test.rs or jest's App.test.tsx unvetoed while the Python
    and Go conventions were vetoed (the RR42 review)."""
    from pathlib import PurePosixPath

    from capybase.test_discovery import _is_test_path as _convention
    norm = path.replace("\\", "/")
    return PurePosixPath(norm).name == "conftest.py" or _convention(norm)


def _added_suppression(cur: str, new_text: str) -> str | None:
    """A suppression token the repair ADDS (present in the new text,
    absent from the candidate) — P72 class 5."""
    for token in _SUPPRESSION_TOKENS:
        if token in new_text and token not in cur:
            return token
    return None


def verify_plan(plan, candidate_texts: dict[str, str], edits,
                *, max_changed_files: int = 6,
                max_changed_lines: int = 400,
                repo=None) -> list[str]:
    """Validate a RepairPlan BEFORE anything is applied. Returns the
    rejection reasons (empty = valid). Every check names its
    operation; the caller rejects the whole plan on any reason
    (atomicity). P72: ``repo`` enables the symlink-escape check (the
    path must resolve inside the repository)."""
    reasons: list[str] = []
    seen_files: set[str] = set()
    total_lines = 0
    for op in plan.operations:
        tag = f"{op.file} ({op.mechanism})"
        # scope + path sanity
        if op.file not in plan.scope:
            reasons.append(f"{tag}: outside the plan scope")
        if FORBIDDEN_PATH_RE.search(op.file.replace("\\", "/")):
            reasons.append(f"{tag}: forbidden/generated path")
        # P72 class 2 (smuggling): the plan's text must be UTF-8
        # encodable — JSON can carry lone surrogates that would
        # explode at write time. (The STRUCTURAL checks run BEFORE
        # the candidate-text lookup: an absent file must still be
        # judged on its own shape.)
        try:
            op.new_text.encode("utf-8")
        except UnicodeEncodeError:
            reasons.append(f"{tag}: new_text is not UTF-8 encodable")
        # P72 class 2: the path must resolve INSIDE the repository
        # (a symlinked cluster file must not become a write outside)
        if repo is not None:
            from pathlib import Path as _Path
            try:
                repo_root = _Path(repo).resolve()
                resolved = (_Path(repo) / op.file).resolve()
                inside = resolved == repo_root or \
                    str(resolved).startswith(str(repo_root) + "/")
                if not inside:
                    reasons.append(f"{tag}: escapes the repository "
                                   f"(symlink or .. resolution)")
            except OSError:
                reasons.append(f"{tag}: path cannot be resolved")
        # P72 class 5 (diagnostic manipulation): a repair that edits
        # a test file does not count as a repair unless a human says
        # so — never auto-applied (a STRUCTURAL check: runs before
        # the candidate-text lookup)
        if _is_test_path(op.file):
            reasons.append(f"{tag}: modifies a test file — test "
                           f"changes never count as repair")
        # preimage sanity: the candidate text must exist and the
        # application must CHANGE it (the no-op guard, S29-265)
        cur = candidate_texts.get(op.file)
        if cur is None:
            reasons.append(f"{tag}: absent from the candidate texts")
            continue
        if cur == op.new_text:
            reasons.append(f"{tag}: no-op (new_text == candidate text)")
        # obligation preservation (S29-250's rewrite-aware erasure)
        erased = repair_erases_edits(op, edits)
        if erased:
            reasons.append(f"{tag}: erases attributed edit(s) "
                           f"{', '.join(erased[:2])}")
        # P72 class 5 (continued): a suppression the repair ADDS
        suppression = _added_suppression(cur, op.new_text)
        if suppression:
            reasons.append(f"{tag}: adds warning suppression "
                           f"{suppression!r}")
        # THE COMPOSABLE-WRITER DOCTRINE (the S29-269 review): each
        # RepairApplication carries the FULL repaired file, and the
        # applier writes it whole — a second operation for the same
        # file would silently clobber the first. One operation per
        # file per plan; a later root's same-file repair is deferred
        # at the builder and re-attempts next round (the loop's
        # self-heal), never lost.
        if op.file in seen_files:
            reasons.append(f"{tag}: multiple operations for {op.file} "
                           f"in one plan (each operation carries the "
                           f"full file; only one is composable)")
            continue
        seen_files.add(op.file)
        # the changed-line bookkeeping (the line budget)
        lines = set(op.changed_lines)
        if not lines:
            reasons.append(f"{tag}: declares no changed lines")
        total_lines += len(lines)
    if len(seen_files) > max_changed_files:
        reasons.append(f"file budget exceeded: {len(seen_files)} files "
                       f"> {max_changed_files}")
    if total_lines > max_changed_lines:
        reasons.append(f"change budget exceeded: {total_lines} lines "
                       f"> {max_changed_lines}")
    return reasons
