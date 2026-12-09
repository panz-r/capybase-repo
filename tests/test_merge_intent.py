"""Tests for :mod:`capybase.merge_intent` — the pure core behind side
classification and silent-resurrection detection.

These exercise the logic directly with text fixtures (no git, no model),
including the real-world ``edit_file.rs`` shape: upstream deletes a test block
while the replayed branch keeps it (the modify/delete ambiguity), and the
silent-undo case where a clean merge resurrects deliberately-deleted code.
"""

from __future__ import annotations

from capybase.merge_intent import (
    ResurrectedBlock,
    classify_side,
    detect_resurrection,
    direction,
)


# ---------------------------------------------------------------------------
# classify_side
# ---------------------------------------------------------------------------


def test_classify_unchanged():
    base = "def f():\n    return 1\n"
    assert classify_side(base, base) == "unchanged"


def test_classify_deleted_empty_side():
    """The edit_file.rs shape: side is empty, base full → deleted."""
    base = "def a():\n    pass\n\ndef b():\n    pass\n"
    assert classify_side(base, "") == "deleted"


def test_classify_deleted_partial():
    """Side removed some base lines, added nothing → deleted."""
    base = "def a():\n    pass\n\ndef b():\n    pass\n"
    side = "def a():\n    pass\n"
    assert classify_side(base, side) == "deleted"


def test_classify_added():
    base = ""
    side = "def new():\n    return 1\n"
    assert classify_side(base, side) == "added"


def test_classify_added_from_near_empty():
    # Base near-empty, side grows it.
    base = "\n\n"
    side = "def new():\n    return 1\n"
    assert classify_side(base, side) == "added"


def test_classify_modified():
    """Side both removes and adds content → modified."""
    base = "def a():\n    return 1\n"
    side = "def a():\n    return 2\n\ndef b():\n    return 3\n"
    assert classify_side(base, side) == "modified"


def test_classify_replaced_same_size_is_modified():
    base = "x = 1\n"
    side = "x = 2\n"
    assert classify_side(base, side) == "modified"


def test_classify_both_empty_is_unchanged():
    assert classify_side("", "") == "unchanged"


# ---------------------------------------------------------------------------
# direction
# ---------------------------------------------------------------------------


def test_direction_modify_delete_current_deleted():
    """The real edit_file.rs case: upstream (current) deleted, replayed kept."""
    base = "    #[test]\n    fn brace_balance_passes() {\n        assert!(true);\n    }\n"
    current = ""  # upstream removed the whole block
    replayed = base  # replayed branch kept it verbatim
    d = direction(base, current, replayed)
    assert d.current == "deleted"
    assert d.replayed == "unchanged"
    assert d.kind == "modify_delete"
    assert d.deleting_side == "current"
    assert "CURRENT_UPSTREAM_SIDE DELETED" in d.summary


def test_direction_modify_delete_replayed_deleted():
    base = "    fn helper() {}\n"
    current = base
    replayed = ""
    d = direction(base, current, replayed)
    assert d.kind == "modify_delete"
    assert d.deleting_side == "replayed"
    assert "REPLAYED_COMMIT_SIDE DELETED" in d.summary


def test_direction_delete_delete():
    """Both sides deleted → delete_delete, not ambiguous, no deleting_side."""
    base = "def a():\n    pass\n\ndef b():\n    pass\n"
    d = direction(base, "", "")
    assert d.kind == "delete_delete"
    assert d.deleting_side is None


def test_direction_both_add():
    base = ""
    d = direction(base, "fn a() {}\n", "fn b() {}\n")
    assert d.kind == "both_add"
    assert d.deleting_side is None


def test_direction_both_modify():
    base = "def f():\n    return 1\n"
    d = direction(base, "def f():\n    return 2\n", "def f():\n    return 3\n")
    assert d.kind == "both_modify"
    assert d.current == "modified"
    assert d.replayed == "modified"


def test_direction_one_unchanged():
    base = "def f():\n    return 1\n"
    d = direction(base, base, "def f():\n    return 2\n")
    assert d.kind == "one_unchanged"
    assert d.replayed == "modified"


def test_direction_both_unchanged():
    base = "def f():\n    return 1\n"
    d = direction(base, base, base)
    assert d.kind == "both_unchanged"


# ---------------------------------------------------------------------------
# detect_resurrection
# ---------------------------------------------------------------------------


def test_detect_resurrection_block_back_whole():
    """Ours deleted a block; the merge result brought it back verbatim."""
    base = "fn a() {}\n\nfn dead() {\n    // old impl\n    do_thing();\n}\n\nfn c() {}\n"
    # ours removed the dead() block (the cleanup commit).
    ours = "fn a() {}\n\nfn c() {}\n"
    # result resurrects dead() — the silent undo.
    result = "fn a() {}\n\nfn dead() {\n    // old impl\n    do_thing();\n}\n\nfn c() {}\n"
    findings = detect_resurrection(base, ours, result, min_block_lines=3)
    assert len(findings) == 1
    f = findings[0]
    assert f.coverage >= 0.99
    assert "fn dead()" in f.text
    assert "do_thing()" in f.text


def test_detect_resurrection_none_when_deletion_held():
    """If the deletion held in the result, nothing is reported (safe case)."""
    base = "fn a() {}\n\nfn dead() {\n    do_thing();\n}\n\nfn c() {}\n"
    ours = "fn a() {}\n\nfn c() {}\n"
    result = ours  # deletion held
    assert detect_resurrection(base, ours, result) == []


def test_detect_resurrection_none_when_ours_deleted_nothing():
    base = "fn a() {}\n"
    assert detect_resurrection(base, base, base) == []


def test_detect_resurrection_ignores_small_blocks():
    """Blocks under min_block_lines are not flagged (coincidental reappearances)."""
    base = "fn a() {}\n}\n"  # one meaningful line
    ours = ""  # removed it
    result = base  # came back
    assert detect_resurrection(base, ours, result, min_block_lines=3) == []


def test_detect_resurrection_partial_coverage_filtered():
    """A block that only partially reappears (below threshold) is not flagged."""
    base = "\n".join(f"line {i}" for i in range(10))
    ours = ""  # all deleted
    # Result only resurrects 2 of the 10 lines → coverage ~0.2, below 0.85.
    result = "line 3\nline 4\n"
    assert detect_resurrection(base, ours, result, min_block_lines=3, min_coverage=0.85) == []


def test_detect_resurrection_sorted_largest_first():
    """Multiple deletions reported largest-first by block size.

    ``ours`` keeps the anchor lines (``fn a`` / ``fn c``) so the two deleted
    regions are separate maximal runs — otherwise the whole base is one
    contiguous delete and reports a single block.
    """
    big = [f"big {i}" for i in range(8)]
    small = [f"small {i}" for i in range(4)]
    base = "\n".join(["fn a"] + big + ["fn c"] + small + ["fn e"])
    # ours keeps the anchors, drops the two dead blocks → two delete regions.
    ours = "fn a\nfn c\nfn e"
    result = base  # both came back
    findings = detect_resurrection(base, ours, result, min_block_lines=3)
    assert len(findings) == 2
    assert findings[0].block_line_count >= findings[1].block_line_count
    assert "big 0" in findings[0].text


def test_detect_resurrection_replace_not_treated_as_deletion():
    """A modification (replace) is not a clean deletion — not flagged."""
    base = "def old():\n    return 1\n\ndef other():\n    return 2\n"
    # ours rewrote old() → a replace, not a clean delete.
    ours = "def new():\n    return 1\n\ndef other():\n    return 2\n"
    # result keeps old() — but since ours didn't *cleanly delete* it, no flag.
    result = base
    findings = detect_resurrection(base, ours, result, min_block_lines=3)
    assert findings == []


def test_side_preservation_semantics():
    """The ONE preservation judge (EXTEND-94d lift) — the orchestrator's
    wholesale-winner floor and the eval's WORKING classification both
    delegate here; its semantics are pinned so the mirror cannot drift."""
    from capybase.merge_intent import side_preservation
    base = "a = 1\nb = 2\nc = 3\n"
    side = "a = 1\nb = 22\nd = 4\n"          # changed b, added d, removed c
    # output preserves the changed line and the addition, honors the removal
    assert side_preservation(base, side, "a = 1\nb = 22\nd = 4\n") == 1.0
    # output reverts b (old b present) but keeps d and the removal. A
    # CHANGED line counts in BOTH buckets (difflib `replace` routes the new
    # line to added and the old line to deleted): added={b22,d} (1/2 ok),
    # deleted={b,c} (1/2 ok) -> 2/4.
    assert side_preservation(base, side, "a = 1\nb = 2\nd = 4\n") == 0.5
    # indentation drift doesn't dent membership (whitespace-normalized)
    assert side_preservation(base, side, "a = 1\n    b = 22\nd = 4\n") == 1.0
    # an unchanged side has nothing to preserve -> None (WORKING vacuous)
    assert side_preservation(base, base, "x\n") is None
    # the deletion side of a delete-vs-rewrite: side deleted c; output kept
    # everything incl. c -> 0.0 (nothing preserved)
    assert side_preservation(base, "a = 1\nb = 2\n", "a = 1\nb = 2\nc = 3\n") == 0.0


def test_side_preservation_orchestrator_and_eval_delegates_agree():
    """The consistency contract: the orchestrator floor's helper and the
    harness judge are the SAME function now — pin that both entry points
    route to merge_intent.side_preservation (guards a future re-split)."""
    from capybase.merge_intent import side_preservation
    from capybase.orchestrator import _side_preservation as orch_pres
    base, side, out = "x = 1\n", "x = 2\ny = 3\n", "x = 2\ny = 3\n"
    assert orch_pres(base, side, out) == side_preservation(base, side, out) == 1.0
    import importlib.util, sys as _sys
    from pathlib import Path as _P
    # RR51-08: derived from the repo root (the old /w/capybase/...
    # literal failed loudly on any other checkout), skipped when the
    # harness script is absent rather than crashing exec_module
    _lerw = _P(__file__).resolve().parent.parent / "scripts" / \
        "live_eval_realworld.py"
    if not _lerw.exists():
        import pytest as _pytest
        _pytest.skip(f"live_eval_realworld.py absent at {_lerw}")
    spec = importlib.util.spec_from_file_location(
        "lerw_delegate_check", str(_lerw))
    mod = importlib.util.module_from_spec(spec)
    _sys.modules[spec.name] = mod  # dataclass resolution needs registration
    spec.loader.exec_module(mod)
    assert mod._side_preservation(base, side, out) == side_preservation(base, side, out)


def test_rr21_50_scaffold_uses_the_canonical_marker_spans():
    """RR21-50 (fails pre-fix): the hand-rolled marker scan matched
    any '======='-prefixed line — an RST/Markdown section underline
    (13 '=') inside the hunk armed past_sep early, and a quoted
    '>>>>>>> note' marker line then CLOSED the hunk mid-dispute:
    the divider, the replayed side, and the closing marker all
    leaked into the scaffold as 'undisputed' bytes (probe pre-fix:
    3 dispute lines certified), and scaffold_share then rejected
    correct resolutions for omitting bytes that were never
    undisputed. The CANONICAL parser's spans (exact-7 divider,
    diff3-aware — _relevant_scaffold_lines' own law) decide now."""
    from capybase.merge_intent import conflict_scaffold_lines
    text = ("Undisputed preamble\n"
            "<<<<<<< HEAD\n"
            "Heading\n"
            "=============\n"          # 13 '=' — NOT a divider
            ">>>>>>> note: quoted marker example\n"
            "=======\n"                 # the real, exact-7 divider
            "Replayed side content\n"
            ">>>>>>> branch\n"
            "Undisputed trailing\n")
    assert conflict_scaffold_lines(text) == [
        "Undisputed preamble", "Undisputed trailing", ""]
    # controls: no hunks — everything is scaffold; a plain conflict
    # unchanged; an RST underline in UNDISPUTED text stays scaffold.
    # The trailing "" is the split("\n") grid's phantom cell after the
    # final newline (the axis the marker spans themselves speak).
    assert conflict_scaffold_lines("a\nb\nc") == ["a", "b", "c"]
    assert conflict_scaffold_lines(
        "pre\n<<<<<<< H\ncur\n=======\nrep\n>>>>>>> b\npost\n") == \
        ["pre", "post", ""]
    assert conflict_scaffold_lines("Title\n=====\nbody\n") == \
        ["Title", "=====", "body", ""]


def test_scaffold_seats_number_lines_on_the_marker_span_grid():
    """(fails pre-fix): the marker parser numbers its hunk spans on the
    ``split("\\n")`` grid, while the scaffold seats enumerated
    ``splitlines()`` — which also tears at a form feed, a vertical tab,
    a lone CR and the Unicode line separators. A form feed riding inside
    a scaffold line ABOVE the hunk shifted every later index, so the
    hunk exclusion cut a real scaffold line out of the list and let the
    hunk's own dispute lines through as 'undisputed' bytes — the class
    the composition guard's wholesale builder already fixed by splicing
    on the marker-span axis."""
    from capybase.merge_intent import (
        conflict_excess_share,
        conflict_scaffold_lines,
        _relevant_scaffold_lines,
    )
    text = ("alpha\n"
            "\x0cbeta\n"               # one line on the \n grid
            "<<<<<<< a\n"
            "A1\n"
            "=======\n"
            "B1\n"
            ">>>>>>> b\n"
            "omega\n")
    scaffold = conflict_scaffold_lines(text)
    assert scaffold == ["alpha", "\x0cbeta", "omega", ""]
    relevant = _relevant_scaffold_lines(text)
    assert relevant == ["alpha", "\x0cbeta", "omega", ""]
    # the excess metric shares the seat: the scaffold set must hold the
    # real line, so 'beta' in the output is NOT alien content
    assert conflict_excess_share(text, "beta\nA1\n") == 0.0


def test_rr26_19_substantive_base_appends_are_modifications_and_nan_blinds_no_more():
    """RR26-19 (fails pre-fix on both legs): (A) classify_side returned
    "added" for ANY deleted==0/added>0 shape — a 1-line append onto a
    100-line base read as a pure addition, direction said both_add
    ("no shared base in this block") while the block WAS 100 lines of
    shared base, and the resolver routed a two-sided append on
    substantive code to the INSERTION UNION rule. The blueprint's hard
    nb_base==0 rule was CALIBRATED: it would have demoted the house's
    own sbcr canonical (a 1-line import base, both sides appending one
    import) to both_modify and rerouted it away from the union rule —
    "added" now requires a NEAR-EMPTY base (≤2 nonblank lines, the
    docstring's own "empty/near-empty"); anything more keeps its base
    identity and an append is a modification. (B) a NaN/inf
    min_coverage failed every cov >= threshold comparison in IEEE-754
    — detect_resurrection returned [] and resurrection went BLIND with
    no error named; a non-finite threshold now reads as "no configured
    opinion" (the documented 0.85 default carries) and finite values
    clamp to the ratio's domain."""
    from capybase.merge_intent import detect_resurrection

    # Leg A: the report's victim — a 100-line base appended on both
    # sides is a BOTH_MODIFY (pre-fix: both_add, "no shared base")
    base = "\n".join(f"line_{i}" for i in range(100))
    d = direction(base, base + "\nline_new_1", base + "\nline_new_2")
    assert d.kind == "both_modify"
    assert classify_side(base, base + "\nline_new_1") == "modified"

    # the near-empty boundary: ≤2 nonblank base lines stay additions
    # (the sbcr canonical's shape), 3+ become modifications
    assert classify_side("import os\n", "import os\nimport sys\n") \
        == "added"
    assert classify_side("a\nb", "a\nb\nc") == "added"
    assert classify_side("a\nb\nc", "a\nb\nc\nd") == "modified"
    # empty-base additions unchanged (control)
    assert classify_side("", "def new():\n    pass\n") == "added"
    # the house canonical still routes both_add
    assert direction("import os\n", "import os\nimport sys\n",
                     "import os\nimport json\n").kind == "both_add"

    # Leg B: a NaN threshold no longer blinds the detector (pre-fix:
    # [] on a full resurrection), inf reads the same "no configured
    # opinion" (the default carries), and out-of-domain finite values
    # clamp to [0, 1] — pinned on a PARTIAL resurrection (cov 0.75):
    # 2.5 clamps to 1.0 and fires nothing, -1.0 clamps to 0.0 and
    # finds, 0.5 (in-domain) finds
    text = "a\nb\nc\nd"
    assert len(detect_resurrection(text, "", text,
                                   min_coverage=float("nan"))) == 1
    assert len(detect_resurrection(text, "", text,
                                   min_coverage=float("inf"))) == 1
    partial = "a\nb\nc\nother"
    assert len(detect_resurrection(text, "", partial,
                                   min_coverage=2.5)) == 0
    assert len(detect_resurrection(text, "", partial,
                                   min_coverage=0.5)) == 1
    assert len(detect_resurrection(text, "", partial,
                                   min_coverage=-1.0)) == 1
