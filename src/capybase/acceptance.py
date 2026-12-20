"""The acceptance policy — Conflict → Candidate[] → Evidence[] → Decision.

Candidate-ref design P3 (remainder). The resolver PRODUCES candidates and
evidence; this module is the sole decider of what acceptance means:

    AUTO_APPLY          — tier A: deterministic resolution, or model-assisted
                          with complete required oracles, no new diagnostics,
                          obligations satisfied.
    PROPOSE_FOR_REVIEW  — tier B: model-assisted with strong independent
                          behavioral evidence, OR any required oracle UNKNOWN
                          (a check that could not run never improves trust).
    STOP                — tier C: verifier disagreement on an accepted
                          candidate (e.g. the model asserted
                          suspected_validator_error while passing), or a
                          high-risk operation class.

The core rules:
- **Unknown is not pass.** An oracle that could not run (missing toolchain,
  undecidable location) degrades the tier — never silently improves it.
- **The resolver never decides safety.** Model self-reports
  (self_reported_confidence, suspected_validator_error) are EVIDENCE here,
  never the deciding input; a suspicion on an accepted candidate is
  verifier-disagreement evidence that lowers the tier.
"""

from __future__ import annotations

import math
import re

#: a duration spelling that parses (int/float digits, optional sign
#: and decimal) — the numeric-string tolerance RR27-07's review added
from capybase import numeric

_NUMERIC_DURATION_RE = re.compile(r"^[-+]?\d+(\.\d+)?$")

from dataclasses import dataclass, field

#: The decision vocabulary (the design's PolicyDecision).
AUTO_APPLY = "AUTO_APPLY"
PROPOSE_FOR_REVIEW = "PROPOSE_FOR_REVIEW"
STOP = "STOP"

#: The tier-to-decision pair table — THE one spelling. The fabric's
#: tier re-derivation and the series promotion gate import it instead
#: of re-spelling their own dict beside this vocabulary.
TIER_DECISIONS = {"A": AUTO_APPLY, "B": PROPOSE_FOR_REVIEW, "C": STOP}


def _safety_class(outcome) -> "SafetyClass | None":
    """The mechanism's D-class (reuse-design stage 1): reproducibility is
    not correctness. SBCR is a reproducible SEARCH (D3-heuristic); exact
    reuse is true algebra (D0). Tier A's "deterministic" was conflating
    them."""
    from capybase.langs import safety_class_for
    cand = getattr(outcome, "accepted", None)
    return safety_class_for(getattr(cand, "provenance", None))


@dataclass
class UnitEvidence:
    """One accepted unit's evidence, derived from the validation result.

    A read-layer over the existing ``ValidationCheckResult`` features and
    the candidate's provenance — validators are not rewritten; their
    recorded evidence is CONSULTED here (single decision point).
    """

    unit_id: str
    deterministic: bool          # provenance starts with "deterministic"
    syntax_unknown: bool         # features["syntax_outcome"] == "unknown"
    syntax_failed: bool          # features["syntax_passed"] is False
    markers_remaining: bool      # markers_remaining OR whole_file_markers_remaining
    markers_missing: bool        # RR28-14: no marker oracle ever ran (s27-71)
    verifier_disagreement: bool  # accepted while suspected_validator_error
    obligations_dropped: bool    # warnings survived on the accepted unit
    safety: str | None = None    # D-class ("exact"/"structural"/"policy"/"heuristic")


@dataclass
class PolicyDecision:
    tier: str                    # "A" | "B" | "C"
    decision: str                # AUTO_APPLY | PROPOSE_FOR_REVIEW | STOP
    reasons: list[str] = field(default_factory=list)


def _name_units(ids: "list[str]") -> str:
    """RR38-69: the house display law's compliant spelling — name at
    most four and COUNT the remainder (obligations.py's own form).
    The old bare [:4] silently under-named the permanent STOP audit
    record's own population."""
    shown = ", ".join(ids[:4])
    if len(ids) > 4:
        shown += f" …and {len(ids) - 4} more"
    return shown


def _int_feature(feats: dict, key: str) -> int:
    """An int feature read by evidence, never a crash on a wrong-typed
    value (the tolerant-evidence doctrine; a string or None reads 0)."""
    val = feats.get(key, 0)
    if isinstance(val, bool) or not isinstance(val, int):
        return 0
    return val


def _unit_id(outcome) -> str:
    """The outcome's unit id: the unit object's own id when it rides
    one, else the flat ``unit_id`` attribute, else ``"?"``."""
    return str(getattr(outcome, "unit", None)
               and outcome.unit.unit_id
               or getattr(outcome, "unit_id", "") or "?")


def _unit_evidence(outcome) -> UnitEvidence:
    """Derive one unit's evidence from a resolution-outcome object."""
    val = getattr(outcome, "validation", None)
    feats = (getattr(val, "features", None) or {}) if val is not None else {}
    cand = getattr(outcome, "accepted", None)
    prov = str(getattr(cand, "provenance", "") or "")
    warnings = list(getattr(val, "warnings", None) or []) if val is not None else []
    _sc = _safety_class(outcome)
    # s27-71: MISSING evidence is not complete evidence — the mirror of
    # "unknown is not pass". An accepted unit whose validation is None
    # (reconciliation-appended whole-file outcomes, R3 accepts) or whose
    # features carry no syntax record at all (fast-verify accepts) used to
    # read as "not unknown, not failed" and could stamp Tier A "complete
    # oracles" on units no oracle ever saw — the inverse of the s27-67d
    # V1 defect (inflated trust instead of a false STOP).
    syntax_missing = (
        val is None
        or ("syntax_passed" not in feats
            and not feats.get("syntax_checked")
            and feats.get("syntax_outcome") != "fail"))
    return UnitEvidence(
        unit_id=_unit_id(outcome),
        # Non-model = a D-class exists (exact reuse has no "deterministic"
        # prefix but is the purest D0 — the class, not the string, decides).
        deterministic=_sc is not None,
        safety=_sc.value if _sc is not None else None,
        syntax_unknown=(feats.get("syntax_outcome") == "unknown"
                        or syntax_missing),
        syntax_failed=feats.get("syntax_passed") is False,
        # RR28-14: the s27-71 mirror extended to the marker oracle —
        # absence is NOT clean (a features dict that never saw a marker
        # check reads missing, not pass), and the whole-file leak key
        # (verification writes whole_file_markers_remaining when no
        # sibling blocks remain) reaches the same STOP channel.
        markers_missing=not ("markers_remaining" in feats
                             or "whole_file_markers_remaining" in feats),
        markers_remaining=bool(
            feats.get("markers_remaining")
            or feats.get("whole_file_markers_remaining")),
        verifier_disagreement=bool(
            getattr(cand, "suspected_validator_error", False)),
        obligations_dropped=(
            # RR37-55 (RF-756): producer identity and the features spine,
            # never message prose — the future-obligation family's drop
            # message ("resolution drops symbol(s) a later commit needs")
            # carries no "obligation" token, so a deterministic unit that
            # DELETED a symbol a later commit needs stamped Tier A /
            # AUTO_APPLY with the warning sitting unread in the same
            # validation object; the substring matched exactly the wrong
            # family half. The gauntlet appends only FAILED checks, so a
            # warning FROM these validators is a drop.
            bool(feats.get("dropped_obligation"))
            or _int_feature(feats, "future_obligation_dropped_count") > 0
            or any(getattr(w, "validator", "") in
                   ("obligation", "future_obligation") for w in warnings)),
    )


#: The public name for the per-unit evidence read (EF-H's adapter
#: imports it; the underscore form stays for acceptance-internal
#: call sites — one formula, two spellings, no copy).
unit_evidence = _unit_evidence


def decide(
    outcomes, tests_passed: bool | None,
    class_prior: dict | None = None,
    tests_timed_out: bool = False,
) -> PolicyDecision:
    """The tier-table policy over a step's accepted units.

    ``outcomes`` are the per-unit resolution outcomes (objects with
    ``.validation`` features and an ``.accepted`` candidate);
    ``tests_passed`` is the step-level test gate's verdict (None when no
    test command is configured, or when the gate did not finish — then
    ``tests_timed_out`` is set, and the gate is an oracle that could not
    run: it degrades the tier and never improves it).
    """
    evidence = [_unit_evidence(o) for o in outcomes
                if getattr(o, "accepted", None) is not None
                and not getattr(o, "superseded", False)]
    # RR19-74, s27-72's own concern: an EMPTY evidence
    # list used to fall through to the model-assisted else-branch and
    # render the phantom reason 'model-assisted unit(s): ; ...' — the
    # audit asserting model-assisted resolution occurred when no unit
    # was ever accepted. The honest early return names the actual
    # state.
    if not evidence:
        return PolicyDecision(
            "B", PROPOSE_FOR_REVIEW,
            ["no accepted candidate units to evaluate"])
    reasons: list[str] = []

    # Tier C first: verifier disagreement on an ACCEPTED candidate is a
    # stop-and-review signal regardless of everything else.
    disagreement = [e.unit_id for e in evidence if e.verifier_disagreement]
    if disagreement:
        return PolicyDecision(
            "C", STOP,
            [f"verifier disagreement on accepted unit(s): "
             f"{_name_units(disagreement)} (suspected_validator_error "
             f"while accepted)"])

    # Hard evidence of defects on accepted units is a stop (defense in
    # depth — the accept path should not have passed these).
    broken = [e.unit_id for e in evidence
              if e.syntax_failed or e.markers_remaining]
    if broken:
        return PolicyDecision(
            "C", STOP,
            ["defects on accepted unit(s) — syntax/markers: "
             f"{_name_units(broken)}"])
    # RR33-03: obligations dropped on an ACCEPTED unit is a defect
    # face, not a tier-A demotion — the fabric adapter has observed
    # it PROOF-CONTRADICT since RR24-23 while this policy held the
    # step at B: two contradictory decision events in one journal
    # (acceptance_trust B/PROPOSE beside the EF8 trace's C/STOP) and
    # a permanent shadow agrees: False. One verdict per evidence
    # kind, both sides — the `broken` axiom: defects on accepted
    # units are a stop.
    dropped = [e.unit_id for e in evidence if e.obligations_dropped]
    if dropped:
        return PolicyDecision(
            "C", STOP,
            [f"required obligation(s) dropped on accepted unit(s): "
             f"{_name_units(dropped)}"])

    # RR27-07: the step-level test gate's EXPLICIT failure is hard
    # evidence of the same class — a D0/D1 resolution that breaks the
    # independent test suite auto-applied as Tier A (probe pre-fix:
    # tier A/AUTO_APPLY under tests_passed=False), and a model-assisted
    # one merely read 'no test-gate evidence (tests_passed=False)' and
    # proposed review — a FALSE absency: False is evidence, None is
    # absence. The module's own axiom decides: defects on accepted
    # units are a stop.
    if tests_passed is False:
        return PolicyDecision(
            "C", STOP,
            ["test gate explicitly failed — the candidate breaks the "
             "independent behavioral verification"])
    if tests_timed_out:
        # The gate was killed at its budget. Nothing failed and nothing was
        # shown to work: an oracle that could not run, which degrades to a
        # proposal and never reads as a pass or as a broken candidate.
        reasons = ["test gate did not finish (timed out) — the step has "
                   "no test evidence"]
        unknown = [e.unit_id for e in evidence if e.syntax_unknown]
        if unknown:
            reasons.append(
                f"unknown oracle(s) — compile evidence missing for: "
                f"{_name_units(unknown)}")
        return PolicyDecision("B", PROPOSE_FOR_REVIEW, reasons)

    # UNKNOWN is not pass: any required oracle that could not run
    # degrades to B.
    unknown = [e.unit_id for e in evidence if e.syntax_unknown]
    if unknown:
        reasons.append(
            f"unknown oracle(s) — compile evidence missing for: "
            f"{_name_units(unknown)}")
        return PolicyDecision("B", PROPOSE_FOR_REVIEW, reasons)

    # RR28-14: the s27-71 mirror for the MARKER oracle — a unit whose
    # features never saw a marker check degrades to B (missing evidence
    # is not complete evidence), never AUTO_APPLY.
    m_missing = [e.unit_id for e in evidence if e.markers_missing]
    if m_missing:
        reasons.append(
            f"marker oracle missing — no marker check ran for: "
            f"{_name_units(m_missing)}")
        return PolicyDecision("B", PROPOSE_FOR_REVIEW, reasons)

    # Tier A: D0/D1-class resolutions with complete oracles. "Deterministic"
    # alone is NOT enough — a reproducible heuristic (SBCR, compiler fixits)
    # is D3 and needs the evidence tiers; a policy choice (D2) is
    # configurable, not exact. (Reuse-design stage 1.) A dropped
    # obligation never reaches this test: the STOP above returned for it.
    classes = [e.safety for e in evidence]
    if evidence and all(
            e.deterministic and e.safety in ("exact", "structural")
            for e in evidence):
        return PolicyDecision("A", AUTO_APPLY, [
            f"D0/D1 deterministic resolution(s): {len(evidence)} unit(s) "
            f"({', '.join(sorted({c or '?' for c in classes}))})"])

    # Model-assisted: the strength of the independent behavioral evidence
    # decides. Tests passing = strong independent evidence (tier B
    # candidate-branch per the design); tests absent = weaker still.
    model_assisted = [e.unit_id for e in evidence if not e.deterministic]
    # s27-72 (sixth pass): an all-D2/D3 deterministic step is NOT
    # "model-assisted" — the old reason rendered an empty unit list and
    # lied about the mechanism class.
    det_classes = sorted({e.safety for e in evidence if e.deterministic})
    # Calibrated confidence (design P3's final piece): the class prior
    # from observed historical outcomes ANNOTATES the review decision —
    # it never flips a tier (evidence decides; a prior alone promoting
    # would be the resolver-decides-safety mistake in statistical dress).
    from capybase.calibration_priors import prior_reason
    _prior = prior_reason(class_prior)
    if not model_assisted and det_classes:
        base = (f"deterministic D2/D3 unit(s) ({', '.join(det_classes)}) "
                f"need evidence tiers — "
                + ("test gate passed" if tests_passed is True
                   else f"no test-gate evidence (tests_passed={tests_passed!r})"))
    else:
        base = (
            f"model-assisted unit(s): {_name_units(model_assisted)}; "
            f"test gate passed (strong independent behavioral evidence)"
            if tests_passed is True else
            f"model-assisted unit(s): {_name_units(model_assisted)}; "
            f"no test-gate evidence (tests_passed={tests_passed!r})")
    reasons = [base] + ([_prior] if _prior else [])
    return PolicyDecision("B", PROPOSE_FOR_REVIEW, reasons)


@dataclass
class OracleEvidence:
    """One oracle's full evidence record (the design's Evidence envelope).

    The deepening beyond the tier inputs (s27-extend-42): scope, the
    tool that produced the verdict, and how long it took — so an
    acceptance is attributable and reproducible, not just graded.
    """

    oracle: str            # e.g. "ccs_syntax" / "syntax"
    outcome: str           # pass | fail | unknown
    scope: str             # unit | file (from syntax_scope)
    tool: str              # the tool's --version line (fingerprint)
    duration_ms: int       # how long the oracle ran

    def as_dict(self) -> dict:
        return {
            "oracle": self.oracle, "outcome": self.outcome,
            "scope": self.scope, "tool": self.tool,
            "duration_ms": self.duration_ms,
        }


def _syntax_duration_ms(v) -> int:
    """RR38-70 (RF-768) / RR40-40: the syntax oracle's duration intake.
    Numeric strings coerce ('12' and '12.9' both read — the review
    nit's law); FINITE floats TRUNCATE (a 4.2ms measurement reads 4ms,
    RR38-70's pinned law — positive_int's exact-integer wall belongs
    to the CONTEXT-WINDOW reader, not this seat); bools, negatives,
    and non-finite values wall inside numeric.positive_int."""
    if isinstance(v, str):
        if _NUMERIC_DURATION_RE.match(v.strip()):
            v = float(v)
        else:
            return 0
    if isinstance(v, float):
        if not math.isfinite(v):
            return 0
        v = int(v)
    return numeric.positive_int(v) or 0


def evidence_envelope(outcome) -> list[OracleEvidence]:
    """The full oracle-evidence list for one resolution outcome.

    Reads what the validators recorded (the RAN checks carry
    syntax_tool / syntax_duration_ms / syntax_scope; the unknown paths
    carry syntax_outcome) — a read-layer, not a validator rewrite.
    The envelope carries ONLY the syntax/compile oracle row — marker
    and brace checks never append (their verdicts ride the features;
    the fabric adapter reads them there).
    """
    val = getattr(outcome, "validation", None)
    if val is None:
        return []
    feats = getattr(val, "features", None) or {}
    ev: list[OracleEvidence] = []
    # The syntax/compile oracle (the strongest deterministic evidence).
    if feats.get("syntax_outcome") == "unknown":
        ev.append(OracleEvidence(
            oracle="syntax", outcome="unknown",
            scope=str(feats.get("syntax_scope") or "unit"),
            tool="", duration_ms=0))
    elif "syntax_passed" in feats or feats.get("syntax_checked"):
        ev.append(OracleEvidence(
            oracle="syntax",
            outcome="pass" if feats.get("syntax_passed") is True
            else ("fail" if feats.get("syntax_passed") is False
                  else "unknown"),
            scope=str(feats.get("syntax_scope") or "unit"),
            tool=str(feats.get("syntax_tool") or ""),
            # RR27-07 (non-finite = no measurement), RR38-70 (typed
            # intake; finite floats truncate), RR40-40 (the wall's
            # exact-integer law vs this seat's truncation law) — one
            # helper, laws documented at its def
            duration_ms=_syntax_duration_ms(
                feats.get("syntax_duration_ms") or 0)))
    return ev
