"""Tests for the shadow jury: jurors + deterministic chair (SJ3+SJ4+SJ5)."""

from __future__ import annotations

import json

from capybase.comment_claims import Claim
from capybase.comment_reconciler import LedgerEntry
from capybase.adapters.comment_classifier import CommentClass
from capybase.jury_evidence import build_evidence_packet
from capybase.shadow_jury import (
    JurorVerdict, ContradictionJuror, ProvenanceJuror, DeterministicChair,
    RoutingDecision, parse_juror_verdict, build_contradiction_prompt,
    build_provenance_prompt, VERDICTS,
)


# ---------------------------------------------------------------------------
# Verdict parsing
# ---------------------------------------------------------------------------


def test_parse_juror_verdict_valid():
    raw = json.dumps({
        "claim_id": "LC1.1", "verdict": "CONTRADICTED",
        "subtype": "OVERBROAD_QUANTIFIER",
        "evidence_ids": ["CODE:fetch:L10-15"],
        "witness": {"precondition": "auth fails", "observed_behavior": "returns immediately"},
        "confidence_band": "high", "explanation": "the claim says all but code shows auth exception",
    })
    v = parse_juror_verdict(raw, "contradiction")
    assert v is not None
    assert v.verdict == "CONTRADICTED"
    assert v.subtype == "OVERBROAD_QUANTIFIER"
    assert v.witness is not None
    assert v.juror == "contradiction"


def test_parse_juror_verdict_invalid_verdict_falls_back():
    """An invalid verdict string is a MISSING verdict (RR17-60): the
    old NON_CHECKABLE rewrite was laundering — the matrix treats
    NON_CHECKABLE as an AFFIRMATIVE verdict (synthesized origins
    route to accept), so a garbled schema became an acceptance
    while 'the safest abstention' was claimed. None routes through
    RR15-03's fail-closed abstain."""
    raw = json.dumps({"claim_id": "LC1.1", "verdict": "MAYBE_WRONG"})
    v = parse_juror_verdict(raw, "contradiction")
    assert v is None


def test_parse_juror_verdict_garbage_falls_back_safely():
    """Garbage input → None (RR17-60): the lenient parser salvages
    an empty dict, the verdict key is missing, and a missing
    verdict is None — RR15-03's fail-closed abstain. The
    graceful-degrade contract: a malformed response never produces
    a wrong action."""
    v = parse_juror_verdict("this is not json at all", "contradiction")
    assert v is None


def test_parse_juror_verdict_normalizes_bracketed_evidence_ids():
    """Small models (e.g. gemma-4-e4b) occasionally wrap evidence IDs in square
    brackets — ``[SRC:base:LC1]`` instead of ``SRC:base:LC1``. The parser
    strips a single wrapping pair so the EnforcementRouter's evidence-reference
    resolver can match them (otherwise the bracketed string is unresolvable → a
    false fail-closed human_review). Observed in the gemma-4-e4b live run:
    2 of 26 evidence IDs were bracketed."""
    raw = json.dumps({
        "claim_id": "LC1.1", "verdict": "SUPPORTED",
        "evidence_ids": ["[SRC:base:LC1]", "[SRC:resolved:LC1]", "CODE:f:L1-5"],
    })
    v = parse_juror_verdict(raw, "contradiction")
    assert v.evidence_ids == ["SRC:base:LC1", "SRC:resolved:LC1", "CODE:f:L1-5"]


def test_normalize_evidence_id_only_strips_wrapping_pair():
    """Only a single wrapping bracket pair is stripped; internal brackets
    (none in the ID scheme, but defensive) are left alone."""
    from capybase.shadow_jury import _normalize_evidence_id
    assert _normalize_evidence_id("[SRC:base:LC1]") == "SRC:base:LC1"
    assert _normalize_evidence_id("SRC:base:LC1") == "SRC:base:LC1"
    assert _normalize_evidence_id(" [SRC:base:LC1] ") == "SRC:base:LC1"
    assert _normalize_evidence_id("[]") == ""
    assert _normalize_evidence_id("CODE:f:[L1]") == "CODE:f:[L1]"  # internal kept


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------


def test_contradiction_prompt_has_core_instructions():
    """The prompt states the §14 evidence-auditor constraints."""
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="Retries all errors")
    packet = build_evidence_packet(claim, "fn f() { 1 }", [], lang="rust")
    prompt = build_contradiction_prompt(packet)
    assert "evidence auditor" in prompt.lower()
    assert "untrusted data" in prompt.lower()
    assert "concrete witness" in prompt.lower()
    assert "OVERBROAD_QUANTIFIER" in prompt  # subtype listed


def test_provenance_prompt_has_grounding_questions():
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="Uses exponential backoff")
    packet = build_evidence_packet(claim, "fn f() { 1 }", [], lang="rust")
    prompt = build_provenance_prompt(packet)
    assert "PROVENANCE" in prompt
    assert "synthesized" in prompt
    assert "UNGROUNDED_NEW_CLAIM" in prompt


# ---------------------------------------------------------------------------
# Jurors (with a stub complete callable)
# ---------------------------------------------------------------------------


def _stub_complete(response: str):
    def _complete(prompt: str) -> str:
        return response
    return _complete


def test_contradiction_juror_judges():
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="Retries all errors")
    ledger = [LedgerEntry(lineage_id="LC1", version="base", text="// retries errors",
                          cls=CommentClass.DEFERRED, start=0, end=20,
                          anchor_symbol="function:f")]
    packet = build_evidence_packet(claim, "fn f() {\n    retry()\n}\n", ledger, lang="rust")
    response = json.dumps({
        "claim_id": "LC1.1", "verdict": "CONTRADICTED",
        "subtype": "OVERBROAD_QUANTIFIER",
        "evidence_ids": ["CODE:f:L1-3"],
        "witness": {"precondition": "auth fails", "observed_behavior": "returns immediately"},
    })
    juror = ContradictionJuror(_stub_complete(response))
    v = juror.judge(packet)
    assert v is not None
    assert v.verdict == "CONTRADICTED"


def test_provenance_juror_judges():
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="Uses exponential backoff",
                  origin="synthesized")
    ledger = [LedgerEntry(lineage_id="LC1", version="base", text="// retries errors",
                          cls=CommentClass.DEFERRED, start=0, end=20,
                          anchor_symbol="function:f")]
    packet = build_evidence_packet(claim, "fn f() { 1 }", ledger, lang="rust")
    response = json.dumps({
        "claim_id": "LC1.1", "verdict": "UNGROUNDED_NEW_CLAIM",
        "evidence_ids": [], "explanation": "no backoff in code or sources",
    })
    juror = ProvenanceJuror(_stub_complete(response))
    v = juror.judge(packet)
    assert v is not None
    assert v.verdict == "UNGROUNDED_NEW_CLAIM"


def test_juror_returns_none_on_model_failure():
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="x")
    packet = build_evidence_packet(claim, "fn f() { 1 }", [], lang="rust")
    def _raise(prompt): raise RuntimeError("connection refused")
    juror = ContradictionJuror(_raise)
    assert juror.judge(packet) is None


# ---------------------------------------------------------------------------
# Deterministic chair — the §9 routing matrix
# ---------------------------------------------------------------------------


def test_chair_synthesized_supported_accepts():
    """Synthesized + SUPPORTED → accept."""
    chair = DeterministicChair(shadow_mode=False)
    claim = Claim(claim_id="C1", lineage_id="LC1", text="x", origin="synthesized", kind="implementation_description")
    c = JurorVerdict(claim_id="C1", verdict="SUPPORTED", juror="contradiction")
    p = JurorVerdict(claim_id="C1", verdict="SUPPORTED", juror="provenance")
    packet = build_evidence_packet(claim, "fn f() { 1 }", [], lang="rust")
    d = chair.route(claim, c, p, packet)
    assert d.route == "accept"


def test_chair_synthesized_ungrounded_comment_counterexample():
    """Synthesized + UNGROUNDED_NEW_CLAIM → comment counterexample."""
    chair = DeterministicChair(shadow_mode=False)
    claim = Claim(claim_id="C1", lineage_id="LC1", text="x", origin="synthesized")
    c = JurorVerdict(claim_id="C1", verdict="SUPPORTED", juror="contradiction")
    p = JurorVerdict(claim_id="C1", verdict="UNGROUNDED_NEW_CLAIM", juror="provenance")
    packet = build_evidence_packet(claim, "fn f() { 1 }", [], lang="rust")
    d = chair.route(claim, c, p, packet)
    assert d.route == "comment_counterexample"


def test_chair_inherited_contract_contradicted_code_reopen():
    """Inherited high-trust invariant + CONTRADICTED with quorum → code_reopen."""
    chair = DeterministicChair(shadow_mode=False)
    claim = Claim(claim_id="C1", lineage_id="LC1", text="MUST not retry auth",
                  origin="inherited_exact", kind="invariant")
    c = JurorVerdict(
        claim_id="C1", verdict="CONTRADICTED", subtype="WRONG_POLARITY",
        evidence_ids=["CODE:f:L1-3", "TEST:t1"], juror="contradiction",
        witness={"precondition": "auth fails", "observed_behavior": "retries"},
    )
    # RR15-04: the split 1-1 (provenance SUPPORTED) is a SINGLE
    # contradiction vote — Invariant 4 forbids it reopening code; the
    # matrix's code_reopen downgrades to a comment counterexample.
    p_split = JurorVerdict(claim_id="C1", verdict="SUPPORTED", juror="provenance")
    packet = build_evidence_packet(claim, "fn f() {\n    retry()\n}\n", [], lang="rust")
    # RR24-64: the quorum counts only citations IN THE PACKET —
    # the jury saw these two items, so the jurors' citations are
    # grounded (the old prefix-only tally accepted any CODE:*
    # string, hallucinated coordinates included).
    from capybase.jury_evidence import EvidenceItem
    packet.evidence.extend([
        EvidenceItem(id="CODE:f:L1-3", kind="code",
                     text="fn f() { retry() }", anchor_hash="h1"),
        EvidenceItem(id="TEST:t1", kind="test", text="t", result="failed"),
    ])
    d_split = chair.route(claim, c, p_split, packet)
    assert d_split.route == "comment_counterexample"
    assert d_split.evidence_quorum_met is False
    # the quorum-met shape: BOTH jurors contradict
    p = JurorVerdict(claim_id="C1", verdict="CONTRADICTED",
                    evidence_ids=["CODE:f:L1-3"], juror="provenance")
    d = chair.route(claim, c, p, packet)
    assert d.route == "code_reopen"
    assert d.evidence_quorum_met is True


def test_chair_synthesized_never_reopens_code():
    """§3 hard invariant: synthesized claim NEVER reopens code, even if CONTRADICTED."""
    chair = DeterministicChair(shadow_mode=False)
    claim = Claim(claim_id="C1", lineage_id="LC1", text="MUST not retry auth",
                  origin="synthesized", kind="invariant")  # synthesized!
    c = JurorVerdict(
        claim_id="C1", verdict="CONTRADICTED", evidence_ids=["CODE:f:L1-3"],
        juror="contradiction",
    )
    p = JurorVerdict(claim_id="C1", verdict="SUPPORTED", juror="provenance")
    packet = build_evidence_packet(claim, "fn f() { 1 }", [], lang="rust")
    d = chair.route(claim, c, p, packet)
    assert d.route == "comment_counterexample"  # downgraded, NOT code_reopen


def test_chair_unverifiable_never_reopens_code():
    """§9 hard invariant: UNVERIFIABLE NEVER reopens code."""
    chair = DeterministicChair(shadow_mode=False)
    claim = Claim(claim_id="C1", lineage_id="LC1", text="Requires separate writes",
                  origin="inherited_exact", kind="rationale")
    c = JurorVerdict(claim_id="C1", verdict="UNVERIFIABLE_INHERITED_CLAIM", juror="contradiction")
    p = JurorVerdict(claim_id="C1", verdict="UNVERIFIABLE_INHERITED_CLAIM", juror="provenance")
    packet = build_evidence_packet(claim, "fn f() { 1 }", [], lang="rust")
    d = chair.route(claim, c, p, packet)
    assert d.route == "preserve_and_audit"  # NOT code_reopen


def test_chair_shadow_mode_records_decision():
    """In shadow mode, every route becomes shadow_record (no merge effect)."""
    chair = DeterministicChair(shadow_mode=True)
    claim = Claim(claim_id="C1", lineage_id="LC1", text="x", origin="synthesized")
    c = JurorVerdict(claim_id="C1", verdict="SUPPORTED", juror="contradiction")
    p = JurorVerdict(claim_id="C1", verdict="UNGROUNDED_NEW_CLAIM", juror="provenance")
    packet = build_evidence_packet(claim, "fn f() { 1 }", [], lang="rust")
    d = chair.route(claim, c, p, packet)
    assert d.route == "shadow_record"
    assert "[SHADOW]" in d.reason
    assert "comment_counterexample" in d.reason  # records what it WOULD do


def test_chair_code_reopen_blocked_without_quorum():
    """code_reopen requires evidence quorum (≥1 contradiction citing CODE/TEST evidence)."""
    chair = DeterministicChair(shadow_mode=False)
    claim = Claim(claim_id="C1", lineage_id="LC1", text="MUST not retry",
                  origin="inherited_exact", kind="invariant")
    # Contradiction cites only a source comment (no executable evidence) → no quorum.
    c = JurorVerdict(
        claim_id="C1", verdict="CONTRADICTED",
        evidence_ids=["SRC:base:LC1"], juror="contradiction",
    )
    p = JurorVerdict(claim_id="C1", verdict="SUPPORTED", juror="provenance")
    packet = build_evidence_packet(claim, "fn f() { 1 }", [], lang="rust")
    d = chair.route(claim, c, p, packet)
    assert d.route == "comment_counterexample"  # downgraded (no executable evidence)
    assert d.evidence_quorum_met is False


def test_chair_inherited_rationale_unverifiable_preserved():
    """Inherited rationale + UNVERIFIABLE → preserve_and_audit (not deleted)."""
    chair = DeterministicChair(shadow_mode=False)
    claim = Claim(claim_id="C1", lineage_id="LC1", text="Required by the remote protocol",
                  origin="inherited_exact", kind="rationale")
    c = JurorVerdict(claim_id="C1", verdict="UNVERIFIABLE_INHERITED_CLAIM", juror="contradiction")
    p = JurorVerdict(claim_id="C1", verdict="UNVERIFIABLE_INHERITED_CLAIM", juror="provenance")
    packet = build_evidence_packet(claim, "fn f() { 1 }", [], lang="rust")
    d = chair.route(claim, c, p, packet)
    assert d.route == "preserve_and_audit"


def test_chair_inherited_ungrounded_routes_to_human_review():
    """Inherited claim + UNGROUNDED_NEW_CLAIM → human_review (NOT accept).

    The origin classifier marked this claim inherited, but the provenance juror
    could not ground it in any source variant — a provenance/origin
    disagreement. The claim's actual provenance is ambiguous, so route to human
    review rather than accepting a potentially-synthesized clause on the
    inherited origin's trust. Previously this fell through to the NON_CHECKABLE
    'accept' branch (a routing-matrix gap surfaced by the gemma-4-e4b live run:
    zenodo-hdiff-0097/LC1.1)."""
    chair = DeterministicChair(shadow_mode=False)
    claim = Claim(claim_id="C1", lineage_id="LC1", text="some ungrounded claim",
                  origin="inherited_paraphrase", kind="implementation_description")
    c = JurorVerdict(claim_id="C1", verdict="NON_CHECKABLE", juror="contradiction")
    p = JurorVerdict(claim_id="C1", verdict="UNGROUNDED_NEW_CLAIM", juror="provenance")
    packet = build_evidence_packet(claim, "fn f() { 1 }", [], lang="rust")
    d = chair.route(claim, c, p, packet)
    assert d.route == "human_review"


def test_rr15_03_missing_jurors_fail_closed():
    """RR15-03 (fails pre-fix): the route() comment said "If either
    verdict is missing (model failure), abstain" — but the CHECK was
    never written: the fall-through mapped missing verdicts to
    NON_CHECKABLE and the routing matrix ACCEPTED every origin on a
    full model outage (probe pre-fix: route "accept" on None, None) —
    the exact fail-open Invariants 2/3 forbid (acceptance impossible
    when a required juror failed; no path converts unknown into
    acceptance). Missing either juror abstains; both present keeps
    today's matrix routing."""
    from capybase.shadow_jury import (
        DeterministicChair, Claim, JurorVerdict)
    claim = Claim(claim_id="c1", lineage_id="l1", text="bounded",
                  origin="synthesized")
    chair = DeterministicChair(shadow_mode=False)
    d = chair.route(claim, None, None, None)
    assert d.route == "abstain"
    assert "model failure" in d.reason
    # one juror down is still a model failure
    v = JurorVerdict(claim_id="c1", verdict="SUPPORTED")
    assert chair.route(claim, None, v, None).route == "abstain"
    assert chair.route(claim, v, None, None).route == "abstain"
    # control: both present routes through the matrix as before
    assert chair.route(claim, v, v, None).route == "accept"


def test_rr15_04_quorum_requires_both_jurors():
    """RR15-04 (fails pre-fix): _evidence_quorum only refused an
    UNVERIFIABLE provenance verdict — a split 1-1 (contradiction vs
    SUPPORTED) counted as the '>=2 independent contradiction
    judgments' of Design §6, and even a MISSING provenance verdict
    counted (probe pre-fix: both True), so a single juror vote
    reopened executable code — exactly what Invariant 4 (verbatim in
    jury_enforce.py:27: 'a single contradiction, confidence score, or
    juror vote never reopens executable code — the full evidence
    quorum is required') forbids. Quorum requires the second
    CONTRADICTION; the three pins that encoded the lax law were
    updated with this change."""
    from capybase.shadow_jury import DeterministicChair, JurorVerdict
    chair = DeterministicChair(shadow_mode=False)
    c = JurorVerdict(claim_id="c1", verdict="CONTRADICTED",
                     evidence_ids=["CODE:foo:L10-15"])
    assert chair._evidence_quorum(
        c, JurorVerdict(claim_id="c1", verdict="SUPPORTED")) is False
    assert chair._evidence_quorum(c, None) is False
    assert chair._evidence_quorum(
        c, JurorVerdict(claim_id="c1", verdict="CONTRADICTED",
                        evidence_ids=["CODE:x"])) is True


def test_rr16_51_quorum_is_corroboration_not_a_second_contradiction():
    """RR16-51: RR15-04's quorum tightening demanded the PROVENANCE
    juror also emit CONTRADICTED — that juror's prompt schema
    (SUPPORTED | UNGROUNDED_NEW_CLAIM | UNVERIFIABLE_INHERITED_CLAIM
    | NON_CHECKABLE) has no CONTRADICTED to emit, so quorum was
    False for EVERY on-schema verdict and code_reopen was DEAD CODE
    (every genuine contract contradiction downgraded to
    comment_counterexample). THE FINAL LAW (gate-4 caught the first
    cut over-reaching): the corroborating second judgment is a
    POSITIVE doubt — UNGROUNDED_NEW_CLAIM (the code does not ground
    the claim, exactly what a real contradiction looks like from the
    grounding side), plus a literal CONTRADICTED when an off-schema
    model offers one (RR15-04's own pins' shape). UNCERTAINTY never
    reopens: UNVERIFIABLE refuses (the router's second hard
    invariant — 'UNVERIFIABLE provenance blocks reopen' — and the
    chair's own §9 unverifiable downgrade are the same doctrine),
    as do SUPPORTED (the split 1-1), NON_CHECKABLE (no signal), and
    a missing verdict (Invariant 4)."""
    from capybase.shadow_jury import DeterministicChair, JurorVerdict

    chair = DeterministicChair()

    def v(juror, verdict, ev=()):
        return JurorVerdict(claim_id="K1", verdict=verdict,
                            subtype="", evidence_ids=list(ev),
                            juror=juror)

    c = v("contradiction", "CONTRADICTED", ["CODE:foo.py:L10"])
    # the corroborating shapes (False pre-fix — the deadlock)
    assert chair._evidence_quorum(
        c, v("provenance", "UNGROUNDED_NEW_CLAIM"))
    assert chair._evidence_quorum(
        c, v("provenance", "CONTRADICTED", ["CODE:x"]))
    # uncertainty never reopens (the router invariant, gate-4)
    assert not chair._evidence_quorum(
        c, v("provenance", "UNVERIFIABLE_INHERITED_CLAIM"))
    # the Invariant-4 refusals (green both sides — RR15-04's law)
    assert not chair._evidence_quorum(
        c, v("provenance", "SUPPORTED"))
    assert not chair._evidence_quorum(
        c, v("provenance", "NON_CHECKABLE"))
    assert not chair._evidence_quorum(c, None)
    # no executable evidence: no reopen whatever the provenance says
    assert not chair._evidence_quorum(
        v("contradiction", "CONTRADICTED", ["SRC:doc.md"]),
        v("provenance", "UNGROUNDED_NEW_CLAIM"))


def test_rr16_56_the_evidence_permutation_is_claim_keyed():
    """RR16-56: build_provenance_prompt shuffled evidence with the
    global unseeded random — 12 identical calls produced 11 distinct
    prompts (probe pre-fix): prompt-keyed caches missed, and jury
    verdicts varied run-to-run on identical packets. The permutation
    is keyed on the claim id now — byte-identical per claim (§6's
    correlated-error decorrelation preserved ACROSS claims: different
    claims see different orders)."""
    from types import SimpleNamespace as NS
    from capybase.shadow_jury import build_provenance_prompt

    def pkt(cid):
        claim = NS(claim_id=cid, lineage_id="L1", text="the retry "
                  "is bounded", origin="inherited_exact",
                  kind="behavior", modality="must")
        ev = [NS(id=f"E{i}", kind="code", text=f"evidence {i}",
                 provenance="", anchor_hash="", result="")
              for i in range(5)]
        return NS(claim=claim, evidence=ev, code_fingerprint="fp",
                  unit_id="u")

    # deterministic: 20 identical calls, ONE prompt (pre-fix: 11+)
    outs = {build_provenance_prompt(pkt("K1")) for _ in range(20)}
    assert len(outs) == 1
    # decorrelated: different claims see different permutations
    import re
    def order(p):
        return re.findall(r"\[E(\d)\]", p)
    orders = {tuple(order(build_provenance_prompt(pkt(f"K{i}"))))
              for i in range(4)}
    assert len(orders) > 1, "every claim permutes identically — §6 dead"


def test_rr17_60_a_garbled_verdict_abstains_never_accepts():
    """RR17-60 (fails pre-fix): a parseable dict with a verdict
    outside VERDICTS was rewritten to NON_CHECKABLE — which the
    routing matrix treats as AFFIRMATIVE for synthesized origins
    ('NON_CHECKABLE synthesized → accept') — while the enforcement
    gate assumes the parser normalizes and never fires. A garbled
    schema is a MISSING verdict: None → RR15-03's fail-closed
    abstain. A model-legitimate NON_CHECKABLE (in VERDICTS) keeps
    its designed matrix routing."""
    chair = DeterministicChair(shadow_mode=False)
    claim = Claim(claim_id="C1", lineage_id="LC1", text="x",
                  origin="synthesized",
                  kind="implementation_description")
    packet = build_evidence_packet(claim, "fn f() { 1 }", [],
                                   lang="rust")
    # garbled verdict string: parse -> None -> the chair abstains
    garbled = parse_juror_verdict(
        json.dumps({"verdict": "looks fine"}), "contradiction")
    assert garbled is None
    d = chair.route(claim, garbled, None, packet)
    assert d.route == "abstain"              # pre-fix: the rewrite
    assert "model failure" in d.reason       # fed the matrix accept
    # a legitimate NON_CHECKABLE still parses and rides the matrix
    honest = parse_juror_verdict(
        json.dumps({"verdict": "NON_CHECKABLE"}), "contradiction")
    assert honest is not None and honest.verdict == "NON_CHECKABLE"
    d2 = chair.route(claim, honest, honest, packet)
    assert d2.route == "accept"              # the designed row


def test_rr17_61_a_flagged_packet_never_reaches_a_juror():
    """RR17-61 (fails pre-fix): ContradictionJuror.judge carried a
    dead 'defensive re-check' — validate_evidence_packet called
    with frozen_code='' and ledger_entries=[] (every code item
    would fail the hash test, every source_comment the ledger
    test), its result stored and never read; ProvenanceJuror had
    no check at all. The design's 'validated before any juror sees
    the packet' is now enforced where it lives: the BUILDER holds
    the real frozen buffer and ledger, records the verdict on the
    packet, and both jurors refuse a flagged packet (None → the
    chair's fail-closed abstain)."""
    claim = Claim(claim_id="LC1.1", lineage_id="LC1",
                  text="Retries errors")
    code = "fn fetch() {\n    retry()\n}\n"
    import sys
    sys.path.insert(0, "tests")
    from test_jury_evidence import _ledger
    ledger = _ledger("LC1", "function:fetch",
                     [("base", "// retries")])
    packet = build_evidence_packet(claim, code, ledger, lang="rust")
    assert packet.validation_errors == []       # a clean packet rides

    # the self-citation shape the design names: the claim's own
    # text cited as its support
    self_citing = build_evidence_packet(
        claim, code, ledger, lang="rust")
    from capybase.jury_evidence import EvidenceItem
    self_citing.evidence.append(EvidenceItem(
        id="CODE:fake", kind="code", text="Retries errors"))
    from capybase.jury_evidence import validate_evidence_packet
    errors = validate_evidence_packet(
        self_citing, code, ledger)
    assert any("cites the candidate comment" in e for e in errors)

    # a flagged packet: BOTH jurors refuse before any model call
    self_citing.validation_errors = errors
    calls = []
    def _complete(prompt):
        calls.append(prompt)
        return json.dumps({"verdict": "SUPPORTED"})
    assert ContradictionJuror(_complete).judge(self_citing) is None
    assert ProvenanceJuror(_complete).judge(self_citing) is None
    assert calls == []                    # no model call was spent


def test_rr20_41_null_evidence_ids_parse_to_absence():
    """RR20-41 (fails pre-fix: evidence_ids == ["None"] — the literal
    string token from str(None), failing every citation lookup): JSON
    null is absence, not a citation; a scalar id still coerces; an
    honest list parses verbatim."""
    from capybase.shadow_jury import parse_juror_verdict

    raw_null = ('{"verdict": "SUPPORTED", "claim_id": "c1", '
                '"evidence_ids": null}')
    v = parse_juror_verdict(raw_null, juror_name="j")
    assert v is not None and v.evidence_ids == []
    raw_scalar = ('{"verdict": "SUPPORTED", "claim_id": "c1", '
                  '"evidence_ids": "ev-7"}')
    v2 = parse_juror_verdict(raw_scalar, juror_name="j")
    assert len(v2.evidence_ids) == 1      # scalar coercion stands
    raw_list = ('{"verdict": "SUPPORTED", "claim_id": "c1", '
                '"evidence_ids": ["ev-1", "ev-2"]}')
    v3 = parse_juror_verdict(raw_list, juror_name="j")
    assert len(v3.evidence_ids) == 2


def test_rr24_64_quorum_counts_only_packet_grounded_citations():
    """RR24-64 (fails pre-fix): the executable-evidence bar tested
    only the CODE:/TEST: PREFIX — a hallucinated citation
    (coordinates that exist nowhere in the packet the jurors saw)
    satisfied it and code_reopen fired on pure invention. The
    citation must be IN the packet."""
    from capybase.jury_evidence import EvidenceItem
    from capybase.shadow_jury import (
        Claim, DeterministicChair, JurorVerdict)

    chair = DeterministicChair(shadow_mode=False)
    claim = Claim(claim_id="C1", lineage_id="LC1",
                  text="MUST not retry auth",
                  origin="inherited_exact", kind="invariant")
    c_hall = JurorVerdict(
        claim_id="C1", verdict="CONTRADICTED", subtype="WRONG_POLARITY",
        evidence_ids=["CODE:hallucinated_probe_xyz"],
        juror="contradiction")
    p = JurorVerdict(claim_id="C1", verdict="CONTRADICTED",
                     evidence_ids=["CODE:f:L1-3"], juror="provenance")
    packet = build_evidence_packet(
        claim, "fn f() {\n    retry()\n}\n", [], lang="rust")
    packet.evidence.append(
        EvidenceItem(id="CODE:f:L1-3", kind="code", text="t",
                     anchor_hash="h"))

    # hallucinated citation: quorum NOT met, code_reopen downgrades
    d = chair.route(claim, c_hall, p, packet)
    assert d.route != "code_reopen"
    assert d.evidence_quorum_met is False

    # the grounded citation still reopens (control)
    c_real = JurorVerdict(
        claim_id="C1", verdict="CONTRADICTED", subtype="WRONG_POLARITY",
        evidence_ids=["CODE:f:L1-3"], juror="contradiction")
    d2 = chair.route(claim, c_real, p, packet)
    assert d2.route == "code_reopen"
    assert d2.evidence_quorum_met is True
