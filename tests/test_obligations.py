"""Tests for the side-obligation contract (#3).

Two pure pieces + the validator + prompt integration:
- :func:`extract_obligations` derives per-side added/changed/removed line content
  (the replace-opcode gap no prior helper covered — both old and new lines).
- :func:`obligations_satisfied` checks a candidate carries them: an added line
  must appear; a changed line must NOT be reverted to base (a synthesis of two
  same-line edits is correct); a removed line is honored, not required.
- :class:`ObligationValidator` wires the check into Phase A.
- :func:`_side_intent_block` renders the contract into the resolve prompt.

These target the failure modes the token-set/verbatim heuristics miss: a dropped
*modification* of an existing line (no new distinctive token) and a reverted edit.
"""

from __future__ import annotations

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.obligations import (
    extract_obligations,
    obligations_satisfied,
    render_obligation_block,
)


def _unit(base: str, current: str, replayed: str) -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path="cfg.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=base, marker_span=(0, 0),
    )


# ---------------------------------------------------------------------------
# extract_obligations
# ---------------------------------------------------------------------------


def test_extract_added_lines():
    """A pure addition is captured as ``added`` (line content, not indices)."""
    ob = extract_obligations(_unit("a = 1", "a = 1\nb = 2", "a = 1\nc = 3"))
    assert ob.current.added == ["b = 2"]
    assert ob.replayed.added == ["c = 3"]
    assert ob.current.changed == [] and ob.current.removed == []


def test_extract_changed_lines_capture_both_old_and_new():
    """A replace is captured as ``changed`` with BOTH the old base line and the
    new side line — the gap no prior helper covered."""
    ob = extract_obligations(_unit("port = 8080", "port = 9090", "port = 7070"))
    assert ob.current.changed == [("port = 8080", "port = 9090")]
    assert ob.replayed.changed == [("port = 8080", "port = 7070")]
    assert ob.current.added == [] and ob.current.removed == []


def test_extract_removed_lines():
    """A clean deletion is captured as ``removed`` (base line content)."""
    ob = extract_obligations(_unit("a = 1\nb = 2", "a = 1", "a = 1\nb = 2"))
    assert ob.current.removed == ["b = 2"]
    assert ob.replayed.empty


def test_extract_unchanged_side_is_empty():
    """A side that conceded (== base) imposes no obligation."""
    ob = extract_obligations(_unit("x = 1", "x = 2", "x = 1"))
    assert ob.replayed.empty
    assert ob.current.changed == [("x = 1", "x = 2")]


def test_extract_length_changing_replace_routes_tail_correctly():
    """A replace where the side is longer/shorter than base routes the unpaired
    tail to added/removed so no line is lost.

    Note difflib aligns the matching prefix: ``a = 1`` (kept) + ``b = 2, c = 3``
    (inserted), so this shows as added — not a replace. A genuine length-changing
    REPLACE (where the first line ALSO changes) routes the tail correctly."""
    # base 2 lines, side 3 lines, first line changed: one replace pair + one added.
    ob = extract_obligations(_unit("a = 1\nb = 2", "A = 1\nb = 2\nc = 3", "a = 1\nb = 2"))
    assert ob.current.changed == [("a = 1", "A = 1")]
    assert ob.current.added == ["c = 3"]


# ---------------------------------------------------------------------------
# obligations_satisfied
# ---------------------------------------------------------------------------


def test_synthesis_of_two_same_line_edits_is_satisfied():
    """Both sides changed the SAME base line; the correct resolution is a
    synthesis of both edits (neither side's exact line). It must be SATISFIED —
    requiring either side's exact line would wrongly flag a valid merge."""
    ob = extract_obligations(_unit(
        'S = ["core"]',
        'S = ["core", "scheduler"]',
        'S = ["core", "reloader"]',
    ))
    ok, dropped = obligations_satisfied(ob, 'S = ["core", "scheduler", "reloader"]')
    assert ok, dropped


def test_reverted_edit_is_flagged():
    """A resolution that kept the OLD base line where a side edited is flagged —
    the silent-undo case the token-set heuristics miss."""
    ob = extract_obligations(_unit("port = 8080", "port = 9090", "port = 9090"))
    ok, dropped = obligations_satisfied(ob, "port = 8080")  # reverted to base
    assert not ok
    assert any("reverted to base" in d for d in dropped)


def test_dropped_added_line_is_flagged():
    """A side's added line missing from the resolution is flagged."""
    ob = extract_obligations(_unit("a = 1", "a = 1\nb = 2", "a = 1\nc = 3"))
    ok, dropped = obligations_satisfied(ob, "a = 1\nc = 3")  # dropped b = 2
    assert not ok
    assert any("b = 2" in d for d in dropped)


def test_deliberate_deletion_is_honored_not_required():
    """A side's removed obligation is HONORED — the resolution need not keep the
    deleted line (flagging it would conflict with the modify/delete machinery)."""
    ob = extract_obligations(_unit("a = 1\nb = 2", "a = 1", "a = 1\nb = 2\nc = 3"))
    # current deleted b=2; resolution omits it → satisfied (deletion honored).
    ok, _ = obligations_satisfied(ob, "a = 1\nc = 3")
    assert ok


def test_both_added_distinct_lines_satisfied_when_both_present():
    ob = extract_obligations(_unit("a = 1", "a = 1\nb = 2", "a = 1\nc = 3"))
    ok, _ = obligations_satisfied(ob, "a = 1\nb = 2\nc = 3")
    assert ok


def test_extract_obligations_uses_refined_base_for_multi_hunk():
    """When diff3 refinement narrows the base to the conflict hunk,
    extract_obligations must use the refined base — not the whole-file base.

    Without this, a multi-hunk conflict's obligations are garbage: the
    whole-file base diffs against a narrow hunk to report 'removed: entire
    file'. The refined base (same shape as the sides) produces accurate
    per-side added/changed/removed."""
    # Simulate a unit where base.text is the WHOLE FILE (as git stage-1
    # provides), current/replayed are narrow hunks, and diff3_refined holds
    # the scoped base hunk.
    whole_file = "struct C {\n    x: u32,\n}\n\nfn f() {\n    let y = 1;\n}\n"
    unit = ConflictUnit(
        session_id="s", step_index=1, path="c.rs", language="rust",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=whole_file),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="    let y = 2;"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="    let y = 1;\n    let z = 3;"),
        original_worktree_text=whole_file, marker_span=(5, 5),
        structural_metadata={
            "diff3_refined": {
                "current": "    let y = 2;",
                "base": "    let y = 1;",
                "replayed": "    let y = 1;\n    let z = 3;",
            }
        },
    )
    ob = extract_obligations(unit)
    # With the refined base, current changed y=1→y=2 (no garbage 'removed struct C').
    assert any("y = 1" in old and "y = 2" in new for old, new in ob.current.changed)
    assert not any("struct C" in r for r in ob.current.removed), "should not report whole-file removals"
    # Replayed added z=3.
    assert any("z = 3" in a for a in ob.replayed.added)
    assert not any("struct C" in r for r in ob.replayed.removed)


# ---------------------------------------------------------------------------
# render_obligation_block (prompt integration)
# ---------------------------------------------------------------------------


def test_render_block_lists_both_sides_obligations():
    ob = extract_obligations(_unit(
        'S = ["core"]', 'S = ["core", "scheduler"]', 'S = ["core", "reloader"]'
    ))
    block = render_obligation_block(ob)
    assert "CURRENT_UPSTREAM_SIDE must preserve:" in block
    assert "REPLAYED_COMMIT_SIDE must preserve:" in block
    assert "scheduler" in block and "reloader" in block


def test_render_block_empty_for_unchanged_conflict():
    """Both sides unchanged → no obligations → empty block (caller omits it)."""
    ob = extract_obligations(_unit("x = 1", "x = 1", "x = 1"))
    assert render_obligation_block(ob) == ""


# ---------------------------------------------------------------------------
# ObligationValidator (Phase A integration)
# ---------------------------------------------------------------------------


def _ctx(unit: ConflictUnit, resolved: str):
    from capybase.conflict_model import CandidateResolution
    from capybase.verification import VerificationContext, ValidationConfig

    cand = CandidateResolution(
        candidate_id="t", unit_id=unit.unit_id, model_name="test",
        prompt_version="v", resolved_text=resolved,
    )
    return VerificationContext(unit=unit, candidate=cand, config=ValidationConfig())


def test_validator_flags_reverted_edit():
    from capybase.verification import ObligationValidator

    unit = _unit("port = 8080", "port = 9090", "port = 9090")
    res = ObligationValidator().verify(_ctx(unit, "port = 8080"))
    assert not res.passed
    assert res.severity == "warning"
    assert res.features["dropped_obligation"] is True


def test_validator_passes_synthesis():
    from capybase.verification import ObligationValidator

    unit = _unit('S = ["core"]', 'S = ["core", "scheduler"]', 'S = ["core", "reloader"]')
    res = ObligationValidator().verify(_ctx(unit, 'S = ["core", "scheduler", "reloader"]'))
    assert res.passed
    assert res.features["dropped_obligation"] is False


def test_validator_no_op_on_unchanged_conflict():
    """Both sides unchanged → no obligations → the validator passes cleanly and
    records that it didn't check."""
    from capybase.verification import ObligationValidator

    unit = _unit("x = 1", "x = 1", "x = 1")
    res = ObligationValidator().verify(_ctx(unit, "x = 1"))
    assert res.passed
    assert res.features["obligation_checked"] is False


def test_prompt_side_intent_block_includes_obligations():
    """The resolve prompt's side-intent block now carries the obligations
    contract (not just the conflict-shape label)."""
    from capybase.resolution_engine import _side_intent_block

    unit = _unit('S = ["core"]', 'S = ["core", "scheduler"]', 'S = ["core", "reloader"]')
    block = _side_intent_block(unit)
    assert "must preserve" in block
    assert "scheduler" in block and "reloader" in block


# ---------------------------------------------------------------------------
# S31-A4: LINE NOISE is never a load-bearing obligation
# ---------------------------------------------------------------------------

def test_s31_a4_line_noise_never_trips_the_obligation_check():
    """The S30-146-era review, decided: a side whose diff adds only
    brace/punctuation lines (`}`, `);`, blanks) must not trip the
    satisfied-check — a restructured resolution places braces differently
    and the strict-mode veto fired on noise ('added }' as a dropped side
    obligation). Identifier-bearing lines stay fully load-bearing."""
    from capybase.obligations import Obligations, SideObligations, obligations_satisfied

    # noise-only additions: never dropped
    noise = Obligations(
        current=SideObligations(added=["}", ");", "", "{"], changed=[],
                                removed=[]),
        replayed=SideObligations(added=[], changed=[], removed=[]))
    ok, dropped = obligations_satisfied(noise, "int x;\n")
    assert ok and dropped == []

    # a noise-only CHANGED pair (brace move): never dropped
    noise2 = Obligations(
        current=SideObligations(added=[], changed=[("}", ");")], removed=[]),
        replayed=SideObligations(added=[], changed=[], removed=[]))
    ok2, dropped2 = obligations_satisfied(noise2, "int x;\n")
    assert ok2 and dropped2 == []

    # identifier-bearing additions: STILL load-bearing (the real veto)
    real = Obligations(
        current=SideObligations(added=["  return cache_lookup(key);"],
                                changed=[], removed=[]),
        replayed=SideObligations(added=[], changed=[], removed=[]))
    ok3, dropped3 = obligations_satisfied(real, "int x;\n")
    assert not ok3 and any("cache_lookup" in d for d in dropped3)

    # an identifier-bearing changed line reverted to base: still flagged
    real2 = Obligations(
        current=SideObligations(
            added=[], changed=[("int a = old();", "int a = new();")],
            removed=[]),
        replayed=SideObligations(added=[], changed=[], removed=[]))
    ok4, dropped4 = obligations_satisfied(real2, "int a = old();\n")
    assert not ok4 and any("reverted to base" in d for d in dropped4)


def test_rr20_70_multiline_change_not_false_flagged_as_revert():
    """RR20-70 (fails pre-fix): the changed-pair guard tested
    new.strip() against `present` — a set of SINGLE lines — so a
    multi-line replacement could NEVER be found there, and a common
    base line ("return 0;") duplicated anywhere else in the file
    made the conjunction fire: the FAITHFUL resolution was vetoed as
    'reverted to base'. Any line of the new content present anywhere
    now satisfies the not-reverted leg; single-line pairs are
    byte-identical to the previous exact-line test."""
    from capybase.obligations import Obligations, SideObligations, obligations_satisfied

    obls = Obligations(
        current=SideObligations(
            added=[], changed=[("  return 0;", "  log_exit();\n  return 0;")],
            removed=[]),
        replayed=SideObligations(added=[], changed=[], removed=[]))
    # the resolution carries the two-line block; an UNRELATED
    # "return 0;" lives elsewhere in the file
    resolved = ("int helper(void) {\n"
                "  log_exit();\n"
                "  return 0;\n"
                "}\n"
                "int other(void) {\n"
                "  return 0;\n"
                "}\n")
    ok, dropped = obligations_satisfied(obls, resolved)
    assert ok, dropped
    # control: a REAL revert — none of the new content's lines
    # anywhere — still flags. (When the multi-line new EMBEDS the old
    # line, as "log_exit();\nreturn 0;" embeds "return 0;", a revert
    # is indistinguishable from the faithful resolution at line-set
    # granularity — the obligations carry no hunk coordinates, and
    # the pre-fix code caught that shape only by the multiline
    # accident that produced this round's false positive.)
    obls2 = Obligations(
        current=SideObligations(
            added=[], changed=[("  return 0;", "  log_exit();\n  return -1;")],
            removed=[]),
        replayed=SideObligations(added=[], changed=[], removed=[]))
    resolved_revert = ("int helper(void) {\n"
                       "  return 0;\n"
                       "}\n"
                       "int other(void) {\n"
                       "  return 0;\n"
                       "}\n")
    ok2, dropped2 = obligations_satisfied(obls2, resolved_revert)
    assert not ok2 and any("reverted to base" in d for d in dropped2)


def test_rr27_11_malformed_refined_falls_back_and_whole_line_scoping_stands():
    """RR27-11 (Leg A + the None door adopted — fails pre-fix; Leg B
    part 1 REJECTED OBSERVATION-FALSE): (A) extract_obligations'
    contract says NEVER RAISES, but the refined unpack was bare — a
    dict/wrong-length/str/int refined_sides crashed it (probe
    pre-fix: ValueError 'too many values to unpack'). Only a
    3-element list/tuple refines; every other shape falls back to
    the raw side texts. (None) obligations_satisfied(None) reads as
    no lines instead of AttributeError.

    LEG B part 1 (file-wide revert false alarm) REJECTED: the
    report's own probe does not reproduce — `present` holds whole
    STRIPPED LINES, so a comment prefix ('# note: default timeout =
    30') can never equal 'timeout = 30' (live: (True, [])). The
    reproducible shape needs the old line as an EXACT whole line
    elsewhere — and that input is byte-identical, at this layer, to
    a GENUINE revert (the model keeping base at the site): the
    function sees only the resolved text, no spans. Pardoning the
    duplicate shape would blind the genuine-revert detection this
    check exists for (pinned by test_validator_flags_reverted_
    edit); the conservative direction stands, frozen here."""
    from unittest.mock import Mock
    from capybase.obligations import (
        Obligations, SideObligations, extract_obligations,
        obligations_satisfied,
    )

    # Leg A: every malformed shape extracts (pre-fix: crash on the
    # dict) — fallback to raw texts, empty obligations for empties
    for shape in ({"current": "a", "base": "b", "replayed": "c",
                   "extra": "d"},
                  ["x"], "cbr", 7, None):
        unit = Mock(refined_sides=shape,
                    base=Mock(text="b\n"), current=Mock(text="c\n"),
                    replayed=Mock(text="r\n"))
        o = extract_obligations(unit)      # never raises
        assert isinstance(o, Obligations)
    # a WELL-FORMED refined triple still refines (control: the
    # replace is classified as CHANGED, per _side_obligations' law)
    unit3 = Mock(refined_sides=("c", "b", "r"),
                 base=Mock(text="other\n"), current=Mock(text="c"),
                 replayed=Mock(text="r"))
    o3 = extract_obligations(unit3)
    assert o3.current.changed == [("b", "c")]

    # the None door
    obls = Obligations(current=SideObligations(
        changed=[("x = 1", "x = 2")]),
        replayed=SideObligations())
    assert obligations_satisfied(obls, None) == (True, [])

    # Leg B freeze: whole-line scoping — the report's comment-prefix
    # example NEVER trips; the genuine revert still catches
    obls2 = Obligations(
        current=SideObligations(changed=[("timeout = 30",
                                          "timeout = 45")]),
        replayed=SideObligations(changed=[("timeout = 30",
                                           "timeout = 90")]))
    composite = "timeout = min(45, 90)\n# note: default timeout = 30"
    assert obligations_satisfied(obls2, composite) == (True, [])
    assert obligations_satisfied(obls2, "timeout = 30")[0] is False
