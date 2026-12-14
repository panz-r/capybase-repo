"""M8 / RP2 (S29-313b, M8-B): the REPLAY PLAN IR — the commit-level
analogue of P55's RepairPlan. Seven terminal states, the
operations[]/residuals[]/evidence[] body, the identity fields
(source_commit + target_tree — the draft's verbatim header), and
the two laws:

THE NO-SILENT-SATISFACTION INVARIANT (P18's accounting doctrine at
commit scale): no replay effect disappears merely because planning
could not understand it — an obligation with no decidable state is
RESIDUAL with its reason, never dropped, never quietly satisfied.
Construction REFUSES an obligation it cannot account; the verifier
re-checks coverage exactly-once over the plan.

OBSOLETE_WITH_PROOF'S STRONG-EVIDENCE BAR: obsolescence requires
STRONG target-evolution subsumption evidence — a proven relation
PLUS the subsumption marker — and NEVER "failed to locate the old
form". The bar lives in the BUILDER (weak proof falls to RESIDUAL
with the honest reason) and is re-checked by the VERIFIER (belt:
a hand-built plan claiming obsolescence on weak evidence is
rejected whole).

The P55/P57 pattern: construction validates; verify_replay_plan
judges the WHOLE plan and one reason rejects it; deterministic
plan_id over the identity fields + the accounted states.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from enum import Enum


class ReplayObligationState(Enum):
    """The seven terminal states (the draft, verbatim)."""

    ALREADY_SATISFIED = "already_satisfied"   # T already has the effect
    DIRECT_TRANSPORT = "direct_transport"     # the postimage applies as-is
    TRANSFORMED = "transformed"               # transport + portfolio adaptation
    RESOLVED = "resolved"                     # the existing resolver stood
    OBSOLETE_WITH_PROOF = "obsolete_with_proof"  # strong subsumption evidence
    RESIDUAL = "residual"                     # the honest unknown
    UNSUPPORTED = "unsupported"               # the operation kind has no mechanism


#: The operation kinds the planner can express (anything else is
#: UNSUPPORTED — an honest terminal state, not an error).
SUPPORTED_OPERATIONS = frozenset({
    "APPLY", "NOOP", "MODIFY", "INSERT", "DELETE",
})

def symbol_pattern(symbol: str) -> "re.Pattern":
    """The pattern that finds ``symbol`` as one whole symbol in a line of
    code: neither inside a longer identifier, nor the start of a longer
    operator.

    Lookaround boundaries, not ``\\b``. A C++ symbol may END in punctuation
    (operator+, operator==, operator[]) or BEGIN with it (~MyClass), and
    ``\\b`` demands a word character on the far side of the match — there
    is none between ``+`` and ``(`` — so every such symbol failed to
    match, where it was looked for as a use or rewritten. The lookarounds
    keep the identifier isolation (``foo`` is never found inside
    ``foobar``) and match punctuation-terminated symbols.

    An operator-tailed symbol must not match inside the LONGER operators
    sharing its prefix: ``operator+`` is not the start of ``operator+=``
    or ``operator++``, and ``operator->`` not that of ``operator->*``.
    When the symbol ends in punctuation, what follows must be neither a
    word character nor one that continues an operator. A word-tailed
    symbol keeps the plain boundary (``foo`` is found in ``foo=1`` — an
    assignment, not a longer symbol)."""
    symbol = symbol or ""
    tail = (r"(?![\w=<>+|&/%!*^~-])" if symbol[-1:] and not symbol[-1].isalnum()
            and symbol[-1] != "_" else r"(?!\w)")
    return re.compile(rf"(?<!\w){re.escape(symbol)}{tail}")


#: The strong-evidence bar for OBSOLETE_WITH_PROOF: the subsumption
#: marker plus a PARSEABLE proven-evolution line (the review pass
#: retired the bare "proven evolution" substring constant — the
#: RR28-15 parse, ``proven evolution: old -> new``, subsumes it and
#: is strictly stronger; negation-framed lines parse nothing).
#: "failed to locate" NEVER qualifies.
_OBSOLETE_SUBSUMPTION_MARKER = "subsumes the effect"


def meets_obsolete_bar(evidence: tuple[str, ...]) -> bool:
    """The strong-evidence bar, one place: the subsumption marker PLUS
    a parseable, non-empty proven-evolution line.

    RR28-15: the old bar was two INDEPENDENT substring tests over the
    join — lexically defeatable by one line carrying both markers
    while asserting their negation ("declined: no proven evolution and
    nothing subsumes the effect"), and the builder's belt re-checks
    with this SAME function so it added nothing against the class. The
    bar now demands the structured shape the stack itself produces
    (the upstream_check._symbols_from parse): ``proven evolution:
    old -> new`` with non-empty symbols, alongside the subsumption
    marker — a negation-framed line parses nothing and declines."""
    # lazy: upstream_check imports this module for its own belt —
    # a module-level import would cycle
    from capybase.upstream_check import _symbols_from
    # RR57-93: the marker AND the parse on the SAME line — the old
    # join-level marker test let a NEGATED line containing the marker
    # pass the strong bar while a DIFFERENT line supplied the parse
    # (OBSOLETE_WITH_PROOF silently dropped the obligation; latent —
    # no default caller feeds proofs — but the RR28-15 docstring's
    # claim was false for exactly this shape).
    for ln in (evidence or ()):
        if _OBSOLETE_SUBSUMPTION_MARKER not in ln:
            continue
        old, new = _symbols_from((ln,))
        if old and new:
            return True
    return False


@dataclass(frozen=True)
class ReplayOperation:
    """One planned edit: the constructed content at a span, with
    the mechanism (``via``) and its attestation."""

    obligation_id: str
    file: str
    span: tuple[int, int]
    content: tuple[str, ...]
    via: str                      # "direct" | "transform:foo->bar" | ...
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReplayResidual:
    """One honestly-unplanned obligation: the reason planning
    stopped, with the evidence it had."""

    obligation_id: str
    reason: str
    evidence: tuple[str, ...] = ()


def _framed(*fields) -> str:
    """RF-696 (RR31-14's law, extracted): ONE framing form for every
    identity-signature field list — chr(31) between fields. RR33-12:
    the ACTUAL guarantee is collision-freedom against the ':' the
    ad-hoc forms used and any field that does not itself contain
    chr(31) — a field carrying the separator still shifts a boundary
    (framed("a\\x1fb", "c") == framed("a", "b\\x1fc")); every caller's
    fields are structurally separator-free (enums, oids, numbers) save
    the counterexample preimage's witness (series_counterexample) — a
    truncated escalation reason, free text, so the boundary shift above
    is live there: two preimages differing across a chr(31) boundary
    finalize to one id and the store keeps the first. The
    embedding-PROOF form is length-prefixing
    (sibling_benchmark/escalation_snapshot) — the form to reach for if
    that free-text witness ever makes the collision worth closing."""
    return chr(31).join(str(f) for f in fields)


@dataclass
class ReplayPlan:
    """The commit-level plan. IDENTITY: source_commit + target_tree
    (the draft's verbatim header); plan_id derives deterministically
    from the identity + the accounted states."""

    source_commit: str
    target_tree: str
    operations: list[ReplayOperation] = field(default_factory=list)
    residuals: list[ReplayResidual] = field(default_factory=list)
    obligation_states: dict[str, ReplayObligationState] = field(
        default_factory=dict)
    #: the STRONG evidence behind every OBSOLETE_WITH_PROOF claim —
    #: carried on the plan so the verifier (and any auditor) can
    #: re-check the bar independently of the builder
    obsolete_proofs: dict[str, tuple[str, ...]] = field(
        default_factory=dict)
    evidence: tuple[str, ...] = ()

    @property
    def plan_id(self) -> str:
        # RR18-16: the identity hash covers the OPERATIONS — file,
        # span, mechanism, and the CONTENT's digest. The old blob
        # hashed only (source_commit, target_tree, states), so two
        # plans for the same commit under different span mappings
        # or adapted content collided on one id, and the experience
        # store's (plan_id, rewrites) dedup silently dropped every
        # later session's record — starving the pattern miner.
        # RR29-88: EVERY identity field is delimiter-framed like the
        # content hash below — the ':'-joined (oid, file, via) fields
        # let distinct pairs render the same signature (oid "b:c" +
        # file "d" vs oid "b" + file "c:d"; Linux paths may legally
        # carry ':'), a shared plan_id, and the experience store's
        # dedup silently dropping the second distinct plan.
        # RR20-54's content-hash framing and RR29-88's field framing
        # ride the ONE helper (RF-696) — the content itself stays a
        # sha256-of-join (the bare join collided "ab"+"c" vs
        # "a"+"bc"; the hash is delimiter-FRAMED by the helper).
        op_signatures = [
            _framed(
                op.obligation_id, op.file, op.span[0],
                op.span[1], op.via,
                hashlib.sha256(
                    chr(31).join(op.content).encode(
                        "utf-8", "surrogatepass")
                ).hexdigest()[:8])
            for op in sorted(self.operations,
                             key=lambda o: (o.file, o.span,
                                            o.obligation_id))]
        # RR24-58: the RESIDUAL reasons and OBSOLETE proofs are
        # identity too — a plan failing on a syntax residual and a
        # plan failing on a permission residual hashed identically
        # (probe pre-fix: both replay-7026f44b36ac), and the
        # experience store's dedup silently dropped the second
        # distinct failure mode from the corpus. Proof bodies hash
        # delimiter-framed (RR20-54's law) with a stable oid sort.
        # RR31-14: BOTH identity fields are \x1f-framed (the
        # proof-signature form directly below — RR24-58's own framing
        # statute) — the ':' join let an id/reason boundary shift (an
        # id containing ':' or a reason beginning ':') collide two
        # distinct residual modes.
        res_signatures = [
            "res:" + _framed(r.obligation_id, r.reason)
            for r in sorted(self.residuals,
                            key=lambda r: r.obligation_id)]
        # RF-696: the oid rides framed (the old ':' join collides
        # on ids containing ':' — plan ids and oid vocabularies grow)
        proof_signatures = [
            "proof:" + _framed(
                oid, hashlib.sha256(
                    chr(31).join(proof).encode(
                        "utf-8", "surrogatepass")
                ).hexdigest()[:8])
            for oid, proof in sorted(self.obsolete_proofs.items())]
        blob = "\x00".join(
            [self.source_commit, self.target_tree]
            # the state pairs ride the framed join too — the bare ':'
            # join survived on the accident that the seven-value state
            # vocabulary holds no colon; the framing statute claims
            # every identity field
            + [_framed(oid, state.value)
               for oid, state in sorted(
                   self.obligation_states.items())]
            + op_signatures
            + res_signatures
            + proof_signatures)
        # RR61-05: the blob pin surrogatepass — op.content and the
        # proof lines are carrier-faithful hunks since the fifth
        # wave; the plan's IDENTITY (the experience store's dedup
        # key) must compute for the carrier class or no carrier
        # plan is ever learned.
        return f"replay-{hashlib.sha256(blob.encode('utf-8', 'surrogatepass')).hexdigest()[:12]}"


def _overlaps(a: tuple[int, int], b: tuple[int, int]) -> bool:
    # RR-N-21: the patch-map empty-span convention (RR-F-43 — end ==
    # start-1 is a PURE INSERTION before start) broke the naive test:
    # two insertions at the same line ((k,k-1) vs (k,k-1)) evaluated
    # k-1 < k → no overlap, and duplicate insertions passed silently.
    # Two empty spans collide iff they insert at the SAME line; an
    # insertion vs a replace at the same start stays adjacent (insert-
    # before-k never touches k..k+2), and empty spans at different
    # boundaries don't collide.
    if a[1] == a[0] - 1 and b[1] == b[0] - 1:
        return a[0] == b[0]
    # RR14-27: (0, 0) is the UNANCHORED/file-level sentinel (partial.py
    # assigns it to unmapped changes), not a physical range — two
    # file-level operations in one file must not "overlap".
    if a == (0, 0) or b == (0, 0):
        return False
    return not (a[1] < b[0] or b[1] < a[0])


def build_replay_plan(obligations, *, source_commit: str,
                      target_tree: str,
                      satisfied_oids=(),
                      resolved_oids=(),
                      transport_ops=None,
                      transformations=None,
                      obsolete_proofs=None) -> "ReplayPlan | None":
    """Classify every obligation into exactly one terminal state
    and assemble the plan. DECLINES (None) only on structural
    violations — an obligation that cannot even be accounted is a
    caller bug, not a plan; the honest-unknown path is RESIDUAL.

    Classification (deterministic, documented): UNSUPPORTED is
    decided FIRST by operation kind (a kind with no mechanism
    never transports or transforms); then RESOLVED (the resolver
    stood) > ALREADY_SATISFIED (no edit needed); a transport WITH
    a portfolio candidate becomes TRANSFORMED (the candidate
    UPGRADES the transport — adapting the stale form is M8's
    point), without one it stays DIRECT_TRANSPORT; then
    OBSOLETE_WITH_PROOF (the strong bar) > RESIDUAL.
    """
    transport_ops = dict(transport_ops or {})
    transformations = dict(transformations or {})
    obsolete_proofs = dict(obsolete_proofs or {})
    plan = ReplayPlan(source_commit=source_commit,
                      target_tree=target_tree)
    for o in obligations:
        oid = o.obligation_id
        if o.operation not in SUPPORTED_OPERATIONS:
            plan.obligation_states[oid] = \
                ReplayObligationState.UNSUPPORTED
            plan.residuals.append(ReplayResidual(
                oid, f"operation kind {o.operation} has no "
                     f"planner mechanism"))
            continue
        if oid in set(resolved_oids or ()):
            plan.obligation_states[oid] = \
                ReplayObligationState.RESOLVED
            continue
        if oid in set(satisfied_oids or ()):
            plan.obligation_states[oid] = \
                ReplayObligationState.ALREADY_SATISFIED
            continue
        if oid in transport_ops and oid in transformations:
            op = transport_ops[oid]
            cand = transformations[oid]
            # RR-N-21: the state claims the candidate UPGRADES the
            # transport, but the old branch emitted the STALE content
            # verbatim — the adaptation engine (plan_adapt) existed and
            # had zero production callers. Route through it: a non-zero
            # word-boundary rewrite becomes the TRANSFORMED operation
            # (count-attested); a zero count is honest silence (the
            # engine's own doctrine) — the obligation falls through to
            # DIRECT_TRANSPORT, never a no-op TRANSFORMED.
            from capybase.plan_adapt import adapt_operation
            _adapted = adapt_operation(
                ReplayOperation(oid, op["file"], op["span"],
                                op["content"], via="direct"),
                [cand])
            if _adapted:
                plan.obligation_states[oid] = \
                    ReplayObligationState.TRANSFORMED
                plan.operations.append(_adapted[0])
                continue
        if oid in transport_ops:
            op = transport_ops[oid]
            plan.obligation_states[oid] = \
                ReplayObligationState.DIRECT_TRANSPORT
            plan.operations.append(ReplayOperation(
                oid, op["file"], op["span"], op["content"],
                via="direct"))
            continue
        proof = obsolete_proofs.get(oid)
        if proof is not None and meets_obsolete_bar(
                tuple(proof)):
            plan.obligation_states[oid] = \
                ReplayObligationState.OBSOLETE_WITH_PROOF
            plan.obsolete_proofs[oid] = tuple(proof)
            continue
        if proof is not None:
            # the claim failed the strong bar — the honest terminal
            # state is RESIDUAL with WHY (never silent obsolescence)
            plan.obligation_states[oid] = \
                ReplayObligationState.RESIDUAL
            plan.residuals.append(ReplayResidual(
                oid, "obsolete claim failed the strong-evidence "
                     "bar (no proven subsumption)",
                tuple(proof)))
            continue
        plan.obligation_states[oid] = ReplayObligationState.RESIDUAL
        plan.residuals.append(ReplayResidual(
            oid, "no decidable state — the honest unknown"))
    reasons = verify_replay_plan(plan, obligations)
    if reasons:
        return None          # construction validates (P55's pattern)
    ev = {e for op in plan.operations for e in op.evidence}
    ev.update(f"{oid} obsolete: {line}"
              for oid, proof in plan.obsolete_proofs.items()
              for line in proof)
    plan.evidence = tuple(sorted(ev))
    return plan


def verify_replay_plan(plan: ReplayPlan, obligations) -> list[str]:
    """The whole-plan judge (P57's pattern): coverage exactly-once
    (the no-silent-satisfaction invariant), the strong-evidence bar
    re-checked, non-overlapping spans per file. One reason rejects
    the ENTIRE plan."""
    reasons: list[str] = []
    oids = [o.obligation_id for o in obligations]
    if len(oids) != len(set(oids)):
        reasons.append("duplicate obligation ids in the input")
    accounted = plan.obligation_states
    for oid in oids:
        if oid not in accounted:
            reasons.append(
                f"{oid}: unaccounted — the no-silent-satisfaction "
                f"invariant")
    for oid in accounted:
        if oid not in set(oids):
            reasons.append(f"{oid}: state for an unknown obligation")
    # the other half of the no-silent-satisfaction invariant: every
    # RESIDUAL/UNSUPPORTED state carries its REASON (a silent
    # residual is a dropped one), and every residual entry maps
    # back to a state that honestly defers
    residual_entries = {r.obligation_id: r
                        for r in plan.residuals}
    for oid, state in accounted.items():
        if state in (ReplayObligationState.RESIDUAL,
                     ReplayObligationState.UNSUPPORTED):
            r = residual_entries.get(oid)
            if r is None:
                reasons.append(
                    f"{oid}: {state.value} without a reason — the "
                    f"invariant's other half")
            elif not r.reason.strip():
                reasons.append(f"{oid}: empty residual reason")
    for rid in residual_entries:
        if accounted.get(rid) not in (
                ReplayObligationState.RESIDUAL,
                ReplayObligationState.UNSUPPORTED):
            reasons.append(
                f"{rid}: residual entry for a "
                f"{accounted.get(rid).value if rid in accounted else 'missing'} state")
    for oid, state in accounted.items():
        if state is ReplayObligationState.OBSOLETE_WITH_PROOF:
            if not meets_obsolete_bar(
                    plan.obsolete_proofs.get(oid, ())):
                reasons.append(
                    f"{oid}: OBSOLETE_WITH_PROOF without strong "
                    f"evidence (the bar: proven evolution + "
                    f"subsumption)")
    # RR29-84: the OPERATION half of exactly-once — coverage ran
    # STATES vs input oids only, so an operation for a no-edit state
    # (ALREADY_SATISFIED) or for an oid absent from the accounting
    # entirely executed with zero accounting lines (the exact
    # no-silent-satisfaction shape the invariant bans; hand-built
    # plans are the verifier's documented adversary).
    for op in plan.operations:
        _st = accounted.get(op.obligation_id)
        if _st not in (ReplayObligationState.DIRECT_TRANSPORT,
                       ReplayObligationState.TRANSFORMED):
            reasons.append(
                f"{op.obligation_id}: operation on a "
                f"{_st.value if _st is not None else 'missing'} "
                f"state — operations ride accounted edits only")
    by_file: dict[str, list[tuple[int, int]]] = {}
    for op in plan.operations:
        by_file.setdefault(op.file, []).append(op.span)
    for f, spans in by_file.items():
        for i in range(len(spans)):
            for j in range(i + 1, len(spans)):
                if _overlaps(spans[i], spans[j]):
                    reasons.append(
                        f"{f}: operations {spans[i]} and {spans[j]} "
                        f"overlap")
    if not plan.source_commit or not plan.target_tree:
        reasons.append("identity fields missing "
                       "(source_commit + target_tree)")
    return reasons
