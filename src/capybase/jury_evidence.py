"""Evidence packet builder + validator for the shadow jury (Part SJ2, design §7).

Builds a bounded packet with stable evidence IDs so jurors reference only
supplied evidence (no hallucinated line numbers or outside knowledge). A
deterministic validator confirms every code evidence hash belongs to the frozen
buffer, source-comment provenance matches the ledger, and the candidate comment
is not cited as support for itself.

The packet shape (design §7):
```json
{
  "claim": {...},
  "evidence": [
    {"id": "SIG:fetch", "kind": "signature", "text": "def fetch(...)"},
    {"id": "CODE:fetch:B4", "kind": "code", "text": "...", "anchor_hash": "..."},
    {"id": "SRC:target:C42", "kind": "source_comment", "text": "...", "provenance": "target"},
    {"id": "TEST:...", "kind": "test", "text": "...", "result": "passed"}
  ]
}
```

The model may reference only evidence IDs in the packet. Routing depends only
on validated structured fields, not free-text explanations.
"""

from __future__ import annotations

import functools
import hashlib
import re
from dataclasses import dataclass, field

from capybase.comment_claims import Claim


@dataclass
class EvidenceItem:
    """One piece of evidence in the packet (design §7)."""
    id: str               # stable ID: "SIG:fetch", "CODE:fetch:B4", "SRC:target:C42"
    kind: str             # signature | code | source_comment | test
    text: str
    provenance: str = ""  # for source_comment: base/current/replayed
    anchor_hash: str = "" # for code: sha256 of the anchored block (validates it's in the frozen buffer)
    result: str = ""      # for test: passed/failed/not_run


@dataclass
class EvidencePacket:
    """The bounded evidence set for one claim (design §7)."""
    claim: Claim
    evidence: list[EvidenceItem] = field(default_factory=list)
    # RR30-05: the 40-line code window cut a still-continuing
    # function — the jurors adjudicate a PARTIAL view and the
    # enforcement context must record it (the handshake the denylist's
    # truncation item exists for; it was structurally dead with zero
    # setters).
    context_truncated: bool = False
    code_fingerprint: str = ""  # sha256 of the frozen executable tokens
    unit_id: str = ""
    # RR17-61: the BUILD-TIME validation verdict (this builder runs
    # with the real frozen buffer and ledger in hand) — jurors
    # refuse a packet flagged here (None -> the chair's fail-closed
    # abstain), enforcing the design's 'validated before any juror
    # sees the packet' at the boundary that used to carry a dead
    # empty-buffer re-check.
    validation_errors: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Evidence ID schemes (stable, parseable)
# ---------------------------------------------------------------------------


def _sig_id(func_name: str) -> str:
    return f"SIG:{func_name}"


def _code_id(func_name: str, block_label: str) -> str:
    return f"CODE:{func_name}:{block_label}"


def _src_id(version: str, lineage_id: str) -> str:
    return f"SRC:{version}:{lineage_id}"


def _test_id(test_name: str) -> str:
    return f"TEST:{test_name}"


# ---------------------------------------------------------------------------
# Code block extraction (for CODE evidence)
# ---------------------------------------------------------------------------


def _extract_code_blocks(
    frozen_code: str, anchor_symbol: str, lang: str, max_blocks: int = 6,
    truncation_out: "list[bool] | None" = None,
) -> list[tuple[str, str, str]]:
    """Extract anchored code blocks for the claim's enclosing function.

    Returns ``[(block_label, block_text, anchor_hash), ...]``. Blocks are
    labeled by line range (e.g. "L10-15") so the IDs are stable. ``anchor_hash``
    is sha256(block_text)[:16] — the validator confirms it's present in the
    frozen code. Capped at ``max_blocks`` to keep the packet bounded.
    """
    if not frozen_code or not anchor_symbol:
        return []
    # Parse the function name from the anchor_symbol ("function:foo" → "foo").
    func_name = anchor_symbol.split(":", 1)[-1] if ":" in anchor_symbol else anchor_symbol
    if not func_name:
        return []
    # Find the function body by locating the def/fn line + matching braces/indent.
    lines = frozen_code.split("\n")
    # RR41-12: the DEFINITION line, not the first line that names the
    # symbol — the brace-language fallback anchored a forward
    # declaration/prototype/call site, the CODE window validated the
    # wrong region clean, and the quorum reopened on it
    start_idx = _resolve_definition_line(frozen_code, func_name, lang)
    if start_idx is None:
        return []
    # Extract a bounded window (the function + a few lines). For brace languages,
    # find the matching closing brace; for Python, find the dedent.
    window = lines[start_idx:start_idx + 40]  # cap at 40 lines
    # RR30-05: the window truncated a still-continuing function when
    # (python) the next line is non-blank and still inside the body,
    # or (brace languages) no depth-0 closer appeared inside it.
    _truncated = False
    if start_idx + 40 < len(lines):
        _nxt = lines[start_idx + 40]
        if lang in ("python", "py"):
            _def_indent = len(lines[start_idx]) - len(
                lines[start_idx].lstrip())
            # RR31-17: decline toward truncated — a BLANK boundary
            # line is ambiguous (a body blank vs the gap before the
            # next def) and the old not-truncated guess left the cut
            # unstated; stating a cut that didn't happen is benign,
            # hiding one is not.
            _truncated = bool(
                len(_nxt) - len(_nxt.lstrip()) > _def_indent
                or not _nxt.strip())
        else:
            # RR31-17: count braces on MASKED lines (the shared
            # brace_utils law) — a brace in a string literal or
            # comment (`printf("}");`) shifted the raw depth so a
            # genuine cut read closed and went unstated.
            from capybase.brace_utils import (
                _mask_strings_and_comments as _bmask)
            _depth = 0
            for _wl in _bmask("\n".join(window), lang).split("\n"):
                _depth += _wl.count("{") - _wl.count("}")
            _truncated = _depth > 0
    if truncation_out is not None:
        truncation_out.append(_truncated)
    blocks: list[tuple[str, str, str]] = []
    # Split the window into ~3-4 chunks of ~5-10 lines each for granular evidence.
    chunk_size = max(5, len(window) // 3)
    for ci in range(0, min(len(window), max_blocks * chunk_size), chunk_size):
        chunk = window[ci:ci + chunk_size]
        if not any(ln.strip() for ln in chunk):
            continue
        block_text = "\n".join(chunk)
        label = f"L{start_idx + ci + 1}-{start_idx + ci + len(chunk)}"
        # RR60-04: surrogatepass (the injective-on-text hash law) — the
        # frozen buffer's code window carries RR57-29 carriers for
        # any non-UTF-8 file under the comment pass; the strict seat
        # raised out of the UNGUARDED packet build at the top of the
        # per-claim iteration (before the jurors' try).
        h = hashlib.sha256(
            block_text.encode("utf-8", "surrogatepass")).hexdigest()[:16]
        blocks.append((label, block_text, h))
        if len(blocks) >= max_blocks:
            break
    return blocks


def _extract_signature(
    frozen_code: str, anchor_symbol: str, lang: str,
) -> str:
    """The enclosing function's signature line (the first line of its body)."""
    if not frozen_code or not anchor_symbol:
        return ""
    func_name = anchor_symbol.split(":", 1)[-1] if ":" in anchor_symbol else anchor_symbol
    if not func_name:
        return ""
    # RR41-12: the SAME resolver the CODE window uses (RF-851) — the
    # two scans can never disagree on the region they anchor
    idx = _resolve_definition_line(frozen_code, func_name, lang)
    if idx is None:
        return ""
    return frozen_code.split("\n")[idx].strip()


def _is_def_line(ln: str, func_name: str, lang: str = "") -> bool:
    """RR24-81: the definition-line test — the name as a WHOLE WORD
    (the raw substring matched get inside get_config and extracted
    the WRONG function), and either a def-style keyword or the
    brace-language shape `name (` (the keyword-only test returned
    nothing for 100% of C/C++/Java definitions).

    RR30-08: the `name (` fallback is for BRACE languages only. On
    def-keyword languages (python/rust-family) the fallback matched
    CALL SITES ABOVE the definition — a caller at line 10 became the
    SIG evidence for a function defined at line 50 and the CODE
    window anchored the caller's neighborhood (the anchor hash
    validates — it IS in the buffer — so the validator structurally
    cannot catch wrong-region evidence)."""
    if not re.search(rf"\b{re.escape(func_name)}\b", ln):
        return False
    if re.search(r"\b(?:def|fn|function|fun|func)\b", ln):
        return True
    # RR31-21: the set is DERIVED (the RR26-09 any_of doctrine) and
    # the spelling is canonicalized first — the hand-rolled tuple
    # missed the alias table's jsx/tsx spellings, so a .tsx/.jsx
    # claim fell through to the `name (` call-site fallback and the
    # wrong-region evidence RR30-08 eliminated reproduced there.
    from capybase.langs import any_of as _defkw_any, canonical_language
    if canonical_language(lang or "") in _defkw_any(
            "python", "rust", "go", "javascript", "typescript",
            "kotlin", "swift"):
        # a def-keyword language: no keyword on the line means a call
        return False
    return re.search(rf"\b{re.escape(func_name)}\s*\(", ln) is not None


_CONTROL_ANCHOR_RE = re.compile(
    r"\b(?:if|for|while|switch|return|catch|do|else)\s*\(")


def _resolve_definition_line(
    frozen_code: str, func_name: str, lang: str = "",
) -> "int | None":
    """RR41-12 (RF-851's resolver): the index of the DEFINITION line.
    The per-line test above stays the candidate filter; for brace
    languages the choice among candidates refuses body-less anchors —
    a `;` before any `{` is a declaration, a prototype, or a call, and
    a control-flow anchor (`if (foo(x)) {`) is a use — and prefers the
    first match that OPENS a body: a `{` on its own line, or the next
    non-blank line's (Allman). A buffer holding no body-opening match
    has no definition to show: None (the anchor-absent shape declines;
    the old first-match anchor validated the WRONG region clean and
    the quorum reopened on it — the declaration at line 4 anchored the
    evidence while the body sat at 19). Def-keyword languages keep
    their first def-keyword line (RR30-08's law)."""
    from capybase.langs import any_of as _defkw_any, canonical_language
    brace = canonical_language(lang or "") not in _defkw_any(
        "python", "rust", "go", "javascript", "typescript", "kotlin",
        "swift")
    # RR57-72: the scan runs on MASKED lines — a commented-out
    # `# def foo(x):` (a legacy block), a doctest, or a docstring line
    # naming the def passed the whole-word+keyword test and won
    # first-match: the SIG evidence window covered the WRONG region and
    # wrong-region SUPPORTED accepted (anchor_hash proves membership,
    # not region). The pipeline's own _unit_for_request masks via
    # blank_strings_and_comments — the masking law reaches this scanner
    # now.
    from capybase.brace_utils import _mask_strings_and_comments
    lines = frozen_code.split("\n")
    masked = (_mask_strings_and_comments(
        frozen_code, language=lang or None).split("\n"))
    for i, ln in enumerate(masked):
        if i >= len(lines):
            break
        if not _is_def_line(ln, func_name, lang):
            continue
        if not brace:
            return i
        if _CONTROL_ANCHOR_RE.search(ln):
            continue
        if ";" in ln and ("{" not in ln or ln.index(";") < ln.index("{")):
            continue
        if "{" in ln:
            return i
        # the review pass: lines that can NEITHER open a body nor end
        # the statement may sit between the signature and its Allman
        # `{` — a ctor initializer list (`Task(int id)\n    : id_(id)\n
        # {`), a K&R parameter declaration block, a `noexcept` on its
        # own line. The old ONE-line lookahead declined the definition
        # and the packet carried NO signature or code at all (a bigger
        # loss than the wrong-region disease this resolver exists to
        # fix). Walk forward through such lines, bounded: a `;`-bearing
        # line ends the statement (a declaration), a `{`-bearing line
        # opens the body.
        j = i + 1
        for _ in range(8):
            if j >= len(lines):
                break
            nxt = lines[j].strip()
            if not nxt:
                j += 1
                continue
            if nxt.startswith("{"):
                return i
            if "}" in nxt:
                break
            if ";" in nxt:
                # a PAREN-FREE `;` line may be a K&R parameter
                # declaration run (`int a; int b;`) between the
                # signature and its `{`; a `;` line WITH parens is a
                # real declaration — the statement ends here
                if "(" in nxt:
                    break
                j += 1
                continue
            j += 1
    return None


# ---------------------------------------------------------------------------
# Packet builder (SJ2)
# ---------------------------------------------------------------------------


def build_evidence_packet(
    claim: Claim,
    frozen_code: str,
    ledger_entries: list,  # list of LedgerEntry (the comment provenance)
    code_fingerprint: str = "",
    unit_id: str = "",
    lang: str = "",
    test_results: list[dict] | None = None,  # [{"name": ..., "result": "passed"}, ...]
) -> EvidencePacket:
    """Build the bounded evidence packet for one claim (design §7).

    Evidence kinds:
    - ``signature``: the enclosing function's signature line.
    - ``code``: anchored code blocks from the frozen buffer (with anchor_hash).
    - ``source_comment``: the provenance variants from the ledger.
    - ``test``: relevant tests with results (when supplied).

    The model may reference only evidence IDs in the packet. A deterministic
    validator (:func:`validate_evidence_packet`) confirms every code evidence
    hash belongs to the frozen buffer, source-comment provenance matches the
    ledger, and the candidate comment is not cited as support for itself.
    """
    packet = EvidencePacket(claim=claim, code_fingerprint=code_fingerprint, unit_id=unit_id)
    anchor = getattr(claim, "lineage_id", "")  # not the anchor; we need the ledger's anchor
    # Find the claim's lineage in the ledger to get the anchor_symbol.
    anchor_symbol = ""
    source_variants: list[tuple[str, str]] = []  # (version, text)
    seen_versions: set[str] = set()  # dedupe by version — see note below
    for entry in ledger_entries:
        if getattr(entry, "lineage_id", "") == claim.lineage_id:
            if not anchor_symbol:
                anchor_symbol = getattr(entry, "anchor_symbol", "")
            version = getattr(entry, "version", "")
            # The evidence ID scheme is SRC:<version>:<lineage>, so two ledger
            # entries with the SAME version (e.g. the same comment text appears
            # twice in the resolved buffer, both classified "resolved") would
            # produce a duplicate evidence ID — which validate_evidence_packet
            # flags as invalid → a false fail-closed human_review. Dedupe by
            # version, keeping the first occurrence (they're the same provenance
            # class for the packet's purpose).
            if version in seen_versions:
                continue
            seen_versions.add(version)
            source_variants.append((version, getattr(entry, "text", "")))
    # Signature evidence.
    sig = _extract_signature(frozen_code, anchor_symbol, lang)
    if sig:
        # RR17-54: a bare anchor IS the name (the extractors' own
        # law) — the old '' fallback emitted 'SIG:' and collided
        # across claims in one batch
        func_name = anchor_symbol.split(":", 1)[-1]
        packet.evidence.append(EvidenceItem(
            id=_sig_id(func_name), kind="signature", text=sig,
        ))
    # Code evidence (anchored blocks with hashes).
    _window_trunc: list[bool] = []
    for label, block_text, h in _extract_code_blocks(
            frozen_code, anchor_symbol, lang,
            truncation_out=_window_trunc):
        # RR30-05: the window cut rides the packet — the enforcement
        # handshake the denylist's truncation item exists for
        if _window_trunc and _window_trunc[0]:
            packet.context_truncated = True
        func_name = anchor_symbol.split(":", 1)[-1]
        packet.evidence.append(EvidenceItem(
            id=_code_id(func_name, label), kind="code", text=block_text, anchor_hash=h,
        ))
    # Source-comment evidence (the provenance variants).
    for version, text in source_variants:
        packet.evidence.append(EvidenceItem(
            id=_src_id(version, claim.lineage_id), kind="source_comment",
            text=text, provenance=version,
        ))
    # Test evidence (when supplied).
    if test_results:
        for t in test_results[:5]:  # cap at 5 tests
            name = t.get("name", "")
            result = t.get("result", "not_run")
            if name:
                packet.evidence.append(EvidenceItem(
                    id=_test_id(name), kind="test", text=name, result=result,
                ))
    # RR17-61: validated ONCE, HERE — the builder holds the real
    # frozen buffer and ledger; the verdict rides the packet.
    packet.validation_errors = list(
        validate_evidence_packet(packet, frozen_code, ledger_entries))
    return packet


# ---------------------------------------------------------------------------
# Packet validator (SJ2 — deterministic, runs before any juror sees the packet)
# ---------------------------------------------------------------------------


@functools.lru_cache(maxsize=4)
def _frozen_window_hashes(frozen_code: str) -> frozenset:
    """All sha256[:16] of 1..40-line contiguous windows of the code
    (bounded: O(lines*40)) — the membership set a code evidence's
    anchor_hash must belong to. Cached: validate_evidence_packet is
    invoked per claim against the SAME frozen buffer."""
    frozen_lines = frozen_code.split("\n") if frozen_code else []
    out: set[str] = set()
    for start in range(len(frozen_lines)):
        for span in range(1, min(41, len(frozen_lines) - start + 1)):
            chunk = "\n".join(frozen_lines[start:start + span])
            # REV-REPORT-51 §3.05: surrogatepass — the frozen-window hash of the
            # SAME carrier buffer the cured block-hash seat one function
            # over narrates as handled (the R66-IC1 injective law; the
            # validator runs unguarded from the per-claim packet build).
            out.add(hashlib.sha256(chunk.encode(
                "utf-8", "surrogatepass")).hexdigest()[:16])
    return frozenset(out)


def validate_evidence_packet(
    packet: EvidencePacket, frozen_code: str, ledger_entries: list,
) -> list[str]:
    """Validate the evidence packet deterministically (design §7).

    Returns a list of validation errors (empty = valid). Confirms:
    - every code evidence's anchor_hash belongs to the frozen buffer,
    - source-comment provenance matches a ledger entry's version,
    - the candidate comment (the claim's own text) is not cited as support,
    - evidence IDs are unique + well-formed.

    A juror verdict citing invalid evidence routes to ``abstain`` (no action).
    """
    errors: list[str] = []
    seen_ids: set[str] = set()
    # RR17-53: the window set is built LAZILY (a packet with no code
    # evidence never pays it) and CACHED across the per-claim
    # invocations that share one frozen buffer (the set is a pure
    # function of frozen_code).
    frozen_hashes: frozenset | None = None
    # Ledger provenance lookup.
    ledger_versions: dict[tuple[str, str], str] = {}
    for entry in ledger_entries:
        lid = getattr(entry, "lineage_id", "")
        ver = getattr(entry, "version", "")
        text = getattr(entry, "text", "")
        if lid and ver:
            ledger_versions[(lid, ver)] = text
    for ev in packet.evidence:
        if ev.id in seen_ids:
            errors.append(f"duplicate evidence id: {ev.id}")
        seen_ids.add(ev.id)
        if ev.kind == "code":
            # RR30-04: the absence IS the error — "every code evidence
            # hash belongs to the frozen buffer" was conditional on
            # the hash existing, so a hash-less CODE item (a public
            # constructor; jury_replay hand-builds packets) validated
            # clean and could satisfy a code-reopen's executable
            # evidence bar with unverified text ("missing evidence is
            # a refusal, never a pass").
            if not ev.anchor_hash:
                errors.append(
                    f"code evidence {ev.id} has no anchor_hash")
                continue
            if frozen_hashes is None:
                frozen_hashes = _frozen_window_hashes(frozen_code)
            if ev.anchor_hash not in frozen_hashes:
                errors.append(
                    f"code evidence {ev.id} anchor_hash not found in frozen buffer "
                    f"(hash {ev.anchor_hash})"
                )
        elif ev.kind == "source_comment":
            # Provenance must match a ledger entry for this lineage + version.
            # Parse the version from the SRC id: "SRC:target:C42" → "target".
            # RR24-81: the FULL id shape is validated (a short id
            # bypassed the check entirely) — the id's OWN lineage
            # must be the claim's, and the text must be the LEDGER's
            # byte-for-byte (a mutated or fabricated comment passed
            # while the (lineage, version) pair merely existed).
            parts = ev.id.split(":", 2)
            if len(parts) != 3 or parts[0] != "SRC":
                errors.append(
                    f"source_comment evidence id {ev.id!r} is not the "
                    f"'SRC:version:lineage' shape")
            else:
                version, lid = parts[1], parts[2]
                if lid != packet.claim.lineage_id:
                    errors.append(
                        f"source_comment evidence {ev.id} lineage {lid!r} "
                        f"is not the claim's {packet.claim.lineage_id!r}")
                key = (packet.claim.lineage_id, version)
                if key not in ledger_versions:
                    errors.append(
                        f"source_comment evidence {ev.id} provenance "
                        f"'{version}' not in ledger for lineage "
                        f"{packet.claim.lineage_id}"
                    )
                elif ev.text != ledger_versions[key]:
                    errors.append(
                        f"source_comment evidence {ev.id} text does not "
                        f"match the ledger entry for "
                        f"({packet.claim.lineage_id}, {version})"
                    )
    # The candidate comment must not be cited as support for itself.
    claim_text_norm = " ".join(packet.claim.text.lower().split())
    for ev in packet.evidence:
        ev_text_norm = " ".join(ev.text.lower().split())
        if ev_text_norm == claim_text_norm and ev.kind != "source_comment":
            errors.append(
                f"evidence {ev.id} cites the candidate comment as support for itself"
            )
    return errors


def packet_to_dict(packet: EvidencePacket) -> dict:
    """Serialize an EvidencePacket to a JSON-friendly dict (for the juror prompt)."""
    return {
        "claim": {
            "claim_id": packet.claim.claim_id,
            "lineage_id": packet.claim.lineage_id,
            "text": packet.claim.text,
            "origin": packet.claim.origin,
            "kind": packet.claim.kind,
            "modality": packet.claim.modality,
        },
        "code_fingerprint": packet.code_fingerprint,
        "unit_id": packet.unit_id,
        # RR31-17: the stated-cut handshake's juror leg — the flag
        # rode only the flight record while the jurors adjudicated
        # the 40-line window as a complete view; the prompt builders
        # render this as a stated-cut line.
        "context_truncated": getattr(
            packet, "context_truncated", False),
        "evidence": [
            {"id": ev.id, "kind": ev.kind, "text": ev.text,
             "provenance": ev.provenance, "anchor_hash": ev.anchor_hash,
             "result": ev.result}
            for ev in packet.evidence
        ],
    }


__all__ = [
    "EvidenceItem",
    "EvidencePacket",
    "build_evidence_packet",
    "validate_evidence_packet",
    "packet_to_dict",
]
