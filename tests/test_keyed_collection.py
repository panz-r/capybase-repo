"""The generic keyed-collection merge engine (reuse-design stage 2).

The engine implements the lifecycle ONCE (filter → idempotency →
transactional edits → validity → certificate); the codec supplies only
the language/construct-specific parts. These tests use a minimal
line-append codec — the manifest-array shape — as the first port.
"""

from __future__ import annotations

from capybase.deterministic_model import OutcomeKind, PrimitiveStatus
from capybase.keyed_collection import (
    ShadowDivergence,
    merge_keyed_collection,
    shadow_compare,
)


class LineAppendCodec:
    """A minimal codec: append missing lines to a section (the
    manifest-array shape — the simplest collection semantics, SET)."""

    def __init__(self, section_marker: str = "[dependencies]"):
        self.section = section_marker

    def applicable_obligations(self, obligations):
        out = []
        for ob in obligations or []:
            if getattr(ob, "operation", "") != "added":
                continue
            if getattr(ob, "status", "") != "MISSING":
                continue
            if getattr(ob, "exclusive", False):
                continue
            line = getattr(ob, "line", "") or ""
            if line.strip():
                out.append(line)
        return out

    def already_present(self, text, item, context=""):
        return item.strip() in text

    def try_edit(self, text, item, context):
        # Append after the last line of the section (or at the end).
        lines = text.split("\n")
        insert_at = len(lines)
        in_section = False
        for i, l in enumerate(lines):
            if l.strip().startswith("[") and l.strip().endswith("]"):
                if in_section:
                    insert_at = i  # next section starts — insert before
                    break
                in_section = l.strip() == self.section
        if not in_section and insert_at == len(lines):
            return None
        pos = min(sum(len(l) + 1 for l in lines[:insert_at]), len(text))
        return (pos, pos, item.rstrip("\n") + "\n")

    def local_validity(self, text):
        return text.count("[") == text.count("]")  # sections balanced


class Obligation:
    def __init__(self, line, operation="added", status="MISSING",
                 exclusive=False):
        self.line = line
        self.operation = operation
        self.status = status
        self.exclusive = exclusive


def test_engine_applies_additive_items():
    codec = LineAppendCodec("[dependencies]")
    text = "[dependencies]\ntokio = \"1\"\n"
    result = merge_keyed_collection(
        codec, text, [Obligation('serde = "1"')], mechanism_id="test/v1")
    assert result.status is PrimitiveStatus.APPLIED
    assert 'serde = "1"' in result.candidate
    assert 'tokio = "1"' in result.candidate
    assert len(result.closed_obligations) == 1
    assert result.certificate["before_hash"] != result.certificate["after_hash"]


def test_engine_idempotent_when_present():
    codec = LineAppendCodec("[dependencies]")
    text = '[dependencies]\ntokio = "1"\nserde = "1"\n'
    result = merge_keyed_collection(
        codec, text, [Obligation('serde = "1"')])
    assert result.status is PrimitiveStatus.NOT_APPLICABLE
    assert "already present" in result.certificate["reason"]


def test_engine_declines_when_no_destination():
    codec = LineAppendCodec("[dependencies]")
    text = "[other-section]\nfoo = 1\n"
    result = merge_keyed_collection(
        codec, text, [Obligation("bar = 2")])
    assert result.status is PrimitiveStatus.NOT_APPLICABLE
    assert result.outcome is OutcomeKind.DECLINED


def test_engine_blocked_on_validity_failure():
    codec = LineAppendCodec("[dependencies]")
    # RR44-22: VALID pre-edit text whose append breaks balance — the
    # old input ("[unclosed") was invalid PRE-edit, so the decline
    # fired at the pre-edit check and the post-edit validity leg
    # (merge_keyed_collection :278, backing all five union mechanisms)
    # was never exercised: deleting :278 kept the old test green.
    # The closing "]" on the next line makes the pre-edit text VALID;
    # the append lands BEFORE it and the result goes UNBALANCED.
    text = "[dependencies]\ntokio = \"1\"\n[unclosed\n]\n"
    result = merge_keyed_collection(
        codec, text, [Obligation("serde = [unclosed")])
    # the post-edit validity leg is the ONLY thing that can decline now
    assert result.status is PrimitiveStatus.BLOCKED


def test_engine_never_raises():
    codec = LineAppendCodec()
    result = merge_keyed_collection(
        codec, None, [Obligation("x")])  # None text — internal error path
    assert result.outcome is OutcomeKind.INTERNAL_ERROR
    assert result.candidate is None or result.candidate == ""


def test_shadow_compare_records_divergences():
    from capybase.import_union import ImportUnionResult

    class FakeOld:
        status = "applied"
        text = "old text"

    new = type("R", (), {
        "status": PrimitiveStatus.NOT_APPLICABLE,
        "candidate": None,
    })()
    divs = shadow_compare("test", FakeOld(), new)
    assert len(divs) == 1
    assert divs[0].old_status == "applied"
    assert divs[0].new_status == "not_applicable"


# ---------------------------------------------------------------------------
# RR-N-47: the running→original boundary — a prior edit's replaced region
# ends at pe + cum + DELTA in running coordinates. The old test
# (pos >= pe + cum) omitted delta: positions after a DELETION's shrunken
# region mapped unshifted (corrupting the transaction record), and
# INTERIOR positions of an insertion shifted below the insertion point.
# ---------------------------------------------------------------------------

def test_rr_n47_position_after_deletion_maps_past_deleted_span():
    """THE deletion discriminator: a 100-char deletion at original
    [100, 200) ends at running offset 100 — pos=150 in running text is
    BEYOND the shrunken region (originally 250). The old test compared
    against 200 + 0, broke with cum unaccumulated, and returned 150
    (verified by probing the old formula pre-fix)."""
    from capybase.keyed_collection import _running_to_original
    assert _running_to_original(150, [(100, 200, -100)]) == 250


def test_rr_n47_interior_position_of_insertion_does_not_shift():
    """A 100-char insertion at original 100 occupies [100, 200) in
    running text — pos=150 is INSIDE the inserted block, which did not
    exist in the original: it does not shift (the old test shifted it
    to 50, BELOW the insertion point — the wrong direction)."""
    from capybase.keyed_collection import _running_to_original
    assert _running_to_original(150, [(100, 100, 100)]) == 150


def test_rr_n47_boundary_position_at_region_end_shifts():
    """pos == run_end (exactly at the insertion's running end — where
    codec-anchored positions land: before a moved closer) shifts — old
    and new agree here; this pins the boundary itself against
    over-correction in either direction."""
    from capybase.keyed_collection import _running_to_original
    assert _running_to_original(200, [(100, 100, 100)]) == 100
    assert _running_to_original(250, [(100, 100, 100)]) == 150


def test_rr_n47_ascending_insertions_accumulate():
    """The RR-F-34 reduction: ascending insert-only sequences (every
    current Tier-A codec shape) behave exactly as the old arithmetic —
    positions above all prior insertions accumulate the shifts; a
    position BETWEEN two insertions accumulates only the lower one."""
    from capybase.keyed_collection import _running_to_original
    edits = [(100, 100, 10), (300, 300, 20)]
    assert _running_to_original(500, edits) == 470
    # running 350 sits ABOVE insert-2's region (it ends at running
    # 330 = 300 + 10 + 20): both shifts apply
    assert _running_to_original(350, edits) == 320
    # running 200 sits BETWEEN insert-1 (ends at 110) and insert-2
    # (starts at 310): only the first shift applies
    assert _running_to_original(200, edits) == 190
    assert _running_to_original(50, edits) == 50


def test_rr17_37_interior_of_a_replacement_keeps_the_frozen_law():
    """RR17-37 DISPOSITIONED REJECTED-AS-FROZEN-LAW (REPORT-5, HIGH):
    the report's scenario — running 500 interior to a (10,20,+500)
    replacement — demands the span start (returning ps), but
    RR-N-47's interior law (pinned directly above: 'an INTERIOR
    position does not shift') freezes the opposite: interior
    coordinates pass through UNCHANGED, and the blueprint's
    `return ps` would break that byte-exact pin (150 -> 100 for the
    insertion shape). The break-at-first-blocked-edit is also sound
    for the caller's disjoint-destination edits: any LATER edit j
    (pe_j >= pe_i) has run_end_j >= run_end_i > pos, so it could
    never have shifted pos anyway — pinned here with the between-
    regions position (525: past edit 1's end, below edit 2's start)
    mapping through the break exactly."""
    from capybase.keyed_collection import _running_to_original
    # the report's exact numbers: interior -> unshifted (the law)
    assert _running_to_original(500, [(10, 20, 500), (30, 40, 0)]) \
        == 500
    # a position BETWEEN the two regions (past edit 1's running end
    # 520, below edit 2's running start 530): the break fires at
    # edit 2 and edit 1's shift is already accumulated — 25
    assert _running_to_original(525, [(10, 20, 500), (30, 40, 0)]) \
        == 25
    # past both regions: both shifts accumulate
    assert _running_to_original(540, [(10, 20, 500), (30, 40, 0)]) \
        == 40


def test_rr27_01_string_statuses_ride_the_wire_and_interior_stays_frozen():
    """RR27-01 (Leg B adopted — fails pre-fix; Leg A REJECTED as a
    re-claim of RR17-37's frozen disposition): (B) to_wire_result
    keyed its status map by ENUM only — a deserialized/hand-built
    PrimitiveResult carrying 'applied' KeyError'd at a public door;
    shadow_compare's status.value raised AttributeError on the same
    shape; and a None candidate+resolved_text passed text=None to the
    wire type. All three normalize now (string statuses map by value,
    unknown values pass through verbatim, None text renders "").
    In-tree constructors all use the enum — the enum behavior is
    byte-identical (controls below).

    LEG A (interior coordinates -> clamp to ps) REJECTED: RR17-37
    (REPORT-5) adjudicated exactly this clamp and the interior
    pass-through law is pinned byte-exact TWICE (150 -> 150 for the
    insertion shape; 500 -> 500 for the replacement shape). The
    report's new observation — the unshifted interior coordinate can
    exceed len(original) and fail the transaction's bounds check on
    audit — is mechanically true but reachable only through a codec
    that returns STRICTLY-INTERIOR try_edit positions, which the
    boundary pin documents as not the codec-anchored shape (anchors
    land AT run_end). And the clamp would not make the record sound:
    it collapses the interior span onto the prior edit's boundary and
    re-application then REFUSES under RR20-25's coincident-insertion
    law — probed: prior [(5,5,+4)], second edit at running [7,8)
    maps to [5,5) and the pair cannot apply. Two approximations, the
    house already chose pass-through and froze it."""
    from capybase.deterministic_model import (
        OutcomeKind, PrimitiveResult, PrimitiveStatus,
    )
    from capybase.keyed_collection import shadow_compare, to_wire_result

    # Leg B: string statuses ride the wire doors (pre-fix: KeyError /
    # AttributeError), unknown values pass through verbatim
    res = PrimitiveResult("applied", OutcomeKind.PROPOSED,
                          candidate="foo")
    assert to_wire_result(res, "foo", mechanism_id="t").status \
        == "APPLIED"
    res_unk = PrimitiveResult("future_status", OutcomeKind.PROPOSED,
                              candidate="foo")
    assert to_wire_result(res_unk, "foo", mechanism_id="t").status \
        == "future_status"
    # None candidate+resolved_text renders "" (pre-fix: text=None)
    res_none = PrimitiveResult("blocked", OutcomeKind.DECLINED)
    assert to_wire_result(res_none, None, mechanism_id="t").text == ""
    # shadow_compare tolerates the string status (pre-fix: no .value)
    assert shadow_compare("t", None, res) == [
        shadow_compare.__globals__["ShadowDivergence"](
            "t", "(status)", "?", "applied")]
    # controls: the enum path is byte-identical
    res_enum = PrimitiveResult(PrimitiveStatus.APPLIED,
                               OutcomeKind.PROPOSED, candidate="bar")
    assert to_wire_result(res_enum, "x", mechanism_id="t").status \
        == "APPLIED"
    assert to_wire_result(
        PrimitiveResult(PrimitiveStatus.BLOCKED, OutcomeKind.DECLINED),
        "x", mechanism_id="t").status == "BLOCKED"
    # Leg A freeze: the interior pass-through stands (150 -> 150)
    from capybase.keyed_collection import _running_to_original
    assert _running_to_original(150, [(100, 100, 100)]) == 150
