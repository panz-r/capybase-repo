"""The generic keyed-collection merge engine (reuse-design stage 2).

ONE lifecycle implementation for the five collection primitives
(import union, named fields, keyed items, attributes, manifest
arrays). Each primitive currently repeats: hash the preimage, filter
obligations, check idempotency, try the edit, validate locally, hash
the output, build the certificate. This engine implements that
lifecycle ONCE; the language-specific codec supplies only:

- what counts as an applicable obligation (the filter)
- what "already present" means (the idempotency key)
- how to apply one edit (the edit function)
- what local validity means (the validator)

The engine enforces the EditTransaction's universal rules (source-hash
CAS, bounds, no overlap) via :mod:`capybase.deterministic_model` and
produces the uniform certificate.

Ports run in SHADOW MODE first: the existing primitive stays
authoritative; the engine's result is compared and divergences
recorded before any switch.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Protocol

from capybase.deterministic_model import (
    EditTransaction,
    OutcomeKind,
    PrimitiveResult,
    PrimitiveStatus,
    SourceSpan,
    TextEdit,
    text_hash,
)


class CollectionCodec(Protocol):
    """The language/construct-specific half of a keyed-collection merge."""

    def applicable_obligations(
        self, obligations: list,
    ) -> list[str]:
        """Filter to the additive, non-exclusive, executable lines."""
        ...

    def already_present(
        self, candidate_text: str, item: str, context: str = "",
    ) -> bool:
        """Idempotency: is this item already in the text?

        ``context`` (RR37-16): the dropped side's text — presence is
        decided in the table the ADDITION targets (RR18-49's scoping at
        the gate); codecs without tables ignore it."""
        ...

    def try_edit(
        self, candidate_text: str, item: str, context: str,
    ) -> tuple[int, int, str] | None:
        """Apply one item: returns (start, end, replacement) or None.

        The engine converts the span+replacement into a TextEdit and
        enforces the transaction rules.
        """
        ...

    def local_validity(self, edited_text: str) -> bool:
        """Local structural validity after the edit (balance, etc.)."""
        ...


def _running_to_original(
    pos: int, prior_edits: "list[tuple[int, int, int]]",
) -> int:
    """Map a RUNNING-text character offset back to original coordinates
    (RR-N-47, correcting RR-F-34's boundary). A prior edit with original
    span ``[ps, pe)`` and delta occupies ``[ps + cum, pe + cum + delta)``
    in running coordinates — its end is ``pe + cum + DELTA``, not
    ``pe + cum``. Only positions at/after that end shift (the position
    sits beyond the replaced region); an INTERIOR position does not
    shift, and — the deletion leg — a position after a deletion's
    shrunken region maps past the deleted original span (the old test
    broke early with cum unaccumulated and returned the unshifted
    offset, corrupting the transaction record). Ascending insert-only
    sequences reduce to the old arithmetic exactly (the boundary case
    pos == run_end shifts under both)."""
    cum = 0
    for ps, pe, delta in sorted(prior_edits):
        run_end = pe + cum + delta
        if pos >= run_end:
            cum += delta
        else:
            # RR27-01 re-claimed the interior clamp (return ps) and
            # was REJECTED — RR17-37's frozen disposition stands: an
            # INTERIOR position passes through UNCHANGED (pinned
            # byte-exact by test_rr_n47_interior_position... and
            # test_rr17_37_interior_of_a_replacement...). The clamp
            # would not make the interior record sound either — it
            # collapses the span onto the prior edit's boundary and
            # the re-application then refuses under RR20-25's
            # coincident-insertion law (probed). No in-tree codec
            # returns strictly-interior try_edit positions; the
            # boundary pin documents where codec anchors land.
            break
    return pos - cum


@dataclass
class ShadowDivergence:
    """One old-vs-new divergence found during shadow execution."""
    mechanism: str
    item: str
    old_status: str
    new_status: str
    old_text_head: str = ""
    new_text_head: str = ""


def to_wire_result(
    result: PrimitiveResult,
    resolved_text: str,
    *,
    mechanism_id: str,
    reason_map: dict[str, str] | None = None,
    applied_cert: Callable[[PrimitiveResult], dict] | None = None,
):
    """Map the engine's :class:`PrimitiveResult` to the legacy wire format.

    Stage 4 (adapter consolidation): every switched primitive's public
    function reduces to codec + engine + THIS mapping — status
    translation, text fallback, the ``primitive`` key, reason
    remapping, and the APPLIED-certificate extension via a
    per-primitive callback (closed over its codec). The wire type
    (:class:`~capybase.import_union.ImportUnionResult`) keeps its
    historical home in import_union; moving it is the deferred package
    restructure. Imported lazily so the engine module stays standalone.
    """
    from capybase.import_union import (
        ImportUnionResult,
        STATUS_APPLIED, STATUS_NOT_APPLICABLE,
        STATUS_AMBIGUOUS, STATUS_BLOCKED,
    )
    # RR27-01: the status may arrive as EITHER the enum or its string
    # value (a deserialized/hand-built PrimitiveResult) — normalize
    # once, key the map by string, and let an unknown value pass
    # through verbatim instead of KeyErroring at a public door.
    raw_status = result.status
    sval = (raw_status.value if hasattr(raw_status, "value")
            else str(raw_status))
    status_map = {
        "applied": STATUS_APPLIED,
        "not_applicable": STATUS_NOT_APPLICABLE,
        "ambiguous": STATUS_AMBIGUOUS,
        "blocked": STATUS_BLOCKED,
    }
    raw_text = (result.candidate if result.candidate is not None
                else resolved_text)
    text = "" if raw_text is None else raw_text
    cert = dict(result.certificate)
    cert["primitive"] = mechanism_id
    if reason_map and "reason" in cert:
        cert["reason"] = reason_map.get(cert["reason"], cert["reason"])
    if sval == "applied" and applied_cert is not None:
        cert.update(applied_cert(result))
    return ImportUnionResult(
        status=status_map.get(sval, sval), text=text, certificate=cert)


def merge_keyed_collection(
    codec: CollectionCodec,
    resolved_text: str,
    missing_obligations: list,
    *,
    other_side_text: str = "",
    mechanism_id: str = "keyed_collection/v0",
) -> PrimitiveResult:
    """The ONE keyed-collection lifecycle.

    Filter → idempotency → per-item edits (transactional) → local
    validity → certificate. Never raises (internal errors →
    INTERNAL_ERROR outcome with the original text).
    """
    before_hash = text_hash(resolved_text)
    base_cert = {
        "primitive": mechanism_id,
        "before_hash": before_hash,
        "after_hash": before_hash,
    }
    try:
        items = codec.applicable_obligations(missing_obligations)
        if not items:
            return PrimitiveResult(
                PrimitiveStatus.NOT_APPLICABLE, OutcomeKind.NOT_APPLICABLE,
                candidate=resolved_text,
                certificate={**base_cert, "reason": "no applicable items"})

        # Idempotency: drop items already present.
        fresh = [i for i in items if not codec.already_present(
            resolved_text, i, context=other_side_text)]
        if not fresh:
            return PrimitiveResult(
                PrimitiveStatus.NOT_APPLICABLE, OutcomeKind.NOT_APPLICABLE,
                candidate=resolved_text,
                certificate={**base_cert,
                             "reason": "all items already present (idempotent)"})

        # Apply each item's edit SEQUENTIALLY — each try_edit sees the
        # text after the previous edit (matching the existing primitives'
        # behavior: later fields may depend on earlier insertions for
        # their destination location). The edits accumulate into ONE
        # transaction against the ORIGINAL text.
        #
        # RR-F-34: ORDER-CORRECT SPAN MAPPING. ``fresh`` arrives in
        # OBLIGATION order, and the old scalar running_offset was only
        # correct for ascending application — an item located ABOVE an
        # earlier insertion recorded a span shifted backwards by the
        # FULL cumulative offset (Field A at 800 first, Field B at 200
        # recorded 160: the transaction record corrupted; re-application
        # spliced the wrong site). The mapping below walks the prior
        # edits' ORIGINAL-coordinate spans: only edits entirely below a
        # position shift it (ascending orders reduce to the old scalar
        # exactly). RR-N-47 corrects the boundary test: a prior edit's
        # replaced region ends at pe + cum + DELTA in running
        # coordinates — interior positions never shift, and positions
        # after a deletion map past the deleted span. try_edit still
        # fires exactly once per item — codecs
        # are STATEFUL (the import codec accumulates closed paths), so a
        # dry-run position probe would double-count.
        prior_edits: list[tuple[int, int, int]] = []  # (orig_start, orig_end, delta)

        edits: list[TextEdit] = []
        closed: list[str] = []
        unresolved: list[str] = []
        running_text = resolved_text
        for item in fresh:
            result = codec.try_edit(running_text, item, other_side_text)
            if result is None:
                unresolved.append(item.strip()[:60])
                continue
            start, end, replacement = result
            s0, e0 = _running_to_original(start, prior_edits), \
                _running_to_original(end, prior_edits)
            # Record the edit against the ORIGINAL text coordinates.
            edits.append(TextEdit(
                span=SourceSpan(s0, e0),
                replacement=replacement,
                reason=f"insert: {item.strip()[:50]}"))
            closed.append(item.strip())
            prior_edits.append((s0, e0, len(replacement) - (end - start)))
            # Update the running text for the next item.
            running_text = (running_text[:start] + replacement
                            + running_text[end:])

        if not closed:
            return PrimitiveResult(
                PrimitiveStatus.NOT_APPLICABLE, OutcomeKind.DECLINED,
                candidate=resolved_text,
                certificate={**base_cert,
                             "reason": "no items could be safely inserted",
                             "unresolved": unresolved})

        # The EditTransaction certificate records the source hash +
        # edit list (auditability). The sequential application above
        # produced the authoritative text — same-position insertions
        # legitimately diverge from a batch re-application (ordering:
        # sequential inserts AFTER prior inserts at the same point,
        # batch descending-order inserts BEFORE them), so the
        # transaction is the RECORD, not the re-application.
        after_hash = text_hash(running_text)
        tx = EditTransaction(
            source_hash=before_hash, edits=tuple(edits),
            mechanism_id=mechanism_id, output_hash=after_hash)
        edited_text = running_text

        # Local structural validity.
        if not codec.local_validity(edited_text):
            return PrimitiveResult(
                PrimitiveStatus.BLOCKED, OutcomeKind.DECLINED,
                candidate=resolved_text,
                certificate={**base_cert,
                             "reason": "local validity check failed"})

        return PrimitiveResult(
            PrimitiveStatus.APPLIED, OutcomeKind.PROPOSED,
            candidate=edited_text,
            transaction=tx,
            closed_obligations=closed,
            certificate={
                **base_cert,
                "after_hash": after_hash,
                "closed_obligations": closed,
                "remaining_obligations": len(unresolved),
                "edits": [e.reason for e in edits],
                "unresolved": unresolved,
            })
    except Exception as exc:  # noqa: BLE001 — never crash resolution
        return PrimitiveResult(
            PrimitiveStatus.BLOCKED, OutcomeKind.INTERNAL_ERROR,
            candidate=resolved_text,
            certificate={**base_cert, "reason": f"internal error: {exc}"})


def shadow_compare(
    mechanism: str,
    old_result,  # ImportUnionResult from the existing primitive
    new_result: PrimitiveResult,
) -> list[ShadowDivergence]:
    """Compare old and new during shadow execution.

    Divergences are recorded, not acted on — the switch decision comes
    after the divergence set is understood (the proposal's rule).
    """
    divergences: list[ShadowDivergence] = []
    # RR35-22 (RF-718): both statuses cross ONE normalizer before any
    # comparison — the legacy wire status is the UPPERCASE constant
    # ("APPLIED", import_union.py) while the engine enum's .value is
    # lowercase ("applied", deterministic_model); compared verbatim,
    # every AGREEING case recorded a spurious (status) divergence and
    # the text leg below (both == "applied") was unreachable with
    # real wire inputs — the shadow gate recorded constant noise and
    # was blind to the one divergence class (both applied, different
    # texts — a wrong splice) it exists to catch. RR27-01 fixed the
    # AttributeError leg only; .lower() on each side is the minimal
    # same-normalizer form (case is not a semantic axis).
    old_status = str(getattr(old_result, "status", "?")).lower()
    # RR27-01: a string-status new_result (deserialized/hand-built)
    # has no .value — normalize instead of AttributeError
    raw_new = new_result.status
    new_status = (raw_new.value if hasattr(raw_new, "value")
                  else str(raw_new))
    new_status = str(new_status).lower()
    if old_status != new_status:
        divergences.append(ShadowDivergence(
            mechanism, "(status)", old_status, new_status))
    old_text = str(getattr(old_result, "text", "") or "")
    new_text = str(new_result.candidate or "")
    if old_status == "applied" and new_status == "applied" and old_text != new_text:
        divergences.append(ShadowDivergence(
            mechanism, "(text)", old_status, new_status,
            old_text_head=old_text[:80], new_text_head=new_text[:80]))
    return divergences
