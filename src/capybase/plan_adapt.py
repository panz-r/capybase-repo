"""M8 / RP3 (S29-313b, M8-C): TARGET-EVOLUTION ADAPTATION — for
every DIRECT_TRANSPORT candidate operation, apply candidate
transformations BEFORE the stale call exists: transport =
original effect + target evolution transform = adapted effect.

NEVER AUTO-AUTHORITATIVE: every adaptation is a CANDIDATE
ReplayOperation with its full attestation (the relation's evidence
ledger); the solver + the verifier judge.

THE RELOCATION CROSSWALK (the S29-313c correction, verbatim): file/
directory relocation adapts via the MAPPER + series lineage (RP7),
not here — the families are code-shape transformations; the
location correspondence is the correspondence layer's job.

The code-shape application is the WORD-BOUNDARY whole-symbol
rewrite (the M1/M2 doctrine, the S29-273 lesson): 'compute' inside
'compute_fast' is never a use of the old form.
"""

from __future__ import annotations

from capybase.replay_plan import ReplayOperation, symbol_pattern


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
    (series_lineage), now at its second site. The boundary itself —
    the lookarounds, and the refusal of a longer operator after an
    operator-tailed symbol (the ROUND-16 review catch; RR24-48's
    ``* ^ ~``) — is ``replay_plan.symbol_pattern``, shared with the
    upstream check that judges the adaptation."""
    pattern = symbol_pattern(old)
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
