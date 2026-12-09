"""M9 / SA6 (S29-313f, M9-I): THE COUNTEREXAMPLE IR — the
universal artifact a violated behavioral expectation becomes, the
one thing the repair infrastructure consumes from the semantic
side exactly the way it consumes a compiler diagnostic.

THE DOCTRINE (the registration's, verbatim in spirit): the
counterexample carries the witness — id, probe, minimal_input,
the four versions' behaviors, the violated obligations, the
involved entities, the classification, the evidence — so that
causal repair, the model prompts, the CEGIS loop (SA11/SA12),
and the evidence store all read ONE shape regardless of whether
the failure came from rustc or from a behavioral divergence.
EXECUTION, DIFFERENTIAL OBSERVATION, COUNTEREXAMPLES,
OBLIGATIONS, AND ACCEPTANCE REMAIN DETERMINISTIC EVIDENCE; the
model may propose, never oraclize.

THE AUTHORITY DISCIPLINE (load-bearing): a counterexample exists
ONLY on observable evidence — a classification whose class
DERIVES an expectation and whose candidate VIOLATED it (the same
gate behavioral_obligation_from enforces). Satisfied
expectations, UNKNOWN inputs (no authority), and the
INTERACTION class (no inferable relation — its witness is a
semantic residual for the resolver/model, not a repair driver)
produce NO counterexample. The factory mirrors SA3's factory:
no violated obligation, no artifact.

THE ADAPTER: to_diagnostic() projects the counterexample onto
the causal subsystem's Diagnostic — tool 'semantic-probe',
failure_class 'behavior_divergence:<class>', ROLE_ROOT (a
counterexample IS a root repair objective; derivatives are
build-driver fallout, a different thing) — shaped so
build_families and everything downstream could consume it
UNCHANGED. UNWIRED TODAY: no production path calls the
projection (to_diagnostic, to_cluster, diagnostic_key) — the
one production consumer of counterexamples uses them as
shadow-verdict witnesses; the projection's callers are tests.
The projection is a VIEW: the counterexample remains the
source of truth, the diagnostic is what the existing
machinery WOULD read.

THE ID is content-derived (the probe identity + the class + the
divergent behaviors + the obligation ids, hashed) — the same
witness always yields the same id, which is what SA12's
CounterexampleSet dedups and re-runs on; two different
expectations violated on one probe yield different ids.

v1 SEAMS, DELIBERATE: minimal_input defaults to the probe's own
command (the pre-SA7 reproducer — SA7's delta debugging shrinks
it in place); the evidence entries are structured strings
naming the authority level (the M9-T ladder:
DIRECT_BEHAVIORAL_WITNESS here — never a numeric confidence).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from capybase.causal_validation import ROLE_ROOT, Diagnostic
from capybase.semantic_assurance import (
    BehaviorClass,
    BehaviorClassification,
    BehavioralObligation,
    _input_fingerprint,
)

#: the four version keys, in the witness's (BehaviorVersion.value)
#: spelling
_VERSION_KEYS = ("source", "replay", "target", "candidate")

#: the authority level a classified behavioral divergence carries
#: on the M9-T ladder — the evidence entries name it explicitly
_DIRECT_BEHAVIORAL_WITNESS = "direct_behavioral_witness"


def _require_str(value, what: str) -> str:
    """Strict store typing (the SA5 review's lesson): no silent
    coercion — a garbled entry is REJECTED with its type named."""
    if not isinstance(value, str):
        raise ValueError(
            f"counterexample {what} must be a string, got "
            f"{type(value).__name__}: {value!r}")
    return value


def _require_str_tuple(value, what: str) -> tuple:
    if not isinstance(value, (list, tuple)):
        raise ValueError(
            f"counterexample {what} must be a list of strings, got "
            f"{type(value).__name__}")
    out = []
    for item in value:
        out.append(_require_str(item, f"{what} entry"))
    return tuple(out)


@dataclass(frozen=True)
class ProbeRef:
    """The probe's identity, persisted with the counterexample:
    what ran (the command), where (cwd_rel), and the two
    fingerprints SA2's identity check is built on. The command is
    part of the artifact — the CEGIS loop re-runs the exact
    witness, and a witness whose reproducer is unknown is a
    story, not evidence."""

    probe_id: str
    command: tuple = ()           # tuple[str, ...]
    cwd_rel: str = ""
    input_fingerprint: str = ""
    environment_fingerprint: str = ""

    def to_dict(self) -> dict:
        return {
            "probe_id": self.probe_id,
            "command": list(self.command),
            "cwd_rel": self.cwd_rel,
            "input_fingerprint": self.input_fingerprint,
            "environment_fingerprint": self.environment_fingerprint,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "ProbeRef":
        if not isinstance(d, dict):
            raise ValueError(
                f"counterexample probe must be a dict, got "
                f"{type(d).__name__}")
        command = d.get("command", [])
        if not isinstance(command, (list, tuple)):
            raise ValueError("counterexample probe command must be "
                             "a list of strings")
        return cls(
            probe_id=_require_str(d.get("probe_id", ""), "probe_id"),
            command=_require_str_tuple(command, "probe command"),
            cwd_rel=_require_str(d.get("cwd_rel", ""), "cwd_rel"),
            input_fingerprint=_require_str(
                d.get("input_fingerprint", ""), "input_fingerprint"),
            environment_fingerprint=_require_str(
                d.get("environment_fingerprint", ""),
                "environment_fingerprint"),
        )


def probe_ref_from(command, observations, *,
                   probe_id: str = "", cwd_rel: str = "") -> ProbeRef:
    """Build the probe ref from the run's command and its
    observations, VALIDATING the identity the same way SA2 does
    (one probe run — probe_id, input_fingerprint, and
    environment_fingerprint all agree) and that the command
    actually hashes to the observations' input fingerprint (a
    command that did not produce these observations is a
    mismatched reproducer, and the CEGIS re-run would silently
    test something else)."""
    command = tuple(command)
    ids = {(o.probe_id, o.input_fingerprint, o.environment_fingerprint)
           for o in observations}
    if len(ids) != 1:
        raise ValueError(
            "probe_ref_from requires observations of ONE probe run "
            f"(probe_id, input_fingerprint, and "
            f"environment_fingerprint must all agree); got "
            f"{len(ids)} distinct identities")
    obs_probe_id, in_f, env_f = ids.pop()
    if probe_id and probe_id != obs_probe_id:
        # the observations ARE the run — an override that renames
        # it launders the artifact's provenance (the probe id
        # rides the CX id and the diagnostic's message)
        raise ValueError(
            f"probe_id override {probe_id!r} disagrees with the "
            f"observations' probe_id {obs_probe_id!r}")
    if _input_fingerprint(list(command), cwd_rel) != in_f:
        raise ValueError(
            "the command does not match the observations' input "
            "fingerprint — the reproducer is not the run's")
    return ProbeRef(probe_id=probe_id or obs_probe_id,
                    command=command, cwd_rel=cwd_rel,
                    input_fingerprint=in_f,
                    environment_fingerprint=env_f)


@dataclass(frozen=True)
class BehaviorSnapshot:
    """One version's persisted behavior: the result kind and the
    normalized observation (the comparison basis SA2 established).
    The raw surfaces stay in the observations' own store — the
    counterexample carries the STABLE digest, not the noise."""

    result_kind: str
    normalized: str

    def to_dict(self) -> dict:
        return {"result_kind": self.result_kind,
                "normalized": self.normalized}

    @classmethod
    def from_dict(cls, d: dict) -> "BehaviorSnapshot":
        if not isinstance(d, dict):
            raise ValueError(
                f"counterexample behavior snapshot must be a dict, "
                f"got {type(d).__name__}")
        return cls(
            result_kind=_require_str(d.get("result_kind", ""),
                                     "result_kind"),
            normalized=_require_str(d.get("normalized", ""),
                                    "normalized"),
        )


@dataclass(frozen=True)
class Counterexample:
    """One violated behavioral expectation as a repair-driving
    artifact: the witness (four behaviors), what it violates
    (obligation ids — the SA3 behavioral id first, the structural
    ids it extends after), where (involved entities — SA11's
    cluster construction input), how to reproduce it
    (minimal_input — SA7's shrink target), and the evidence lines
    (structured strings naming the authority level; never a
    numeric confidence)."""

    counterexample_id: str
    probe: ProbeRef
    minimal_input: dict = field(default_factory=dict)
    source_behavior: BehaviorSnapshot = BehaviorSnapshot("", "")
    replay_behavior: BehaviorSnapshot = BehaviorSnapshot("", "")
    target_behavior: BehaviorSnapshot = BehaviorSnapshot("", "")
    candidate_behavior: BehaviorSnapshot = BehaviorSnapshot("", "")
    violated_obligations: tuple = ()      # tuple[str, ...]
    involved_entities: tuple = ()         # tuple[str, ...]
    classification: BehaviorClass = BehaviorClass.UNKNOWN
    expected_relation: str = ""
    evidence: tuple = ()                  # tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "counterexample_id": self.counterexample_id,
            "probe": self.probe.to_dict(),
            "minimal_input": dict(self.minimal_input),
            "source_behavior": self.source_behavior.to_dict(),
            "replay_behavior": self.replay_behavior.to_dict(),
            "target_behavior": self.target_behavior.to_dict(),
            "candidate_behavior": self.candidate_behavior.to_dict(),
            "violated_obligations": list(self.violated_obligations),
            "involved_entities": list(self.involved_entities),
            "classification": self.classification.value,
            "expected_relation": self.expected_relation,
            "evidence": list(self.evidence),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Counterexample":
        if not isinstance(d, dict):
            raise ValueError(
                f"counterexample must be a dict, got "
                f"{type(d).__name__}")
        minimal = d.get("minimal_input", {})
        if not isinstance(minimal, dict):
            raise ValueError(
                "counterexample minimal_input must be a dict (the "
                f"structured input SA7 shrinks), got "
                f"{type(minimal).__name__}")
        raw_cls = d.get("classification", "")
        _require_str(raw_cls, "classification")
        try:
            classification = BehaviorClass(raw_cls)
        except ValueError:
            raise ValueError(
                f"counterexample classification {raw_cls!r} is not "
                f"a BehaviorClass value")
        # the store must not resurrect what the factory refuses to
        # build: UNKNOWN has no authority and INTERACTION is a
        # semantic residual — neither is ever a counterexample
        if classification in (BehaviorClass.UNKNOWN,
                              BehaviorClass.INTERACTION):
            raise ValueError(
                f"a counterexample cannot carry classification "
                f"{classification.value!r} — no violated, derivable "
                f"expectation exists for it")
        violated = _require_str_tuple(
            d.get("violated_obligations", []), "violated_obligations")
        if not violated:
            raise ValueError(
                "a counterexample with zero violated obligations "
                "contradicts the authority discipline — the factory "
                "only builds on a violated expectation")
        return cls(
            counterexample_id=_require_str(
                d.get("counterexample_id", ""), "counterexample_id"),
            probe=ProbeRef.from_dict(d.get("probe", {})),
            minimal_input=minimal,
            source_behavior=BehaviorSnapshot.from_dict(
                d.get("source_behavior", {})),
            replay_behavior=BehaviorSnapshot.from_dict(
                d.get("replay_behavior", {})),
            target_behavior=BehaviorSnapshot.from_dict(
                d.get("target_behavior", {})),
            candidate_behavior=BehaviorSnapshot.from_dict(
                d.get("candidate_behavior", {})),
            violated_obligations=violated,
            involved_entities=_require_str_tuple(
                d.get("involved_entities", []), "involved_entities"),
            classification=classification,
            expected_relation=_require_str(
                d.get("expected_relation", ""), "expected_relation"),
            evidence=_require_str_tuple(d.get("evidence", []),
                                        "evidence"),
        )

    def to_diagnostic(self) -> Diagnostic:
        """The projection onto the causal subsystem's IR, shaped so
        the existing attribution -> family -> cluster machinery
        could consume a behavioral failure EXACTLY as it consumes a
        compiler diagnostic — unchanged. UNWIRED: no production
        path calls this yet (the callers are tests). tool
        'semantic-probe' (honest: it is not pytest, and it is not
        rustc); ROLE_ROOT (a counterexample is a root repair
        objective); failure_class carries the class so downstream
        filters can tell a replay-only loss from a both-agree
        regression. A VIEW: the counterexample stays the source of
        truth."""
        entities = ", ".join(self.involved_entities)
        # RR26-05: the symbol is the first NON-EMPTY entity — an
        # involved_entities=("",) stuffed an empty symbol and the
        # diagnostic key read "D0:?:" (an unmatchable key). NOTE:
        # path stays None BY DOCTRINE (the RR20-71 freeze — file
        # association rides to_cluster(files=...), entities are
        # bare symbols, and cwd_rel is a DIRECTORY, not the
        # regressed file; the report's path=cwd_rel leg rejected).
        sym = next((e for e in self.involved_entities if e),
                   self.probe.probe_id)
        return Diagnostic(
            tool="semantic-probe",
            message=(f"behavior divergence on probe "
                     f"{self.probe.probe_id}: {self.expected_relation},"
                     f" candidate differs"
                     + (f" ({entities})" if entities else "")),
            code="M9",
            symbol=sym,
            severity="error",
            failure_class=f"behavior_divergence:"
                          f"{self.classification.value}",
            role=ROLE_ROOT,
        )

    def diagnostic_key(self, index: int) -> str:
        """The cluster/graph diagnostic key for this
        counterexample's projection, in attempt_cluster_repairs'
        stable convention (D{index}:{path or '?'}:{symbol[:40]}).
        UNWIRED: no production path calls this yet. ``index`` is
        the position the caller places the counterexample's
        Diagnostic at in the merged diagnostics list — the
        counterexample is the source of truth, the key is what
        the existing machinery WOULD match on."""
        if isinstance(index, bool) or not isinstance(index, int) \
                or index < 0:
            raise ValueError(
                f"the diagnostic index must be a non-negative "
                f"integer, got {index!r}")
        diag = self.to_diagnostic()
        return (f"D{index}:{diag.path or '?'}:"
                f"{(diag.symbol or '')[:40]}")

    def to_cluster(self, *, index: int, files: tuple = (),
                   edits: tuple = (), obligations=None,
                   residuals: tuple = (), context_chars: int = 0,
                   capped: bool = False):
        """SA11's cluster construction: the counterexample plus
        the changed function's material (the caller's files —
        the ReplayPlan operation's file, the correspondence's
        sites, the evolution's migrated call sites — each with
        its WHY and snippet) become the RepairCluster shaped for
        the P32-P40 machinery through attempt_cluster_repairs,
        exactly as a compiler diagnostic's cluster. UNWIRED: no
        production path calls this yet (the callers are tests).
        ``edits`` are the likely-causing CandidateEdits (the
        attribution's); ``obligations`` default to the
        counterexample's own violated set (they ride);
        ``residuals`` the semantic residuals beside them."""
        from capybase.repair_graph import ClusterFile, \
            RepairCluster
        cluster_files = []
        for f in files:
            if isinstance(f, ClusterFile):
                cluster_files.append(f)
                continue
            if not (isinstance(f, (tuple, list)) and len(f) == 3):
                raise ValueError(
                    "to_cluster files entries must be ClusterFile "
                    f"or (path, why, snippet) triples, got "
                    f"{type(f).__name__}: {f!r}")
            # RR26-05: a plain list triple is the same triple —
            # JSON round-trips hand the caller lists
            cluster_files.append(ClusterFile(f[0], f[1], f[2]))
        cluster_files = tuple(cluster_files)
        return RepairCluster(
            diagnostic=self.diagnostic_key(index),
            symbols=tuple(self.involved_entities),
            edits=tuple(edits),
            obligations=(tuple(self.violated_obligations)
                         if obligations is None
                         else tuple(obligations)),
            residuals=tuple(residuals),
            files=cluster_files,
            context_chars=context_chars,
            capped=capped)


def counterexample_id_for(probe: ProbeRef, classification:
                          BehaviorClass, expected: str,
                          candidate: str,
                          violated_obligations) -> str:
    """The content-derived identity: the probe's identity + the
    class + the divergent pair + the sorted obligation ids,
    hashed. The same witness always yields the same id (SA12's
    set dedups and re-runs on it); a different expectation or a
    different divergence yields a different one."""
    # RR26-05: cwd_rel rides the digest — identical test
    # subcommands in two monorepo packages (pkg/a/tests/run.sh,
    # pkg/b/tests/run.sh) produced COLLIDING ids and one
    # package's failure masked the other's in the dedup cache
    blob = "\x00".join((
        probe.probe_id, probe.cwd_rel,
        probe.input_fingerprint,
        classification.value, expected, candidate,
        *sorted(violated_obligations)))
    from capybase.carrier import carrier_key
    return "cx-" + hashlib.sha256(carrier_key(blob)).hexdigest()[:16]


def counterexample_from(classification: BehaviorClassification,
                        obligation,
                        *, probe: ProbeRef,
                        involved_entities=(),
                        minimal_input=None,
                        evidence=(),
                        counterexample_id: str = "",
                        ) -> "Counterexample | None":
    """The factory, mirroring behavioral_obligation_from's gate:
    a counterexample ONLY on observable evidence — a violated,
    derivable expectation. ``obligation`` None (satisfied /
    UNKNOWN / interaction) => None. A classification/obligation
    PAIR that does not belong together is a laundering attempt
    and raises (probe_id and class must agree)."""
    if obligation is None:
        return None
    if not isinstance(obligation, BehavioralObligation):
        raise ValueError(
            "counterexample_from requires a BehavioralObligation "
            f"(SA3's artifact), got {type(obligation).__name__}")
    if classification.probe_id != obligation.probe_id \
            or classification.classification is not \
            obligation.classification:
        raise ValueError(
            "the classification and the obligation do not belong "
            "to the same violation (probe_id/class mismatch — a "
            "mixed pair would launder one probe's witness under "
            "another's obligation)")
    # the witness itself must agree too (the probe's live catch):
    # two classifications of DIFFERENT candidate observations can
    # share probe_id and class — an obligation from the other run
    # would build an artifact whose id says one divergence while
    # its candidate snapshot shows another. RR42-18: RR15-29's
    # explicit-None law (applied to the same fields below) ported to
    # this first read — a witness whose "normalized" key EXISTS with a
    # null value made .get(..., {}) return None and None.get raise an
    # unnamed AttributeError instead of the named mismatch refusal.
    witness_candidate = ((classification.witness or {}).get(
        "normalized") or {}).get("candidate", "")
    if obligation.expected_behavior != classification.expected \
            or obligation.candidate_behavior != witness_candidate:
        raise ValueError(
            "the obligation's expected/candidate behaviors do not "
            "match the classification's witness — the pair comes "
            "from different observations of the probe")
    if classification.candidate_preserved is not False:
        return None       # belt: no violated expectation, no CX

    witness = classification.witness or {}
    # RR15-29: explicit-None-safe (a null witness entry is an
    # empty view, not a crash)
    kinds = witness.get("result_kinds") or {}
    norms = witness.get("normalized") or {}

    def snap(key: str) -> BehaviorSnapshot:
        return BehaviorSnapshot(
            result_kind=str(kinds.get(key, "")),
            normalized=str(norms.get(key, "")))

    violated = _require_str_tuple(
        (obligation.obligation_id,
         *(_require_str_tuple(obligation.source_obligations,
                             "source_obligations"))),
        "violated obligations")
    # no silent coercion of the producer's inputs (the review's
    # probe: a bare string iterates per character — involved_
    # entities="parse" built ('p','a','r','s','e'))
    entities = _require_str_tuple(involved_entities,
                                  "involved_entities")
    evidence_items = _require_str_tuple(evidence, "evidence")
    if minimal_input is None:
        # the pre-SA7 reproducer IS the probe's own command
        minimal_input = {"command": list(probe.command),
                         "cwd_rel": probe.cwd_rel}
    elif not isinstance(minimal_input, dict):
        raise ValueError(
            "minimal_input must be a dict (the structured input "
            f"SA7 shrinks), got {type(minimal_input).__name__}")
    default_evidence = (
        f"authority={_DIRECT_BEHAVIORAL_WITNESS} "
        f"class={classification.classification.value} "
        f"probe={probe.probe_id} "
        f"input_fingerprint={probe.input_fingerprint} "
        f"expected={obligation.expected_behavior} "
        f"candidate={obligation.candidate_behavior}",
    )
    return Counterexample(
        counterexample_id=counterexample_id
        or counterexample_id_for(
            probe, classification.classification,
            obligation.expected_behavior,
            obligation.candidate_behavior, violated),
        probe=probe,
        minimal_input=dict(minimal_input),
        source_behavior=snap("source"),
        replay_behavior=snap("replay"),
        target_behavior=snap("target"),
        candidate_behavior=snap("candidate"),
        violated_obligations=violated,
        involved_entities=entities,
        classification=classification.classification,
        expected_relation=obligation.expected_relation,
        evidence=evidence_items + default_evidence,
    )
