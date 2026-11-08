"""Full-file context propagation — whole-file asymmetry signals.

Region-level units carry FRAGMENT side texts; the reverted
parent_deletion_override rule (14681db) failed because fragment-level
signals can't answer "which side rewrote the file". These tests pin the
pure full-file analyses in merge_intent (churn, context dict, takeover
gates) and their stamping on every unit at extraction — including entity
sub-units. The gate fixtures mirror the corpus cases that calibrate the
thresholds: 0073 (wholesale deletion → fires), 0061 (symmetric additive →
declines), 0046 (high ratio, tiny churn → declines), and a merge that
respects the deletion (declines — no harm, no takeover).
"""

from __future__ import annotations

from capybase.conflict_extractor import ConflictExtractor
from capybase.git_backend import GitBackend
from capybase.merge_intent import (
    FULL_FILE_ASYMMETRY_RATIO,
    FULL_FILE_STALE_FRACTION,
    FULL_FILE_STALE_MIN_LINES,
    asymmetry_takeover_gates,
    full_file_context,
    side_churn,
)

from tests.conftest import git


# ---------------------------------------------------------------------------
# side_churn / full_file_context
# ---------------------------------------------------------------------------

def test_side_churn_counts_both_directions():
    base = "a\nb\nc\nd\n"
    side = "a\nx\nc\n"          # b→x replace, d deleted
    # replace: 1 removed + 1 added; delete: 1 removed → 3
    assert side_churn(base, side) == 3
    assert side_churn(base, base) == 0


def test_full_file_context_wholesale_deletion_0073_shape():
    base = "\n".join(f"line{i}" for i in range(100)) + "\n"
    current = "line0\nline1\nline2\n"                      # deleted 97
    replayed = "\n".join(f"line{i}" for i in range(98)) + "\nnew\n"  # ~3 churn
    ctx = full_file_context(base, current, replayed)
    assert ctx["asymmetry_side"] == "current"
    assert ctx["deleting_side"] == "current"
    assert ctx["churn_ratio"] >= FULL_FILE_ASYMMETRY_RATIO
    assert ctx["current_churn"] > ctx["replayed_churn"]
    assert ctx["base_lines"] == 100
    assert ctx["current_lines"] == 3


def test_full_file_context_symmetric_additive_0061_shape():
    base = "\n".join(f"b{i}" for i in range(50)) + "\n"
    current = base + "cur_add\n"
    replayed = base + "rep_add\n"
    ctx = full_file_context(base, current, replayed)
    assert ctx["asymmetry_side"] is None
    assert ctx["deleting_side"] is None
    assert ctx["churn_ratio"] == 0.0


def test_full_file_context_net_adder_has_no_deleting_side():
    # Asymmetric (current rewrote wholesale) but current GREW — the
    # deleting_side framing doesn't apply; asymmetry_side still set.
    base = "\n".join(f"b{i}" for i in range(50)) + "\n"
    current = "\n".join(f"x{i}" for i in range(80)) + "\n"
    replayed = base + "r\n"
    ctx = full_file_context(base, current, replayed)
    assert ctx["asymmetry_side"] == "current"
    assert ctx["deleting_side"] is None


# ---------------------------------------------------------------------------
# asymmetry_takeover_gates — corpus-calibrated separation
# ---------------------------------------------------------------------------

def _mkfile(n, prefix="l"):
    return "\n".join(f"{prefix}{i}" for i in range(n)) + "\n"


def test_gates_fire_on_stale_loser_content():
    # 0073 shape: current rewrote wholesale; the merge keeps the stale
    # side's conflict-region content on top — 36% of the merge is absent
    # from the winner. Corpus separation: failing merges ~0.36, good
    # merges <= 0.021.
    base = _mkfile(100)
    current = "l0\nl1\n"                      # winner deleted 98 lines
    replayed = _mkfile(98)                    # near-base
    merged = _mkfile(40)                      # merge kept stale content
    g = asymmetry_takeover_gates(base, current, replayed, merged)
    assert g["ratio_ok"] and g["dominance_ok"] and g["stale_ok"]
    assert g["winner"] == "current"
    assert g["fires"] is True


def test_gates_decline_symmetric_additive_0061_shape():
    base = _mkfile(50)
    current = base + "cur\n"
    replayed = base + "rep\n"
    merged = base + "cur\nrep\n"
    g = asymmetry_takeover_gates(base, current, replayed, merged)
    assert g["ratio_ok"] is False
    assert g["fires"] is False


def test_gates_decline_small_churn_high_ratio_0046_shape():
    # Ratio clears 0.90 but the winner churned only 20 of 300 lines — both
    # sides made minor edits; a takeover would drop the other side's real work.
    base = _mkfile(300)
    current = _mkfile(299)                    # 1-line deletion (churn 1)
    replayed = _mkfile(282) + "rep1\nrep2\n"  # ~20-line change (churn ~20)
    merged = _mkfile(280) + "cur\nrep1\nrep2\n"
    g = asymmetry_takeover_gates(base, current, replayed, merged)
    assert g["ratio_ok"] is True          # high ratio...
    assert g["dominance_ok"] is False     # ...but no dominant rewrite
    assert g["fires"] is False


def test_gates_decline_when_merge_matches_winner():
    # Wholesale deletion, dominant churn — and the merge ≈ the winner with
    # only tiny fresh additions (< 15% stale): no takeover, keep the merge.
    base = _mkfile(100)
    current = _mkfile(20)                     # winner deleted 80 lines
    replayed = _mkfile(98)
    merged = _mkfile(20) + "new_line\n"       # one fresh line (~5% stale)
    g = asymmetry_takeover_gates(base, current, replayed, merged)
    assert g["ratio_ok"] and g["dominance_ok"]
    assert g["stale_fraction"] < FULL_FILE_STALE_FRACTION
    assert g["fires"] is False


def test_gates_absolute_floor_prevents_tiny_merge_fires():
    # Winner reduced to 5 lines; the merge adds 1 legitimate loser line →
    # 17% stale by fraction, but only 1 stale line — below the absolute
    # floor, so no takeover.
    base = _mkfile(100)
    current = _mkfile(5)
    replayed = _mkfile(98)
    merged = _mkfile(5) + "fix_line\n"
    g = asymmetry_takeover_gates(base, current, replayed, merged)
    assert g["stale_fraction"] >= FULL_FILE_STALE_FRACTION
    assert g["stale_lines"] < FULL_FILE_STALE_MIN_LINES
    assert g["fires"] is False


def test_gates_whitespace_drift_is_not_stale():
    # The same lines with different indentation must not count as stale —
    # only genuinely absent content does.
    base = _mkfile(100)
    current = _mkfile(20)
    replayed = _mkfile(98)
    merged = "\n".join("    " + f"l{i}" for i in range(20)) + "\n"
    g = asymmetry_takeover_gates(base, current, replayed, merged)
    assert g["stale_fraction"] == 0.0
    assert g["fires"] is False


def test_gates_journal_sample_lists_stale_lines():
    base = _mkfile(100)
    current = _mkfile(5)
    replayed = _mkfile(98)
    merged = _mkfile(50)                      # 45 stale lines
    g = asymmetry_takeover_gates(base, current, replayed, merged)
    assert g["fires"] is True
    assert g["stale_lines"] >= FULL_FILE_STALE_MIN_LINES
    assert 1 <= len(g["stale_sample"]) <= 3


# ---------------------------------------------------------------------------
# Edge shapes in full_file_context
# ---------------------------------------------------------------------------

def test_full_file_context_empty_winner_side():
    # The winner deleted the file to nothing: churn = base, dominance set,
    # deleting_side = winner. No division-by-zero anywhere.
    base = _mkfile(50)
    ctx = full_file_context(base, "", base + "x\n")
    assert ctx["asymmetry_side"] == "current"
    assert ctx["deleting_side"] == "current"
    assert ctx["current_churn"] == 50
    assert 0.0 <= ctx["churn_ratio"] <= 1.0


def test_full_file_context_zero_base_add_add():
    # Both sides added the file (no base): near-symmetric churn, no
    # asymmetry, no crash.
    ctx = full_file_context("", "a\nb\n", "a\nc\n")
    assert ctx["base_lines"] == 0
    assert ctx["asymmetry_side"] is None
    assert ctx["deleting_side"] is None


# ---------------------------------------------------------------------------
# _try_whole_file_portfolio shape fix (fragment-base units + stage texts)
# ---------------------------------------------------------------------------

def test_whole_file_portfolio_uses_stage_texts_not_fragment_base():
    from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
    from capybase.orchestrator import _try_whole_file_portfolio

    base = "\n".join(f"b{i}" for i in range(60)) + "\n"
    rep_frag = "\n".join(f"r{i}" for i in range(30))
    original = (
        "b0\n<<<<<<< A\nfrag_cur\n=======\n" + rep_frag
        + "\n>>>>>>> B\n" + "\n".join(f"b{i}" for i in range(1, 40))
        + "\n<<<<<<< A\nfrag_cur2\n=======\n" + rep_frag
        + "\n>>>>>>> B\nb41\n"
    )
    # Sub-units: fragment base (empty — add/add split semantics), tiny sides.
    def _unit(uid, span):
        return ConflictUnit(
            session_id="s", step_index=0, path="f.cc", language="cpp",
            unit_id=uid, unit_kind="text_marker_block",
            base=ConflictSide(label="BASE", text=""),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="frag_cur"),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep_frag),
            original_worktree_text=original, marker_span=span,
        )

    units = [_unit("f.cc:1:0#s0", (1, 34)), _unit("f.cc:1:1#s0", (76, 109))]
    accepted = [(
        units[0],
        CandidateResolution(
            candidate_id="c0", unit_id=units[0].unit_id, model_name="t",
            prompt_version="t", resolved_text="frag_cur", provenance="t"),
    ), (
        units[1],
        CandidateResolution(
            candidate_id="c1", unit_id=units[1].unit_id, model_name="t",
            prompt_version="t", resolved_text="frag_cur2", provenance="t"),
    )]

    events = []

    class _J:
        def emit(self, name, payload, **kw):
            events.append((name, payload))

    # Without stage texts the function no-ops (fragment base) — the old bug.
    assert _try_whole_file_portfolio(
        units, accepted, original, journal=_J(), path="f.cc") is None
    assert not any(n == "whole_file_portfolio_gate" for n, _ in events)
    # With stage texts it computes and journals the true file shapes.
    true_sides = (
        {"current": base.replace("b59", "b59_cur"), "replayed": base + "extra\n"},
        base,
    )
    _try_whole_file_portfolio(
        units, accepted, original, journal=_J(), path="f.cc",
        true_sides=true_sides)
    gate = next(p for n, p in events if n == "whole_file_portfolio_gate")
    assert gate["sides_source"] == "stages"
    assert gate["base_lines"] == 60


def test_whole_file_portfolio_skips_asymmetric_files():
    # The min()-coverage metric mis-scores asymmetric files (a merge that
    # correctly drops the inert side's lines scores 0.0; a whole-side swap
    # then picks the stale side as often as the right one). Such files are
    # the asymmetry-takeover's territory — the portfolio must decline.
    from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
    from capybase.orchestrator import _try_whole_file_portfolio

    base = _mkfile(100)
    rep_frag = _mkfile(10)
    original = (
        "l0\n<<<<<<< A\nstub\n=======\n" + rep_frag
        + "\n>>>>>>> B\nshared1\nshared2\n"
        + "<<<<<<< A\nstub\n=======\n" + rep_frag + "\n>>>>>>> B\ntail\n"
    )
    units, accepted = [], []
    for k, span in enumerate([(1, 14), (17, 30)]):
        u = ConflictUnit(
            session_id="s", step_index=0, path="f.cc", language="cpp",
            unit_id=f"f.cc:1:{k}", unit_kind="text_marker_block",
            base=ConflictSide(label="BASE", text=""),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="stub"),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep_frag),
            original_worktree_text=original, marker_span=span,
        )
        units.append(u)
        accepted.append((u, CandidateResolution(
            candidate_id=f"c{k}", unit_id=u.unit_id, model_name="t",
            prompt_version="t", resolved_text="stub", provenance="t")))

    events = []

    class _J:
        def emit(self, name, payload, **kw):
            events.append((name, payload))

    true_sides = ({"current": _mkfile(3), "replayed": base}, base)
    assert _try_whole_file_portfolio(
        units, accepted, original, journal=_J(), path="f.cc",
        true_sides=true_sides) is None
    gate = next(p for n, p in events if n == "whole_file_portfolio_gate")
    assert gate["skipped"] == "asymmetric_file"
    assert gate["churn_ratio"] >= 0.90


# ---------------------------------------------------------------------------
# Extraction stamping
# ---------------------------------------------------------------------------

def _wholesale_repo(repo, n: int = 120) -> dict:
    """A repo stopped at a UU conflict shaped like protobuf-0073: current
    (upstream) reduced the file to a stub, replayed kept it near-base."""
    base = _mkfile(n)
    current = "l0\nl1\nl2\n"
    replayed = _mkfile(n - 2) + "tail\n"
    path = "big.cc"

    (repo / path).write_text(base)
    git(repo, "add", path)
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "branch", "feat")
    git(repo, "checkout", "-q", "feat")
    (repo / path).write_text(replayed)
    git(repo, "add", path)
    git(repo, "commit", "-q", "-m", "replayed touch")
    git(repo, "checkout", "-q", "main")
    (repo / path).write_text(current)
    git(repo, "add", path)
    git(repo, "commit", "-q", "-m", "upstream rewrite")
    git(repo, "checkout", "-q", "feat")
    r = git(repo, "rebase", "main", check=False)
    assert r.returncode != 0, "expected a rebase conflict"
    return {"repo": repo, "path": path}


def test_full_file_context_stamped_on_units(repo):
    info = _wholesale_repo(repo)
    ex = ConflictExtractor(GitBackend(info["repo"]))
    units = ex.extract_file_units(info["path"], step_index=1, session_id="s1")
    assert units
    for u in units:
        ffc = u.structural_metadata.get("full_file_context")
        assert ffc is not None, f"{u.unit_id} missing full_file_context"
        assert ffc["base_lines"] == 120
        assert ffc["asymmetry_side"] == "current"
        assert ffc["deleting_side"] == "current"


def test_context_survives_entity_split(repo):
    # Same shape in Python with many top-level defs so the marker unit
    # entity-splits; every sub-unit must still carry the full-file context.
    n = 120
    base = "\n".join(f"def f{i}():\n    return {i}\n" for i in range(n // 2))
    current = "def f0():\n    return 0\n"
    replayed = base + "\ndef extra():\n    return 42\n"
    path = "many.py"

    (repo / path).write_text(base)
    git(repo, "add", path)
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "branch", "feat")
    git(repo, "checkout", "-q", "feat")
    (repo / path).write_text(replayed)
    git(repo, "add", path)
    git(repo, "commit", "-q", "-m", "replayed add")
    git(repo, "checkout", "-q", "main")
    (repo / path).write_text(current)
    git(repo, "add", path)
    git(repo, "commit", "-q", "-m", "upstream delete")
    git(repo, "checkout", "-q", "feat")
    r = git(repo, "rebase", "main", check=False)
    assert r.returncode != 0, "expected a rebase conflict"

    ex = ConflictExtractor(GitBackend(repo))
    units = ex.extract_file_units(path, step_index=1, session_id="s1")
    assert units
    for u in units:
        ffc = u.structural_metadata.get("full_file_context")
        assert ffc is not None, f"{u.unit_id} missing full_file_context"
        assert ffc["asymmetry_side"] == "current"


def test_whole_file_portfolio_reads_the_era_vote(monkeypatch):
    """S30-166 (the third consumer gap, closed): the whole-file
    promotion is no longer ERA-BLIND. A DECISIVE vote against the
    winner demands double the coverage margin (0.10); the vote is
    evidence the consumer reads, never a veto — a decisive margin still
    wins, and absent/tied/agreeing evidence never blocks."""
    from capybase.conflict_model import CandidateResolution
    from capybase.orchestrator import (
        _era_vote_conflicts, _try_whole_file_portfolio)
    import capybase.orchestrator as orch
    import capybase.structural_resolver as sr

    era_current = {"vote": "current", "cur_hits": 24, "rep_hits": 2,
                   "cur_churn": 100.0, "rep_churn": 5.0}
    # the truth table: decisive-against conflicts; agree/tie/absent never
    assert _era_vote_conflicts(era_current, "replayed") is True
    assert _era_vote_conflicts(era_current, "current") is False
    # RR39-67 moved-law carry: the near-tie suppression is
    # superseded — the vote exists to break exactly these silent
    # list-order ties (redis-0049: 11115 vs 11109); a DECISIVE vote
    # in a near-tie now conflicts with the winner.
    assert _era_vote_conflicts(
        {"vote": "current", "cur_hits": 10, "rep_hits": 10,
         "cur_churn": 50.0, "rep_churn": 50.0}, "replayed") is True
    assert _era_vote_conflicts(None, "replayed") is False
    assert _era_vote_conflicts(
        {"vote": None, "cur_churn": 1.0, "rep_churn": 1.0},
        "replayed") is False

    # the integration: controlled candidates (span-None whole-file) and
    # a controlled score — the winner is all-replayed at margin 0.06
    class _U:
        unit_id = "u"
        marker_span = None
        language = "cpp"
        path = "f.cc"
    _wf_cur = CandidateResolution(
        candidate_id="cur", unit_id="u", model_name="t",
        prompt_version="t", resolved_text="cur_x\n", provenance="t")
    _wf_rep = CandidateResolution(
        candidate_id="rep", unit_id="u", model_name="t",
        prompt_version="t", resolved_text="rep_x\n", provenance="t")

    def _sides(units, *, on_decline=None):
        return [("current", [(_U(), _wf_cur)]),
                ("replayed", [(_U(), _wf_rep)])]

    def _score(text, _b, _c, _r, *, rep_ic=0.56):
        if "cur_x" in text:
            return 0.50
        if "rep_x" in text:
            return rep_ic
        return 0.50  # the per-unit buffer

    class _J:
        def __init__(self):
            self.events = []
        def emit(self, name, payload, **kw):
            self.events.append((name, payload))

    # RF-811 moved-law carry: _try_whole_file_portfolio's internal
    # candidates call moved WITH it to capybase.whole_file_sides (the
    # class-side callers still resolve through orchestrator). Both.
    import capybase.whole_file_sides as wfs
    monkeypatch.setattr(orch, "_whole_file_side_candidates", _sides)
    monkeypatch.setattr(wfs, "_whole_file_side_candidates", _sides)
    monkeypatch.setattr(sr, "intent_coverage_score", _score)
    units = [_U(), _U()]
    accepted = [(_U(), _wf_cur), (_U(), _wf_cur)]
    original = "x\n"
    true_sides = ({"current": "cur_x\n", "replayed": "rep_x\n"}, "b\n")

    # margin 0.06 + decisive vote AGAINST the winner: declined + journaled
    j = _J()
    out = _try_whole_file_portfolio(
        units, accepted, original, journal=j, path="f.cc",
        true_sides=true_sides, era_vote=era_current)
    assert out is None
    dec = [p for n, p in j.events if n == "whole_file_portfolio_era_decline"]
    assert dec and dec[0]["winning_side"] == "replayed"
    assert dec[0]["era_vote"] == "current"

    # decisive margin (0.40): the promotion STILL fires (evidence, not veto)
    monkeypatch.setattr(sr, "intent_coverage_score",
                        lambda t, b, c, r: _score(t, b, c, r, rep_ic=0.90))
    out2 = _try_whole_file_portfolio(
        units, accepted, original, journal=_J(), path="f.cc",
        true_sides=true_sides, era_vote=era_current)
    assert out2 is not None and out2[1]["side"] == "replayed"


def test_rr16_15_coverage_sum_semantics_frozen():
    """RR16-15 leg 1 DISPOSITION: the sum-based coverage is the
    metric's DELIBERATE design — woven resurrection (clickhouse-0013,
    a corpus-calibrated pin: the deleted block's lines interleaved
    among new content) is detected precisely BY the sum, and the
    deletion-respect prune arm's multiset removal depends on the
    finding firing. A largest-contiguous-run metric was adopted for
    this finding and REVERTED the same round: it made every interleaved
    resurrection invisible (the woven prune pin went red). Precision
    lives downstream (the audit path's convergent-add filter; the prune
    arm's exact find_block_run gating). The sum law is frozen here."""
    from capybase.merge_intent import _coverage_against

    block = ["}", "import a", "", "let x = 1;", "import b", "}"]
    scattered = (["}", "import a"] + ["filler"] * 50
                 + ["", "let x = 1;"] + ["f"] * 50 + ["import b", "}"])
    # the scattered presence IS the woven-resurrection signal: sum = 1.0
    assert _coverage_against(block, scattered) == 1.0
    assert _coverage_against(block, ["head"] + list(block) + ["tail"]) == 1.0
    assert _coverage_against(block, ["unrelated"] * 20) == 0.0


def test_rr16_15_stale_lines_keep_token_boundaries():
    """RR16-15 leg 2: _line_set joined with "" — 'return x' and
    'returnx' collapsed to the same string, so an identifier split/join
    drift between the merge and the winning side was invisible to the
    stale-line gate (probe pre-fix on a genuine asymmetry shape: stale
    0; post-fix: 1, sample names the drifted line)."""
    from capybase.merge_intent import asymmetry_takeover_gates

    base = "\n".join(f"base line {i} content" for i in range(20)) + "\n"
    cur = "\n".join(f"NEW implementation {i}" for i in range(20)) + "\n"
    rep = base + "# tiny\n"
    merged = cur.replace("NEW implementation 5", "NEWimplementation 5")
    g = asymmetry_takeover_gates(base, cur, rep, merged)
    assert g["winner"] == "current"
    assert g["stale_lines"] == 1
    assert "NEWimplementation 5" in g["stale_sample"][0]
    # control: whitespace/indentation drift alone is still NOT stale
    merged2 = cur.replace("NEW implementation 5",
                          "    NEW     implementation 5")
    g2 = asymmetry_takeover_gates(base, cur, rep, merged2)
    assert g2["stale_lines"] == 0
