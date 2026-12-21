"""REVIEW-REPORT-17 / Round 29 Phase 9a — the HIGH pair plus the
hygiene pair: the deletion-blind entity walk (RR29-42), gcc's insertion
fixit encoding (43), the type remover's declaration guard (44), and
the per-file undeclared-allowance history (45)."""

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _unit(base, cur, rep):
    from capybase.conflict_model import ConflictSide, ConflictUnit
    return ConflictUnit(
        session_id="s", step_index=1, path="m.py", language="python",
        unit_id="m.py:1:0",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=base)


def test_rr29_42_both_sides_deletion_does_not_resurrect():
    """RR29-42 (fails pre-fix): both sides delete `audit` and each adds
    its own method — detect_renames_2way's removed set is rename-only
    by contract, so the walk's else branch re-emitted the deleted base
    entity verbatim: dead code resurrected in a compiling candidate."""
    from capybase.structural_resolver import _try_entity_disjoint
    base = ("class Svc:\n"
            "    def load(self):\n        return 1\n\n"
            "    def save(self):\n        return 2\n\n"
            "    def audit(self):\n        return 3\n")
    cur = base.replace(
        "    def audit(self):\n        return 3\n",
        "    def debug_a(self):\n        return 9\n")
    rep = base.replace(
        "    def audit(self):\n        return 3\n",
        "    def debug_b(self):\n        return 8\n")
    out = _try_entity_disjoint(_unit(base, cur, rep))
    assert out is not None, "the disjoint merge should still fire"
    assert "def audit" not in out, out
    assert "debug_a" in out and "debug_b" in out
    # control: no deletions — disjoint additions still merge
    cur2 = base + "    def debug_a(self):\n        return 9\n"
    rep2 = base + "    def debug_b(self):\n        return 8\n"
    out2 = _try_entity_disjoint(_unit(base, cur2, rep2))
    assert out2 is not None and "def audit" in out2
    # one-side deletion keeps the established replace contract (the
    # RR-N-22 pins): the deleting side replaced it, the other still
    # carries the entity — the conservative keep, nothing lost
    cur3 = base + "    def extra(self):\n        return 7\n"
    out3 = _try_entity_disjoint(_unit(base, cur3, rep))
    assert out3 is not None and "def audit" in out3


def test_rr29_43_gcc_insertion_fixit_splices_exactly():
    """RR29-43 (fails pre-fix): gcc encodes an insertion as start col
    = end col + 1 ({11:11-11:10}:";") — the generic slice duplicated
    the byte left of the insertion point ('    a = b;b')."""
    from capybase.orchestrator import _fixit_slice_bounds
    line = "    a = b"
    cs, ce = _fixit_slice_bounds(11, 10)     # the real gcc encoding
    assert line[:cs] + ";" + line[ce:] == "    a = b;"
    # zero-width (the shape the comment assumed) is already an insert
    cs2, ce2 = _fixit_slice_bounds(11, 11)
    assert line[:cs2] + ";" + line[ce2:] == "    a = b;"
    # a genuine replacement range still replaces exactly one char
    # (cols 9..10 inclusive are 'b' in '    a = b')
    cs3, ce3 = _fixit_slice_bounds(9, 10)
    assert line[:cs3] + "x" + line[ce3:] == "    a = x"


def test_a_fixit_column_counts_bytes_and_the_slice_counts_characters():
    """gcc's fix-it columns count bytes; the slice that applies the
    hint indexes characters. Every column below is one the compiler
    printed for that line under LC_ALL=C: with one two-byte character
    left of the hint the start column is one past the hint's character
    column, with three it is three past, and a lone non-UTF-8 byte
    carried as a surrogate is one of each. The bounds for a line carry
    the byte columns across to that line's own characters."""
    from capybase.diagnostic_text import (
        _fixit_char_bounds, _fixit_slice_bounds)

    line = "int f(void) { /* é */ return fooo; }"
    cs, ce = _fixit_char_bounds(line, 31, 35)        # {2:31-2:35}:"foo"
    assert line[:cs] + "foo" + line[ce:] == \
        "int f(void) { /* é */ return foo; }"
    carrier = "int f(void) { /* \udce9 */ return fooo; }"
    cs, ce = _fixit_char_bounds(carrier, 30, 34)     # {2:30-2:34}:"foo"
    assert carrier[:cs] + "foo" + carrier[ce:] == \
        "int f(void) { /* \udce9 */ return foo; }"
    # an insertion, in gcc's start = end + 1 encoding, after three
    wide = "    int x; /* ééé */ x 1;"               # {2:26-2:26}:";"
    cs, ce = _fixit_char_bounds(wide, 26, 26)
    assert wide[:cs] + ";" + wide[ce:] == "    int x; /* ééé */ x; 1;"
    # an ASCII line: the character bounds are the byte bounds
    assert _fixit_char_bounds("    a = b", 11, 10) == \
        _fixit_slice_bounds(11, 10)
    assert _fixit_char_bounds("    a = b", 9, 10) == \
        _fixit_slice_bounds(9, 10)


def test_rr29_44_type_remover_declines_forward_declarations():
    """RR29-44 (fails pre-fix): `struct Peer;` matched the type-start
    regex; the brace scan never opened and swallowed the next
    unrelated balanced body (an unreferenced helper rode along)."""
    from capybase.orchestrator import _remove_duplicate_type_blocks
    decl = ("struct Peer;\n"
            "static int seed_rng(void) {\n    return 4;\n}\n")
    assert _remove_duplicate_type_blocks(decl, {"Peer"}) is None
    # control: a real duplicate definition is removed
    real = ("struct Peer { int x; };\n"
            "static int seed_rng(void) {\n    return 4;\n}\n")
    out = _remove_duplicate_type_blocks(real, {"Peer"})
    assert out is not None and "seed_rng" in out and "Peer" not in out


def test_rr29_45_und_history_resets_per_file():
    """RR29-45: the undeclared-allowance history is a per-file
    sequence fact — the reset rides the per-file tracker init (the
    S28-116 window never crosses files or steps)."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    i = src.index("_ss_no_clear = 0")
    window = src[i:i + 1200]
    assert "self._wf_und_history = []" in window
