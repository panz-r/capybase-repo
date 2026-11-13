"""Tests for the histogram diff implementation (capybase.diff).

Validates that :class:`HistogramMatcher`:
1. Produces a provably **maximal** LCS (matches the DP ground-truth length),
   valid (matched pairs are a real common subsequence), and monotone
   (strictly increasing on both axes) — the LCS invariants.
2. Exposes the difflib API surface (``get_opcodes``, ``get_matching_blocks``,
   ``ratio``) with the correct shapes and conventions.
3. Finds the true LCS on repeat-heavy shapes where difflib's greedy matching
   is non-maximal (RR49-05: the doc's old "anchors on the rarest common
   element" phrasing named an implementation detail no test witnesses — the
   pinned law is the maximality it produces, vs difflib's greedy).
4. Agrees with ``git diff --histogram`` on the set of matched lines for a
   realistic fixture (the reference implementation).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from capybase.diff import HistogramMatcher, line_matcher


# ---------------------------------------------------------------------------
# LCS correctness: maximal + valid + monotone (the invariants)
# ---------------------------------------------------------------------------


def _dp_lcs_len(a: list, b: list) -> int:
    """Ground-truth LCS length via O(n*m) dynamic programming."""
    dp = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) - 1, -1, -1):
        for j in range(len(b) - 1, -1, -1):
            if a[i] == b[j]:
                dp[i][j] = dp[i + 1][j + 1] + 1
            else:
                dp[i][j] = max(dp[i + 1][j], dp[i][j + 1])
    return dp[0][0]


def _assert_valid_lcs(a, b, matches):
    """Assert matches are a valid maximal monotone common subsequence."""
    # Valid: every pair points to equal elements.
    for i, j in matches:
        assert a[i] == b[j], f"invalid pair ({i},{j}): a[{i}]={a[i]!r} != b[{j}]={b[j]!r}"
    # Monotone: strictly increasing on both axes.
    for k in range(len(matches) - 1):
        assert matches[k][0] < matches[k + 1][0], f"a-index not increasing at {k}"
        assert matches[k][1] < matches[k + 1][1], f"b-index not increasing at {k}"
    # Maximal: length equals the DP ground truth.
    assert len(matches) == _dp_lcs_len(a, b), (
        f"non-maximal: histogram={len(matches)}, DP truth={_dp_lcs_len(a, b)}"
    )


def test_lcs_invariants_on_random_inputs():
    """1000 random cases: the matching is maximal, valid, and monotone."""
    import random
    rng = random.Random(2024)
    for _ in range(1000):
        vocab_size = rng.randint(2, 12)
        vocab = [f"v{i}" for i in range(vocab_size)]
        a = [rng.choice(vocab) for _ in range(rng.randint(0, 25))]
        b = [rng.choice(vocab) for _ in range(rng.randint(0, 25))]
        m = line_matcher(a, b)
        # RR49-05: the direct call — the old `get_matching_blocks()
        # and _pairs_from_blocks(m)` left operand was evaluated and
        # discarded (the blocks list always carries difflib's
        # zero-length terminator, so it was never falsy). RR50-05
        # scopes the old belt honestly: a broken terminator made the
        # `and` yield [] — which _assert_valid_lcs still caught on
        # every NON-zero-LCS iteration (898/1000, re-replicated at
        # RR51-06: 102 zero-LCS iterations, 71 of them empty-input,
        # passed vacuously — a 10% class, not "rare"; the old
        # ~998/1000 figure was inherited unchecked from the finding)
        _assert_valid_lcs(a, b, _pairs_from_blocks(m))


def _pairs_from_blocks(m: HistogramMatcher):
    """Flatten matching blocks back into (i,j) pairs."""
    pairs = []
    for i, j, n in m.get_matching_blocks():
        for k in range(n):
            pairs.append((i + k, j + k))
    return pairs


# ---------------------------------------------------------------------------
# Difflib API parity
# ---------------------------------------------------------------------------


def test_get_opcodes_shape():
    """Opcodes are well-formed (tag, i1, i2, j1, j2), contiguous, full coverage."""
    m = line_matcher(["a", "b", "c"], ["a", "x", "c"])
    ops = m.get_opcodes()
    assert ops == [("equal", 0, 1, 0, 1), ("replace", 1, 2, 1, 2), ("equal", 2, 3, 2, 3)]
    # Coverage: opcodes must fully cover both sequences.
    assert ops[0][1] == 0 and ops[-1][2] == 3  # a fully covered
    assert ops[0][3] == 0 and ops[-1][4] == 3  # b fully covered
    # Contiguity: each opcode's start == previous opcode's end.
    for k in range(1, len(ops)):
        assert ops[k][1] == ops[k - 1][2], "a-side not contiguous"
        assert ops[k][3] == ops[k - 1][4], "b-side not contiguous"


def test_get_matching_blocks_terminator():
    """Last matching block is the (len(a), len(b), 0) sentinel."""
    import difflib
    m = line_matcher(["a", "b", "c"], ["a", "x", "c"])
    blocks = m.get_matching_blocks()
    assert blocks[-1] == difflib.Match(3, 3, 0)
    # The real blocks: Match(0,0,1) for 'a', Match(2,2,1) for 'c'.
    assert difflib.Match(0, 0, 1) in blocks
    assert difflib.Match(2, 2, 1) in blocks


def test_ratio_identical_is_one():
    assert line_matcher(["a", "b"], ["a", "b"]).ratio() == 1.0


def test_ratio_disjoint_is_zero():
    assert line_matcher(["a", "b"], ["x", "y"]).ratio() == 0.0


def test_ratio_bounded_zero_to_one():
    m = line_matcher(["a", "b", "c"], ["a", "x", "c"])
    r = m.ratio()
    assert 0.0 <= r <= 1.0
    # 2 matches out of 3+3=6 → 2*2/6 ≈ 0.667
    assert r == pytest.approx(2 / 3, abs=0.01)


def test_empty_inputs():
    import difflib
    assert line_matcher([], []).get_opcodes() == []
    assert line_matcher([], []).get_matching_blocks() == [difflib.Match(0, 0, 0)]
    assert line_matcher([], []).ratio() == 1.0  # both empty → identical


def test_one_side_empty():
    # a empty, b non-empty → pure insert.
    assert line_matcher([], ["a", "b"]).get_opcodes() == [("insert", 0, 0, 0, 2)]
    # a non-empty, b empty → pure delete.
    assert line_matcher(["a", "b"], []).get_opcodes() == [("delete", 0, 2, 0, 0)]


def test_pure_insertion():
    assert line_matcher(["a", "b"], ["a", "x", "b"]).get_opcodes() == [
        ("equal", 0, 1, 0, 1),
        ("insert", 1, 1, 1, 2),
        ("equal", 1, 2, 2, 3),
    ]


def test_pure_deletion():
    assert line_matcher(["a", "x", "b"], ["a", "b"]).get_opcodes() == [
        ("equal", 0, 1, 0, 1),
        ("delete", 1, 2, 1, 1),
        ("equal", 2, 3, 1, 2),
    ]


def test_token_list_inputs():
    """The matcher works on token lists, not just lines."""
    toks_a = ["def", "foo", "(", ")", ":", "return", "1"]
    toks_b = ["def", "bar", "(", ")", ":", "return", "2"]
    m = line_matcher(toks_a, toks_b)
    ops = m.get_opcodes()
    # def ( ) : return match; foo→bar and 1→2 replace.
    equal_spans = [(i1, i2) for tag, i1, i2, _, _ in ops if tag == "equal"]
    matched = sum(i2 - i1 for i1, i2 in equal_spans)
    assert matched == 5  # def, (, ), :, return


# ---------------------------------------------------------------------------
# Histogram anchor behavior: diverges from naive Myers on rare elements
# ---------------------------------------------------------------------------


def test_maximality_beats_the_intuitive_anchor():
    """RR49-05 (retitled from test_anchors_on_rarest_element — the old
    name claimed the rarest-element anchoring law this body never
    witnesses): on the classic anchor-intuition shape the maximal LCS
    is the 4 blanks; matching 'unique' would yield only length 3. The
    pinned law is MAXIMALITY — the matcher sacrifices the intuitively
    appealing unique anchor for the longer common subsequence."""
    a = ["blank", "blank", "blank", "unique", "blank"]
    b = ["blank", "unique", "blank", "blank", "blank"]
    m = line_matcher(a, b)
    _assert_valid_lcs(a, b, _pairs_from_blocks(m))
    # The maximal LCS length is 4 (the blanks); 'unique' is sacrificed for
    # maximality — exactly what a correct LCS computes.
    assert sum(n for _, _, n in m.get_matching_blocks()) == 4


def test_maximal_lcs_where_difflib_falls_short():
    """difflib's greedy get_matching_blocks is not guaranteed maximal; our
    patience-LIS is. Pin a case where histogram finds the true LCS and difflib
    does not (a known difflib limitation on interleaved repeats)."""
    import difflib
    a = ["v8", "v10", "v10", "v9", "v7", "v8", "v10", "v6", "v5", "v8", "v0", "v10", "v2"]
    b = ["v1", "v7", "v10", "v4", "v2", "v5", "v5", "v8", "v6", "v1", "v7", "v6", "v9",
         "v5", "v0", "v3", "v9", "v1", "v10", "v5", "v0"]
    truth = _dp_lcs_len(a, b)
    h_len = sum(n for _, _, n in line_matcher(a, b).get_matching_blocks())
    d_len = sum(n for _, _, n in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_matching_blocks())
    assert h_len == truth, "histogram must be maximal"
    # difflib falls short here (its documented greedy limitation).
    assert d_len < truth, "expected difflib to be non-maximal on this case"


# ---------------------------------------------------------------------------
# Golden test against git diff --histogram (the reference implementation)
# ---------------------------------------------------------------------------


@pytest.fixture
def git_available():
    # RR48-21: PATH lookup, not the hard-coded FHS pair (which silently
    # skipped the golden test on every non-FHS layout that had git)
    import shutil
    if not shutil.which("git"):
        pytest.skip("git not available")
    return True


def _git_histogram_matched_lines(a_text: str, b_text: str, tmp_path: Path) -> set[str]:
    """Run `git diff --no-index --histogram` and extract the unchanged (+) lines.

    Returns the set of lines that appear UNCHANGED in git's histogram view
    (context lines, present in both a and b at the matched positions). These are
    the lines git's histogram algorithm considered matched.
    """
    fa = tmp_path / "a.txt"
    fb = tmp_path / "b.txt"
    fa.write_text(a_text)
    fb.write_text(b_text)
    proc = subprocess.run(
        ["git", "diff", "--no-index", "--histogram", "--no-color", str(fa), str(fb)],
        capture_output=True, text=True,
    )
    # Context lines start with a space in the unified diff. Collect them.
    matched = set()
    for line in proc.stdout.splitlines():
        if line.startswith(" "):
            matched.add(line[1:])
    return matched


def test_golden_against_git_histogram(git_available, tmp_path):
    """Our histogram matcher agrees with git's histogram diff on the set of
    matched (unchanged) lines for a realistic code-like fixture."""
    a_lines = [
        "import os", "import sys", "", "def handler(req):",
        "    data = load()", "    return data", "",
        "class Service:", "    def start(self):", "        pass",
    ]
    b_lines = [
        "import os", "import json", "", "def handler(req):",
        "    data = fetch()", "    return data", "",
        "class Service:", "    def start(self):", "        pass",
        "    def stop(self):", "        pass",
    ]
    # Our matcher's matched lines.
    m = line_matcher(a_lines, b_lines)
    ours = {a_lines[i] for i, _ in _pairs_from_blocks(m)}
    # git's matched lines (context lines in the unified output).
    a_text = "\n".join(a_lines) + "\n"
    b_text = "\n".join(b_lines) + "\n"
    theirs = _git_histogram_matched_lines(a_text, b_text, tmp_path)
    # RR48-07: the claimed agreement was UNWITNESSED (theirs referenced
    # once, inside a substring check on ours; either side drifted
    # arbitrarily) — the set equality is the assertion now (RR50-06:
    # the old "modulo whitespace-only edge effects" aside deleted —
    # the assert below is STRICT, and the aside invited a future
    # loosening)
    assert ours == theirs, (sorted(ours - theirs), sorted(theirs - ours))
    # The core matched lines: import os, def handler(req):, return data, class Service, etc.
    assert "import os" in ours and "import os" in theirs
    assert "def handler(req):" in ours
    assert "class Service:" in ours
    assert "    return data" in ours  # indented line matched


# ---------------------------------------------------------------------------
# Constructor / mutator API parity with difflib
# ---------------------------------------------------------------------------


def test_set_seqs_after_construction():
    """set_seqs / set_seq1 / set_seq2 reset the memoized match."""
    m = HistogramMatcher()
    m.set_seqs(["a", "b"], ["a", "b"])
    assert m.ratio() == 1.0
    m.set_seq2(["x", "y"])
    assert m.ratio() == 0.0
    m.set_seq1(["x", "y"])
    assert m.ratio() == 1.0


def test_isjunk_and_autojunk_accepted_but_ignored():
    """The constructor accepts isjunk/autojunk for API parity (histogram has no
    junk heuristic). They must not crash and must not change the result."""
    m1 = HistogramMatcher(None, ["a", "b"], ["a", "c"], autojunk=False)
    m2 = HistogramMatcher(lambda x: False, ["a", "b"], ["a", "c"], autojunk=True)
    assert m1.get_opcodes() == m2.get_opcodes()


# ---------------------------------------------------------------------------
# char_ratio: character-level Gestalt similarity (replaces difflib .ratio())
# ---------------------------------------------------------------------------

from capybase.diff import char_ratio, _HAS_C  # noqa: E402


def test_char_ratio_identical():
    assert char_ratio("hello", "hello") == 1.0


def test_char_ratio_disjoint():
    assert char_ratio("abc", "xyz") == 0.0


def test_char_ratio_both_empty():
    assert char_ratio("", "") == 1.0


def test_char_ratio_one_empty():
    assert char_ratio("abc", "") == 0.0
    assert char_ratio("", "abc") == 0.0


def test_char_ratio_matches_gestalt_formula():
    """char_ratio IS 2*|LCS|/(len(a)+len(b)) — the Gestalt ratio. Verify against
    a DP ground-truth on a case with known LCS."""
    # "hello" vs "hallo": LCS is "hllo" (h, l, l, o) = 4. 2*4/(5+5) = 0.8
    assert char_ratio("hello", "hallo") == pytest.approx(0.8)
    # "abcdef" vs "af": LCS is "af" = 2. 2*2/(6+2) = 0.5
    assert char_ratio("abcdef", "af") == pytest.approx(0.5)


def test_char_ratio_is_maximal():
    """Our char_ratio computes the TRUE maximal LCS, so it's >= difflib's
    greedy ratio everywhere and STRICTLY greater where difflib undercounts.
    RR48-21: the old case ("ababab"/"bababa") passes at EQUALITY — the
    maximal claim was unwitnessed; this probed pair is a real difflib
    undercount (true LCS 5 of 15 chars -> 0.667; difflib's greedy
    blocks match only 4 -> 0.533), pinned strictly."""
    import difflib
    a = "abaababba"
    b = "bbbbab"
    ours = char_ratio(a, b)
    theirs = difflib.SequenceMatcher(a=a, b=b, autojunk=False).ratio()
    assert ours > theirs, (ours, theirs)
    assert ours == pytest.approx(2 * 5 / 15)   # the true LCS is 5 ("babba" tail)


def test_char_ratio_random_matches_dp_ground_truth():
    """char_ratio matches the DP ground-truth LCS ratio over random strings."""
    import random
    rng = random.Random(99)
    for _ in range(500):
        n, m = rng.randint(0, 20), rng.randint(0, 20)
        a = "".join(rng.choice("abc") for _ in range(n))
        b = "".join(rng.choice("abc") for _ in range(m))
        # DP ground truth.
        dp = [[0] * (m + 1) for _ in range(n + 1)]
        for i in range(n - 1, -1, -1):
            for j in range(m - 1, -1, -1):
                if a[i] == b[j]:
                    dp[i][j] = dp[i + 1][j + 1] + 1
                else:
                    dp[i][j] = max(dp[i + 1][j], dp[i][j + 1])
        expected = 2.0 * dp[0][0] / (n + m) if (n + m) > 0 else 1.0
        assert char_ratio(a, b) == pytest.approx(expected, abs=1e-9)


@pytest.mark.skipif(not _HAS_C, reason="C extension not available")
def test_char_ratio_performance():
    """The C char_ratio must handle SBCR-scale inputs fast: 1000 calls on
    2000-char strings must finish far inside a minute (the pure-Python DP
    would take minutes). RR48-21: the old 5s wall-clock bound was a flake
    class on loaded CI runners — the ceiling now catches only the
    CATASTROPHIC regression it exists for (DP-class slowness), never a
    slow machine."""
    import time
    text = "x = some_function(arg1, arg2)\n" * 70  # ~2000 chars
    t0 = time.monotonic()
    for _ in range(1000):
        char_ratio(text, text)
    elapsed = time.monotonic() - t0
    assert elapsed < 60.0, \
        f"char_ratio catastrophically slow: {elapsed:.1f}s for 1000 calls"


# ---------------------------------------------------------------------------
# C extension parity: C histogram_match vs pure-Python _histogram_diff
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not _HAS_C, reason="C extension not available")
def test_c_histogram_match_matches_python_maximality():
    """The C histogram_match produces the same LCS LENGTH as the pure-Python
    _histogram_diff over random inputs (both maximal). The exact pairs may
    differ (multiple maximal LCS exist), but the length must match."""
    import random
    from capybase.diff import _histogram_diff
    from capybase import _cdiff
    rng = random.Random(2025)
    for _ in range(300):
        vocab = [f"v{i}" for i in range(rng.randint(2, 10))]
        a = [rng.choice(vocab) for _ in range(rng.randint(0, 25))]
        b = [rng.choice(vocab) for _ in range(rng.randint(0, 25))]
        c_len = len(_cdiff.histogram_match(a, b))
        py_len = len(_histogram_diff(a, b))
        assert c_len == py_len, f"C={c_len} != py={py_len} on a={a}, b={b}"


def test_match_namedtuple_has_size_field():
    """Our Match namedtuple supports .size (the field callers depend on)."""
    from capybase.diff import Match
    m = Match(0, 0, 5)
    assert m.size == 5
    assert m.a == 0
    assert m.b == 0


@pytest.mark.skipif(not _HAS_C, reason="C extension not available")
def test_rr15_01_native_histogram_validity_and_lcs_completeness():
    """RR15-01 (CRITICAL-flagged; dispositioned UNREACHABLE-as-behavior
    and HARDENED): the report traced trailing-suffix omission and
    relative-bounds recursion from the PYTHON reference's anchoring —
    but the C anchors on the full-candidate LIS, under which any
    matchable gap content extends the chain by construction, so both
    cited paths never fire (4000-case differential testing against
    brute-force LCS: zero validity or completeness deviations,
    pre-AND-post hardening). The latent misbounded recursion was real
    code, though — refine_gaps now carries the slice bounds and the
    trailing gap, matching its own comments, for provably zero
    behavior change. This pin freezes the observable contract the
    hardening must not disturb: equal-content, strictly-monotone
    pairs, exactly LCS-length, on duplicate-heavy inputs."""
    import random
    from capybase import _cdiff as C

    def lcs_len(a, b):
        dp = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
        for i in range(len(a) - 1, -1, -1):
            for j in range(len(b) - 1, -1, -1):
                dp[i][j] = dp[i + 1][j + 1] + 1 if a[i] == b[j] \
                    else max(dp[i + 1][j], dp[i][j + 1])
        return dp[0][0]

    rng = random.Random(4242)
    for _ in range(300):
        n, m = rng.randint(1, 12), rng.randint(1, 12)
        vocab = rng.randint(2, 6)
        a = [rng.randint(0, vocab) for _ in range(n)]
        b = [rng.randint(0, vocab) for _ in range(m)]
        got = C.histogram_match(a, b)
        assert all(a[i] == b[j] for i, j in got), (a, b, got)
        for (i1, j1), (i2, j2) in zip(got, got[1:]):
            assert i1 < i2 and j1 < j2, (a, b, got)
        assert len(got) == lcs_len(a, b), (a, b, got)
    # the report's trailing-tail hand shape
    assert sorted(C.histogram_match(
        ["x1", "gapA", "x2", "tail1", "tail2"],
        ["x1", "gapB", "x2", "tail1", "tail2"])) == \
        [(0, 0), (2, 2), (3, 3), (4, 4)]


@pytest.mark.skipif(not _HAS_C, reason="C extension not available")
def test_rr15_02_char_ratio_codepoint_parity():
    """RR15-02 (fails pre-fix): the native char_ratio unpacked strings
    as UTF-8 BYTES ("s#") — two disjoint multi-byte characters matched
    on shared continuation bytes (é vs ñ -> 0.5; the Python reference
    computes 0.0), so native and fallback environments ranked entity
    similarity differently. The C now reads CODEPOINTS ("UU" +
    PyUnicode_READ_CHAR); native == fallback at every input."""
    import random
    from capybase import _cdiff as C
    from capybase.diff import _char_ratio_py as PY, char_ratio
    assert C.char_ratio("\u00e9", "\u00f1") == 0.0
    assert char_ratio("\u00e9", "\u00f1") == 0.0
    rng = random.Random(7)
    alphabets = ["ab", "abc\u00e9\u00f1\u4e2d", "\u4e2d\u6587\u30a2\u30ea",
                 "a\u0301bc"]
    for _ in range(400):
        al = rng.choice(alphabets)
        a = "".join(rng.choice(al) for _ in range(rng.randint(0, 10)))
        b = "".join(rng.choice(al) for _ in range(rng.randint(0, 10)))
        assert abs(C.char_ratio(a, b) - PY(a, b)) <= 1e-12, (a, b)
    # controls: empty laws and identical strings unchanged
    assert char_ratio("", "") == 1.0
    assert char_ratio("x", "") == 0.0
    assert char_ratio("\u4e2d\u6587", "\u4e2d\u6587") == 1.0


def test_rr15_13_cosine_clamped_to_unit_range():
    """RR15-13 (fails pre-fix): the raw dot/(|a||b|) quotient drifts
    past 1.0 on near-identical large-magnitude vectors (measured
    1.0000000000000007 in a 200k random hunt), and any downstream
    math.acos raises a domain error on the overshoot. Clamped to
    [-1, 1]; the inner per-call `import math` moved to module level."""
    import math
    from capybase.diff import cosine_similarity
    # the measured drift shape: identical large-magnitude vectors
    a = [987654.321, -123456.789, 555555.555, -777777.777]
    assert cosine_similarity(a, a) <= 1.0
    # exhaustive hunt stays in range and acos never raises
    import random
    rng = random.Random(11)
    for _ in range(20000):
        n = rng.randint(2, 8)
        v = [rng.uniform(-1e6, 1e6) for _ in range(n)]
        w = v[:] if rng.random() < 0.5 else [
            x + rng.uniform(-1e-3, 1e-3) for x in v]
        c = cosine_similarity(v, w)
        assert -1.0 <= c <= 1.0
        math.acos(c)
    # controls: the canonical values are unchanged
    assert cosine_similarity([1, 0], [0, 1]) == 0.0
    assert cosine_similarity([1, 0], [-1, 0]) == -1.0


def test_rr15_15_histogram_validity_after_dead_code_removal():
    """RR15-15: b_counts/a_count were computed and never read — dead
    leftovers of an unbuilt rarest-first design whose claim also sat
    in the docstring. Removed; the anchoring is the patience emission
    order alone. This pin freezes the output contract the removal
    must not disturb (the RR15-01 native pin covers the C side)."""
    import random
    from capybase.diff import _histogram_diff
    rng = random.Random(5)
    for _ in range(2000):
        a = [rng.randint(0, 4) for _ in range(rng.randint(0, 10))]
        b = [rng.randint(0, 4) for _ in range(rng.randint(0, 10))]
        got = _histogram_diff(a, b)
        assert all(a[i] == b[j] for i, j in got)
        for (i1, j1), (i2, j2) in zip(got, got[1:]):
            assert i1 < i2 and j1 < j2


def test_rr16_01_histogram_diff_is_maximal():
    """RR16-01 disposition pin: the report's leg-1 dead frequency tables
    were removed by RR15-15 (the live comment cites it — stale
    coordinates), and the leg-2 'half-sided gap blindspot' is not a
    defect: the gap and trailing-suffix conditions EXACTLY gate slice
    non-emptiness (a skipped gap has an empty slice on one axis —
    nothing matchable inside), and the report's victim
    (["x","y","z"] vs ["z","x","y","z"]) returns the full 3-chain,
    not the claimed single match. A randomized differential against
    the true LCS DP holds the maximality contract permanently."""
    from capybase.diff import _histogram_diff

    assert _histogram_diff(["x", "y", "z"], ["z", "x", "y", "z"]) == \
        [(0, 1), (1, 2), (2, 3)]
    assert _histogram_diff(["a", "b"], ["a", "b", "c"]) == [(0, 0), (1, 1)]
    assert _histogram_diff(["z", "x"], ["z"]) == [(0, 0)]

    import random

    def dp_lcs(a, b):
        n, m = len(a), len(b)
        dp = [[0] * (m + 1) for _ in range(n + 1)]
        for i in range(n - 1, -1, -1):
            for j in range(m - 1, -1, -1):
                dp[i][j] = (dp[i + 1][j + 1] + 1 if a[i] == b[j]
                            else max(dp[i + 1][j], dp[i][j + 1]))
        return dp[0][0]

    rng = random.Random(16)
    for _ in range(300):
        n, m = rng.randint(0, 12), rng.randint(0, 12)
        alpha = "xyzwq"[: rng.randint(2, 5)]
        a = [rng.choice(alpha) for _ in range(n)]
        b = [rng.choice(alpha) for _ in range(m)]
        got = _histogram_diff(a, b)
        assert all(a[i] == b[j] for i, j in got)
        assert all(got[k][0] < got[k + 1][0] and got[k][1] < got[k + 1][1]
                   for k in range(len(got) - 1))
        assert len(got) == dp_lcs(a, b), (a, b, got)


def test_rr26_31_nonfinite_vectors_score_zero_and_absent_names_do_not_crash():
    """RR26-31 (fails pre-fix on both legs): (A) a non-finite vector
    component poisoned dot and the norms to NaN — IEEE-754 comparisons
    against NaN are all False, so min(1.0, nan) == 1.0 and the clamp
    CERTIFIED corrupt vectors as a PERFECT 1.0 match (probe pre-fix:
    [nan, 1.0] vs [1.0, 1.0] scored 1.0), prioritizing corrupt
    candidates in critic scoring. Non-finite input (or a non-numeric
    slot) now reads as no signal: 0.0. (B) char_ratio(None, ...) hit
    the C extension's type check and crashed the character-verification
    pass; an absent name follows the metric's own conventions — both
    absent → 1.0 (the both-empty law), one absent → 0.0 (disjoint)."""
    from capybase.diff import char_ratio, cosine_similarity

    # Leg A: corrupt vectors score 0.0 (pre-fix: 1.0 — the false
    # perfect match), finite math unchanged
    nan = float("nan")
    assert cosine_similarity([nan, 1.0], [1.0, 1.0]) == 0.0
    assert cosine_similarity([1.0, 1.0], [nan, 1.0]) == 0.0
    assert cosine_similarity([float("inf"), 1.0], [1.0, 1.0]) == 0.0
    assert cosine_similarity([1.0, "x"], [1.0, 1.0]) == 0.0
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == 1.0
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == 0.0

    # Leg B: absent names follow the both-empty / disjoint conventions
    # (pre-fix: TypeError 'argument 1 must be str, not None')
    assert char_ratio(None, None) == 1.0
    assert char_ratio(None, "test") == 0.0
    assert char_ratio("test", None) == 0.0
    assert char_ratio("abc", "abc") == 1.0
