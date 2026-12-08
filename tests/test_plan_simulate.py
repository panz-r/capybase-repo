"""THE PLAN'S LINE SPACE AND ITS APPLICATION — the two functions every
plan judge and the landing ride, pinned directly: texts_from_text's
phantom line and created-file law; _apply_operations' fit, overlap and
creation laws. The transactional simulation that once wrapped them had
no caller and is gone.
"""

from __future__ import annotations

from unittest.mock import Mock

from capybase.plan_simulate import _apply_operations, texts_from_text
from capybase.replay_plan import ReplayOperation, ReplayPlan

TARGET_TEXT = ("def a():\n"
               "    return 1\n"
               "\n"
               "def b():\n"
               "    return 2\n")


def _net():
    """The target's own line space, as the landing reads it."""
    return texts_from_text(lambda f: TARGET_TEXT, ["net.py"])[1]


def test_overlapping_operations_collide_under_the_re_check():
    # a hand-built pair the builder's own validation would refuse: the
    # application judges span fit and pairwise overlap itself and never
    # trusts the plan's gates
    _, reasons = _apply_operations(_net(), [
        ReplayOperation("O1", "net.py", (2, 3), ("x",), "direct"),
        ReplayOperation("O2", "net.py", (3, 4), ("y",), "direct")])
    assert any("overlaps" in r for r in reasons)


def test_rr_n21_duplicate_insertions_collide():
    # two insertions at the same line ((k, k-1) empty spans): the
    # naive overlap test evaluated k-1 < k and let the duplicates
    # through the re-check; the canonical rule collides them
    _, reasons = _apply_operations(_net(), [
        ReplayOperation("O1", "net.py", (3, 2), ("x",), "direct"),
        ReplayOperation("O2", "net.py", (3, 2), ("y",), "direct")])
    assert any("overlaps" in r for r in reasons)


def test_rr16_26_new_file_creation_applies():
    """A NEW FILE is a pure insertion at line 1 of a file absent from
    the target tree — the only shape that can create one. Before this,
    every new-file operation died as "not in the target tree"."""
    new = ("def fresh():", "    return 'brand new'")
    work, reasons = _apply_operations(
        _net(), [ReplayOperation("N1", "brand_new.py", (1, 0), new,
                                 "direct")])
    assert reasons == []
    assert work["brand_new.py"] == list(new)
    # a file no operation touches is carried unchanged
    assert work["net.py"] == _net()["net.py"]


def test_rr20_50_phantom_line_does_not_host_operations():
    """split("\\n") left a PHANTOM trailing empty string: an operation
    at line n+1 'fit' an n-line file, and replacing the phantom
    silently stripped the file's trailing newline. The phantom is
    popped, the operation does not fit, and the legal last-line
    replace lands with the re-append bit set."""
    eol, texts = texts_from_text(lambda f: TARGET_TEXT, ["net.py"])
    assert eol["net.py"] is True
    n = len(texts["net.py"])
    _, reasons = _apply_operations(texts, [
        ReplayOperation("O1", "net.py", (n + 1, n + 1),
                        ("    return 99",), "direct")])
    assert any("does not fit" in r for r in reasons)
    work, reasons3 = _apply_operations(texts, [
        ReplayOperation("O1", "net.py", (n, n),
                        ("    return 99",), "direct")])
    assert reasons3 == []
    assert work["net.py"][-1] == "    return 99"


def test_a_file_an_earlier_operation_created_takes_the_next():
    """A new file created by operation 1 is recorded: the SECOND
    operation on the same new file (header at (1,0), body appended at
    (2,1)) attaches — it once read 'not in the target tree' and a valid
    multi-part creation died. A genuinely absent file still refuses."""
    op1 = Mock(file="new.py", span=(1, 0), content=["# header"],
               obligation_id="O1")
    op2 = Mock(file="new.py", span=(2, 1), content=["def f(): pass"],
               obligation_id="O2")
    new_texts, reasons = _apply_operations({}, [op1, op2])
    assert reasons == []
    assert new_texts["new.py"] == ["# header", "def f(): pass"]
    op3 = Mock(file="absent.py", span=(3, 2), content=["x"],
               obligation_id="O3")
    _, r2 = _apply_operations({"keep.py": ["a"]}, [op3])
    assert any("not in the target tree" in r for r in r2)


def test_rr16_26_non_creation_shapes_on_absent_files_stay_rejected():
    """The exemption is a CREATION law, not an absent-file amnesty:
    a replacement on an absent file has nothing to replace, and two
    creations of the same file collide exactly as duplicate
    same-line insertions always have (RR-N-21)."""
    def _op(oid, span, content=("x",)):
        return ReplayOperation(
            obligation_id=oid, file="ghost.py", span=span,
            content=content, via="direct")

    from capybase.plan_simulate import _apply_operations
    texts = {"net.py": TARGET_TEXT.splitlines()}
    _, replace_reasons = _apply_operations(
        texts, [_op("g:replace:1", (1, 2))])
    assert any("is not in the target tree" in r
               for r in replace_reasons)
    _, insert_reasons = _apply_operations(
        texts, [_op("g:insert:1", (2, 1))])
    assert any("is not in the target tree" in r
               for r in insert_reasons)
    _, double = _apply_operations(
        {}, [_op("n:create:1", (1, 0), ("a", "b")),
             _op("n:create:2", (1, 0), ("c",))])
    assert any("overlaps another operation" in r for r in double)

def test_rr20_54_content_splits_cannot_collide():
    """RR20-54 (fails pre-fix: plan_id hashed "".join(content) — the
    SAME text split differently across operations hashed
    identically, and the experience store conflated two different
    plans): the content hash is \\x1f-framed per element."""
    from capybase.replay_plan import ReplayOperation

    def _h(content):
        import hashlib
        return hashlib.sha256(
            "\\x1f".join(content).encode()).hexdigest()[:8]

    # the framing is the law under test — probe it through the same
    # join the plan_id uses
    assert _h(["ab", "c"]) != _h(["a", "bc"])
    assert _h(["a", "b", "c"]) != _h(["ab", "c"])
    # and identical splits stay identical
    assert _h(["a", "b"]) == _h(["a", "b"])
    # the plan-level identity: same ops -> same plan_id
    ops = [ReplayOperation(obligation_id="O1", file="f.py",
                           span=(1, 1), content=("a", "b"), via="x")]
    from capybase.replay_plan import ReplayPlan
    p1 = ReplayPlan(source_commit="c", target_tree="t", operations=ops)
    p2 = ReplayPlan(source_commit="c", target_tree="t", operations=[
                        ReplayOperation(obligation_id="O1", file="f.py",
                                        span=(1, 1), content=("ab",),
                                        via="x")])
    assert p1.plan_id != p2.plan_id      # pre-fix: identical ids

def test_rr43_11_empty_present_file_is_no_lines():
    """The created-file law's own comment bans [""] for ABSENT files
    while texts_from_text minted it for EMPTY-PRESENT ones — one
    phantom line, a (1,1) replace "fits", and injected content landed
    in a file that has nothing to replace."""
    from capybase.plan_simulate import _apply_operations, texts_from_text
    from capybase.replay_plan import ReplayOperation

    _, texts = texts_from_text(lambda f: "", ["e.py"])
    assert texts == {"e.py": []}
    # the (1,1) replace against the empty file declines
    work, reasons = _apply_operations(
        {"e.py": []},
        [ReplayOperation("O1", "e.py", (1, 1), ("injected",), "direct")])
    assert reasons and "does not fit" in reasons[0]
    # the absent file stays absent (the original law, unchanged)
    _, texts2 = texts_from_text(lambda f: None, ["gone.py"])
    assert "gone.py" not in texts2
    # the (1,0) pure insertion on an empty-present file still lands
    work2, reasons2 = _apply_operations(
        {"e.py": []},
        [ReplayOperation("O1", "e.py", (1, 0), ("line",), "direct")])
    assert not reasons2 and work2["e.py"] == ["line"]

def test_rr43_12_mid_chain_replace_past_eof_declines():
    """The validator counted every prior op as PURE INSERTION while the
    applier REPLACES — ops (1,0)[a,b], (2,2)[x,y,z], (5,5)[Q] on an
    absent file validated clean and the 'replace line 5' op APPENDED
    (['a','x','y','z','Q']). The validator replays net deltas: the
    chain has 4 lines after op 2, (5,5) does not fit, the plan
    declines."""
    from capybase.plan_simulate import _apply_operations
    from capybase.replay_plan import ReplayOperation

    ops = [
        ReplayOperation("O1", "n.py", (1, 0), ("a", "b"), "direct"),
        ReplayOperation("O2", "n.py", (2, 2), ("x", "y", "z"), "direct"),
        ReplayOperation("O3", "n.py", (5, 5), ("Q",), "direct"),
    ]
    work, reasons = _apply_operations({}, ops)
    assert reasons and "O3" in reasons[0] and "does not fit" in reasons[0]
    # the same chain with the tail op INSIDE the replayed extent lands
    ops_ok = [
        ReplayOperation("O1", "n.py", (1, 0), ("a", "b"), "direct"),
        ReplayOperation("O2", "n.py", (2, 2), ("x", "y", "z"), "direct"),
        ReplayOperation("O3", "n.py", (4, 4), ("Q",), "direct"),
    ]
    work2, reasons2 = _apply_operations({}, ops_ok)
    assert not reasons2 and work2["n.py"] == ["a", "x", "y", "Q"]
