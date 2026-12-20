"""P1+P2: the typed patch parser and the Myers LCS line mapper.

The parser tests feed REAL `git diff-tree -p --root` bytes (via
GitBackend.commit_patch) — the shapes the shadow layer will actually
see — plus handcrafted edge shapes (the no-newline marker, binary).
The mapper tests use a brute-force LCS oracle on small random inputs
and the structural properties (monotonic, injective, identity) on
larger ones.
"""

from __future__ import annotations

import random
import subprocess
from pathlib import Path

import pytest

from capybase.git_backend import GitBackend
from capybase.patch_map import (
    ChangeGroup,
    ChangeOp,
    DiffBudgetExceeded,
    Span,
    map_lines,
    parse_patch,
)
from capybase.patch_map.lcs import map_lines_tolerant
from tests.conftest import git


def _patch(repo: Path, *oids: str) -> bytes:
    gb = GitBackend(repo)
    return gb.commit_patch(*oids)


# ---------------------------------------------------------------------------
# P1: the parser, against real git output
# ---------------------------------------------------------------------------

def _repo_with_history(tmp_path: Path) -> Path:
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "app.py").write_text("one\ntwo\nthree\n")
    (repo / "keep.txt").write_text("keep\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    # modify app.py (replace + insert), delete keep.txt, create new.txt
    (repo / "app.py").write_text("one\nTWO-modified\nthree\nfour\n")
    git(repo, "rm", "-q", "keep.txt")
    (repo / "new.txt").write_text("created\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "second")
    return repo


def test_parse_real_patch_replace_delete_create(tmp_path):
    repo = _repo_with_history(tmp_path)
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    groups = parse_patch(_patch(repo, head))
    by_old = {g.old_path: g for g in groups}
    by_new = {g.new_path: g for g in groups}
    # app.py: the replace of line 2 + the insertion of line 4
    app = by_old["app.py"]
    assert not app.binary and not app.created and not app.deleted
    ops = [c.op for c in app.changes]
    assert ChangeOp.REPLACE in ops
    assert ChangeOp.INSERT in ops
    rep = next(c for c in app.changes if c.op == ChangeOp.REPLACE)
    assert rep.deleted_lines == ("two",)
    assert rep.inserted_lines == ("TWO-modified",)
    assert rep.source_span.start == 2 and rep.source_span.end == 2
    assert rep.target_span.start == 2 and rep.target_span.end == 2
    ins = next(c for c in app.changes if c.op == ChangeOp.INSERT)
    assert ins.inserted_lines == ("four",)
    # the empty source span is POSITIONAL: inserted after source line 3
    assert ins.source_span == Span(4, 3)
    assert ins.target_span.start == 4
    # keep.txt deleted: a group with new_path None and a DELETE change
    keep = by_new[None] if None in by_new else next(
        g for g in groups if g.deleted)
    assert keep.deleted
    assert keep.changes and keep.changes[0].op == ChangeOp.DELETE
    assert keep.changes[0].deleted_lines == ("keep",)
    # new.txt created: a group with old_path None and an INSERT change
    new = next(g for g in groups if g.created)
    assert new.created and new.changes[0].op == ChangeOp.INSERT
    assert new.changes[0].inserted_lines == ("created",)


def test_rr_n25_empty_range_spans_follow_the_convention(tmp_path):
    """RR-N-25: git's `,0` hunk counts encode an EMPTY range whose
    start names the line BEFORE it (0 for a whole-file creation) —
    the parser ignored the counts and anchored the empty span one
    line early, emitting the degenerate start-0 Span(0, -1) for
    every creation and whole-file deletion. The empty side now
    carries the convention the Span type documents: Span(1, 0) —
    the file's single position, before line 1."""
    repo = _repo_with_history(tmp_path)
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    groups = parse_patch(_patch(repo, head))
    new = next(g for g in groups if g.created)
    assert new.changes[0].source_span == Span(1, 0)
    keep = next(g for g in groups if g.deleted)
    assert keep.changes[0].target_span == Span(1, 0)


def test_a_span_is_sliced_through_one_clamped_helper():
    """The seats that read a change's target region sliced it by hand,
    four of them without the clamp a span that starts at 0 needs — each
    behind an earlier guard of its own. The slice is one helper's now,
    clamped wherever it is read."""
    from capybase.patch_map.types import span_bounds, span_lines
    lines = ["l1", "l2", "l3"]
    assert span_lines(lines, 2, 3) == ["l2", "l3"]
    assert span_lines(lines, 4, 3) == []            # an empty span
    assert span_lines(lines, 4, 9) == []            # past the file's end
    # unclamped, a start of 0 reads the bound from the file's END
    assert lines[-1:2] == [] and span_lines(lines, 0, 2) == ["l1", "l2"]
    assert span_bounds(0, -1) == (0, 0)
    assert span_lines(("a", "b"), 1, 1) == ("a",)   # a tuple in, a tuple out


def test_the_span_collision_law_is_one_predicate():
    """The collision predicate was spelled three times in two coordinate
    conventions — the transport's half-open checker and the partial
    constructor's and the accounting verifier's raw inclusive copies —
    and each kept its members by hand. One predicate states the law;
    the three seats read it."""
    import inspect

    from capybase.patch_map import partial, transport
    from capybase.patch_map.types import Span, spans_collide

    # regions: overlap collides; adjacency and disjointness do not
    assert spans_collide(3, 6, 5, 9)
    assert spans_collide(3, 6, 1, 4)
    assert spans_collide(3, 6, 3, 6)          # a span with itself
    assert not spans_collide(3, 6, 7, 9)      # immediately after
    assert not spans_collide(3, 6, 1, 2)      # immediately before
    assert not spans_collide(3, 6, 20, 25)
    # insertion points: one boundary collides, two do not
    assert spans_collide(4, 3, 4, 3)
    assert not spans_collide(4, 3, 5, 4)
    # a point strictly inside a region collides, either order; at the
    # region's edges it does not
    assert spans_collide(5, 4, 3, 6)
    assert spans_collide(3, 6, 5, 4)
    assert not spans_collide(3, 2, 3, 6)      # immediately before
    assert not spans_collide(7, 6, 3, 6)      # immediately after
    # the unmapped-span sentinel collides with nothing at the planner
    assert transport._check_collisions(
        [("f.py", Span(0, 0)), ("f.py", Span(0, 0))]) is None
    # the three seats read the one law, and the arithmetic is spelled once
    for mod in (transport, partial):
        src = inspect.getsource(mod)
        assert "b1 < a2 or b2 < a1" not in src
        assert "na < k <= nb" not in src
    for seat in (transport._check_collisions, partial.construct_partial,
                 partial.verify_accounting):
        assert inspect.getsource(seat).count("spans_collide(") == 1


def test_rr_n25_midfile_zero_count_header_anchors_after_line():
    """The type docstring's own example, pinned: `@@ -3,0 +4,2 @@`
    means INSERT AFTER SOURCE LINE 3 — the empty source span is
    Span(4, 3), not the one-line-early Span(3, 2). This mid-file
    `,0` shape needs zero-context diffs (unused by commit_patch, but
    the parser is a public contract-bound function — any -U0 source
    hits it)."""
    raw = (
        "diff --git a/f.txt b/f.txt\n"
        "--- a/f.txt\n"
        "+++ b/f.txt\n"
        "@@ -3,0 +4,2 @@\n"
        "+alpha\n"
        "+beta\n")
    groups = parse_patch(raw)
    ch = groups[0].changes[0]
    assert ch.op == ChangeOp.INSERT
    assert ch.source_span == Span(4, 3)
    assert ch.target_span == Span(4, 5)


def test_parse_rename_arrives_as_delete_plus_create(tmp_path):
    """S29-176/C4, pinned: diff-tree plumbing has no rename detection —
    a rename is a deleted-file group + a created-file group."""
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.txt").write_text("one\ntwo\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "mv", "f.txt", "g.txt")
    git(repo, "commit", "-qm", "rename")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    groups = parse_patch(_patch(repo, head))
    assert any(g.deleted for g in groups)
    assert any(g.created for g in groups)
    assert not any(g.old_path and g.new_path and g.old_path != g.new_path
                   for g in groups)


def test_parse_binary_group_has_no_changes(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "keep.txt").write_text("keep\n")
    (repo / "img.bin").write_bytes(b"\x00\x01\x02\xff")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    (repo / "img.bin").write_bytes(b"\x00\x01\x03\xfe\xfd")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "binary change")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    groups = parse_patch(_patch(repo, head))
    img = next(g for g in groups if g.old_path == "img.bin"
               or g.new_path == "img.bin")
    assert img.binary
    assert img.changes == ()


def test_parse_no_newline_marker_is_not_a_line(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.txt").write_text("a")  # no trailing newline
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    (repo / "f.txt").write_text("a\nb")  # still ends without a newline
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "second")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    raw = _patch(repo, head)
    assert b"\\ No newline at end of file" in raw
    groups = parse_patch(raw)
    f = next(g for g in groups if g.new_path == "f.txt")
    # git rewrites the unterminated last line: the unterminated "a" is
    # DELETED and terminated "a"+"b" inserted — the marker contributed
    # no lines of its own
    assert sum(len(c.inserted_lines) for c in f.changes) == 2
    assert sum(len(c.deleted_lines) for c in f.changes) == 1
    assert "b" in [l for c in f.changes for l in c.inserted_lines]


def test_parse_multihunk_line_numbers(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.txt").write_text("".join(f"line{i}\n" for i in range(1, 41)))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    lines = [f"line{i}" for i in range(1, 41)]
    lines[4] = "CHANGED-5"
    lines[34] = "CHANGED-35"
    (repo / "f.txt").write_text("".join(f"{l}\n" for l in lines))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "two hunks")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    groups = parse_patch(_patch(repo, head))
    f = groups[0]
    assert len(f.changes) == 2
    assert f.changes[0].source_span.start == 5
    assert f.changes[0].deleted_lines == ("line5",)
    assert f.changes[1].source_span.start == 35
    assert f.changes[1].deleted_lines == ("line35",)


def test_parse_root_commit_diff(tmp_path):
    """--root: a ROOT commit diffs against the empty tree — every file
    is a creation group (the series' first commit can be a root)."""
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.txt").write_text("content\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "the root commit itself")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    groups = parse_patch(_patch(repo, head))
    assert len(groups) == 1
    g = groups[0]
    assert g.created and g.new_path == "f.txt" and g.old_path is None
    assert g.changes[0].op == ChangeOp.INSERT


def test_parse_empty_input_is_no_groups():
    """commit_patch returns b'' on ANY failure — an empty patch parses
    to no groups, never an exception (the P6 shadow layer checks for
    this explicitly)."""
    assert parse_patch(b"") == []
    assert parse_patch("") == []


def test_parse_multiline_replacement_is_one_change(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.txt").write_text("a\nb\nc\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    (repo / "f.txt").write_text("a\nX\nY\nZ\nc\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "replace 1 line with 3")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    groups = parse_patch(_patch(repo, head))
    f = groups[0]
    assert len(f.changes) == 1
    c = f.changes[0]
    assert c.op == ChangeOp.REPLACE
    assert c.deleted_lines == ("b",)
    assert c.inserted_lines == ("X", "Y", "Z")
    assert c.source_span.start == 2 and c.source_span.end == 2
    assert c.target_span.start == 2 and c.target_span.end == 4


# ---------------------------------------------------------------------------
# P2: the Myers mapper — oracle + properties
# ---------------------------------------------------------------------------

def _brute_lcs_len(a: list[str], b: list[str]) -> int:
    # dp table on small inputs — the correctness oracle
    n, m = len(a), len(b)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            if a[i - 1] == b[j - 1]:
                dp[i][j] = dp[i - 1][j - 1] + 1
            else:
                dp[i][j] = max(dp[i - 1][j], dp[i][j - 1])
    return dp[n][m]


def test_mapper_matches_brute_force_lcs_on_random_inputs():
    rng = random.Random(20261005)
    for _ in range(300):
        a = [rng.choice("abcde") for _ in range(rng.randrange(0, 13))]
        b = [rng.choice("abcde") for _ in range(rng.randrange(0, 13))]
        pairs = map_lines(a, b)
        assert len(pairs) == _brute_lcs_len(a, b), (a, b, pairs)


def _assert_structural(pairs, a, b):
    for (ia, ib), (ja, jb) in zip(pairs, pairs[1:]):
        assert ia < ja and ib < jb  # monotonic (hence injective)
    for ia, ib in pairs:
        assert a[ia] == b[ib]


def test_mapper_identity_is_full_correspondence():
    lines = [f"line{i}" for i in range(500)]
    pairs = map_lines(lines, lines)
    assert pairs == [(i, i) for i in range(500)]


def test_rr20_72_allocation_is_itemsize_blind():
    """RR20-72 (latent portability — green both sides on 4-byte-int
    hosts, honestly labeled): the V buffer was allocated as
    bytes(4 * (2*vmax + 1)) while the cap math right below read the
    REAL v.itemsize — on any ABI where array('i').itemsize is 8,
    4*odd is never a multiple of 8 (2*vmax+1 is odd by construction)
    and the constructor raised 'bytes length not a multiple of item
    size' before round 0, killing every map_lines call on the
    platform. The init is now the itemsize-blind [0]*(2*vmax+1); the
    pin exercises odd element counts (vmax odd AND even) through the
    real allocator and freezes the platform-independence claim the
    old comment already made."""
    from array import array
    # the element count is 2*vmax+1 — odd for EVERY vmax; exercised
    # at both parities of vmax through the real map_lines
    pairs_odd = map_lines(["a"], [])            # vmax=1 -> 3 elements
    assert pairs_odd == []
    pairs_even = map_lines(["a", "b"], ["b"])   # vmax=3 -> 7 elements
    assert pairs_even == [(1, 0)]
    big = [f"l{i}" for i in range(40)]
    pairs_big = map_lines(big, big)             # vmax=80 -> 161 elements
    assert pairs_big == [(i, i) for i in range(40)]
    # the freeze: whatever THIS platform's itemsize is, a
    # list-initialized array takes odd counts without byte arithmetic
    assert len(array("i", [0] * 161)) == 161


# ---------------------------------------------------------------------------
# P2b (S29-206): the whitespace-tolerant refill — exact first, strip-keyed
# Myers over the unmatched gaps; the kind rides the evidence, the transport
# still compares bytes.
# ---------------------------------------------------------------------------


def test_mapper_tolerant_refills_reindented_gap():
    a = ["def f():", "    x = 1", "    return x"]
    b = ["def f():", "\tx = 1", "\treturn x"]
    out = map_lines_tolerant(a, b)
    assert [(i, j) for i, j, _k in out] == [(0, 0), (1, 1), (2, 2)]
    assert [k for _i, _j, k in out] == ["exact", "ws", "ws"]


def test_mapper_tolerant_identity_is_all_exact():
    lines = [f"line{i}" for i in range(200)]
    out = map_lines_tolerant(lines, lines)
    assert [(i, j) for i, j, _k in out] == [(i, i) for i in range(200)]
    assert {k for _i, _j, k in out} == {"exact"}
    assert map_lines_ws_pairs(out) == []


def test_mapper_tolerant_exact_wins_over_normalized():
    # the byte-equal middle line matches in pass 1 ("exact") even though
    # BOTH neighbors only strip-match — pass 2 never sees byte-equal lines
    a = ["  ctx1", "A", "  ctx2"]
    b = ["ctx1", "A", "ctx2"]
    out = map_lines_tolerant(a, b)
    assert [(i, j, k) for i, j, k in out] == [
        (0, 0, "ws"), (1, 1, "exact"), (2, 2, "ws")]


def test_mapper_tolerant_keeps_monotonic_injective_random():
    rng = random.Random(20260906)
    pool = ["x = 1", "y = 2", "  z = 3", "\tw = 4", "end"]
    for _ in range(300):
        a = [rng.choice(pool) for _ in range(rng.randrange(0, 12))]
        b = [rng.choice(pool) for _ in range(rng.randrange(0, 12))]
        out = map_lines_tolerant(a, b)
        for (ia, ib, _ka), (ja, jb, _kb) in zip(out, out[1:]):
            assert ia < ja and ib < jb, (a, b, out)
        for ia, ib, _k in out:
            assert a[ia].strip() == b[ib].strip(), (a, b, out)


def test_mapper_tolerant_budget_exceeded_is_honest():
    with pytest.raises(DiffBudgetExceeded):
        map_lines_tolerant([f"{i}\n" for i in range(30)],
                           [f"{chr(65 + i)}\n" for i in range(30)],
                           max_d=3)


def map_lines_ws_pairs(out):
    return [(i, j) for i, j, k in out if k == "ws"]


def test_mapper_shifted_insertion_keeps_monotonic_pairs():
    a = ["a", "b", "c"]
    b = ["x", "y", "a", "b", "z", "c"]
    pairs = map_lines(a, b)
    _assert_structural(pairs, a, b)
    assert len(pairs) == 3  # a, b, c all match


def test_mapper_budget_exceeded_on_divergent_input():
    a = [f"a{i}" for i in range(300)]
    b = [f"b{i}" for i in range(300)]
    with pytest.raises(DiffBudgetExceeded):
        map_lines(a, b, max_d=50)


def test_mapper_empty_inputs():
    assert map_lines([], []) == []
    assert map_lines(["x"], []) == []
    assert map_lines([], ["x"]) == []


def test_mapper_duplicate_lines_are_injective():
    a = ["x", "x", "x"]
    b = ["x", "x"]
    pairs = map_lines(a, b)
    _assert_structural(pairs, a, b)
    assert len(pairs) == 2  # injective: 3 sources cannot match 2 targets


def test_read_blob_raw_bytes_and_absent(tmp_path):
    """read_blob returns RAW bytes (a binary blob round-trips exactly)
    and None for an absent path — the patch-map layer's tree read."""
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    payload = bytes(range(256)) + b"\ntext tail\n"
    (repo / "blob.bin").write_bytes(payload)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "binary blob")
    tree = git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    gb = GitBackend(repo)
    assert gb.read_blob(tree, "blob.bin") == payload
    assert gb.read_blob(tree, "absent.txt") is None


def test_rr17_18_quoted_binary_headers_keep_their_paths():
    """RR17-18: git QUOTES paths with special characters
    ("a/data file.bin") — the quoted header carries no " b/"
    delimiter, the split missed, and the ONLY path source a binary
    diff has (no ---/+++ lines) yielded (None, None): a binary diff
    on a spaced path lost its identity entirely. The header unquotes
    first (the blueprint's own '" "' split), then the delimiter
    split; hunked diffs still prefer ---/+++."""
    from capybase.patch_map.parser import parse_patch

    quoted = ('diff --git "a/data file.bin" "b/data file.bin"\n'
              "index 0000000..1111111 100644\n"
              "Binary files a/data file.bin and b/data file.bin differ\n")
    g = parse_patch(quoted)
    assert [(x.old_path, x.new_path, x.binary) for x in g] == \
        [("data file.bin", "data file.bin", True)]   # pre-fix: Nones

    unquoted = quoted.replace('"', "")
    g2 = parse_patch(unquoted)
    assert [(x.old_path, x.new_path) for x in g2] == \
        [("data file.bin", "data file.bin")]

    # a quoted header WITH hunks: ---/+++ remains the preferred source
    text = ('diff --git "a/test file.txt" "b/test file.txt"\n'
            "index 0000000..1111111 100644\n"
            '--- "a/test file.txt"\n+++ "b/test file.txt"\n'
            "@@ -1 +1 @@\n-old\n+new\n")
    g3 = parse_patch(text)
    assert [(x.old_path, x.new_path) for x in g3] == \
        [("test file.txt", "test file.txt")]


def test_rr17_22_spans_are_one_based_no_negative_wrap():
    """RR17-22 DISPOSITIONED UNREACHABLE (REPORT-5, HIGH): the report
    premises a 0-based target_span (start == 0) driving the slicers'
    lo = start - 1 to -1 and wrapping — but the Span type's own
    contract is 'A 1-based inclusive line span' and EVERY producer
    builds start >= 1: the parser advances 0-encoded starts (RR-N-25:
    @@ -0,0 +1,k @@ -> Span(1, k), never the degenerate (0, k-1)),
    the classifier's EXACT emits t0 + 1, its anchors t + 1, and
    transport's fallback is Span(1, 0). classify_eligibility is
    additionally reachable only for EXACT/TWO_SIDED_ANCHOR mappings
    (UNIQUELY_LOCATABLE; the SUPPORT gate refuses the rest), and the
    report's new-file leg never reaches a slicer at all (CREATE_DELETE
    -> UNSUPPORTED first). This pin freezes the boundary law at the
    exact hunk the report quotes."""
    from capybase.patch_map.parser import parse_patch
    from capybase.patch_map.types import Span

    # the report's hunk: insertion at the very start of a file
    g = parse_patch(
        "diff --git a/f.txt b/f.txt\n"
        "--- a/f.txt\n+++ b/f.txt\n"
        "@@ -0,0 +1,2 @@\n+alpha\n+beta\n")[0]
    ch = g.changes[0]
    assert (ch.target_span.start, ch.target_span.end) == (1, 2)  # 1-based
    target = ["first", "second", "third"]
    lo, hi = ch.target_span.start - 1, max(ch.target_span.start - 1,
                                           ch.target_span.end)
    assert lo == 0 and hi == 2
    assert target[lo:hi] == ["first", "second"]  # a wrap read the LAST

    # the empty default slices EMPTY, never negative
    s = Span(1, 0)
    lo, hi = s.start - 1, max(s.start - 1, s.end)
    assert lo == 0 and target[lo:hi] == []

    # the new-file leg: refused by the SUPPORT gate before any slicing
    g2 = parse_patch(
        "diff --git a/new.txt b/new.txt\n"
        "new file mode 100644\n"
        "--- /dev/null\n+++ b/new.txt\n"
        "@@ -0,0 +1,2 @@\n+alpha\n+beta\n")[0]
    assert g2.created
    from capybase.patch_map.eligibility import (
        EligibilityKind, is_supported)
    from unittest.mock import MagicMock
    mc = MagicMock()
    mc.mapping_kind = "exact"
    assert is_supported(mc, g2).kind is EligibilityKind.UNSUPPORTED


def test_rr20_13_asymmetric_quoted_header_keeps_both_paths():
    """RR20-13 (fails pre-fix: (None, None)): git quotes exactly the
    side that needs it — a rename from an unquoted path onto a spaced
    one emits `diff --git a/normal.bin "b/spaced file.bin"`. The
    delimiter is ` "b/`, invisible to the plain " b/" probe, so the
    header-only BINARY group (no ---/+++ to override) lost both
    paths. The other three quoting shapes already worked (RR17-18's
    both-quoted; _strip_prefix's quoted branch for quoted-old)."""
    from capybase.patch_map.parser import parse_patch
    raw = ('diff --git a/normal.bin "b/spaced file.bin"\n'
           'Binary files a and b differ\n')
    (g,) = parse_patch(raw)
    assert g.old_path == "normal.bin"
    assert g.new_path == "spaced file.bin"
    # escaped quotes inside the quoted new side survive at today's bar
    raw2 = ('diff --git a/x.bin "b/y \\"z\\".bin"\n'
            'Binary files a and b differ\n')
    (g2,) = parse_patch(raw2)
    assert g2.old_path == "x.bin"
    assert g2.new_path == 'y \\"z\\".bin'
    # the three pre-existing shapes are unchanged (controls)
    (g3,) = parse_patch(
        'diff --git "a/s p.bin" b/n.bin\nBinary files differ\n')
    assert (g3.old_path, g3.new_path) == ("s p.bin", "n.bin")
    (g4,) = parse_patch(
        'diff --git "a/x.bin" "b/y.bin"\nBinary files differ\n')
    assert (g4.old_path, g4.new_path) == ("x.bin", "y.bin")
    (g5,) = parse_patch(
        'diff --git a/x.bin b/y.bin\nBinary files differ\n')
    assert (g5.old_path, g5.new_path) == ("x.bin", "y.bin")


def test_rr20_14_start_zero_span_slices_the_head_not_the_wrap():
    """RR20-14, calibrated (the report's false-APPLY framing corrected
    by the probe): for a pure INSERT the preimage is empty BY
    DEFINITION — [] == [] -> APPLY is the DESIGNED empty-slot law
    (identical to a legit Span(1, 0) head insertion, and materialize
    clamps the same way), so the negative wrap produced the SAME
    verdict there. The wrap's real bite is the REPLACEMENT shape:
    start-0 with end >= 1 sliced lines[-1:hi], which on a multi-line
    file is [] (a false BLOCKED — the head region never compared) and
    on a one-line file accidentally the right line. The clamp the
    module's comment always promised makes the head compare honestly
    both ways; pipeline-unreachable today (EXACT/TWO_SIDED spans
    start >= 1; the SUPPORT gate excludes one-sided anchors)."""
    from capybase.patch_map.eligibility import (
        EligibilityKind, classify_eligibility)
    from capybase.patch_map.types import (
        ChangeOp, HunkChange, MappingKind, MappedChange, Span)

    def _mc(tgt):
        return MappedChange(
            change_id="x:r:1", source_path="x",
            source_span=Span(1, 1), target_path="x", target_span=tgt,
            operation=ChangeOp.REPLACE, anchors=(),
            mapping_kind=MappingKind.EXACT, reject_reason=None)

    hc = HunkChange(op=ChangeOp.REPLACE, source_span=Span(1, 1),
                    target_span=Span(1, 1),
                    deleted_lines=("old head",),
                    inserted_lines=("new head",))
    # pre-fix: lines[-1:1] == [] on the 2-line file -> BLOCKED
    e = classify_eligibility(_mc(Span(0, 1)), hc,
                             ["old head", "second"])
    assert e.kind is EligibilityKind.APPLY
    # and a genuinely diverged head still declines
    e2 = classify_eligibility(_mc(Span(0, 1)), hc,
                              ["other head", "second"])
    assert e2.kind is EligibilityKind.BLOCKED


def test_rr20_47_combined_diffs_are_out_of_vocabulary():
    """RR20-47 DISPOSITIONED OBSERVATION-FALSE, TWICE (freeze): the
    report claims (a) rebases hit diff --cc/@@@ combined hunks and
    (b) parse_patch CRASHES on them. (a) is false — every producer
    feeds `diff-tree -p --root` output (git_backend 535/1102, the
    parser's own contract), and under that flag MERGE COMMITS YIELD
    NO PATCH AT ALL (live-probed: a two-parent merge under diff-tree
    -r -p --root prints nothing). (b) is false — the diff --cc line
    is preamble-skipped, ---/+++ never open a group, and the @@@ line
    matches no branch: the combined input DECLINES silently to zero
    groups (no raise, live-probed), a benign decline. The blueprint's
    tolerant skip would silently parse a 3-way hunk as a 2-way one."""
    from capybase.patch_map.parser import parse_patch

    combined = ("diff --cc src/main.rs\n"
                "index abc,def..123\n"
                "--- a/src/main.rs\n+++ b/src/main.rs\n"
                "@@@ -10,4 -10,4 +10,6 @@@\n"
                "++context line\n")
    assert parse_patch(combined) == []      # declines, never crashes


def test_rr21_19_binary_patch_payloads_drain_not_crash():
    """RR21-19 (fails pre-fix at the parser's own contract): a
    --binary patch's payload — 'literal <n>'/'delta <n>' headers
    and base-85 data lines — has no hunk grammar, and the old
    fall-through raised 'unexpected diff line: literal 1024',
    killing the whole parse (probe pre-fix: ValueError). PRODUCER
    CALIBRATION (registered): every parse_patch caller today feeds
    commit_patch's 'diff-tree -r -p --root' output, which emits the
    handled 'Binary files ... differ' line for binary changes, not
    the payload — the sole --binary producer (lookahead.py:336)
    feeds git apply, not the parser; the drain is latent hygiene
    for the parser's documented contract ('GIT binary patch'
    groups, its docstring's own vocabulary)."""
    from capybase.patch_map.parser import parse_patch
    patch = (
        "diff --git a/logo.png b/logo.png\n"
        "index 0000000..abcdef1 100644\n"
        "GIT binary patch\n"
        "literal 1024\n"
        "zcmeAS@N?(olHy`u{ack!AeQe0v_?#<Z)9<;hF2-Xg_n\n"
        "\n"
        "literal 0\n"
        "HcmV?d00001\n"
        "\n"
        "diff --git a/text.txt b/text.txt\n"
        "--- a/text.txt\n"
        "+++ b/text.txt\n"
        "@@ -1 +1 @@\n"
        "-old\n"
        "+new\n")
    groups = parse_patch(patch)
    assert len(groups) == 2
    assert groups[0].binary is True
    assert groups[0].old_path == "logo.png"
    # the following TEXT group parses normally
    assert groups[1].binary is False
    assert groups[1].changes
    # the reachable 'Binary files differ' shape still works
    reachable = parse_patch(
        "diff --git a/img.png b/img.png\n"
        "index 111..222 100644\n"
        "Binary files a/img.png and b/img.png differ\n")
    assert reachable[0].binary is True


def test_rr26_23_streamed_inputs_materialize_and_bool_budgets_refuse():
    """RR26-23 (Leg A adopted — fails pre-fix; Leg B REJECTED
    OBSERVATION-FALSE, frozen here): (A1) map_lines read its inputs
    with len() — a lazily-streamed iterable crashed before round 0;
    the inputs materialize once at the door now. (A2) max_d=True IS an
    int in Python (isinstance says yes) and silently budgeted the walk
    at 1 — every normal pair raised DiffBudgetExceeded with the
    nonsense message '1 of max_d=True'; a bool/negative/non-int now
    refuses with its own ValueError. (B) the tolerant refill's `and`
    gap bound REJECTED: a ONE-SIDED gap (lines inserted on one side,
    none on the other) has no possible correspondence by construction —
    the mapping is injective and cannot cross the exact anchors, and
    map_lines over an empty-vs-anything range returns [] (probed), so
    skipping the empty refill is a provably-equivalent optimization,
    not an omission; TWO-SIDED gaps refill normally."""
    import pytest
    from capybase.patch_map.lcs import (
        DiffBudgetExceeded, map_lines, map_lines_tolerant,
    )

    # Leg A1: the streamed input maps (pre-fix: TypeError at len())
    gen = (line for line in ["a", "b"])
    assert map_lines(gen, ["a", "b"]) == [(0, 0), (1, 1)]
    # Leg A2: the bool and negative budgets refuse at the door
    # (pre-fix: DiffBudgetExceeded "1 of max_d=True")
    with pytest.raises(ValueError, match="non-negative int"):
        map_lines(["a", "b", "c"], ["x", "y", "z"], max_d=True)
    with pytest.raises(ValueError, match="non-negative int"):
        map_lines(["a"], ["a"], max_d=-3)
    # a normal diff still maps (control)
    assert map_lines(["a", "b", "c"], ["a", "x", "c"]) == [(0, 0), (2, 2)]

    # Leg B freeze: the one-sided gap carries no correspondence — the
    # empty-side refill is [] by construction, so the skip changes
    # nothing; the two-sided gap refills through whitespace
    assert map_lines([], ["  b1", "  b2"], key=str.strip) == []
    a, b = ["a", "c"], ["a", "  b1", "  b2", "c"]
    assert map_lines_tolerant(a, b) == [(0, 0, "exact"), (1, 3, "exact")]
    a2, b2 = ["a", "x", "c"], ["a", "  x", "c"]
    assert map_lines_tolerant(a2, b2) == [
        (0, 0, "exact"), (1, 1, "ws"), (2, 2, "exact")]
