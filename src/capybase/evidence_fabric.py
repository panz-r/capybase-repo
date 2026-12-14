"""M7 / EF-A (S29-255): the EVIDENCE & DECISION FABRIC's core types —
the epistemic substrate every subsystem will REPRESENT, COMBINE, and
AUDIT facts through: entities, evidence, claims, contradiction, the
state table, and the decision trace.

THE READ (the registration's): Capybase's subsystems each develop
PRIVATE concepts of evidence, strong-enough, unknown, and
authoritative — the divergence that eventually creates subtle bugs.
The fabric CENTERS practice the house already has scattered (the
UNKNOWN-is-not-pass doctrine, acceptance.py as one domain's policy,
the append-only journal, PM4-3's authority predicates). M7 does not
invent; it centers.

THE ANTI-OVERENGINEERING LAW (verbatim): NO general-purpose logic
programming; NO arbitrary inference language; NO Bayesian engine; NO
universal 0-1 confidence; NO huge ontology. The useful abstraction
is SMALL. Domain code still knows what mapping / causal-regression /
obligation-satisfaction / repair-applicability MEAN — the fabric
carries WHAT WAS OBSERVED and WHICH POLICY CONVERTED FACTS INTO
ACTION, never the domain semantics themselves.

WHAT IS HERE (EF-A, the first migration phase):
EF1 EntityRef — stable cross-system identity: a common KEY FORMAT
    (kind:stable_id) plus the kind registry, NOT an inheritance
    forest and NOT new analytics.
EF2 EvidenceRecord — one observation: producer, subjects, assertion,
    polarity, the SEMANTIC evidence class (never a numeric
    confidence — Myers-unique=.91, compiler=.97, LLM=.83 are not
    commensurable and nobody may pretend otherwise), the
    independence group, and what it was computed against.
EF3 Claim + the ledger — the thing Capybase establishes, with
    evidence attached; the EF11 state table (ESTABLISHED / REFUTED /
    CONTESTED / UNKNOWN) computed so that producer ORDER never
    decides and the EF7 law holds structurally: a MODEL_PROPOSAL
    alone never establishes and never refutes.
EF8's Decision — the versioned decision trace (result, policy name
    and version, the claims and evidence consumed, the rule path).

WHAT LANDED THROUGH THE ARC: the substrate (EF-A/B/C), five
    domain adapters (EF-D..EF-H: patch-map obligations, causal
    deltas, repair plans, model proposals, acceptance), the typed
    policies (EF6 + ReviewContextPolicy), offline replay (EF-I),
    live policy shadows (EF-J), explain (EF-K), counterfactual
    attribution (EF-L).

THE RETIREMENT LEDGER (EF-M — the migration's own rule: legacy
    decision + fabric shadow MUST AGREE; authority flips per domain
    only on SUSTAINED PARITY over a real corpus, which the gated
    harvest measures):
    - RETIRED NOW (mechanical duplication): the five tolerant
      journal parsers consolidated onto journal.iter_journal_events
      (one parser; a second tolerant parser is a defect).
    - SUBSUMED, SHADOWED (parity gates live, authority flip
      deferred to corpus parity): the acceptance tier
      (fabric_tier vs acceptance.decide), the plan-verification
      decision (RepairPolicy vs verify_plan's accept/reject), the
      partial-transport accounting decision (ObligationPolicy),
      the causal assertions (CausalPolicy vs classify_delta).
    - STAYS LEGACY (no fabric coverage yet): the mapping triples'
      evidence and compose verdicts (the adapter's later instants
      — EF-D's own scope honesty), the resolver's unit-resolution
      decisions beyond the acceptance oracle envelope, the
      memory-side exact-reuse experience, the comment jury.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

_log = logging.getLogger("capybase.fabric")

# ---------------------------------------------------------------------------
# EF-C (EF14's representation): the journal event vocabulary
# ---------------------------------------------------------------------------

#: The fabric's acts as journal events — the adapter wires its
#: session journal's emit as the Fabric's recorder and every act is
#: durable; EF9's offline replay rebuilds from these lines WITHOUT
#: rerunning git/compilers/tests/models. The payload shapes ARE the
#: contract (pinned by the round trip): claim_created carries the
#: [predicate, subject, object] triple; evidence_observed carries
#: the full EvidenceRecord dict plus the claim keys it attached to
#: (all-or-nothing per event); decision_made carries Decision's
#: dict. CLAIM state is NEVER journaled — it is computed (EF14's
#: "no summary state" law, held by omission).
EVENT_CLAIM_CREATED = "claim_created"
EVENT_EVIDENCE_OBSERVED = "evidence_observed"
EVENT_DECISION_MADE = "decision_made"
FABRIC_EVENT_TYPES = frozenset({EVENT_CLAIM_CREATED,
                                EVENT_EVIDENCE_OBSERVED,
                                EVENT_DECISION_MADE})

# ---------------------------------------------------------------------------
# EF1: EntityRef — the common key format + the kind registry
# ---------------------------------------------------------------------------

#: The kind vocabulary (the registry). A kind outside this set is a
#: typo, not a new concept — adding one is a deliberate registration
#: (an EF round), never a string accident. "unit" was the FIRST such
#: registration (EF-H, the acceptance adapter: the accepted unit is
#: acceptance's subject).
ENTITY_KINDS = frozenset({
    "commit", "tree", "file", "region", "boundary", "symbol",
    "change", "patch_obligation", "plan_obligation", "candidate",
    "diagnostic", "diagnostic_family", "repair_cluster",
    "repair_plan", "transformation", "validation_run",
    "model_invocation", "unit",
})

_KEY_SPLIT_NOTE = (
    "the kind is everything before the FIRST colon — symbol ids may "
    "contain colons (symbol:Class::method), candidate ids carry "
    "tree refs (candidate:tree:abc)")


def _check_kind(kind: str) -> str:
    if kind not in ENTITY_KINDS:
        raise ValueError(
            f"unknown entity kind {kind!r} — the registry is "
            f"{sorted(ENTITY_KINDS)}")
    return kind


@dataclass(frozen=True, order=True)
class EntityRef:
    """Stable cross-system identity: ``kind:stable_id``.

    change:C17 / obligation→patch_obligation:O17 /
    candidate:tree:abc / diagnostic:D22 /
    symbol:DatabaseManager::GetDefaultDatabase. Subsystems glue
    through the TEXT (journalable, comparable) rather than bespoke
    id plumbing — "D22 concerns S9; S9 modified by C17" becomes
    three refs and a claim, not a converter."""

    kind: str
    stable_id: str

    def __post_init__(self):
        _check_kind(self.kind)
        if not self.stable_id:
            raise ValueError(
                f"EntityRef needs a non-empty stable_id "
                f"(kind {self.kind!r})")

    @property
    def text(self) -> str:
        return f"{self.kind}:{self.stable_id}"

    @classmethod
    def parse(cls, text: str) -> "EntityRef | None":
        """Parse a key; None on anything malformed (a foreign string
        is data, not a crash). """ + _KEY_SPLIT_NOTE
        if not isinstance(text, str) or ":" not in text:
            return None
        kind, stable_id = text.split(":", 1)
        if kind not in ENTITY_KINDS or not stable_id:
            return None
        return cls(kind=kind, stable_id=stable_id)

    @classmethod
    def coerce(cls, value) -> "EntityRef | None":
        """An EntityRef, its key text, or None — the tolerant intake
        every adapter will stand on."""
        if isinstance(value, EntityRef):
            return value
        if isinstance(value, str):
            return cls.parse(value)
        return None


# ---------------------------------------------------------------------------
# EF2: EvidenceRecord — one observation, classified not scored
# ---------------------------------------------------------------------------

#: The semantic classes. DOMAIN POLICY decides sufficiency; the
#: substrate's only built-in judgment is the floor: PROOF is the
#: establishing class, and MODEL_PROPOSAL never establishes or
#: refutes alone (EF7's law, structural).
CLASS_PROOF = "PROOF"
CLASS_DIRECT_OBSERVATION = "DIRECT_OBSERVATION"
CLASS_DERIVED = "DERIVED"
CLASS_HEURISTIC = "HEURISTIC"
CLASS_MODEL_PROPOSAL = "MODEL_PROPOSAL"
CLASS_ADVISORY = "ADVISORY"
EVIDENCE_CLASSES = frozenset({
    CLASS_PROOF, CLASS_DIRECT_OBSERVATION, CLASS_DERIVED,
    CLASS_HEURISTIC, CLASS_MODEL_PROPOSAL, CLASS_ADVISORY,
})

POLARITY_SUPPORT = "SUPPORT"
POLARITY_CONTRADICT = "CONTRADICT"
POLARITIES = frozenset({POLARITY_SUPPORT, POLARITY_CONTRADICT})

#: The witness bucket for records that name no independence group
#: (EF-B's instances will make this rare): one shared bucket, so
#: unattributed records are ONE witness — the conservative floor.
UNATTRIBUTED_GROUP = "(unattributed)"

#: raw_details key carrying per-scope-entry fingerprints observed at
#: record time ({EntityRef.text: fingerprint}) — EF12's freshness
#: contract between producer and fabric.
SCOPE_FINGERPRINTS = "scope_fingerprints"

# EF12: the freshness tri-state. FRESH and STALE are observations
# (every declared input checked: unchanged, or changed); UNVERIFIED
# is the honest unknown — nothing declared, or a declared entry the
# current state does not know. Absence of a check is never silently
# a pass (EF5's law projected onto freshness).
FRESH = "FRESH"
STALE = "STALE"
UNVERIFIED = "UNVERIFIED"


def record_scope_fingerprints(record: EvidenceRecord) -> dict:
    """The record's declared input fingerprints: the
    SCOPE_FINGERPRINTS map from raw_details, or — when the producer
    declared exactly ONE scope entry and one source_fingerprint —
    that single pair (the composite-fingerprint producers: one
    baseline-cache-style key over one tree)."""
    declared = record.raw_details.get(SCOPE_FINGERPRINTS)
    if isinstance(declared, dict):
        return {str(k): str(v) for k, v in declared.items()}
    if record.source_fingerprint and len(record.scope) == 1:
        return {record.scope[0].text: record.source_fingerprint}
    return {}


def freshness(record: EvidenceRecord,
              current: dict[str, str]) -> str:
    """EF12's check: FRESH iff every declared scope entry's CURRENT
    fingerprint matches the observed one; STALE iff ANY declared
    entry differs (an observed change is a stronger fact than an
    unknown — STALE wins over UNVERIFIED when both apply);
    UNVERIFIED when there is nothing to check against."""
    declared = record_scope_fingerprints(record)
    if not declared:
        return UNVERIFIED
    differs = False
    missing = False
    for ref_text, observed in declared.items():
        now = current.get(ref_text)
        if now is None:
            missing = True
        elif now != observed:
            differs = True
    if differs:
        return STALE
    if missing:
        return UNVERIFIED
    return FRESH


@dataclass(frozen=True)
class EvidenceRecord:
    """One observation about the world, as one mechanism saw it.

    id/producer/producer_version: WHO observed (records are
    identified by id — dedupe is by id, never by content hashing).
    subjects: the EntityRefs the assertion is about.
    assertion: the observation in words (context for humans and
    models; the CLASS and POLARITY are what policies consume).
    polarity: whether the record supports or contradicts the claims
    it is attached to.
    evidence_class: the semantic class — deliberately NOT a numeric
    confidence.
    independence_group: which underlying event this observation
    shares (a compiler run, a mapping pass, one model invocation) —
    EF4's correlation identity; witnesses are counted per GROUP,
    never per record.
    source_fingerprint/scope: WHAT it was computed against. THE
    CONTRACT (EF-B's freshness law): with EXACTLY ONE scope entry,
    source_fingerprint IS that entry's observed fingerprint (the
    composite baseline-style producers); anything finer-grained
    uses the raw_details scope_fingerprints map. The inference errs
    conservative — a mismatched or unknown current value can only
    STALE or UNVERIFIED a record, never grant freshness it did not
    earn (a wrongly-FRESH record would require the CALLER to feed
    the same wrong value into current, which is the caller's error
    to make visibly).
    raw_details: producer-specific context, JSON-safe.

    NOTE: not hashable (raw_details may carry dicts) — identity is
    the id, the ledger dedupes on it."""

    id: str
    producer: str
    subjects: tuple[EntityRef, ...]
    assertion: str
    polarity: str
    evidence_class: str
    independence_group: str = ""
    producer_version: str = ""
    source_fingerprint: str = ""
    scope: tuple[EntityRef, ...] = ()
    raw_details: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.id or not self.producer:
            raise ValueError("an evidence record needs id + producer")
        if self.polarity not in POLARITIES:
            raise ValueError(f"bad polarity {self.polarity!r}")
        if self.evidence_class not in EVIDENCE_CLASSES:
            raise ValueError(
                f"bad evidence class {self.evidence_class!r} — the "
                f"classes are {sorted(EVIDENCE_CLASSES)}")

    def to_dict(self) -> dict:
        return {
            "id": self.id, "producer": self.producer,
            "producer_version": self.producer_version,
            "subjects": [s.text for s in self.subjects],
            "assertion": self.assertion,
            "polarity": self.polarity,
            "evidence_class": self.evidence_class,
            "independence_group": self.independence_group,
            "source_fingerprint": self.source_fingerprint,
            "scope": [s.text for s in self.scope],
            "raw_details": self.raw_details,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "EvidenceRecord | None":
        """Tolerant read: a structurally wrong record is None, never
        a crash and never a silently-mangled reload (the journal and
        the stores share this doctrine; wrong-SHAPE raw_details skips
        the record — dict(list-of-pairs) laundering included)."""
        try:
            rd = d.get("raw_details")
            if rd is None:
                rd = {}
            if not isinstance(rd, dict):
                return None
            subjects = tuple(filter(None, (
                EntityRef.coerce(s) for s in d.get("subjects") or ())))
            scope = tuple(filter(None, (
                EntityRef.coerce(s) for s in d.get("scope") or ())))
            return cls(
                id=str(d["id"]), producer=str(d["producer"]),
                subjects=subjects, assertion=str(d.get("assertion")
                                                 or ""),
                polarity=str(d["polarity"]),
                evidence_class=str(d["evidence_class"]),
                independence_group=str(
                    d.get("independence_group") or ""),
                producer_version=str(
                    d.get("producer_version") or ""),
                source_fingerprint=str(
                    d.get("source_fingerprint") or ""),
                scope=scope,
                raw_details=rd)
        except (KeyError, TypeError, ValueError):
            return None


# ---------------------------------------------------------------------------
# EF3 + EF11's table: the Claim, the ledger, the state
# ---------------------------------------------------------------------------

class ClaimState:
    """EF11: ESTABLISHED / REFUTED / CONTESTED / UNKNOWN.

    The substrate's table (producer ORDER never decides; a
    MODEL_PROPOSAL never establishes or refutes — EF7's law):
    - PROOF support AND PROOF contradict -> CONTESTED (proof against
      proof means something upstream is wrong; never silently pick)
    - PROOF contradict alone -> REFUTED
    - PROOF support alone -> ESTABLISHED
    - any support AND any contradict (no proofs) -> CONTESTED
      (not sufficient for deterministic action, excellent model
      context)
    - otherwise -> UNKNOWN (absence of supporting evidence never
      silently becomes contradictory evidence — the house law)

    This is the FLOOR, not a domain judgment: EF6's typed policies
    decide sufficiency per domain (weaker classes may establish
    under an explicit policy; never under the default)."""

    ESTABLISHED = "ESTABLISHED"
    REFUTED = "REFUTED"
    CONTESTED = "CONTESTED"
    UNKNOWN = "UNKNOWN"


#: The classes the default table treats as establishing (the floor).
ESTABLISHING_CLASSES = frozenset({CLASS_PROOF})


@dataclass(frozen=True)
class Claim:
    """The thing Capybase establishes: ``subject PREDICATE object``
    (R17 MAPS_TO R82; O14 SATISFIED_BY C7; foo EVOLVED_TO bar).
    Evidence attaches in the ledger; the claim itself carries no
    confidence and no verdict — the state is always COMPUTED from
    the attached evidence, so it changes when evidence changes and
    never when a producer reorders its output."""

    predicate: str
    subject: EntityRef
    obj: EntityRef

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.predicate, self.subject.text, self.obj.text)

    @property
    def text(self) -> str:
        return (f"{self.subject.text} {self.predicate} "
                f"{self.obj.text}")


@dataclass(frozen=True)
class Decision:
    """EF8's trace: WHICH policy converted WHICH facts into WHAT
    action, and by which rule — the audit line that makes decisions
    replayable offline (EF9) and shadow-comparable (EF10)."""

    result: str
    policy_name: str
    policy_version: str
    # RR24-24: the annotation was tuple[str, ...] but the real claim
    # keys are (P, S, O) STRING TRIPLES (unit_claim_key /
    # plan_claim_keys) — and the old roundtrip list(k)/tuple(k)
    # EXPLODED a plain-string key into its characters (the wrong
    # annotation invited exactly that shape). The roundtrip is now
    # shape-tolerant: a triple serializes as a list and returns a
    # tuple; a string key stays a string on both sides.
    input_claims: tuple
    evidence_ids: tuple[str, ...]
    rule_path: str                     # e.g. "transport/v4:proof+preimage"

    def to_dict(self) -> dict:
        return {"result": self.result,
                "policy_name": self.policy_name,
                "policy_version": self.policy_version,
                "input_claims": [list(k) if isinstance(k, (list, tuple))
                                 else str(k)
                                 for k in self.input_claims],
                "evidence_ids": list(self.evidence_ids),
                "rule_path": self.rule_path}

    @classmethod
    def from_dict(cls, d: dict) -> "Decision | None":
        try:
            return cls(
                result=str(d["result"]),
                policy_name=str(d["policy_name"]),
                policy_version=str(d["policy_version"]),
                input_claims=tuple(
                    tuple(k) if isinstance(k, list) else str(k)
                    for k in d.get("input_claims") or ()),
                evidence_ids=tuple(
                    str(x) for x in d.get("evidence_ids") or ()),
                rule_path=str(d.get("rule_path") or ""))
        except (KeyError, TypeError, ValueError):
            return None


class Fabric:
    """The in-memory ledger: evidence records, claims, and the
    attachment between them. The SUBSTRATE LAWS live here so every
    EF6 policy inherits them structurally:

    - duplicate evidence never strengthens (re-observing an id is a
      no-op — support is witnesshood, not line count)
    - correlation resistance is AVAILABLE: witnesses are counted per
      independence group (three records of one compiler run are one
      witness; what a policy does with the count is the policy's)
    - order independence: state and traces derive from SORTED,
      deduplicated attachments — producer order never decides
    - model safety: MODEL_PROPOSAL records attach as context and
      never establish or refute under the default table (EF7)
    """

    def __init__(self, recorder=None):
        """``recorder`` (EF-C): an optional callable
        ``(event_type, payload)`` invoked on every act — the adapter
        wires its session journal's emit (adding step_index in the
        closure) and the fabric's acts become durable events with
        zero fabric-side journal knowledge."""
        self._recorder = recorder
        self._records: dict[str, EvidenceRecord] = {}
        self._claims: dict[tuple[str, str, str], Claim] = {}
        self._attachments: dict[tuple[str, str, str],
                                set[str]] = {}

    # -- claims ----------------------------------------------------------

    def declare(self, predicate: str, subject, obj) -> Claim:
        """Create (or return) the claim. Idempotent — declaring an
        existing claim attaches nothing and resets nothing. Under a
        recorder, only the FIRST declaration journals claim_created
        (a re-declaration is a no-op, not an event)."""
        s = EntityRef.coerce(subject)
        o = EntityRef.coerce(obj)
        if s is None or o is None or not predicate:
            raise ValueError(
                "a claim needs a predicate and two parseable refs")
        claim = Claim(predicate=predicate, subject=s, obj=o)
        if claim.key not in self._claims and self._recorder:
            self._recorder(EVENT_CLAIM_CREATED,
                           {"claim": [predicate, s.text, o.text]})
        self._claims.setdefault(claim.key, claim)
        self._attachments.setdefault(claim.key, set())
        return self._claims[claim.key]

    def claim(self, key) -> Claim | None:
        k = _claim_key(key)
        return self._claims.get(k)

    def declared(self, key) -> bool:
        """Whether the claim exists in this fabric — the reader's
        pre-check (an evidence event for an undeclared claim skips
        WHOLE: the record must not land contextless)."""
        try:
            return _claim_key(key) in self._claims
        except ValueError:
            return False

    @property
    def claims(self) -> tuple[Claim, ...]:
        return tuple(self._claims[k]
                     for k in sorted(self._claims))

    # -- evidence --------------------------------------------------------

    def observe(self, record: EvidenceRecord, *,
                claims=()) -> None:
        """Append one observation and attach it to claims. The
        duplicate law: an id already observed is a NO-OP (the first
        observation stands; re-observing is replay, not new
        evidence) — though its ATTACHMENTS still apply (attaching an
        existing record to new claims is linkage replay, legitimate
        and journaled)."""
        self._records.setdefault(record.id, record)
        for c in claims:
            k = _claim_key(c)
            if k not in self._claims:
                raise KeyError(
                    f"claim {k} not declared — declare before "
                    f"attaching evidence")
            self._attachments[k].add(record.id)
        if self._recorder:
            self._recorder(EVENT_EVIDENCE_OBSERVED, {
                "record": record.to_dict(),
                "claims": [list(_claim_key(c))
                           for c in claims]})

    def record(self, record_id: str) -> EvidenceRecord | None:
        return self._records.get(record_id)

    @property
    def records(self) -> tuple[EvidenceRecord, ...]:
        return tuple(self._records[k] for k in sorted(self._records))

    # -- derived views ---------------------------------------------------

    def evidence_for(self, key) -> tuple[EvidenceRecord, ...]:
        """The claim's attached records, SORTED by id — the order
        independence law (nothing downstream sees producer order)."""
        k = _claim_key(key)
        return tuple(self._records[i]
                     for i in sorted(self._attachments.get(k, ())))

    def witnesses(self, key, *,
                  polarity: str = POLARITY_SUPPORT) -> tuple[str, ...]:
        """The DISTINCT independence groups observing with this
        polarity — the correlation-resistant count (records sharing
        a group are observations of ONE underlying event). A record
        WITHOUT a group lands in the ONE shared UNATTRIBUTED_GROUP
        bucket: unattributed records are ONE witness, never N — the
        conservative direction (under-counting can only fail to
        establish, never inflate), and the discipline that pushes
        producers to name their groups."""
        k = _claim_key(key)
        groups: set[str] = set()
        for rec in self.evidence_for(k):
            if rec.polarity != polarity:
                continue
            groups.add(rec.independence_group
                       or UNATTRIBUTED_GROUP)
        return tuple(sorted(groups))

    def claim_state(self, key, *,
                    establishing: frozenset =
                    ESTABLISHING_CLASSES,
                    current: dict[str, str] | None = None) -> str:
        """EF11's table over the attached evidence (see ClaimState).
        ``establishing`` is the floor's parameterization — the seam
        EF6's typed policies will own; the default stays PROOF.

        EF12's FRESHNESS LAW (the ``current`` seam): when the
        caller supplies the CURRENT fingerprints of the world
        ({EntityRef.text: fingerprint}), only FRESH evidence
        establishes or refutes — a STALE record (a declared scope
        entry's fingerprint changed) or an UNVERIFIED one (nothing
        declared, or the current state does not know a declared
        entry) stays ATTACHED as context and never reaches
        authority. ``current=None`` (the default) applies no
        freshness law — the pre-EF-B behavior for callers that have
        no world state to check against; the law bites exactly when
        it can be checked. Revalidation is EXPLICIT: a fresh
        observation of the same fact, never silence.

        READS ARE TOLERANT, WRITES ARE LOUD (the deliberate
        asymmetry): an undeclared claim's state is UNKNOWN — an
        audit over a partial fabric must never crash — while
        observe() REFUSES to attach to an undeclared claim, because
        a silent no-op attachment is a lost observation."""
        recs = self.evidence_for(key)
        if current is not None:
            recs = tuple(r for r in recs
                         if freshness(r, current) == FRESH)
        est = frozenset(establishing)
        proof_up = any(r.polarity == POLARITY_SUPPORT
                       and r.evidence_class in est for r in recs)
        proof_down = any(r.polarity == POLARITY_CONTRADICT
                         and r.evidence_class in est for r in recs)
        any_up = any(r.polarity == POLARITY_SUPPORT for r in recs)
        any_down = any(r.polarity == POLARITY_CONTRADICT
                       for r in recs)
        if proof_up and proof_down:
            return ClaimState.CONTESTED
        if proof_down:
            return ClaimState.REFUTED
        if proof_up:
            return ClaimState.ESTABLISHED
        if any_up and any_down:
            return ClaimState.CONTESTED
        return ClaimState.UNKNOWN

    def stale_records(self, current: dict[str, str]) \
            -> tuple[EvidenceRecord, ...]:
        """The STALE records under a current world state — the
        audit/explain view (EF15 will render it; the freshness LAW
        itself is claim_state's ``current`` seam). Witnesses and
        context counts deliberately INCLUDE stale records: staleness
        removes AUTHORITY, not visibility."""
        return tuple(r for r in self.records
                     if freshness(r, current) == STALE)

    # -- persistence (EF14's journal will ride these forms) -------------

    def to_dict(self) -> dict:
        return {
            "records": [r.to_dict() for r in self.records],
            "claims": [[c.predicate, c.subject.text, c.obj.text]
                       for c in self.claims],
            # RR18-14: structured triples — the pipe-joined key
            # collided with pipe-bearing TEXTS (symbol signatures:
            # 'int | str', Rust closures '|x| ...'), and the split
            # re-parse silently dropped those attachments on load
            "attachments": [
                {"claim": list(k), "evidence_ids": sorted(v)}
                for k, v in sorted(self._attachments.items())
                if v],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Fabric":
        """Tolerant load: bad records skip, bad attachments skip —
        a corrupt line must never be worth crashing an audit over."""
        fab = cls()
        for rd in d.get("records") or ():
            rec = EvidenceRecord.from_dict(rd)
            if rec is not None:
                fab._records.setdefault(rec.id, rec)
        for triple in d.get("claims") or ():
            try:
                fab.declare(str(triple[0]), str(triple[1]),
                            str(triple[2]))
            except (KeyError, TypeError, ValueError, IndexError):
                continue
        # RR18-14: the structured list is the canonical form; the
        # legacy pipe-joined dict still loads (migration — old
        # fabric files stay readable; pipe-free keys parse ident)
        raw_att = d.get("attachments") or ()
        if isinstance(raw_att, list):
            for entry in raw_att:
                if not isinstance(entry, dict):
                    continue
                claim_triple = entry.get("claim")
                if not isinstance(claim_triple, (list, tuple)) \
                        or len(claim_triple) != 3:
                    continue
                parts = tuple(str(x) for x in claim_triple)
                if parts not in fab._claims:
                    continue
                for i in entry.get("evidence_ids") or ():
                    if i in fab._records:
                        fab._attachments[parts].add(str(i))
        elif isinstance(raw_att, dict):
            for joined, ids in raw_att.items():
                parts = tuple(joined.split("|", 2))
                if len(parts) != 3 or parts not in fab._claims:
                    continue
                for i in ids or ():
                    if i in fab._records:
                        fab._attachments[parts].add(str(i))
        return fab

    def save(self, path: Path | str) -> None:
        # RR21-54: atomic (tmp + rename), the s27-85 artifact law — a
        # crash mid-write left a TORN fabric that load's tolerance then
        # silently emptied (every record gone, zero visibility).
        # RR35-38 (RF-721): the ONE shared spelling (pid-tagged tmp +
        # finally-cleanup + allow_nan=False at the seat).
        from capybase.atomic_io import atomic_write_json
        # ensure_ascii (the experience store's choice): record paths
        # are repo-derived text decoded with surrogateescape — a
        # lone surrogate raised at the strict utf-8 handle inside
        # atomic_write_json and the save crashed; the \uXXXX escape
        # round-trips losslessly through load and keeps the file
        # pure ASCII.
        atomic_write_json(path, self.to_dict(),
                          ensure_ascii=True, indent=1)

    @classmethod
    def load(cls, path: Path | str) -> "Fabric":
        p = Path(path)
        if not p.exists():
            return cls()
        try:
            d = json.loads(p.read_text(encoding="utf-8",
                                       errors="replace"))
        except (OSError, json.JSONDecodeError) as exc:
            # Still the honest empty — the tolerant-reader law (an
            # audit never crashes over the corpus it reads) — but never
            # SILENTLY: an unreadable fabric file is the loss of every
            # accumulated record, and that gets said out loud.
            _log.warning("unreadable fabric at %s (%s); "
                         "returning empty fabric", path, exc)
            return cls()
        return cls.from_dict(d) if isinstance(d, dict) else cls()

    # -- the journal reader (EF14's representation, EF9's substrate) ---

    @classmethod
    def from_events(cls, events) -> "Fabric":
        """Rebuild a fabric from (event_type, payload) pairs — the
        journal replay. TOLERANT, ALL-OR-NOTHING PER EVENT: a
        wrong-shaped payload skips the event; an evidence_observed
        whose claims were never declared (a lost claim_created line)
        skips WHOLE (a contextless record is not evidence); unknown
        event types pass through ignored (the journal carries many
        kinds — the fabric reads only its own). Replaying a stream
        TWICE is the duplicate law — the same fabric, by
        construction."""
        fab = cls()
        for et, payload in events:
            if not isinstance(payload, dict):
                continue
            if et == EVENT_CLAIM_CREATED:
                triple = payload.get("claim")
                if not isinstance(triple, list) or len(triple) != 3:
                    continue
                try:
                    fab.declare(str(triple[0]), str(triple[1]),
                                str(triple[2]))
                except ValueError:
                    continue
            elif et == EVENT_EVIDENCE_OBSERVED:
                rd = payload.get("record")
                rec = EvidenceRecord.from_dict(rd) \
                    if isinstance(rd, dict) else None
                if rec is None:
                    continue
                # an ABSENT/empty claims list is legitimate (context
                # rides unattached); a MALFORMED one is corrupt and
                # skips whole — the two must not conflate
                raw_claims = payload.get("claims")
                if raw_claims is None:
                    raw_claims = []
                claims: list[tuple[str, str, str]] = []
                if not isinstance(raw_claims, list):
                    continue
                malformed = False
                for k in raw_claims:
                    if not isinstance(k, list) or len(k) != 3:
                        malformed = True
                        break
                    claims.append((str(k[0]), str(k[1]), str(k[2])))
                if malformed:
                    continue
                # skip WHOLE on undeclared claims — the record must
                # not land contextless (observe registers before it
                # raises, so the check comes first)
                if claims and not all(fab.declared(k)
                                      for k in claims):
                    continue
                try:
                    fab.observe(rec, claims=claims)
                except KeyError:
                    continue
            # decision_made and every non-fabric event: audit trail,
            # not fabric state
        return fab

    @classmethod
    def from_journal(cls, path) -> "Fabric":
        """Read a session journal (JSONL, one JournalEvent per line)
        and rebuild the fabric its fabric-events describe. Tolerant:
        corrupt lines and non-fabric events skip — an audit must
        never crash over the journal it reads."""
        p = Path(path)
        if not p.exists():
            return cls()
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return cls()
        events: list[tuple[str, object]] = []
        # RR39-33: the JSONL reader rides split("\n") — the writer's
        # own separator (RR38-33's law at the fabric's second seat).
        # splitlines' wider boundary class (\x0b/\x0c/\u2028 inside a
        # JSON string payload) split a carrying event mid-line, the
        # halves failed json.loads, and the event silently vanished
        # from the audit artifact the live-eval harvest converts.
        for line in text.split("\n"):
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(d, dict) or "event_type" not in d:
                continue
            events.append((str(d["event_type"]), d.get("payload")))
        return cls.from_events(events)


def emit_decision(recorder, decision: Decision) -> None:
    """EF-C: journal a DECISION — the adapter's one-liner. The
    decision is not fabric state (nothing derives from it inside the
    fabric); it is the audit trail EF9 replays offline and EF10
    shadow-compares, so it rides the same recorder the acts use."""
    if recorder:
        recorder(EVENT_DECISION_MADE, decision.to_dict())


def _claim_key(value) -> tuple[str, str, str]:
    """A Claim, its key tuple, or a 'P|S|O'-joined string — the
    tolerant claim reference. Attachments persist as structured
    (P, S, O) triples (RR18-14: the pipe-joined key collided with
    pipe-bearing TEXTS — symbol signatures 'int | str', Rust
    closures '|x| ...' — and the split re-parse silently dropped
    those attachments on load), so claim texts may carry '|' and
    the string branch here is tolerance for OLD pipe-joined data,
    never a persistence form."""
    if isinstance(value, Claim):
        return value.key
    if isinstance(value, tuple) and len(value) == 3:
        return (str(value[0]), str(value[1]), str(value[2]))
    if isinstance(value, str):
        parts = value.split("|", 2)
        if len(parts) == 3:
            return (parts[0], parts[1], parts[2])
    raise ValueError(f"not a claim reference: {value!r}")


def parse_claim_keys(dec) -> "tuple[list, str | None]":
    """RR31-34: THE one claim-key parsing law for the replay trio —
    string keys parse through ``_claim_key`` (tuple(k) shredded them
    into characters), structured keys pass verbatim (the policies'
    own key vocabulary). Any unparseable key names itself in the
    returned reason and the caller must treat the decision as
    UNRESOLVED — never decide over the surviving subset (attribution
    silently dropped unparseable keys and certified the remainder
    while replay broke-and-reported; one law now)."""
    keys: list = []
    for k in getattr(dec, "input_claims", None) or ():
        if isinstance(k, str):
            try:
                keys.append(_claim_key(k))
            except (ValueError, TypeError) as exc:
                return keys, (f"unparseable claim key: "
                              f"{type(exc).__name__}: {exc}")
        else:
            keys.append(tuple(k) if isinstance(k, (list, tuple)) else k)
    return keys, None
