"""REVIEW-REPORT-18 / Round 30 Phases 1-2 — the jury fail-closed
chain and data quality: the atomize warned-empty (01), the origin
classifier live (02), the reopen anchor (03), hash-less code
evidence (04), the truncation handshake (05), the claim_id echo
(06), origin-aware dispositions (07), call-site signatures (08),
the session binding (12), degraded decision records (16), the
complete floor (17), and the preflight comment (19)."""

from pathlib import Path
from types import SimpleNamespace as NS

REPO = Path(__file__).resolve().parent.parent


# ----------------------------------------------------------------- parser

def test_rr30_01_warned_empty_is_a_degradation():
    """RR30-01 (fails pre-fix): the atomizer parser's lenient []
    (garbage, truncation, text-less entries) skipped the claim in
    BOTH modes — no degraded outcome, no latch, no event."""
    from capybase.comment_claims import parse_atomized_claims_verbose
    c, w = parse_atomized_claims_verbose('{"claims": []}', "L1")
    assert c == [] and w == []          # clean zero-claim: legit skip
    c, w = parse_atomized_claims_verbose("garbage {{{", "L1")
    assert w                             # warned-empty: degradation
    c, w = parse_atomized_claims_verbose(
        '{"claims": [{"kind": "limit"}]}', "L1")
    assert w and "no text" in w[0]
    # wiring: the pipeline routes warned-empty through the
    # fail-closed leg (enforce degrades; shadow records the skip)
    src = (REPO / "src/capybase/jury_pipeline.py").read_text()
    assert "atomize unparseable" in src
    i = src.index("atomize unparseable")
    # RR38-52 (d3d27360) restructured the gate: the reason is computed
    # FIRST (the marker), then routed — so the gate's own calls FOLLOW
    # the marker. The old before-window now only reached the except
    # leg's call (a vacuous pass for this gate); the window is the
    # gate's own block, both modes.
    gate = src[i:i + 500]
    assert "_jury_enforce_degraded" in gate      # enforce degrades
    assert "jury_shadow_skipped" in gate         # shadow records


def test_a_clean_zero_claim_answer_is_journaled_in_both_modes(tmp_path):
    """The clean zero-claim answer is the legitimate skip (above), and
    the skip was silent: the raise arm and the warns arm each record a
    typed event, the clean arm recorded nothing, so a rewritten comment
    went unjuried without a trace."""
    from types import SimpleNamespace as NS

    from tests.test_scaffold_floor_m12 import _orch

    for mode in ("shadow", "enforce"):
        orch = _orch(tmp_path, f"rr30-zero-{mode}")
        orch.resolution_engine = NS(
            raw_complete=lambda prompt, **kw: '{"claims": []}')
        out = orch._run_jury(
            "m.py", NS(succeeded=True, buffer="int main(){return 0;}\n",
                       final_plan=NS(actions=[NS(
                           operation="rewrite", text="the code holds",
                           lineage_id="L1")])),
            [], "c", "int main(){return 0;}\n", "int main(){return 1;}\n",
            "int main(){return 2;}\n", mode=mode)
        assert out == []
        evs = [e.payload for e in orch.journal.read_events()
               if e.event_type == "jury_shadow_skipped"]
        assert [(p.get("lineage_id"), p.get("reason")) for p in evs] == [
            ("L1", "atomize: clean zero-claim answer")], mode


def test_rr30_02_origin_falls_back_to_the_classifier():
    """RR30-02 (fails pre-fix): the parse fallback was the constant
    origin_uncertain — classify_claim_origin was imported into the
    pipeline and never called; garbled-origin synthesized claims
    escaped the counterexample channel."""
    from capybase.comment_claims import parse_atomized_claims_verbose
    variants = ["The cache MUST be flushed before return."]
    raw = ('{"claims": [{"text": "The cache MUST be flushed before '
           'return.", "origin": "garbled!!"}]}')
    claims, _ = parse_atomized_claims_verbose(raw, "L1", variants)
    assert claims[0].origin == "inherited_exact"
    claims2, _ = parse_atomized_claims_verbose(raw, "L1", None)
    assert claims2[0].origin == "origin_uncertain"


def test_rr30_03_reopen_anchor_is_the_ledger_string():
    """RR30-03 (fails pre-fix): anchor_symbol carried the chair's
    witness DICT — ':'-in-dict is key membership (always False) and
    every jury-driven reopen re-resolved unit 0."""
    import inspect
    from capybase import jury_enforce as je
    body = inspect.getsource(je.EnforcementRouter._code_reopen)
    assert "anchor_symbol=_anchor" in body
    assert "ctx.ledger_entries" in body
    src = (REPO / "src/capybase/jury_pipeline.py").read_text()
    assert '"anchor_symbol": getattr(' in src
    i = src.index("reopen_requests = [{")
    assert "witness" not in src[i:i + 320]


def test_rr30_04_hashless_code_evidence_is_an_error():
    """RR30-04 (fails pre-fix): the frozen-buffer membership check
    was gated on the hash existing — a hash-less CODE item validated
    clean and could satisfy a code-reopen's evidence bar."""
    from capybase.jury_evidence import (EvidenceItem, EvidencePacket,
                                        validate_evidence_packet)
    from capybase.comment_claims import Claim
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="t",
                  origin="inherited_exact", kind="limitation",
                  modality="code")
    pkt = EvidencePacket(claim=claim, evidence=[
        EvidenceItem(id="CODE:LC1:L1-2", kind="code", text="x = 1",
                     anchor_hash="")])
    errs = validate_evidence_packet(pkt, "def f():\n    x = 1\n", [])
    assert any("no anchor_hash" in e for e in errs), errs


def test_rr30_05_the_truncation_handshake_exists():
    """RR30-05 (fails pre-fix): EnforcementContext.context_truncated
    had zero setters — the denylist's truncation item was dead and
    the flight record asserted full-context inspection."""
    from types import SimpleNamespace as NS
    from capybase.comment_claims import Claim
    from capybase.jury_evidence import build_evidence_packet
    body = "\n".join(f"    x{i} = {i}" for i in range(60))
    code = f"def big():\n{body}\n    return 1\n"
    claim = Claim(claim_id="LC1.1", lineage_id="LC1",
                  text="big must return 1", origin="inherited_exact",
                  kind="limitation", modality="code")
    ledger = [NS(lineage_id="LC1", version="base",
                 text="big must return 1", cls=None, start=0, end=10,
                 anchor_symbol="function:big", line=1,
                 changed_with_code=False, placement="leading",
                 referenced_identifiers=[])]
    pkt = build_evidence_packet(claim, code, ledger, lang="python")
    assert pkt.context_truncated is True
    pkt2 = build_evidence_packet(
        claim, "def s():\n    return 1\n", ledger, lang="python")
    assert pkt2.context_truncated is False
    # wiring: the pipeline threads it, accounted
    src = (REPO / "src/capybase/jury_pipeline.py").read_text()
    assert "packet.context_truncated" in src
    assert "truncation_accounted = True" in src


def test_rr30_06_foreign_claim_id_echo_abstains():
    """RR30-06 (fails pre-fix): the echoed claim_id was parsed and
    never compared — a cached verdict for LC2.2 bound to LC2.3."""
    from capybase.comment_claims import Claim
    from capybase.shadow_jury import DeterministicChair, JurorVerdict
    chair = DeterministicChair(shadow_mode=False)
    claim = Claim(claim_id="LC2.3", lineage_id="LC2", text="t",
                  origin="inherited_exact", kind="limitation",
                  modality="code")
    stale = JurorVerdict(claim_id="LC2.2", verdict="CONTRADICTED",
                         subtype="", evidence_ids=[], witness=None,
                         confidence_band="high", explanation="",
                         juror="contradiction")
    fine = JurorVerdict(claim_id="LC2.3", verdict="SUPPORTED",
                        subtype="", evidence_ids=[], witness=None,
                        confidence_band="high", explanation="",
                        juror="provenance")
    pkt = NS(validation_errors=[], context_truncated=False,
             evidence=[])
    dec = chair.route(claim, stale, fine, pkt)
    assert dec.route == "abstain", dec.route
    assert "foreign claim_id" in dec.reason
    # a matching echo (or none) routes normally
    dec2 = chair.route(claim, fine, fine, pkt)
    assert dec2.route != "abstain" or "foreign" not in dec2.reason


def test_rr30_07_synthesized_unverifiable_removes():
    """RR30-07 (fails pre-fix): UNVERIFIABLE_INHERITED_CLAIM restored
    SYNTHESIZED claims — the CEGIS loop was ordered to preserve the
    updater's invention verbatim."""
    from capybase.jury_enforce import _disposition_for
    assert _disposition_for(
        "synthesized", "UNVERIFIABLE_INHERITED_CLAIM") == "remove"
    assert _disposition_for(
        "origin_uncertain", "UNVERIFIABLE_INHERITED_CLAIM") == "remove"
    assert _disposition_for(
        "inherited_paraphrase",
        "UNVERIFIABLE_INHERITED_CLAIM") == "restore"


def test_rr30_08_python_call_sites_are_not_signatures():
    """RR30-08 (fails pre-fix): the brace-language `name (` fallback
    matched call sites above the definition — the SIG evidence
    became a call line and the CODE window anchored the caller."""
    from capybase.jury_evidence import _extract_signature
    code = ("result = fetch(url)\n"
            "\n"
            "def fetch(url):\n"
            "    return url\n")
    sig = _extract_signature(code, "function:fetch", "python")
    assert sig == "def fetch(url):", sig
    # brace languages keep the fallback (C/C++/Java need it). MOVED
    # LAW (RR41-12): a buffer whose only matches are a declaration and
    # a call holds NO definition — the declaration must not anchor
    # (the wrong-region evidence this round's resolver refuses); the
    # old leg asserted the declaration text itself as SIG
    ccode = "int compute(int a);\nint x = compute(a);\n"
    csig = _extract_signature(ccode, "function:compute", "c")
    assert csig == "", csig
    # the definition-shaped match still resolves through name+paren
    dcode = "int compute(int a) {\n    return a;\n}\n"
    assert _extract_signature(
        dcode, "function:compute", "c") == "int compute(int a) {"


def test_rr30_12_16_17_19_pipeline_laws():
    src = (REPO / "src/capybase/jury_pipeline.py").read_text()
    # 12: the real session binding (no getattr mask)
    assert 'getattr(self.journal, "session_id", "")' not in src
    assert "self.journal.paths.session_id" in src
    # 16: degraded outcomes persist a decision record
    assert '"degraded": True' in src
    i16 = src.index("RR30-16")
    assert "jury_enforce_decision" in src[i16:i16 + 900]
    # 17: the complete floor — the budget comes through window_ask (the
    # 2048 floor or the configured maximum, capped by what the window
    # leaves, with the pre-flight the other seats take); the spelling
    # that passed the maximum uncapped is gone
    i17 = src.index("RR30-17")
    seat17 = src[i17:i17 + 1100]
    assert '_ask = window_ask(self, prompt, seat="jury"' in seat17
    assert "max_tokens=_ask" in seat17
    assert "preflight=False" not in src
    assert "max_tokens=max(" not in src
    # 19: the bridge comment states the config twin is live
    vsrc = (REPO / "src/capybase/verification.py").read_text()
    assert "the config twin is the LIVE flag" in vsrc
