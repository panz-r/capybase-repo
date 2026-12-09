"""P37 (S29-235's order): the bounded causal CEGIS loop — the pure
progress/novelty controller.

Every repaired candidate re-runs causal validation; progress is
LEXICOGRAPHIC on (root new diagnostic count, severity weight of new
diagnostics, unsatisfied obligations, unresolved residuals) — ROOT-based
per S29-234 (raw diagnostic counts lie by wrapper output) — plus
candidate-fingerprint novelty: no identical candidate twice. Bounded at
~2 rounds; no observable progress -> escalate (the fix-A/create-B/
recreate-A cycle cannot masquerade as productivity).

The orchestrator supplies the I/O; this module is the arithmetic and
the state machine, pinned at the pure level.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

#: Severity weights for the progress key's second component.
SEVERITY_WEIGHT = {"fatal": 2, "nonfatal": 1}

DEFAULT_MAX_ROUNDS = 2

#: P67: the CONDITIONAL third round's scope bound — the cumulative
#: distinct files repaired across all rounds; two plans' worth of
#: files (the plan verifier's default budget is 6). Beyond it the
#: scope has "exploded" and the cap stays at two.
SCOPE_EXPLOSION_LIMIT = 12

#: P67: the absolute round ceiling — the conditional grant can extend
#: two to three, never beyond (capability without agent-loop drift).
MAX_CONDITIONAL_ROUNDS = 3

#: S30-154a: THE PROBLEM-PACE BOUNDS — the causal ladder's per-problem
#: loop is bank-bounded and count-bounded (duckdb-0063: ~62 single-root
#: problems each spent one model call banking an accepted operation, and
#: build_repair_plan then declined the WHOLE plan because it exceeded
#: MAX_PLAN_OPERATIONS=6 — the plan was doomed from the 7th banked app,
#: yet ~55 more calls followed). BANK_MULTIPLIER: process at most
#: 2x the plan capacity per round (six bankable plus decline headroom);
#: the remainder re-clusters next round (the pacing doctrine — bounded
#: rounds x bounded problems replaces unbounded spend).
PROBLEM_BANK_MULTIPLIER = 2

#: S30-154a: the invocation wall ceiling — "don't start work we cannot
#: finish" (the true_side_portfolio doctrine). The machinery's own
#: contract is "~2 rounds"; the observed spin ran 33 minutes. Checked
#: before each new round and before each problem's model path.
CAUSAL_REPAIR_WALL_CEILING_S = 300.0

#: Loop decisions.
CONTINUE = "continue"      # progress observed; another round is earned
STALL = "stall"            # no lexicographic progress; escalate
EXHAUSTED = "exhausted"    # rounds cap reached
NOVELTY = "novelty"        # the candidate was already attempted
DECLINED = "declined"      # no repair application this round


def progress_key(*, root_new: int, severity_weight: int,
                 unsatisfied_obligations: int = 0,
                 unresolved_residuals: int = 0) -> tuple:
    """The lexicographic progress measure — LOWER is better."""
    return (root_new, severity_weight,
            unsatisfied_obligations, unresolved_residuals)


def lineage_progress_key(*, persistent_roots: int,
                         unrelated_new_roots: int,
                         unsatisfied_obligations: int = 0,
                         unresolved_residuals: int = 0,
                         severity_weight: int = 0,
                         cumulative_scope: int = 0) -> tuple:
    """P66: the ROOT-LINEAGE progress vector — LOWER is better.

    (persistent_previous_roots, UNRELATED_new_roots,
    unsatisfied_obligations, unresolved_residuals, severity_weight,
    cumulative_scope). DOWNSTREAM new roots (the same cluster/family
    as an original root — same evolved symbol, the repair's own
    rewrites' old names) do NOT count against progress: compilers
    mask downstream errors, and fixing an earlier failure revealing
    the next frontier of the SAME break is genuine productivity.
    Unrelated new roots DO count. Elimination of the previous causal
    root earns strong priority: persistent dropping dominates every
    other slot. S29-234's severity STATE split rides after the
    accounting slots.

    RR39-89: the ROUND-DIFFERENTIAL repair_scope_growth once sat at
    slot 4, ahead of severity — a STALLED repair (every diagnostic
    slot identical) that merely touched fewer files this round read
    as strict progress ((1,0,0,0,0,2) < (1,0,0,0,2,2)) and evaded
    the stall detector for another model round. The scope metric
    now rides as the TAIL as a MONOTONE cumulative footprint (the
    union of files touched across rounds — it never shrinks, so it
    can never manufacture progress; P67's explosion guard reads its
    own cumulative_scope parameter, not this slot)."""
    return (persistent_roots, unrelated_new_roots,
            unsatisfied_obligations, unresolved_residuals,
            severity_weight, cumulative_scope)


@dataclass
class RootLineage:
    """P66: the ORIGINAL root identities anchoring the lineage —
    persistent = an original (path, symbol) still failing; downstream
    = a new root in the lineage's family. The family STARTS as the
    original symbols themselves (the same-evolved-symbol rule) and
    grows with the rewrites OF lineage-owned names — a revealed root
    naming the old OR the new name of a lineage rewrite is
    downstream. A rewrite of an UNRELATED name joins nothing: the
    fix-A/create-B cycle must keep counting against progress."""

    original: tuple[tuple[str | None, str], ...]
    downstream_symbols: set[str] = field(default_factory=set)

    def __post_init__(self):
        self.downstream_symbols |= {
            sym for _p, sym in self.original if sym}

    def advance(self, new_roots) -> None:
        """RR12-53: the lineage advances to the CURRENT round's
        frontier at every CONTINUE — the original set stays frozen at
        round 0 while roots move on, so round 2's key measured against
        round 0's (already eliminated) frontier: persistent read 0 for
        a STALLED round-2 (falsely granting the conditional third
        round) and scope growth read as fresh regression for a round 2
        that legitimately eliminated the revealed root (falsely
        stalling and rolling back a working repair)."""
        self.original = tuple(
            (getattr(d, "path", None), getattr(d, "symbol", ""))
            for d in (new_roots or ()))
        self.downstream_symbols |= {
            sym for _p, sym in self.original if sym}

    def note_rewrite_family(self, rewrites) -> None:
        """The repair's rewrites OF lineage-owned names extend the
        family with both names (old and new) — the revealed frontier
        may name either.

        RR12-53: CALL/REGION rewrites carry full expressions, not bare
        identifiers — the exact-match test was a no-op for every
        non-rename mechanism (UPDATE_CALL, family, REPLACE_REGION), and
        the new call form's symbol read as an unrelated root. A rewrite
        whose old side MENTIONS a family name extends the family with
        the NEW side's SYMBOL-POSITION identifiers (RR38-27/RF-757:
        call heads and qualified-chain members — the positions a
        diagnostic names); unrelated tokens on EITHER side (db, ctx,
        argument names in the new expression) do not join —
        over-broadening would mask genuine unrelated roots as
        downstream."""
        import re as _re
        for old, new in rewrites or ():
            if not old:
                continue
            if any(old == sym for _p, sym in self.original):
                self.downstream_symbols.add(old)
                if new:
                    self.downstream_symbols.add(new)
                continue
            old_ids = set(_re.findall(r"[A-Za-z_]\w*", old))
            if old_ids & self.downstream_symbols:
                # RR38-27 (RF-757): the NEW side joins through the
                # FAMILY discipline — only SYMBOL-POSITION identifiers
                # extend the family (call heads and qualified-chain
                # members, the positions a diagnostic names); the old
                # dump added every argument and generic token, so a
                # root merely NAMED like an argument ever seen in a
                # rewritten expression was downstream FOREVER —
                # masking genuine unrelated roots out of the P66
                # progress key (the masked stall read as strict
                # improvement, and the third-round grant fired on a
                # false "the surfaced roots are the family's own").
                # the call-head position — CONTROL KEYWORDS excluded:
                # `if (`, `while (`, `catch (` are positions a diagnostic
                # never names; the first form joined `if` and `while`
                # into the family (noise in the unrelated-roots mask)
                self.downstream_symbols |= {
                    m for m in _re.findall(
                        r"[A-Za-z_]\w*(?=\s*\()", new or "")
                    if m not in _CALL_POSITION_KEYWORDS}
                # the member axis splits by the accessor: a `.`-member
                # joins only when CALLED (followed by `(` — a diagnostic
                # names calls, never field reads: `self.db` put the
                # object's name in the family); a `::`-member is a path
                # segment (always a symbol). BOTH legs exclude the
                # sibling generic set (coalesce's
                # _GENERIC_DIAG_SYMBOLS — `result` off `store.result`
                # masked a genuine unrelated root named `result`, the
                # finding's own example, from the progress key)
                from capybase.coalesce import _GENERIC_DIAG_SYMBOLS
                self.downstream_symbols |= {
                    m for m in _re.findall(
                        r"(?<=[.])[A-Za-z_]\w*(?=\s*\()", new or "")
                    if m not in _CALL_POSITION_KEYWORDS
                    and m not in _GENERIC_DIAG_SYMBOLS}
                self.downstream_symbols |= {
                    m for m in _re.findall(
                        r"(?<=[::])[A-Za-z_]\w*", new or "")
                    if m not in _GENERIC_DIAG_SYMBOLS}


#: RR38-27 (review pass): keyword spellings that legitimately precede
#: `(` — a diagnostic never names them, so they never join a family.
_CALL_POSITION_KEYWORDS = frozenset({
    "if", "for", "while", "switch", "catch", "match", "return",
    "sizeof", "typeof", "panic", "assert", "debug_assert",
})


def _root_weight(roots) -> int:
    return sum(SEVERITY_WEIGHT.get(
        "fatal" if (getattr(d, "severity", "error") != "warning")
        else "nonfatal", 1) for d in roots)


def delta_progress_key(delta, *, lineage: "RootLineage | None" = None,
                       cumulative_scope: int = 0,
                       unsatisfied_obligations: int = 0,
                       unresolved_residuals: int = 0) -> tuple:
    """The key for a causal DeltaReport (the orchestrator's form).

    Without a ``lineage`` the LEGACY 4-slot key (root_new, severity,
    obligations, residuals) — every pre-P66 caller and pin unchanged.
    With one, the P66 lineage vector: persistent = an original
    (path, symbol) still failing; unrelated = a new root OUTSIDE the
    lineage's family (downstream roots do not count). The severity
    weight covers the roots that count (persistent + unrelated).
    ``cumulative_scope`` is the RR39-89 tail: the MONOTONE union of
    files touched across rounds (never the per-round differential —
    a differential can shrink on a stalled round and counterfeit
    progress).

    RR17-43: the obligation/residual slots are CALLER-fed (the
    orchestrator's per-round obligation accounting) — the DeltaReport
    carries no such fields, and for rounds with no accounting in
    hand they default 0 (the pre-RR17-43 behavior of every path;
    the third-round grant's regression checks read these slots)."""
    roots = list(getattr(delta, "root_new_diagnostics", []) or [])
    if lineage is None:
        return progress_key(root_new=len(roots),
                            severity_weight=_root_weight(roots),
                            unsatisfied_obligations=unsatisfied_obligations,
                            unresolved_residuals=unresolved_residuals)
    original = set(lineage.original)
    persistent = [r for r in roots
                  if (getattr(r, "path", None),
                      getattr(r, "symbol", "")) in original]
    unrelated = [r for r in roots
                 if (getattr(r, "path", None),
                     getattr(r, "symbol", "")) not in original
                 and getattr(r, "symbol", "") not in
                 lineage.downstream_symbols]
    return lineage_progress_key(
        persistent_roots=len(persistent),
        unrelated_new_roots=len(unrelated),
        unsatisfied_obligations=unsatisfied_obligations,
        unresolved_residuals=unresolved_residuals,
        cumulative_scope=cumulative_scope,
        severity_weight=_root_weight(persistent + unrelated))


def candidate_fingerprint(candidate_texts: dict[str, str]) -> str:
    """Stable identity of a candidate STATE (sorted, length-framed
    path+content hash): the novelty guard's unit — the same tree
    twice is not two tries, and (RR23-36's framing) two DIFFERENT
    trees are never the same try: flat \\0 joins collapsed file
    boundaries and collided distinct trees."""
    blob = "\x00".join(
        f"{len(p)}:{p}:{len(candidate_texts[p])}:"
        f"{candidate_texts[p]}"
        for p in sorted(candidate_texts))
    from capybase.carrier import carrier_key
    return hashlib.sha256(carrier_key(blob)).hexdigest()[:16]


@dataclass
class LoopState:
    max_rounds: int = DEFAULT_MAX_ROUNDS
    rounds: int = 0
    seen: set[str] = field(default_factory=set)

    def record(self, fingerprint: str, key: tuple) -> None:
        self.rounds += 1
        self.seen.add(fingerprint)
        # ``key`` rides for the caller's post_repair_verdict comparison
        # (the strict-improvement gate decides there, on the keys it
        # holds); LoopState keeps no best-so-far of its own — nothing
        # ever read one.

    def verdict(self, fingerprint: str,
                applications: int) -> str:
        """The PRE-apply round gate: 0 applications declines; a
        candidate already attempted is not a second try; otherwise the
        round may proceed. (The progress and caps verdicts live in
        :meth:`post_repair_verdict` — the repaired candidate's key is
        only knowable AFTER the re-gate.)"""
        if applications == 0:
            return DECLINED
        if fingerprint in self.seen:
            return NOVELTY
        return "proceed"

    def post_repair_verdict(self, new_key: tuple, prev_key: tuple,
                            *, lineage=None,
                            cumulative_scope: int = 0) -> str:
        """The POST-re-gate round gate: STRICT lexicographic
        improvement earns another round; equality or regression is a
        stall (the fix-A/create-B cycle cannot masquerade as
        productivity); the rounds cap is exhaustion.

        P67: the CONDITIONAL third round — when the default cap (2) is
        reached, ONE more round is granted only if the previous root
        was ELIMINATED (persistent == 0), the surfaced roots are the
        family's own (unrelated == 0), the obligations and residuals
        did not regress, and the cumulative repair scope has not
        exploded. The candidate-novelty condition is enforced by the
        pre-apply guard INSIDE the granted round (the fingerprint
        check). Without a lineage, no grant — two remains the cap.
        The ceiling is absolute: three rounds, never a fourth."""
        if self.rounds >= MAX_CONDITIONAL_ROUNDS:
            return EXHAUSTED
        if self.rounds >= self.max_rounds:
            if self.third_round_denial_reasons(
                    new_key, prev_key, lineage, cumulative_scope):
                return EXHAUSTED
        if not (new_key < prev_key):
            return STALL
        return CONTINUE

    def third_round_denial_reasons(self, new_key: tuple,
                                   prev_key: tuple, lineage,
                                   cumulative_scope: int) -> list[str]:
        """The P67 grant conditions, each NAMED — empty means the
        third round is earned. The orchestrator journals the reasons
        so the census can distinguish a condition-denial from a plain
        cap exhaustion."""
        if lineage is None:
            return ["no lineage"]
        persistent, unrelated, obligations, residuals = new_key[:4]
        _pp, _pu, prev_obl, prev_res = prev_key[:4]
        reasons: list[str] = []
        if persistent != 0:
            reasons.append(f"the previous root persists "
                           f"(persistent={persistent})")
        if unrelated != 0:
            reasons.append(f"an unrelated root surfaced "
                           f"(unrelated={unrelated})")
        if obligations > prev_obl:
            reasons.append("obligations regressed")
        if residuals > prev_res:
            reasons.append("residuals regressed")
        if cumulative_scope > SCOPE_EXPLOSION_LIMIT:
            reasons.append(f"the repair scope exploded "
                           f"({cumulative_scope} files > "
                           f"{SCOPE_EXPLOSION_LIMIT})")
        return reasons

