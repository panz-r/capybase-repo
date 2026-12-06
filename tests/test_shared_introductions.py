"""Tokens both sides introduce, and what the flow does with them.

A conflict where each side adds a member of an enumerated family and both
sides pick the same number: the union of the two lines compiles, and no
check sees that two tags share a value. The resolve prompt asked for that
union twice over ("union them", "preserve each side's changes
independently"), and the obligation check read a line that kept its name
but changed the number exactly as it reads a line that was dropped.

The derivation here is a fact about the text, nothing more: a token that
stands in both sides' additions and in neither the base nor the rest of
the file. Whether the two additions can share it is the model's to judge.
"""
from __future__ import annotations

from capybase.conflict_model import ContextBundle, ConflictSide, ConflictUnit
from capybase.obligations import (
    Obligations,
    SideObligations,
    extract_obligations,
    obligations_satisfied,
    shared_introductions,
)

BEFORE = (
    "#define KIND_INT      (-7)  /* an integer */\n"
    "#define KIND_REAL     (-8)  /* a real */\n"
)
AFTER = (
    "#define KIND_BLOB     (-9)  /* a blob */\n"
    "#define KIND_LEN      (-10) /* a length */\n"
)
TABLE = "#define KIND_TABLE    (-20) /* a table handle */\n"
CONTEXT = "#define KIND_CONTEXT  (-20) /* a call context handle */\n"


def _marked(cur: str = TABLE, rep: str = CONTEXT, *, after: str = AFTER,
            head: str = "<<<<<<< HEAD\n") -> str:
    return BEFORE + head + cur + "=======\n" + rep + ">>>>>>> topic\n" + after


def _unit(cur: str = TABLE, rep: str = CONTEXT, *, base: str = "",
          original: str | None = None, span=(2, 6)) -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path="src/argkinds.h", language="c",
        conflict_type="UU", unit_id="h", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=_marked(cur, rep) if original is None else original,
        marker_span=span,
    )


# ---------------------------------------------------------------------------
# the derivation
# ---------------------------------------------------------------------------


def test_a_number_both_sides_introduce_is_shared():
    assert shared_introductions(_unit()) == frozenset({"-20"})


def test_a_number_one_side_introduces_alone_is_not_shared():
    other = "#define KIND_CONTEXT  (-21) /* a call context handle */\n"
    assert shared_introductions(_unit(rep=other)) == frozenset()


def test_a_number_the_rest_of_the_file_already_holds_is_not_shared():
    after = AFTER + "#define KIND_PAD      (-20) /* padding, set elsewhere */\n"
    assert shared_introductions(_unit(original=_marked(after=after))) == frozenset()


def test_a_number_the_base_holds_is_not_shared():
    base = "#define KIND_OLD      (-20) /* retired */\n"
    assert shared_introductions(_unit(base=base)) == frozenset()


def test_a_number_inside_a_comment_is_not_an_introduction():
    cur = "#define KIND_TABLE    (-20) /* it was -99 once */\n"
    rep = "#define KIND_CONTEXT  (-20) /* it was -99 once, too */\n"
    assert shared_introductions(_unit(cur, rep)) == frozenset({"-20"})


def test_a_name_both_sides_introduce_is_shared():
    cur = "    keep_handle(win);\n    return 0;\n"
    rep = "    keep_handle(doc);\n"
    assert shared_introductions(_unit(cur, rep)) == frozenset({"keep_handle"})


def test_with_no_file_text_every_token_the_two_lines_share_is_an_introduction():
    """The derivation is textual and nothing else: with only an empty base
    known, even the keyword both lines are written with is shared."""
    assert shared_introductions(_unit(original="")) == frozenset({"-20", "define"})


def test_a_stand_in_unit_that_lacks_its_sides_yields_nothing():
    from types import SimpleNamespace as NS
    assert shared_introductions(NS()) == frozenset()


# ---------------------------------------------------------------------------
# the obligations carry them
# ---------------------------------------------------------------------------


def test_extract_obligations_carries_the_shared_introductions():
    ob = extract_obligations(_unit())
    assert ob.shared == frozenset({"-20"})
    assert [ln.strip() for ln in ob.current.added] == [TABLE.strip()]


def test_obligations_built_by_hand_have_no_shared_introductions():
    ob = Obligations(current=SideObligations(added=["x = -20"]),
                     replayed=SideObligations(added=["y = -20"]))
    assert ob.shared == frozenset()


# ---------------------------------------------------------------------------
# the check: a line kept with a shared token changed is carried, not dropped
# ---------------------------------------------------------------------------

UNION = TABLE + CONTEXT
RENUMBERED = TABLE + "#define KIND_CONTEXT  (-21) /* a call context handle */\n"
RENUMBERED_TABLE = "#define KIND_TABLE    (-21) /* a table handle */\n" + CONTEXT


def test_the_union_is_carried_as_before():
    assert obligations_satisfied(extract_obligations(_unit()), UNION) == (True, [])


def test_a_line_kept_with_the_shared_number_changed_is_carried():
    ob = extract_obligations(_unit())
    assert obligations_satisfied(ob, RENUMBERED) == (True, [])
    assert obligations_satisfied(ob, RENUMBERED_TABLE) == (True, [])


def test_a_line_that_is_gone_is_still_dropped():
    ob = extract_obligations(_unit())
    ok, dropped = obligations_satisfied(ob, TABLE)
    assert ok is False
    assert dropped == [
        "REPLAYED added: #define KIND_CONTEXT (-20) /* a call context handle */"]


def test_a_line_changed_in_something_else_is_still_dropped():
    renamed = TABLE + "#define KIND_CALL     (-21) /* a call context handle */\n"
    ob = extract_obligations(_unit())
    ok, dropped = obligations_satisfied(ob, renamed)
    assert ok is False and len(dropped) == 1 and dropped[0].startswith("REPLAYED added: ")


def test_the_shared_number_must_be_in_the_line_that_changed():
    """The relaxation is per line: the number moved to another line of the
    resolution while the added line itself is gone reads as the drop it is."""
    moved = TABLE + "#define KIND_CONTEXT  (KIND)\n#define KIND (-21)\n"
    ob = extract_obligations(_unit())
    ok, dropped = obligations_satisfied(ob, moved)
    assert ok is False and len(dropped) == 1


def test_without_shared_introductions_the_exact_line_law_stands():
    ob = Obligations(current=SideObligations(added=[TABLE.strip()]),
                     replayed=SideObligations(added=[CONTEXT.strip()]))
    ok, dropped = obligations_satisfied(ob, RENUMBERED)
    assert ok is False and len(dropped) == 1


def test_the_validator_passes_the_renumbered_resolution():
    from capybase.conflict_model import CandidateResolution
    from capybase.verification import (
        ObligationValidator,
        VerificationContext,
        ValidationConfig,
    )

    unit = _unit()
    cand = CandidateResolution(candidate_id="t", unit_id="h", model_name="test",
                               prompt_version="v", resolved_text=RENUMBERED)
    res = ObligationValidator().verify(VerificationContext(
        unit=unit, candidate=cand, config=ValidationConfig()))
    assert res.passed and res.features["dropped_obligation"] is False

    gone = CandidateResolution(candidate_id="t", unit_id="h", model_name="test",
                               prompt_version="v", resolved_text=TABLE)
    res = ObligationValidator().verify(VerificationContext(
        unit=unit, candidate=gone, config=ValidationConfig()))
    assert not res.passed and res.features["dropped_replayed_obligation"] is True


# ---------------------------------------------------------------------------
# the resolve prompt
# ---------------------------------------------------------------------------


def _prompt(unit: ConflictUnit) -> str:
    from capybase.resolution_engine import build_resolve_prompt
    return build_resolve_prompt(unit, ContextBundle(primary_text=unit.original_worktree_text))


def test_the_prompt_states_what_both_sides_introduce():
    prompt = _prompt(_unit())
    assert "SHARED INTRODUCTIONS" in prompt and "-20" in prompt
    assert "in neither BASE nor the rest of this file" in prompt
    # the two sentences that asked for the union whatever the additions
    # shared do not stand beside it
    assert "preserve each side's changes independently." not in prompt
    assert "imports are additive" not in prompt


def test_the_prompt_is_unchanged_where_nothing_is_shared():
    other = "#define KIND_CONTEXT  (-21) /* a call context handle */\n"
    prompt = _prompt(_unit(rep=other))
    assert "SHARED INTRODUCTIONS" not in prompt
    assert "preserve each side's changes independently." in prompt
    assert "union them (imports are additive; keep every side's adds)" in prompt
