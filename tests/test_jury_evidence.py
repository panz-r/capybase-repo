"""Tests for the evidence packet builder + validator (Part SJ2, design §7)."""

from __future__ import annotations

from capybase.comment_claims import Claim
from capybase.comment_reconciler import LedgerEntry
from capybase.adapters.comment_classifier import CommentClass
from capybase.jury_evidence import (
    EvidencePacket, EvidenceItem,
    build_evidence_packet, validate_evidence_packet, packet_to_dict,
)


def _ledger(lineage_id, anchor, versions_and_texts):
    """Build a minimal ledger for testing."""
    out = []
    for version, text in versions_and_texts:
        out.append(LedgerEntry(
            lineage_id=lineage_id, version=version, text=text,
            cls=CommentClass.DEFERRED, start=0, end=len(text),
            anchor_symbol=anchor,
        ))
    return out


# ---------------------------------------------------------------------------
# Packet builder
# ---------------------------------------------------------------------------


def test_build_evidence_packet_includes_signature():
    """The packet includes the enclosing function's signature."""
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="Retries errors",
                  origin="inherited_paraphrase", kind="error_behavior")
    code = "fn fetch(url: &str) -> Response {\n    do_fetch(url)\n}\n"
    ledger = _ledger("LC1", "function:fetch", [("base", "// retries"), ("current", "// retries v2")])
    packet = build_evidence_packet(claim, code, ledger, lang="rust")
    sigs = [e for e in packet.evidence if e.kind == "signature"]
    assert len(sigs) == 1
    assert "fetch" in sigs[0].text


def test_build_evidence_packet_includes_code_blocks_with_hashes():
    """Code evidence has anchor_hashes that validate against the frozen buffer."""
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="Retries errors")
    code = "fn fetch() {\n    let x = 1;\n    let y = 2;\n    x + y\n}\n"
    ledger = _ledger("LC1", "function:fetch", [("base", "// base comment")])
    packet = build_evidence_packet(claim, code, ledger, lang="rust")
    code_evs = [e for e in packet.evidence if e.kind == "code"]
    assert len(code_evs) >= 1
    assert all(e.anchor_hash for e in code_evs)  # all have hashes


def test_build_evidence_packet_includes_source_comments():
    """Source-comment evidence carries the provenance variants."""
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="Retries errors")
    code = "fn fetch() { 1 }\n"
    ledger = _ledger("LC1", "function:fetch",
                     [("base", "// base"), ("current", "// cur"), ("replayed", "// rep")])
    packet = build_evidence_packet(claim, code, ledger, lang="rust")
    src_evs = [e for e in packet.evidence if e.kind == "source_comment"]
    assert len(src_evs) == 3  # base + current + replayed
    versions = {e.provenance for e in src_evs}
    assert versions == {"base", "current", "replayed"}


def test_build_evidence_packet_includes_tests_when_supplied():
    """Test evidence is included when test_results is supplied."""
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="Returns 42")
    code = "fn answer() { 42 }\n"
    ledger = _ledger("LC1", "function:answer", [("base", "// returns 42")])
    packet = build_evidence_packet(
        claim, code, ledger, lang="rust",
        test_results=[{"name": "test_answer", "result": "passed"}],
    )
    test_evs = [e for e in packet.evidence if e.kind == "test"]
    assert len(test_evs) == 1
    assert test_evs[0].result == "passed"


def test_build_evidence_packet_dedupes_duplicate_versions():
    """When a lineage has two ledger entries with the SAME version (e.g. the
    same comment text appears twice in the resolved buffer, both classified
    'resolved'), the packet must NOT emit two evidence items with the same ID.

    The evidence ID scheme is SRC:<version>:<lineage>, so a duplicate version
    would produce a duplicate ID — which validate_evidence_packet flags as
    invalid → a false fail-closed human_review. build_evidence_packet dedupes
    by version (keeping the first). Surfaced by the gemma-4-e4b live run:
    zenodo-hdiff-0093/LC1.2 and zenodo-hdiff-0097/LC1.1."""
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="Retries errors")
    code = "fn fetch() { 1 }\n"
    # Two 'resolved' entries for the same lineage (duplicate version).
    ledger = _ledger("LC1", "function:fetch", [
        ("resolved", "// first resolved"),
        ("resolved", "// second resolved"),  # duplicate version
        ("base", "// base"),
    ])
    packet = build_evidence_packet(claim, code, ledger, lang="rust")
    src_evs = [e for e in packet.evidence if e.kind == "source_comment"]
    ids = [e.id for e in src_evs]
    # No duplicate IDs.
    assert len(ids) == len(set(ids)), f"duplicate evidence IDs: {ids}"
    # Only one 'resolved' (the first), plus base.
    assert "SRC:resolved:LC1" in ids
    assert "SRC:base:LC1" in ids
    assert ids.count("SRC:resolved:LC1") == 1


# ---------------------------------------------------------------------------
# Packet validator
# ---------------------------------------------------------------------------


def test_validate_evidence_packet_clean():
    """A well-formed packet with valid hashes → no errors."""
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="Retries errors")
    code = "fn fetch() {\n    retry()\n}\n"
    ledger = _ledger("LC1", "function:fetch", [("base", "// retries")])
    packet = build_evidence_packet(claim, code, ledger, lang="rust")
    errors = validate_evidence_packet(packet, code, ledger)
    assert errors == [], f"expected no errors, got: {errors}"


def test_validate_evidence_packet_detects_bad_code_hash():
    """A code evidence with a hash not in the frozen buffer → error."""
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="Retries errors")
    code = "fn fetch() {\n    retry()\n}\n"
    ledger = _ledger("LC1", "function:fetch", [("base", "// retries")])
    packet = build_evidence_packet(claim, code, ledger, lang="rust")
    # Tamper with a code evidence's hash.
    for ev in packet.evidence:
        if ev.kind == "code":
            ev.anchor_hash = "deadbeefdeadbeef"
            break
    errors = validate_evidence_packet(packet, code, ledger)
    assert any("not found in frozen buffer" in e for e in errors)


def test_validate_evidence_packet_detects_bad_provenance():
    """A source_comment with a version not in the ledger → error."""
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="Retries errors")
    code = "fn fetch() { 1 }\n"
    ledger = _ledger("LC1", "function:fetch", [("base", "// retries")])
    packet = build_evidence_packet(claim, code, ledger, lang="rust")
    # Inject a source_comment with a fake version.
    packet.evidence.append(EvidenceItem(
        id="SRC:fake_version:LC1", kind="source_comment",
        text="// fake", provenance="fake_version",
    ))
    errors = validate_evidence_packet(packet, code, ledger)
    assert any("not in ledger" in e for e in errors)


def test_validate_evidence_packet_detects_self_citation():
    """The candidate comment cited as its own support → error."""
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="Retries errors")
    code = "fn fetch() { 1 }\n"
    ledger = _ledger("LC1", "function:fetch", [("base", "// retries")])
    packet = build_evidence_packet(claim, code, ledger, lang="rust")
    # Inject a code evidence whose text IS the claim text.
    packet.evidence.append(EvidenceItem(
        id="CODE:self", kind="code", text="Retries errors", anchor_hash="",
    ))
    errors = validate_evidence_packet(packet, code, ledger)
    assert any("support for itself" in e for e in errors)


def test_packet_to_dict_serializable():
    """packet_to_dict produces a JSON-serializable dict for the juror prompt."""
    import json
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="Retries errors")
    code = "fn fetch() { 1 }\n"
    ledger = _ledger("LC1", "function:fetch", [("base", "// retries")])
    packet = build_evidence_packet(claim, code, ledger, lang="rust")
    d = packet_to_dict(packet)
    # Must be JSON-serializable.
    json.dumps(d)
    assert d["claim"]["claim_id"] == "LC1.1"
    assert len(d["evidence"]) >= 1


def test_rr17_53_no_code_evidence_never_builds_the_window_set(monkeypatch):
    """RR17-53 (fails pre-fix): the O(lines x 40) window-hash set
    built UNCONDITIONALLY on every per-claim invocation — a packet
    with no code evidence paid it anyway, and K claims against one
    buffer paid it K times. The set is now built lazily on the
    first code evidence that needs it, and cached across the
    per-claim invocations that share the frozen buffer."""
    import hashlib as _hl
    import capybase.jury_evidence as je
    je._frozen_window_hashes.cache_clear()

    calls = {"n": 0}
    real = _hl.sha256

    def counting(data):
        calls["n"] += 1
        return real(data)

    monkeypatch.setattr(je.hashlib, "sha256", counting)

    code = "\n".join(f"line {i}" for i in range(200)) + "\n"
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="Retries errors")
    no_code = EvidencePacket(
        claim=claim, evidence=[
            EvidenceItem(id="SIG:fetch", kind="signature",
                         text="fn fetch()", provenance=""),
        ])
    assert validate_evidence_packet(no_code, code, []) == []
    assert calls["n"] == 0            # pre-fix: 8000 window digests

    with_code = EvidencePacket(
        claim=claim, evidence=[
            EvidenceItem(
                id="CODE:L0-2", kind="code", text="line 0\nline 1",
                anchor_hash=real(b"line 0\nline 1").hexdigest()[:16],
                provenance=""),
        ])
    assert validate_evidence_packet(with_code, code, []) == []
    built = calls["n"]
    assert built > 0                  # the lazy build paid once
    # the cached second claim against the same buffer pays nothing
    assert validate_evidence_packet(with_code, code, []) == []
    assert calls["n"] == built


def test_rr17_54_a_bare_anchor_names_itself_in_the_ids():
    """RR17-54 (fails pre-fix): build_evidence_packet's two id sites
    fell back to '' / 'fn' for a colon-less anchor while the
    extractors themselves treat a bare anchor as the function name —
    a bare 'compute' emitted 'SIG:' and 'CODE:fn:L1-2', and two
    claims on different bare anchors in one batch collided on
    'SIG:' (the duplicate-id check's false human_review, the exact
    shape the dedupe comment exists to prevent)."""
    import sys
    from pathlib import Path as _P
    # RR50-09: absolute (cwd-relative breaks any non-root invocation)
    # and RESTORED after the import (the r30f1 review-pass shape)
    _here = str(_P(__file__).resolve().parent)
    sys.path.insert(0, _here)
    try:
        from test_jury_evidence import _ledger
    finally:
        sys.path.remove(_here)
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="Retries")
    led = _ledger("LC1", "compute", [("base", "// x")])
    packet = build_evidence_packet(
        claim, "fn compute() { 1 }\n", led, lang="rust")
    ids = [e.id for e in packet.evidence]
    assert "SIG:compute" in ids             # pre-fix: 'SIG:'
    assert any(i.startswith("CODE:compute:") for i in ids)  # 'CODE:fn:'
    # the anchored form rides unchanged
    led2 = _ledger("LC1", "function:compute", [("base", "// x")])
    packet2 = build_evidence_packet(
        claim, "fn compute() { 1 }\n", led2, lang="rust")
    assert "SIG:compute" in [e.id for e in packet2.evidence]


def test_rr24_81_word_bounded_def_matching_and_full_src_validation():
    """RR24-81 (fails pre-fix on all legs): (1) the raw substring
    name test matched 'get' inside 'def get_config():' and
    extracted the WRONG function's signature/body; (2) the
    def/fn-keyword-only test returned nothing for every C/C++/Java
    definition (brace languages have no keyword); (3) SRC evidence
    validation never checked the id's OWN lineage, never compared
    the TEXT against the ledger, and short ids bypassed the check
    entirely — a fabricated comment passed while the
    (lineage, version) pair merely existed."""
    from capybase.jury_evidence import (
        EvidenceItem, EvidencePacket, _extract_signature,
        validate_evidence_packet)
    from capybase.comment_claims import Claim

    py = "def get_config():\n    return 1\n\ndef get():\n    return 2\n"
    assert _extract_signature(py, "function:get", "python") == "def get():"
    c = "int lookup(const char *k) {\n    return 0;\n}\n"
    assert _extract_signature(c, "function:lookup", "c") == \
        "int lookup(const char *k) {"

    # the validation legs
    claim = Claim(claim_id="LC1.1", lineage_id="LC1", text="# a",
                  origin="inherited_exact", kind="invariant")
    ledger = [LedgerEntry(lineage_id="LC1", version="base", text="# a",
                          cls=CommentClass.DEFERRED, start=0, end=3,
                          anchor_symbol="function:f", line=1)]

    def pkt(item):
        return EvidencePacket(claim=claim, evidence=[item])

    # a FOREIGN lineage in the id is caught
    errs = validate_evidence_packet(
        pkt(EvidenceItem(id="SRC:base:OTHER", kind="source_comment",
                         text="# a", provenance="base")), "", ledger)
    assert any("lineage" in e for e in errs)
    # a MUTATED text is caught
    errs2 = validate_evidence_packet(
        pkt(EvidenceItem(id="SRC:base:LC1", kind="source_comment",
                         text="# TAMPERED", provenance="base")), "", ledger)
    assert any("does not match the ledger" in e for e in errs2)
    # a malformed short id is caught (pre-fix bypass)
    errs3 = validate_evidence_packet(
        pkt(EvidenceItem(id="SRC", kind="source_comment",
                         text="# a", provenance="base")), "", ledger)
    assert any("shape" in e for e in errs3)
    # the honest packet passes
    errs4 = validate_evidence_packet(
        pkt(EvidenceItem(id="SRC:base:LC1", kind="source_comment",
                         text="# a", provenance="base")), "", ledger)
    assert errs4 == []
