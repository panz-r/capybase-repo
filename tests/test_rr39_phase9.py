"""Round 39 (REVIEW-REPORT-27) Extension III — RR39-76..86 (11
findings).
"""

from __future__ import annotations

import math
from types import SimpleNamespace


def test_rr39_76_crlf_blank_lines_normalize_identically():
    from capybase.exact_reuse import _normalize_preimage
    lf = "def f():\n    x = 1\n    \n    return x\n"
    crlf = "def f():\r\n    x = 1\r\n    \r\n    return x\r\n"
    assert _normalize_preimage(lf) == _normalize_preimage(crlf), (
        "preimage equality ignores the terminator convention "
        "(pre-fix: the indented blank line kept its \\r)")


def test_rr39_77_check_apply_tri_state_annotation():
    import inspect
    from capybase.git_backend import GitBackend
    sig = inspect.signature(GitBackend.check_apply)
    assert sig.return_annotation in (bool | None, "bool | None"), (
        "check_apply declares its tri-state (None = the check could "
        "not run)")


def test_rr39_78_heavy_modify_no_longer_double_counts():
    from capybase.classifier import _classify_nontrivial, _HEAVY_MODIFY_ENTITIES
    # a small clean 3-entity refactor on ONE function: size small,
    # no overlaps, severity medium — pre-fix touches_def +
    # heavy_modify double-counted to strong=2 and escalated to hard
    out = _classify_nontrivial(
        size=8, touches_def=True, same_line_overlap=False,
        same_symbol_overlap=False, severity="medium",
        merge_kind="both_modify", modify_delete=False,
        ops_modified=_HEAVY_MODIFY_ENTITIES, reasons=[])
    assert out != "hard", (
        f"a single-factor heavy modify stays out of the hard band "
        f"(got {out}; pre-fix: touches_def double-counted)")


def test_rr39_79_worker_tunnels_base_exceptions():
    import inspect
    from capybase.adapters import llm_openai as L
    src = inspect.getsource(L)
    assert "except BaseException as exc:" in src, (
        "the daemon worker tunnels BaseException — a KeyboardInterrupt "
        "in the reader died silently and the main thread blocked the "
        "full generation window")


def test_rr39_80_single_line_fence_pair_is_closed():
    from capybase.adapters.llm_openai import _try_parse_complete
    # a one-line fenced JSON payload must not read as an unclosed
    # block (pre-fix: the stream ran to network timeout)
    single = '```json {"resolved_text": "x"} ```\n'
    parsed, _parts = _try_parse_complete(single)
    assert parsed, (
        "the single-line fence pair parses (pre-fix: _open stayed "
        "True and the stream read to network timeout)")


# ---------------------------------------------------------------------------
# RR39-81..86 — the review pass: six Extension-III fixes carried no
# regression pins (the commit message's "+12" claimed them). All six
# were probed through the production entries before pinning.
# ---------------------------------------------------------------------------

def test_rr39_81_comment_brace_never_rejects_the_destination():
    """A trailing comment carrying an unclosed brace ("use std::io; //
    see {docs") made the raw brace scan reject a VALID destination
    line and import union declined. The scan runs on the family's
    comment-masked line (pre-fix: False)."""
    from capybase.import_union import _is_single_line_use
    assert _is_single_line_use("use std::io; // see {docs")
    assert _is_single_line_use("use std::io;")
    assert not _is_single_line_use("let x = {unclosed;")


def test_rr39_82_coverage_counts_multiplicity():
    """intent_coverage_score's set arithmetic collapsed multiplicity —
    a side adding three identical lines scored 1/1 coverage for a
    candidate keeping ONE, and a base line already present made every
    addition of it invisible. Counter multisets."""
    from capybase.structural_resolver import intent_coverage_score
    cov = intent_coverage_score("a\nb\n", "a\n",
                                "a\nb\nb\nb\n", "a\nb\n")
    assert cov < 1.0, (
        "dropping two of three identical additions costs coverage "
        "(pre-fix: the set saw one b and scored 1.0)")
    assert intent_coverage_score(
        "a\nb\nb\nb\n", "a\n", "a\nb\nb\nb\n", "a\nb\nb\nb\n") == 1.0


def test_rr39_83_crlf_width_feeds_the_deferred_offset():
    """The deferred-core offset's +1-per-prefix-line assumed LF — a
    CRLF tree drifted by len(prefix) bytes and the deferred splice
    landed mid-token. The terminator's width is the worktree's own:
    the offset lands exactly AFTER a CRLF (pre-fix: one byte short,
    inside the last prefix line)."""
    from capybase.conflict_model import ConflictUnit, ConflictSide
    from capybase.structural_resolver import _resolve_structurally_core
    lines = [f"l{i}" for i in range(1, 16)]
    base = "\r\n".join(lines) + "\r\n"
    # overlapping modifies (current edits lines 7-9, replayed 8-10):
    # partial_disjoint declines and the GENERALIZED mini-conflict
    # defers the ambiguous core — the rule whose offset arithmetic
    # the drift lived in.
    cur = lines.copy(); cur[6:9] = ["cur_a", "cur_b", "cur_c"]
    rep = lines.copy(); rep[7:10] = ["rep_b", "rep_c", "rep_d"]
    u = ConflictUnit(
        path="f.py", language="python", conflict_type="UU",
        unit_id="f.py:1:0", unit_kind="text_marker_block",
        session_id="s", step_index=1,
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="\r\n".join(cur) + "\r\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="\r\n".join(rep) + "\r\n"),
        original_worktree_text=base, marker_span=(0, 14),
    )
    r = _resolve_structurally_core(u)
    assert r is not None and r.deferred_core, "the fixture defers a core"
    off = r.deferred_core_offset
    assert r.text[off - 2:off] == "\r\n", (
        "the deferred splice lands on the CRLF boundary (pre-fix: "
        "the +1-per-line drift put it inside the last prefix line)")


def test_rr39_84_walk_prunes_the_object_tree():
    """_iter_files rglob'd the whole repo — .git/objects fully
    descended before the filter ran (tens of seconds, OOM-scale on
    large repos). os.walk with in-place pruning stops the descent:
    no .git path is ever yielded, real text files are."""
    import os
    import tempfile
    from capybase.search_expansion import SearchExpander
    d = tempfile.mkdtemp()
    for sub in (".git/objects", "src"):
        os.makedirs(os.path.join(d, sub))
    for rel in (".git/objects/aa", "src/a.py", "src/b.h"):
        with open(os.path.join(d, rel), "w") as fh:
            fh.write("x\n")
    got = sorted(str(p) for p in SearchExpander(d)._iter_files())
    assert not any(".git" in p for p in got)
    assert got == [os.path.join(d, "src") + x for x in ("/a.py", "/b.h")]
    # the PRUNING is the load-bearing half (the finding is performance:
    # the pre-fix yield-set was already clean, but rglob DESCENDED the
    # object tree first). In-place dirs[:] pruning stops the walk.
    import inspect
    body = inspect.getsource(SearchExpander._iter_files)
    assert "dirs[:]" in body, (
        "the walk prunes in place (pre-fix: rglob descended .git/"
        "objects and vendor trees before the filter ran)")


def test_rr39_85_nan_confidence_loses_the_tie_deterministically():
    """A NaN confidence through the tuple tie-break key degraded the
    total order to arbitrary winners (and None crashed Timsort). The
    finite-safe accessor walls both to 0.0: the NaN candidate now
    deterministically loses a confidence tie to a real 0.5 — pre-fix
    the NaN rode the key and the sort kept the (arbitrary) input
    order."""
    from capybase.conflict_model import CandidateResolution
    from capybase.consensus import select

    def _cand(mid: str, conf: float, text: str) -> CandidateResolution:
        return CandidateResolution(
            candidate_id=f"u:{mid}", unit_id="u", model_name=mid,
            resolved_text=text, prompt_version="v1",
            provenance="plain_llm", explanation="",
            self_reported_confidence=conf)

    # DISTINCT texts: two singleton clusters tie on size, and the
    # cluster order is the confidence tie-break's own stage.
    nan_first = _cand("m1", float("nan"), "aaa")
    half = _cand("m2", 0.5, "bbb")
    report = select([nan_first, half], "rust")
    winner = report.winner
    assert winner is not None and winner.model_name == "m2", (
        "the 0.5-confidence candidate wins the tie (pre-fix: the NaN "
        "key kept the input order and m1 won)")
    # the bool wall (the second review): True is an int to isinstance —
    # a bool confidence sorts as 0.0, never as 1.0. Pydantic coerces
    # True to 1.0 at construction, so the raw shape arrives only
    # through unvalidated construction (model_construct — the
    # deserialized/duck-typed class the wall's comment names).
    true_c = CandidateResolution.model_construct(
        candidate_id="u:m3", unit_id="u", model_name="m3",
        resolved_text="ccc", prompt_version="v1", provenance="plain_llm",
        explanation="", self_reported_confidence=True)
    real = _cand("m4", 0.5, "ddd")
    report2 = select([true_c, real], "rust")
    assert report2.winner is not None and report2.winner.model_name == "m4", (
        "a bool confidence walls to 0.0 (True is not confidence 1.0)")


def test_rr39_86_punctuation_adjacent_comment_still_strips():
    """A trailing comment directly ADJACENT to punctuation
    ("x = 1;// note") survived the strip (the whitespace-only
    predecessor check) and split consensus clusters over a formatting
    difference. The predecessor set covers code punctuation."""
    from capybase.consensus import _strip_trailing_comment
    assert _strip_trailing_comment("x = 1;// note", language="rust") \
        == "x = 1;"
    assert _strip_trailing_comment("x = 1; // note", language="rust") \
        == "x = 1;"
    # the language law stands: // is NOT a comment in python
    assert _strip_trailing_comment("x = a // b", language="python") \
        == "x = a // b"
