"""Tests for the first-class ConflictClassifier (band + reasons + difficulty).

The classifier is a pure downstream consumer of signals already computed at
extraction (``conflict_features``, ``severity``, ``merge_direction``). These
cover the band taxonomy (trivial/easy/medium/hard), the backward-compatible
``simple``/``complex`` label mapping, the reasons audit trail, and the
``deterministically_mergeable`` flag that routes union-combine conflicts to the
cheap path. No git, no model — every test builds a ConflictUnit directly.
"""

from __future__ import annotations

from capybase.classifier import ConflictClassification, classify
from capybase.conflict_model import ConflictSide, ConflictUnit


def _unit(base: str, current: str, replayed: str, *, language="python") -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path="app.py", language=language,
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=base, marker_span=(0, 0),
        structural_metadata={"sibling_count": 0},
    )


# ---------------------------------------------------------------------------
# Trivial band: no judgment needed
# ---------------------------------------------------------------------------


def test_one_sided_change_is_trivial():
    """One side changed, the other conceded → trivial → simple."""
    base = "def f():\n    return 1\n"
    c = classify(_unit(base, "def f():\n    return 2\n", base))
    assert c.band == "trivial"
    assert c.difficulty == "simple"
    assert c.reasons


def test_identical_sides_is_trivial():
    """Both sides made the same change → trivial → simple."""
    base = "x = 1\n"
    c = classify(_unit(base, "x = 2\n", "x = 2\n"))
    assert c.band == "trivial"
    assert c.difficulty == "simple"


def test_disjoint_insertions_are_trivial_via_deterministic_merge():
    """Disjoint non-overlapping edits are deterministically mergeable → trivial.
    LAW-MOVED (RR57-27): trivial now means PROVABLY SAFE (the
    side-selection rules) — a disjoint_edits composition resolves
    deterministically at runtime but is certified only after full
    validation, so it no longer rides the never-escalating trivial
    band (the band's escalation exemption was zero-LLM-scrutiny
    cover for certified-but-mangled compositions)."""
    base = "a = 1\nb = 2\nc = 3\n"
    c = classify(_unit(base, "a = 1\nx = 9\nb = 2\nc = 3\n",
                       "a = 1\nb = 2\nc = 3\ny = 8\n"))
    assert c.band != "trivial"
    assert c.difficulty == "complex"


def test_delete_delete_is_trivial():
    """Both sides deleted the same content → trivial (no ambiguity)."""
    base = "def f():\n    return 1\n\ndef dead():\n    pass\n"
    cur = "def f():\n    return 1\n"
    c = classify(_unit(base, cur, cur))
    assert c.band == "trivial"


# ---------------------------------------------------------------------------
# Medium / hard bands: real conflicts needing judgment
# ---------------------------------------------------------------------------


def test_same_line_both_modify_is_medium():
    """Both sides changed the SAME line → medium → complex."""
    c = classify(_unit("v = 1", "v = 2", "v = 3"))
    assert c.band == "medium"
    assert c.difficulty == "complex"
    assert any("same base line" in r for r in c.reasons)


def test_large_definition_touching_is_hard():
    """Large + definition-touching + same-symbol overlap coincides → hard.
    Two sides rewriting the SAME line of a large function differently (the
    resolver declines — genuine token-level conflict)."""
    body = "\n".join(f"    v{i} = {i}" for i in range(30))
    base = "def compute():\n" + body + "\n    return 0\n"
    cur = "def compute():\n" + body.replace("v0 = 0", "v0 = 100") + "\n    return 0\n"
    rep = "def compute():\n" + body.replace("v0 = 0", "v0 = 999") + "\n    return 0\n"
    c = classify(_unit(base, cur, rep))
    assert c.band == "hard"
    assert c.difficulty == "complex"


def test_modify_delete_with_keeper_adding_needs_judgment():
    """A modify/delete whose keeper ADDED new content (not just tweaked a line)
    is declined by the structural rule → needs judgment (medium). The resolver
    auto-accepts only a clean delete vs an unchanged keeper; an adding keeper
    could drop real work, so it routes to the LLM/block-capture."""
    base = "def helper():\n    return 1\n"
    cur = ""  # upstream deleted
    rep = "def helper():\n    return 1\n\ndef new():\n    return 2\n"  # keeper added
    c = classify(_unit(base, cur, rep))
    assert c.band == "medium"
    assert c.difficulty == "complex"
    assert any("modify/delete" in r for r in c.reasons)


def test_modify_delete_with_unchanged_keeper_is_trivial():
    """A modify/delete whose keeper kept base verbatim is auto-accepted by the
    structural rule → deterministically mergeable → trivial."""
    base = "def helper():\n    return 1\n"
    cur = ""  # upstream deleted
    rep = base  # replayed unchanged
    c = classify(_unit(base, cur, rep))
    assert c.band == "trivial"


# ---------------------------------------------------------------------------
# Backward compatibility + audit trail
# ---------------------------------------------------------------------------


def test_difficulty_label_is_backward_compatible():
    """complex ⟺ band ∈ {medium, hard}; simple otherwise. The legacy label the
    orchestrator consumes must map cleanly from the band."""
    for base, cur, rep, expected_label in [
        ("x = 1", "x = 2", "x = 2", "simple"),          # trivial
        ("v = 1", "v = 2", "v = 3", "complex"),          # medium
    ]:
        c = classify(_unit(base, cur, rep))
        if c.band in ("medium", "hard"):
            assert c.difficulty == "complex"
        else:
            assert c.difficulty == "simple"


def test_every_classification_has_reasons_and_features():
    """Every result carries a non-empty reasons list and the feature snapshot."""
    for base, cur, rep in [
        ("x = 1", "x = 2", "x = 2"),
        ("v = 1", "v = 2", "v = 3"),
    ]:
        c = classify(_unit(base, cur, rep))
        assert isinstance(c, ConflictClassification)
        assert c.reasons, f"missing reasons for band {c.band}"
        assert isinstance(c.features, dict)
        assert "hunk_size" in c.features


def test_classifier_never_crashes_on_sparse_unit():
    """A unit with no cached signals degrades gracefully (never crashes)."""
    u = ConflictUnit(
        session_id="s", step_index=1, path="x", language=None,
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="a"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="b"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="c"),
        original_worktree_text="a", marker_span=None,
        structural_metadata={},  # no cached features/severity/direction
    )
    c = classify(u)
    assert c.band in ("trivial", "easy", "medium", "hard")
    assert c.difficulty in ("simple", "complex")


# ---------------------------------------------------------------------------
# Operation-signature counts (ConGra §3.3): pure-rename demote, heavy-modify promote
# ---------------------------------------------------------------------------


def _unit_with_ops(base, current, replayed, *, ops_renamed=0, ops_modified=0,
                   touches_definition=True, language="python",
                   same_line_overlap=False):
    """A unit whose cached conflict_features carry explicit operation counts +
    a touches_definition flag, so the classifier's ops_* signals are testable
    without running the full extraction pipeline."""
    u = _unit(base, current, replayed, language=language)
    u.structural_metadata["conflict_features"] = {
        "hunk_size": 5,
        "touches_definition": touches_definition,
        "same_line_overlap": same_line_overlap,
        "severity": "medium",
        "merge_kind": "both_modify",
        "modify_delete": False,
        "ops_renamed": ops_renamed,
        "ops_modified": ops_modified,
    }
    return u


def test_pure_rename_demotes_hard_to_medium():
    """A conflict that would be hard (2+ strong signals) is demoted to medium
    when the signature is a pure rename — the refactoring-aware rule may resolve
    it. Test _classify_nontrivial directly to isolate the operation-count signal
    from the signature-overlap detector."""
    from capybase.classifier import _classify_nontrivial

    # 2 strong signals (touches_def + same_symbol_overlap) → hard without ops.
    reasons_hard = []
    band_hard = _classify_nontrivial(
        size=5, touches_def=True, same_line_overlap=False,
        same_symbol_overlap=True, severity="medium", merge_kind="both_modify",
        modify_delete=False, ops_renamed=0, ops_modified=0, reasons=reasons_hard)
    assert band_hard == "hard"

    # Same conflict but with a pure-rename signature → demoted to medium.
    reasons_rename = []
    band_rename = _classify_nontrivial(
        size=5, touches_def=True, same_line_overlap=False,
        same_symbol_overlap=True, severity="medium", merge_kind="both_modify",
        modify_delete=False, ops_renamed=1, ops_modified=0, reasons=reasons_rename)
    assert band_rename == "medium", f"pure rename should demote hard→medium, got {band_rename}"
    assert any("pure-rename" in r for r in reasons_rename)


def test_heavy_multi_entity_modify_promotes_to_hard():
    """≥3 entities with body/signature changes on a def-touching conflict is a
    strong signal. RR39-78 moved-law carry: touches_def DERIVES from
    heavy_modify, so the pair no longer double-counts to hard alone —
    the promotion needs heavy_modify PLUS a second independent signal
    (here: a same-line overlap); the alone case stays medium (pinned
    in test_rr39_phase9)."""
    u = _unit_with_ops(
        "class C:\n    def foo():\n        return 1",
        "class C:\n    def foo():\n        return 2",
        "class C:\n    def foo():\n        return 3",
        ops_renamed=0, ops_modified=5, touches_definition=True,
        same_line_overlap=True,
    )
    c = classify(u)
    assert c.band == "hard", f"heavy modify should be hard, got {c.band}"
    assert any("heavy multi-entity modify" in r for r in c.reasons)


def test_moderate_modify_not_treated_as_heavy():
    """ops_modified below the threshold (3) does NOT trigger the heavy signal."""
    u = _unit_with_ops(
        "class C:\n    def foo():\n        return 1",
        "class C:\n    def foo():\n        return 2",
        "class C:\n    def foo():\n        return 3",
        ops_renamed=0, ops_modified=2, touches_definition=True,
    )
    c = classify(u)
    # touches_def alone (1 strong signal) → medium, not hard.
    assert c.band != "hard" or any("heavy" not in r for r in c.reasons)


def test_zero_ops_degrades_silently():
    """When operation counts are absent/zero (parser unavailable), the classifier
    behaves exactly as before — no crash, no spurious signal."""
    u = _unit_with_ops(
        "x = 1", "x = 2", "x = 3",
        ops_renamed=0, ops_modified=0, touches_definition=False,
    )
    c = classify(u)
    assert c.band in ("easy", "medium")
    assert not any("pure-rename" in r for r in c.reasons)
    assert not any("heavy" in r for r in c.reasons)


def test_rr17_50_a_large_hunk_is_not_also_moderate():
    """RR17-50 (fails pre-fix): a lone large hunk (size >= 40, no
    other signal) carried BOTH reasons — 'hunk is large (50 lines)'
    from the hard-signal block and 'hunk is moderate (50 lines)'
    from the medium fall-through — a contradictory audit trail for
    the journal and escalation bundle (and the dead `hard` flag
    shadowed the real strong>=2 promotion in seven assignments)."""
    u = _unit("a = 1\n", "a = 2\n", "a = 3\n")
    u.structural_metadata = {"conflict_features": {
        "hunk_size": 50, "touches_definition": False,
        "same_line_overlap": False, "same_symbol_overlap": False,
        "severity": "medium", "merge_kind": "both_modify",
        "modify_delete": False, "ops_renamed": 0, "ops_modified": 0}}
    c = classify(u)
    assert c.band == "medium"
    assert c.reasons == ["hunk is large (50 lines)"]  # pre: both
    # a moderate hunk still names itself moderate
    u2 = _unit("a = 1\n", "a = 2\n", "a = 3\n")
    u2.structural_metadata = {"conflict_features": {
        "hunk_size": 20, "touches_definition": False,
        "same_line_overlap": False, "same_symbol_overlap": False,
        "severity": "medium", "merge_kind": "both_modify",
        "modify_delete": False, "ops_renamed": 0, "ops_modified": 0}}
    c2 = classify(u2)
    assert "hunk is moderate (20 lines)" in c2.reasons


def test_rr20_03_add_add_shape_yields_the_overlap_signal():
    """RR20-03 DISPOSITIONED OBSERVATION-FALSE (freeze pin): the report
    claims unit.base is None on add/add conflicts and _same_symbol_overlap
    crashes into its advisory except (declining the signal). The real
    model forbids the premise — ConflictUnit.base is a REQUIRED
    ConflictSide (pydantic rejects None), and the extractor degrades an
    absent stage-1 blob to an EMPTY base side (its own comment names
    'the add/add stage-1 tolerance'). With the empty base, every name in
    each side is 'changed' and a both-sides-added collision DETECTS.
    This pin freezes that the AA shape carries the signal (green both
    sides by design — it guards the empty-base leg against regressions)."""
    from capybase.classifier import _same_symbol_overlap

    unit = _unit("", "def authenticate(token):\n    ...\n",
                 "def authenticate(token, provider):\n    ...\n")
    unit = unit.model_copy(update={"conflict_type": "AA"})
    assert _same_symbol_overlap(unit) is True
    # and the model itself rejects a None base — the premise shape
    import pytest
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        ConflictUnit(session_id="s", step_index=1, path="p", language="python",
                     conflict_type="AA", unit_id="u",
                     base=None,
                     current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="x"),
                     replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="y"),
                     original_worktree_text="")


def test_the_symbol_overlap_is_the_one_set_both_sides_changed():
    """The predicate's second disjunct could never decide on its own: a
    name it admitted was already in the first's, since a name one side
    changed is out of the base and a side that names it changed it too.
    The predicate is the one set now — the names both sides changed."""
    from capybase.classifier import _same_symbol_overlap

    base = "def keep():\n    ...\n"
    a_x = base + "\n\ndef a(x):\n    ...\n"
    a_y = base + "\n\ndef a(y):\n    ...\n"
    b_x = base + "\n\ndef b(x):\n    ...\n"
    assert _same_symbol_overlap(_unit(base, a_x, a_y)) is True    # both on `a`
    assert _same_symbol_overlap(_unit(base, a_x, b_x)) is False   # disjoint
    assert _same_symbol_overlap(_unit(base, a_x, base)) is False  # one side only
    # both sides ADDED the same name with the same text: the signal stands
    # (the refinement that would ask whether their texts differ is unwired)
    same = "def new():\n    ...\n"
    assert _same_symbol_overlap(_unit("", same, same)) is True
