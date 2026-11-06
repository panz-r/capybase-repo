"""M7 / EF6 (S29-255): the typed domain policies — centralized
AUTHORITY POLICY per domain, NOT one giant rule engine. Each policy
is a small, VERSIONED, named class over the fabric's claims that
returns an EF8 Decision (replayable offline, shadow-comparable);
each DELEGATES to the derivation its adapter already proved (one
formula per question, wherever it lives).

THE REGISTRATION'S CORE DEMONSTRATION — same evidence, different
authority threshold — is realized here on the LIVE repair seam:
RepairPolicy demands the plan's three EF7 claims ALL ESTABLISHED
(proof-class verification — action authority), while
ReviewContextPolicy over the SAME claims and the SAME evidence
answers a different question (is there anything worth showing a
human/model as context?) and accepts weaker classes. TransportPolicy
vs ResidualLocalizationPolicy vs ModelContextPolicy (the
registration's triad, over mapping evidence) is the same shape and
lands when the mapping-triples adapter does — the seam is proven.

THE LAWS THE LAYER INHERITS STRUCTURALLY: UNKNOWN never authorizes
(no policy may treat an unestablished claim as passing — the floor
plus every policy's explicit UNVERIFIED result); model proposals
never establish (the floor); freshness arbitrates (policies may
pass ``current``; stale evidence loses authority before the policy
ever sees a state).

Deliberately NOT here: a rule engine, an inference language, a
policy DSL — four small classes, each answering one domain question.
"""

from __future__ import annotations

from capybase.evidence_fabric import (
    POLARITY_SUPPORT,
    Decision,
    EntityRef,
)
from capybase.replay_plan import ReplayObligationState


class DomainPolicy:
    """The typed substrate: a named, versioned authority policy.
    ``decide`` returns an EF8 Decision — versioned, replayable,
    shadow-comparable; ``rule_path`` names the branch that fired.

    THE REPLAY SHAPE (EF-I): ``decide_keys`` is the core — the
    decision over CLAIM KEYS (what the journal carries), optionally
    under a supplied world (EF12's freshness arbitrating before the
    policy sees a state). The domain-object ``decide`` wrappers
    compute the keys and delegate; replay never needs the domain
    objects, only the journal."""

    name: str = "?"
    version: str = "1"

    def decide(self, fabric, **inputs) -> Decision:
        raise NotImplementedError

    def decide_keys(self, fabric, keys, *,
                    current: dict | None = None) -> Decision:
        raise NotImplementedError

    def _decision(self, result, keys, evidence_ids, rule) -> Decision:
        return Decision(
            result=result, policy_name=self.name,
            policy_version=self.version,
            input_claims=tuple(keys),
            evidence_ids=tuple(sorted(evidence_ids)),
            rule_path=rule)


def _states(fabric, keys):
    return [(k, fabric.claim_state(k)) for k in keys]


def _records(fabric, keys):
    ids: set[str] = set()
    for k in keys:
        ids.update(r.id for r in fabric.evidence_for(k))
    return ids


class RepairPolicy(DomainPolicy):
    """The plan's three EF7 claims under the ACTION threshold: ALL
    ESTABLISHED -> VERIFIED_APPLY; any REFUTED -> DECLINED; anything
    else (unknown or contested) -> UNVERIFIED — unknown never
    authorizes, and never silently blocks either (the difference is
    the rule_path)."""

    name = "RepairPolicy"

    def decide(self, fabric, plan, candidate_ref) -> Decision:
        from capybase.repair_fabric_adapter import plan_claim_keys
        return self.decide_keys(
            fabric, plan_claim_keys(plan, candidate_ref))

    def decide_keys(self, fabric, keys, *,
                    current: dict | None = None) -> Decision:
        # RR34-40: the vacuous face its two siblings carry
        # (ObligationPolicy's NO_OBLIGATIONS, CausalPolicy's
        # NO_ASSERTIONS — RR16-40's law) — a zero-claim replay face
        # read UNVERIFIED/"unknown-or-contested"; unknown never
        # authorizes either way (fail-closed), but the label lied.
        if not keys:
            return self._decision("NO_CLAIMS", keys, (),
                                  "v1:no-claims")
        states = [(k, fabric.claim_state(k, current=current))
                  for k in keys]
        if any(s == "REFUTED" for _k, s in states):
            return self._decision("DECLINED", keys,
                                  _records(fabric, keys),
                                  "v1:any-refuted")
        if states and all(s == "ESTABLISHED" for _k, s in states):
            return self._decision("VERIFIED_APPLY", keys,
                                  _records(fabric, keys),
                                  "v1:all-established")
        return self._decision("UNVERIFIED", keys,
                              _records(fabric, keys),
                              "v1:unknown-or-contested")


class ObligationPolicy(DomainPolicy):
    """The partial-transport ledger's claims: every obligation's
    terminal-state claim ESTABLISHED (the accounting verifier's
    proof) -> PARTIAL_TRANSPORT_ALLOWED; else the decline/unverified
    split — the whole-commit boundary is all-or-nothing by design."""

    name = "ObligationPolicy"

    def decide(self, fabric, ledger, candidate_ref) -> Decision:
        from capybase.patch_map.fabric_adapter import (
            obligation_claim_key,
        )
        return self.decide_keys(
            fabric, [obligation_claim_key(o, candidate_ref)
                     for o in ledger])

    def decide_keys(self, fabric, keys, *,
                    current: dict | None = None) -> Decision:
        # RR16-40: an EMPTY ledger is vacuous, not unknown — a commit
        # that generated no partial obligations has nothing to verify
        # and nothing to decline (CausalPolicy's own empty-keys
        # precedent: NO_ASSERTIONS). The fall-through used to read
        # all-of-nothing as UNVERIFIED, stamping clean commits with
        # an authority failure they could never clear.
        if not keys:
            return self._decision("NO_OBLIGATIONS", keys, (),
                                  "v1:no-obligations")
        states = [(k, fabric.claim_state(k, current=current))
                  for k in keys]
        if states and all(s == "ESTABLISHED" for _k, s in states):
            return self._decision("PARTIAL_TRANSPORT_ALLOWED", keys,
                                  _records(fabric, keys),
                                  "v1:all-accounted")
        if any(s == "REFUTED" for _k, s in states):
            return self._decision("DECLINED", keys,
                                  _records(fabric, keys),
                                  "v1:any-refuted")
        return self._decision("UNVERIFIED", keys,
                              _records(fabric, keys),
                              "v1:unknown")


class CausalPolicy(DomainPolicy):
    """The delta classifier's asserted relations: every asserted
    claim ESTABLISHED -> the classifier's own conclusion stands as
    the decision; otherwise the fabric failed to reproduce it
    (REGISTRATION_MISMATCH — the parity signal, never a gate)."""

    name = "CausalPolicy"

    def decide(self, fabric, delta_report, candidate_ref) -> Decision:
        from capybase.causal_fabric_adapter import (
            asserted_deltas,
            delta_claim_key,
        )
        return self.decide_keys(
            fabric,
            [delta_claim_key(d.relation, d.fingerprint, candidate_ref)
             for d in asserted_deltas(delta_report)])

    def decide_keys(self, fabric, keys, *,
                    current: dict | None = None) -> Decision:
        if not keys:
            # the classifier asserted NOTHING (the all-UNKNOWN
            # report): nothing stands and nothing mismatches — a
            # distinct result, so a vacuous report never reads as
            # disagreement (the parity gate agrees vacuously; the
            # policy must not contradict it in the same journal)
            return self._decision("NO_ASSERTIONS", keys, (),
                                  "v1:no-assertions")
        states = [(k, fabric.claim_state(k, current=current))
                  for k in keys]
        if all(s == "ESTABLISHED" for _k, s in states):
            result = "ASSERTIONS_STAND"
            rule = "v1:all-established"
        else:
            result = "ASSERTIONS_MISMATCH"
            rule = "v1:not-all-established"
        return self._decision(result, keys, _records(fabric, keys),
                              rule)


class AcceptancePolicy(DomainPolicy):
    """The acceptance tier over the per-unit ACCEPTABLE claims —
    DELEGATES to fabric_tier (the derivation EF-H proved; the
    domain tightening beyond the floor lives there)."""

    name = "AcceptancePolicy"

    def decide(self, fabric, unit_ids, candidate_ref) -> Decision:
        return self.decide_keys(
            fabric, [("ACCEPTABLE", f"unit:{u}",
                      EntityRef.coerce(candidate_ref).text)
                     for u in unit_ids])

    def decide_keys(self, fabric, keys, *,
                    current: dict | None = None) -> Decision:
        from capybase.acceptance_fabric_adapter import fabric_tier
        # ``current`` is inapplicable today BY CONSTRUCTION: the
        # acceptance records carry no scope (nothing to stale). If
        # the acceptance adapter ever gains scoped records, this
        # policy must thread the world through fabric_tier.
        del current
        unit_ids = [k[1].split(":", 1)[1] for k in keys]
        candidate = keys[0][2] if keys else ""
        tier, decision = fabric_tier(fabric, unit_ids, candidate)
        return self._decision(decision, keys,
                              _records(fabric, keys),
                              f"tier-{tier}")


class ReviewContextPolicy(DomainPolicy):
    """THE REGISTRATION'S DEMONSTRATION, on the live repair seam:
    over the SAME plan claims and the SAME evidence as
    RepairPolicy, the CONTEXT question — is there anything worth
    showing a human or a model — accepts ANY support witness
    (weaker classes included; model proposals count, clearly
    labeled). Action authority is NOT granted here, ever: the
    result feeds review surfaces, not the apply path."""

    name = "ReviewContextPolicy"

    def decide(self, fabric, plan, candidate_ref) -> Decision:
        from capybase.repair_fabric_adapter import plan_claim_keys
        return self.decide_keys(
            fabric, plan_claim_keys(plan, candidate_ref))

    def decide_keys(self, fabric, keys, *,
                    current: dict | None = None) -> Decision:
        # ``current`` is deliberately NOT applied: witnesses keep
        # stale evidence visible (context, not authority — the
        # freshness law's other half, pinned at the substrate)
        del current
        with_witness = [k for k in keys if fabric.witnesses(
            k, polarity=POLARITY_SUPPORT)]
        if with_witness:
            return self._decision("REVIEW_CONTEXT_AVAILABLE", keys,
                                  _records(fabric, keys),
                                  "v1:any-support-witness")
        return self._decision("NO_CONTEXT", keys,
                              _records(fabric, keys),
                              "v1:no-witness")


class PlannerPolicy(DomainPolicy):
    """RP12 (M8-K): the planner's rescue bar as a typed policy —
    the RP11 hook's fully-verified decision, replayable offline
    ("would planner vN have transported O17" with no model call
    and no recompile). Every obligation's claim ESTABLISHED and
    every state in the RESCUE FAMILY => RESCUE_ALLOWED; any
    residual/unsupported claim (even honestly ESTABLISHED — the
    plan accounted it, the resolver must handle it) =>
    DEFERRED_TO_RESOLVER; any REFUTED => RESCUE_DECLINED; unknown
    => DEFERRED (unknown never authorizes)."""

    name = "PlannerPolicy"

    def decide(self, fabric, plan, candidate_ref) -> Decision:
        from capybase.plan_fabric_adapter import plan_claim_keys
        return self.decide_keys(
            fabric, plan_claim_keys(plan, candidate_ref))

    def decide_keys(self, fabric, keys, *,
                    current: dict | None = None) -> Decision:
        from capybase.plan_fabric_adapter import (
            PREDICATE_FOR_PLAN_STATE,
            RESCUE_FAMILY,
        )
        # ONE source of truth for the rescue family — the adapter's
        # RESCUE_FAMILY constant (the review's catch: the first
        # draft re-listed the five states inline, a drift risk)
        rescue_predicates = {
            PREDICATE_FOR_PLAN_STATE[s] for s in RESCUE_FAMILY}
        defer_predicates = {
            PREDICATE_FOR_PLAN_STATE[ReplayObligationState.RESIDUAL],
            PREDICATE_FOR_PLAN_STATE[
                ReplayObligationState.UNSUPPORTED],
        }
        # RR34-40: the vacuous face (the siblings' law) — a
        # zero-claim face read DEFERRED/"unknown-or-mixed".
        if not keys:
            return self._decision("NO_OBLIGATIONS", keys, (),
                                  "v1:no-obligations")
        states = [(k, fabric.claim_state(k, current=current))
                  for k in keys]
        if any(s == "REFUTED" for _k, s in states):
            return self._decision("RESCUE_DECLINED", keys,
                                  _records(fabric, keys),
                                  "v1:any-refuted")
        if any(k[0] in defer_predicates for k, _s in states):
            return self._decision("DEFERRED_TO_RESOLVER", keys,
                                  _records(fabric, keys),
                                  "v1:has-residual-or-unsupported")
        if (states and all(s == "ESTABLISHED" for _k, s in states)
                and all(k[0] in rescue_predicates
                        for k, _s in states)):
            return self._decision("RESCUE_ALLOWED", keys,
                                  _records(fabric, keys),
                                  "v1:fully-verified")
        return self._decision("DEFERRED_TO_RESOLVER", keys,
                              _records(fabric, keys),
                              "v1:unknown-or-mixed")


class PlannerStrictPolicy(PlannerPolicy):
    """The SHADOW candidate (register_shadow; never active until
    adopted): same bar, PLUS every SATISFIED_UPSTREAM claim must
    carry an UPSTREAM PROOF record — the writer's classification
    alone no longer upgrades an obligation to satisfied. The
    counterfactual the offline replay answers: 'would the STRICTER
    planner have rescued?'"""

    name = "PlannerStrictPolicy"

    def decide_keys(self, fabric, keys, *,
                    current: dict | None = None) -> Decision:
        from capybase.plan_fabric_adapter import (
            PREDICATE_FOR_PLAN_STATE,
        )
        satisfied_keys = [
            k for k in keys
            if k[0] == PREDICATE_FOR_PLAN_STATE[
                ReplayObligationState.ALREADY_SATISFIED]]
        from capybase.evidence_fabric import (
            ESTABLISHING_CLASSES, FRESH, POLARITY_SUPPORT, freshness,
        )
        # RR34-39: the REFUTED arm FIRST — super()'s ladder names it
        # RESCUE_DECLINED; the proof loop used to run before it, so
        # an ALREADY_SATISFIED obligation whose claim was REFUTED
        # and carried no upstream proof returned
        # DEFERRED_TO_RESOLVER — the rule_path named a signal that
        # did not decide (both outcomes deny rescue; the journal
        # misattributed).
        if any(fabric.claim_state(k, current=current) == "REFUTED"
               for k in keys):
            return super().decide_keys(fabric, keys, current=current)
        for k in satisfied_keys:
            # RR18-15: the proof test gates on ALL THREE semantic
            # axes — POLARITY (a contradicting upstream-check record
            # is evidence AGAINST satisfaction, and the old
            # producer-prefix match counted it as proof), CLASS (an
            # ADVISORY/HEURISTIC record never upgrades an
            # obligation), and FRESHNESS (stale evidence from a
            # prior tree satisfies nothing when current fingerprints
            # were supplied).
            recs = fabric.evidence_for(k)
            if current is not None:
                recs = [r for r in recs
                        if freshness(r, current) == FRESH]
            has_proof = any(
                r.producer.startswith("upstream-check/")
                and r.polarity == POLARITY_SUPPORT
                and r.evidence_class in ESTABLISHING_CLASSES
                for r in recs)
            if not has_proof:
                return self._decision(
                    "DEFERRED_TO_RESOLVER", keys,
                    _records(fabric, keys),
                    "v2:upstream-proof-required")
        return super().decide_keys(fabric, keys, current=current)


# ---------------------------------------------------------------------------
# EF-J (S29-255): shadow policy evaluation
# ---------------------------------------------------------------------------

#: The SHADOW REGISTRY — candidate policy versions developed against
#: LIVE evidence WITHOUT controlling behavior (the active policy
#: decides; the shadows observe). EMPTY BY DEFAULT: a shadow exists
#: exactly when a policy change is being proposed — the development
#: workflow is: write the candidate class, register_shadow() it, run
#: the corpus, read policy_shadow_difference (live divergence) plus
#: the offline replay's override deltas (EF-I, over history); when
#: adopted, the candidate becomes the active version and
#: unregisters. The cost with no candidate registered is zero.
SHADOW_POLICIES: dict[str, type] = {}


def register_shadow(policy_cls) -> None:
    """Register a candidate (idempotent by name; the name it runs
    under is its own — a shadow REPLACES the active policy's
    decision in comparison, so name it after the policy it
    proposes to change, e.g. a RepairPolicy v2 candidate is
    registered under 'RepairPolicy')."""
    SHADOW_POLICIES[policy_cls.name] = policy_cls


def unregister_shadow(name: str) -> None:
    SHADOW_POLICIES.pop(name, None)


def run_policy_shadows(fabric, keys, active: Decision,
                       emit=None) -> list[dict]:
    """EF-J: run every registered shadow candidate over the SAME
    claims the active policy decided; return (and journal, via
    ``emit``) one policy_shadow_difference per disagreement. A
    raising candidate journals policy_shadow_error and never breaks
    the run (the shadow is observation, fail-open always)."""
    diffs: list[dict] = []
    for name in sorted(SHADOW_POLICIES):
        # a candidate runs ONLY over its OWN policy's decisions: a
        # RepairPolicy candidate over acceptance claims would parse
        # unit ids out of repair_plan refs and decide a phantom
        # review tier (the review's catch — the cross-policy leak)
        if name != active.policy_name:
            continue
        cls = SHADOW_POLICIES[name]
        try:
            shadow = cls().decide_keys(fabric, keys)
        except Exception as exc:  # noqa: BLE001 — the shadow never
            if emit:              # gates anything, including itself
                emit("policy_shadow_error",
                     {"policy": name, "error": str(exc)[:160]})
            continue
        if (shadow.result != active.result
                or shadow.rule_path != active.rule_path):
            d = {"policy": name,
                 "active_result": active.result,
                 "active_rule": active.rule_path,
                 "shadow_result": shadow.result,
                 "shadow_rule": shadow.rule_path}
            diffs.append(d)
            if emit:
                emit("policy_shadow_difference", d)
    return diffs
