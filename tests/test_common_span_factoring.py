"""Common-span factoring (S28-136): lossless shrinking of large conflict
sides for the LLM prompt.

When the three sides share large identical line runs, the resolve prompt
renders each side as differing segments + ordered ``@Ak`` references; the
model's resolution may reference them, and capybase re-expands the shared
spans verbatim into the final resolved text. Pins: the 3-way common-run
computation (interval intersection, the reviewer's A1/A2/A3 shape), the
expansion protocol (strict), and the rendering (per-side elision with
ordered references).
"""

from __future__ import annotations

from capybase.common_spans import (
    expand_factored_resolution, factor_common_spans, ref_index,
)
from capybase.conflict_model import (
    ConflictSide, ConflictUnit, estimate_tokens,
)


def _reviewer_example():
    """The external review's exact shape: one side renames process_user →
    persist_user; the replayed side inserts an audit call. Padding lines
    give the shared span enough bulk to clear the factoring gate."""
    pad = [f"    passthrough_{i} = {i}" for i in range(20)]
    base = "def process_user(user):\n    validate(user)\n" + "\n".join(
        pad + ["    save(user)"])
    cur = base.replace("process_user", "persist_user")
    rep = ("def process_user(user):\n    validate(user)\n    audit(user)\n"
           + "\n".join(pad + ["    save(user)"]))
    return base, cur, rep


# ---------------------------------------------------------------------------
# Factoring
# ---------------------------------------------------------------------------


def test_reviewer_shape_factors_into_shared_span_plus_deltas():
    base, cur, rep = _reviewer_example()
    f = factor_common_spans(base, cur, rep, min_run=2, min_shared_lines=8)
    assert f is not None
    # The shared span is the identical tail (pad + save) — common to all
    # three. The deltas carry the rename (cur) and the audit insertion (rep).
    assert f["shared_lines"] >= 20
    assert "persist_user" in f["rendered_cur"]
    assert "process_user" in f["rendered_rep"]
    assert "audit" in f["rendered_rep"]
    # The shared span TEXT comes from base (pad + save).
    assert f["spans"] and "save(user)" in f["spans"][-1]


def test_below_gate_returns_none():
    base = "def f():\n    return 1\n    return 2\n    return 3\n"
    cur = "def g():\n    return 1\n    return 2\n    return 3\n"
    rep = "def h():\n    return 1\n    return 2\n    return 3\n"
    # All sides identical except single leading tokens: the common runs are
    # 2 lines each — below min_run → nothing factorable.
    assert factor_common_spans(base, cur, rep) is None


def test_no_common_material_returns_none():
    base = "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\n"
    cur = "x = 10\ny = 20\nz = 30\n"
    rep = "q = 100\nw = 200\n"
    assert factor_common_spans(base, cur, rep) is None


def test_document_order_and_ref_numbering():
    pad = "\n".join(f"    shared_{i} = {i}" for i in range(8))
    base = f"def f():\n{pad}\n    mid = 1\n{pad}\n"
    cur = f"def f():\n{pad}\n    mid = 2\n{pad}\n"
    rep = f"def f():\n{pad}\n    mid = 3\n{pad}\n"
    f = factor_common_spans(base, cur, rep, min_run=2, min_shared_lines=4)
    assert f is not None
    assert "@A2" in f["rendered_base"] and "@A1" in f["rendered_base"]
    # document order: @A1 appears before @A2 in every rendered side
    assert f["rendered_base"].index("@A1") < f["rendered_base"].index("@A2")


def test_identical_sides_still_factor_but_expansion_trivial():
    base = "def f():\n" + "\n".join(f"    x{i} = {i}" for i in range(60))
    f = factor_common_spans(base, base, base)
    assert f is not None  # identical sides are 100% common material
    # expansion of a fully-shared render reconstructs the side verbatim
    assert expand_factored_resolution(f["rendered_base"], f["spans"]) == base


# ---------------------------------------------------------------------------
# Expansion protocol
# ---------------------------------------------------------------------------


def test_expand_interleaves_refs_and_literals():
    spans = ["alpha-line\nalpha-line2", "beta-line"]
    text = "@A1\nmid = 1\n@A2\n"
    assert expand_factored_resolution(text, spans) == (
        "alpha-line\nalpha-line2\nmid = 1\nbeta-line\n")


def test_expand_unknown_index_declined():
    assert expand_factored_resolution("@A9", ["x"]) is None


def test_expand_out_of_order_declined():
    spans = ["a\n", "b\n"]
    assert expand_factored_resolution("@A2\n@A1\n", spans) is None


def test_expand_repeated_ref_declined():
    spans = ["a\n", "b\n"]
    assert expand_factored_resolution("@A1\n@A1\n", spans) is None


def test_expand_missing_span_declined():
    spans = ["a\n", "b\n"]
    assert expand_factored_resolution("@A1\n", spans) is None


def test_partial_line_ref_does_not_satisfy_coverage():
    """A reference mid-line (inside a code line) does NOT count as a
    reference — the strict coverage check still fails the reconstruction
    (the shared span would be silently dropped)."""
    spans = ["span text"]
    text = "code = compute(@A1)\n"
    assert expand_factored_resolution(text, spans) is None


def test_ref_index_semantics():
    assert ref_index("@A1") == 0
    assert ref_index("@A12") == 11
    # the renderer's annotated form is tolerated (trailing count hint)
    assert ref_index("@A1 (6 shared lines elided)") == 0
    assert ref_index("code @A1") is None


# ---------------------------------------------------------------------------
# Lossless round trip: elide, then re-expand, per side
# ---------------------------------------------------------------------------


def _multi_span_fixture():
    base_parts, cur_parts, rep_parts = [], [], []
    for k in range(6):
        run = [f"    shared_{k}_{j} = {j}" for j in range(6)]
        base_parts += run
        cur_parts += run
        rep_parts += run
        base_parts.append(f"    base_delta_{k} = {k}")
        cur_parts.append(f"    cur_delta_{k} = {k}")
        rep_parts.append(f"    rep_delta_{k} = {k}")
    return ("\n".join(base_parts), "\n".join(cur_parts),
            "\n".join(rep_parts))


def _reexpand(rendered: str, spans: list[str]) -> str:
    rebuilt = []
    for line in rendered.split("\n"):
        idx = ref_index(line)
        rebuilt.append(spans[idx] if idx is not None else line)
    return "\n".join(rebuilt)


def test_round_trip_reconstructs_each_side_losslessly():
    """Factoring elides shared runs from a side's rendering; substituting
    the spans back at the reference positions must reproduce the ORIGINAL
    side text exactly — the definition of lossless. Applied to all three
    sides of a multi-span fixture."""
    base, cur, rep = _multi_span_fixture()
    f = factor_common_spans(base, cur, rep, min_run=2, min_shared_lines=8)
    assert f is not None and len(f["spans"]) >= 2
    for rendered, original in (
        (f["rendered_base"], base),
        (f["rendered_cur"], cur),
        (f["rendered_rep"], rep),
    ):
        rebuilt = _reexpand(rendered, f["spans"])
        assert rebuilt == original, (
            "lossless reconstruction violated:\n--- rendered ---\n"
            f"{rendered}\n--- rebuilt ---\n{rebuilt}\n--- original ---\n"
            f"{original}")


def test_expansion_of_rendered_base_by_spans_equals_base():
    """The rendered side + the span list, re-expanded, must equal the
    original side exactly (stronger than the ref-position check: this is
    the expand_factored_resolution protocol applied to a render)."""
    base, cur, rep = _reviewer_example()
    f = factor_common_spans(base, cur, rep, min_run=2, min_shared_lines=8)
    assert f is not None
    expanded = expand_factored_resolution(f["rendered_base"], f["spans"])
    assert expanded == base


# ---------------------------------------------------------------------------
# S28-136 integration: the oversize pre-guard measures the FACTORED
# essential, and the factoring stash computes BEFORE that guard (ordering
# regression: the stash originally lived after the guard, so oversized
# units were skipped before factoring ever engaged).
# ---------------------------------------------------------------------------


def test_oversize_guard_measures_factored_essential(repo):
    """With the factoring stash active, the pre-guard's essential is the
    FACTORED sides' size — not the raw windowed marker text."""
    import json

    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine
    from capybase.conflict_model import estimate_tokens

    cfg = Config()
    cfg.model.model = "fake"
    cfg.model.context_window = 300
    # reserve=100 (not 0): the guard's `or 1024` fallback treats 0 as unset
    cfg.model.completion_reserve = 100
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    engine = ResolutionEngine(cfg.model, client=object())
    orch = Orchestrator(
        cfg, repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    unit = ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="b"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="c"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="r"),
        original_worktree_text="def f():\n    x = 1\n",
        marker_span=(1, 1),
    )
    rendered = {
        "rendered_cur": "cur delta lines\n" * 10,
        "rendered_base": "base delta lines\n" * 10,
        "rendered_rep": "rep delta lines\n" * 10,
    }
    unit.structural_metadata["_common_span_factoring"] = rendered

    oversized, essential, available = orch._llm_oversized_for_window(unit)
    expected = estimate_tokens(
        rendered["rendered_cur"] + "\n" + rendered["rendered_base"]
        + "\n" + rendered["rendered_rep"])
    assert essential == expected, (
        f"the guard must measure the FACTORED sides ({expected}), "
        f"got {essential}")
    assert not oversized  # 10x3 delta lines fit comfortably in 300 tokens


def test_factoring_stash_computes_before_oversize_guard():
    """Ordering regression: the factoring stash must compute BEFORE the
    oversize pre-guard in _resolve_unit — the pre-guard reads the stash to
    measure the factored essential; a stash computed after the guard made
    the whole mechanism dead for fresh oversized units (the exact cases
    the pilot targets)."""
    src = (repo_root() / "src" / "capybase" / "orchestrator.py").read_text()
    stash_at = src.find("S28-136 common-span factoring (MUST run before")
    guard_at = src.find("# LLM size guard: if the essential conflict content")
    assert stash_at != -1 and guard_at != -1
    assert stash_at < guard_at, (
        "the factoring stash must be computed before the oversize pre-guard")
    # And it must be a SIBLING cascade stage (8-space indent). Regression:
    # the block once shipped nested inside the source-portfolio branch at a
    # deeper indent, AFTER that branch's `return early` — syntactically
    # valid, unreachable dead code, and every pilot prompt went out
    # unfactored while the guard measured raw essentials.
    stage = src[stash_at:guard_at]
    ifs = [ln for ln in stage.split("\n") if ln.strip().startswith("if (")]
    assert ifs, "factoring stage entry `if (` not found before the guard"
    assert ifs[0].startswith("        if ("), (
        "the factoring stage must sit at cascade-stage indent (8 spaces), "
        f"not nested: found indent {len(ifs[0]) - len(ifs[0].lstrip())}")


def test_resolve_unit_attaches_stash_and_llm_prompt_is_factored(repo):
    """End-to-end pin for the same regression: a fresh _resolve_unit on an
    oversized-but-factorable unit must attach the stash ITSELF (not rely on
    a pre-seeded one), pass the oversize guard on the FACTORED essential,
    and send a factored prompt (@A1, shared run elided) to the client."""
    from capybase.adapters.llm_openai import LLMResponse
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine

    common = "".join(f"shared_line_{i:03d} = {i}\n" for i in range(80))
    cur_t = "cur_top = 'd1'\n" + common + "cur_bottom = 'd2'\n"
    rep_t = "rep_top = 'd3'\n" + common + "rep_bottom = 'd4'\n"

    cfg = Config()
    cfg.model.model = "fake"
    cfg.model.samples = 1
    cfg.model.enable_self_consistency = False
    # Window small enough that the raw side-sum is oversized (~1160t > 200t)
    # but the factored sides (2 deltas + one @A1 ref per side) fit.
    cfg.model.context_window = 300
    cfg.model.completion_reserve = 100
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.validation.enable_per_unit_syntax_check = False
    cfg.features.structural_resolution = False
    cfg.features.combination_search = False
    cfg.future.enable_source_portfolio = False
    cfg.future.enable_common_span_factoring = True

    captured: list = []

    class _Capture:
        def complete(self, messages, *, model, temperature, max_tokens,
                     json_mode):
            captured.append(messages)
            return LLMResponse(text="garbage — parse must fail, that is fine")

    engine = ResolutionEngine(cfg.model, client=_Capture())
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=engine,
                        out=lambda *_a, **_k: None)
    orch.step = 1

    unit = ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=common),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur_t),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep_t),
        original_worktree_text=cur_t,  # windowed block is oversized unfactored
        marker_span=(0, cur_t.count("\n") - 1),
    )
    outcome = orch._resolve_unit(unit, max_retries=0)

    assert unit.structural_metadata.get("_common_span_factoring") is not None, (
        "the orchestrator must attach the factoring stash on a fresh resolve "
        "(dead-code regression: the stage once sat behind a `return early`)")
    assert captured, (
        "the unit must reach the LLM — the guard must measure the FACTORED "
        "essential, not skip it as oversized")
    assert "@A1 (" in str(captured[0]), "the prompt must be factored"
    assert "shared_line_040" not in str(captured[0]), (
        "the shared run must be elided from the prompt")
    assert "too large for model window" not in (outcome.reason or "")


def repo_root():
    from pathlib import Path
    return Path(__file__).resolve().parent.parent


def test_rr16_10_no_none_sides_ever_ship():
    """RR16-10 disposition pin: _render's overlapping-image None was
    shipped inside the result dict (callers concatenate the sides into
    prompt strings). The branch is UNREACHABLE by construction — shifts
    are match-block-derived and difflib blocks ascend on BOTH axes, so
    consecutive ranges' side images cannot overlap (4000-case fuzz with
    insertions and deletions: zero) — and the hardening guard now
    declines to None (the callers' unfactored fallback) if that
    monotonicity ever breaks. The fuzz battery freezes the invariant."""
    import random
    from capybase.common_spans import factor_common_spans

    rng = random.Random(16)
    checked = 0
    for _ in range(600):
        n = rng.randint(20, 60)
        base = [rng.choice("abcde") for _ in range(n)]
        sides = []
        for _ in range(2):
            arr = list(base)
            for _ in range(rng.randint(1, 4)):
                i = rng.randrange(len(arr))
                if rng.random() < 0.4 and len(arr) > 10:
                    del arr[i:i + rng.randint(1, 3)]
                else:
                    arr.insert(i, rng.choice("xyz"))
            sides.append(arr)
        r = factor_common_spans("\n".join(base), "\n".join(sides[0]),
                                "\n".join(sides[1]),
                                min_run=2, min_shared_lines=6)
        if r is not None:
            checked += 1
            assert isinstance(r["rendered_base"], str)
            assert isinstance(r["rendered_cur"], str)
            assert isinstance(r["rendered_rep"], str)
    assert checked > 50  # the battery really exercised factored results


def test_rr22_36_code_shaped_at_lines_stay_literal():
    """RR22-36 (fails pre-fix): the \\b boundary let @A<digits>
    followed by ANY non-word char match — decorators (@A1(cls)),
    attribute accesses, and ruby-style assignments were intercepted
    as span references: real code lines DISCARDED and replaced with
    span text, or the later true reference read as a duplicate and
    the expansion aborted (probe pre-fix: ref_index('@A1(cls)') == 0,
    expansion None). A reference line is @A<digits> optionally
    followed ONLY by the renderer's own parenthesized annotation."""
    from capybase.common_spans import expand_factored_resolution, ref_index
    assert ref_index("@A1(cls)") is None
    assert ref_index("@A1.prop") is None
    assert ref_index("@A1 = calc()") is None
    assert ref_index("@A1") == 0
    assert ref_index("@A2 (12 shared lines elided)") == 1
    # the decorator line survives literally; the true reference expands
    spans = ["def common():\n    pass\n"]
    resolved = "@A1(cls)\ndef serialize():\n    pass\n@A1 (2 elided)\n"
    out = expand_factored_resolution(resolved, spans)
    assert out is not None
    assert "@A1(cls)" in out          # the decorator kept
    assert "def common():" in out     # the span expanded
    assert "def serialize():" in out


def _csp_lines(base, edits):
    """Apply {start: (n_delete, [new_lines])} edits to a base line
    list, returning the edited list (1-based start, inclusive)."""
    out = list(base)
    for start in sorted(edits, reverse=True):
        ndel, ins = edits[start]
        out[start - 1:start - 1 + ndel] = ins
    return out


def test_rr24_28_intersections_of_disjoint_blocks_are_disjoint_adjacent():
    """RR24-28 freeze (observation-false): the report claimed the
    disjointify loop's `if lo < prev_hi: continue` DROPPED valid
    overlapping ranges (its PoC allegedly collapsed 300 lines to
    [[0, 100]]). Live pre-fix probes: the exact PoC input yields
    BOTH ranges — [[0, 90, 0, 0], [90, 250, 11, 11]], adjacent not
    overlapping — and the drop branch is unreachable by
    construction: difflib matching blocks are non-overlapping in
    both coordinates, and the intersection of two disjoint interval
    families is disjoint-adjacent. This pin freezes that law so a
    future matching-block change that breaks it fails HERE."""
    from capybase.common_spans import _qualifying_common_ranges
    import random

    # (a) the report's PoC shape (edits near line 100, a long
    # common run behind and ahead) — both ranges survive; the
    # claimed collapse to a single [[0, 100]] does not reproduce.
    base = [f"line {i}" for i in range(300)]
    cur = _csp_lines(base, {101: (1, ["edited in current"])})
    rep = _csp_lines(base, {101: (1, ["edited in current",
                                      "added in replayed"]*5)})
    out = _qualifying_common_ranges(base, cur, rep, min_run=4)
    assert out == [[0, 100, 0, 0], [101, 300, 0, 9]], out

    # (b) two-shift construction (cur inserts at 60, rep at 100):
    # three ranges, every consecutive pair disjoint-ADJACENT
    # (b[0] >= a[1], never b[0] < a[1]).
    cur2 = _csp_lines(base, {61: (0, ["cur ins"])})
    rep2 = _csp_lines(base, {101: (0, ["rep ins"])})
    out2 = _qualifying_common_ranges(base, cur2, rep2, min_run=4)
    assert out2 == [[0, 60, 0, 0], [60, 100, 1, 0],
                    [100, 300, 1, 1]], out2
    for a, b in zip(out2, out2[1:]):
        assert b[0] >= a[1]

    # (c) randomized stress: 200 two-side edit trials, zero
    # overlaps ever reach the drop branch.
    rng = random.Random(7)
    overlaps = 0
    for _ in range(200):
        b3 = [f"l{i}" for i in range(80)]
        ce, re_ = {}, {}
        for _ in range(3):
            s = rng.randrange(5, 75)
            ce[s] = (rng.randrange(0, 3), [f"c{rng.randrange(9)}"
                     for _ in range(rng.randrange(0, 4))])
            s2 = rng.randrange(5, 75)
            re_[s2] = (rng.randrange(0, 3), [f"r{rng.randrange(9)}"
                       for _ in range(rng.randrange(0, 4))])
        for r in _qualifying_common_ranges(
                b3, _csp_lines(b3, ce), _csp_lines(b3, re_),
                min_run=4):
            pass
        rs = _qualifying_common_ranges(
            b3, _csp_lines(b3, ce), _csp_lines(b3, re_), min_run=4)
        for a, b in zip(rs, rs[1:]):
            if b[0] < a[1]:
                overlaps += 1
    assert overlaps == 0
