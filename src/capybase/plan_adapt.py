"""M8 / RP3 (S29-313b, M8-C): TARGET-EVOLUTION ADAPTATION — for
every DIRECT_TRANSPORT candidate operation, consult the
transformation portfolio BEFORE the stale call exists: transport =
original effect + target evolution transform = adapted effect.

THE CANDIDATE SOURCES (both, gathered for the solver — RP4 decides,
never this module):
1. The INTENT WALK's candidates (RP1's derive_candidate_transforms
   — the proven-relation attestations).
2. THE PROMOTED REGISTRY (P74's rules via mining.entry_pattern +
   families.apply_pattern) — the flywheel's SECOND proactive
   consumer: today's model-repaired regression shape becomes
   tomorrow's planned adaptation before the conflict exists.

NEVER AUTO-AUTHORITATIVE (the law both upstream layers set): every
adaptation is a CANDIDATE ReplayOperation with its full attestation
(the relation's evidence ledger, or the registry entry's
support/consistency provenance); RP4's solver + the verifier judge.

THE RELOCATION CROSSWALK (the S29-313c correction, verbatim): file/
directory relocation adapts via the MAPPER + series lineage (RP7),
not here — the families are code-shape transformations; the
location correspondence is the correspondence layer's job.

The code-shape application is the WORD-BOUNDARY whole-symbol
rewrite (the M1/M2 doctrine, the S29-273 lesson): 'compute' inside
'compute_fast' is never a use of the old form.
"""

from __future__ import annotations

import re

from capybase.replay_plan import ReplayOperation


def _rewrite_symbol(text: str, old: str, new: str) -> tuple[str, int]:
    """The whole-word rewrite with the count (never a substring).

    RR16-29: lookaround boundaries, not \\b — a C++ symbol may END in
    punctuation (operator+, operator==, operator[]) or BEGIN with it
    (~MyClass), and \\b demands a \\w on the other side of the match
    (there is no boundary between '+' and '('), so every such
    adaptation silently counted 0 and the obligation fell back to
    DIRECT_TRANSPORT with the stale symbol. (?<!\\w)...(?!\\w) keeps
    identifier isolation (foo never matches inside foobar) while
    matching punctuation-terminated symbols. The RR14-33 law
    (series_lineage), now at its second site.

    ROUND-16 REVIEW CATCH: an operator-tailed old symbol must not
    match inside a LONGER operator sharing its prefix — 'operator+'
    rewrote 'operator+=' to '<new>=' and 'operator++' to '<new>+'
    (the lookaround's (?!) sees only word chars; the pre-fix \\b
    accidentally refused these). When old ends in a non-word char,
    the trailing lookaround ALSO refuses the operator-continuation
    characters (= + < > | & / % ! * ^ ~ - — series_lineage's full
    _op_chars; RR24-48: the first three were missing, and
    'operator->' rewrote the pointer-to-member 'operator->*' to
    '<new>*'); word-tailed symbols keep the
    plain boundary ('foo' still matches in 'foo=1' — assignment,
    not a symbol extension)."""
    tail = (r"(?![\w=<>+|&/%!*^~-])" if old[-1:] and not old[-1].isalnum()
            and old[-1] != "_" else r"(?!\w)")
    pattern = re.compile(rf"(?<!\w){re.escape(old)}{tail}")
    # RR21-09: a STRING replacement is a re TEMPLATE — backslashes
    # in the new symbol parse as group references (\1, \g<1>) or
    # escapes (\t, \n), and the pattern has ZERO groups, so a
    # replacement carrying a backslash crashed plan adaptation with
    # 'invalid group reference' (or silently rewrote to a tab). A
    # callable bypasses template parsing: the new symbol is LITERAL.
    return pattern.subn(lambda _m: new, text)


def adapt_operation(operation: ReplayOperation,
                    candidates) -> list[ReplayOperation]:
    """Apply every CANDIDATE transformation to the transport
    content — one ADAPTED operation per candidate (the ambiguity is
    the solver's list, the RP1-review doctrine), each attested by
    its own evidence plus the rewrite count. Candidates whose old
    form does not appear (word-boundary) adapt nothing and yield
    nothing — honest silence, never a no-op op."""
    out: list[ReplayOperation] = []
    content = "\n".join(operation.content)
    for cand in candidates or ():
        adapted, count = _rewrite_symbol(
            content, cand.old_symbol, cand.new_symbol)
        if count == 0:
            continue
        out.append(ReplayOperation(
            obligation_id=operation.obligation_id,
            file=operation.file,
            span=operation.span,
            content=tuple(adapted.split("\n")),
            via=f"transform:{cand.old_symbol}->{cand.new_symbol}",
            evidence=tuple(cand.evidence) + (
                f"{count} site(s) rewritten "
                f"{cand.old_symbol} -> {cand.new_symbol} in the "
                f"transported content",)))
    return out


def consult_registry(operation: ReplayOperation,
                     registry_entries, *,
                     symbols=()) -> list[ReplayOperation]:
    """The promoted-registry source: every entry whose pattern
    matches the transport content adapts it (via the pattern layer,
    all-or-nothing per entry — one invalid site declines the whole
    application), attested by the registry entry's provenance.

    THE RELEVANCE GATE (the M4 doctrine's plan-time analogue — the
    review's catch): the pattern matching the CONTENT alone is
    self-referential (the content obviously contains the old form);
    a rule matching a BYSTANDer occurrence would rewrite it — the
    bystander disease M4 cured. ``symbols`` is the obligation's
    symbol context (the intent walk's obligation->edit->symbol
    edges — the plan-time analogue of the diagnostic's symbols);
    when provided, a literal word of the rule's old pattern must
    appear in it. Without a context the match stands alone — the
    caller's choice, documented here."""
    from capybase.families import apply_pattern
    from capybase.mining import entry_pattern

    content = "\n".join(operation.content)
    out: list[ReplayOperation] = []
    for entry in registry_entries or ():
        pat, _why = entry_pattern(entry)
        if pat is None:
            continue    # the entry is outside the rails — the
            # tolerant skip, same as the repair ladder's M5
        if symbols:
            import re as _re
            words = {w for part in _re.split(r"\$v\d+",
                                             entry.pattern_old)
                     for w in _re.findall(r"\w+", part)}
            if not any(_re.search(rf"\b{_re.escape(w)}\b", s)
                       for w in words for s in symbols):
                continue    # a bystander match — the rule's shape
                # is not this obligation's problem
        # RR41-02: a match starting inside a string or comment is not
        # a site (the exact applier's law) — the replay masks too
        from capybase.repair_graph import language_for
        new_text, _changed, _pairs, _r = apply_pattern(
            content, pat, language_for(operation.file))
        if new_text is None:
            continue
        out.append(ReplayOperation(
            obligation_id=operation.obligation_id,
            file=operation.file,
            span=operation.span,
            content=tuple(new_text.split("\n")),
            via=f"registry:{entry.pattern_old}->{entry.pattern_new}",
            evidence=(
                f"promoted registry rule (support {entry.support}, "
                f"consistency {entry.consistency:.2f}, mechanism "
                f"{entry.mechanism}): {entry.pattern_old!r} -> "
                f"{entry.pattern_new!r}",
                f"{len(_pairs)} site(s) adapted in the transported "
                f"content",)))
    return out


def gather_adaptations(operation: ReplayOperation,
                       walk_candidates=(),
                       registry_entries=(),
                       *,
                       symbols=()) -> list[ReplayOperation]:
    """Both candidate sources, deduplicated by (via, content) —
    the solver's input list (RP4). Ordering deterministic: the
    walk's candidates first (relation attestation), then the
    registry's (mined attestation). RF-952: ``symbols`` threads
    through to consult_registry's relevance gate — the bystander
    filter the direct path already had was unreachable from this
    aggregator (a caller through gather_adaptations could not
    reject bystander pattern matches)."""
    seen: set[tuple[str, tuple[str, ...]]] = set()
    out: list[ReplayOperation] = []
    for op in list(adapt_operation(operation, walk_candidates)) + \
            list(consult_registry(operation, registry_entries,
                                  symbols=symbols)):
        key = (op.via, op.content)
        if key in seen:
            continue
        seen.add(key)
        out.append(op)
    return out
