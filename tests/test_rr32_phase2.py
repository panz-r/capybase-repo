"""REVIEW-REPORT-20 Round 32 — Phase 2 pins (borrowed-verdict and
truncation classes): RR32-09 (the resurrection law at every takeover
landing), RR32-13 (rescue-stamped D1 ledger), RR32-14 (the wall is
not a verdict), RR32-15 (.ok-checked git reads), RR32-03 (own-bytes
at the defer seat), RR32-06 (the trust reader on the one iterator)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

REPO = Path(__file__).resolve().parent.parent


class _J:
    def __init__(self):
        self.events = []

    def emit(self, ev, payload, **kw):
        self.events.append((ev, payload))


def test_rr32_09_every_landing_runs_the_resurrection_law():
    """RR32-09 (HIGH): the resurrection law pre-committed at the two
    rung seats only — the F1 ballot, its other-side fallback, the
    tier-2 adjudicated side, and the churn fallback wrote
    _takeover_landed_paths bare. One shared landing helper
    (_takeover_land) gates every write."""
    from capybase.orchestrator import _takeover_land
    orch = NS(journal=_J(), step=1,
              config=NS(validation=NS()))
    # the r38f1 arithmetic: current deleted the 4-block; the take
    # (the replayed construction) keeps it in place
    base = "".join(f"line {i}\n" for i in range(30))
    _deleted = "".join(f"line {i}\n" for i in range(10, 14))
    ours = base.replace(_deleted, "").replace("line 3\n", "cur 3\n")
    resurrecting = base.replace("line 7\n", "rep 7\n")
    sides = {"current": ours, "replayed": resurrecting}
    assert _takeover_land(orch, "f.c", "replayed", resurrecting,
                          sides, base, "f1_tier1_takeover") is False
    assert not hasattr(orch, "_takeover_landed_paths")
    assert orch.journal.events[0][0] == "take_resurrects_deleted_content"
    assert orch.journal.events[0][1]["site"] == "f1_tier1_takeover"
    # a clean take records
    assert _takeover_land(orch, "f.c", "current", ours, sides, base,
                          "test") is True
    assert orch._takeover_landed_paths == {"f.c": "current"}
    # wiring: all four sites route through the helper; no bare writes
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    sites = ["f1_tier1_takeover", "f1_tier2_fallback",
             "f1_tier2_takeover", "f1_churn_fallback"]
    for st in sites:
        assert f'"{st}"' in src, st
    # the ONLY bare writes left: the helper's own (orch.-prefixed)
    # and the context-merge landing (a MERGE, not a wholesale take —
    # no side to check; calibrated in the commit message)
    _lines = src.splitlines()
    bare = [i for i, ln in enumerate(_lines)
            if "_takeover_landed_paths[path] = (" in ln]
    assert len(bare) == 1, bare
    assert "context_merge" in _lines[bare[0] + 1]


def test_rr32_13_rescued_uids_get_a_clean_convergence_ledger():
    """RR32-13 (HIGH): RR29-29 stamped the rescued OUTCOME rows but
    nothing rewrote the D1 convergence ledger persisted at the
    ESCALATED return — a same-step re-entry inherited phantom cycle
    counts (the hatch could accept on an inherited 'seen 2x', the
    no-progress guard fire on one fresh failure). The stamp clears
    the rescued uid's ledger entries."""
    from capybase.orchestrator import Orchestrator
    orch = object.__new__(Orchestrator)
    orch._step_convergence_hashes = {"u1": {"h": 2}, "u2": {"h": 5}}
    orch._step_failure_sigs = {"u1": ["sig"], "u2": ["s2"]}
    u1 = NS(unit_id="u1")
    u2 = NS(unit_id="u2")
    o1 = NS(unit=u1, accepted=None)
    o2 = NS(unit=u2, accepted=None)
    result = NS(outcomes=[o1, o2])
    Orchestrator._stamp_rescued_outcomes(
        orch, result, [(u1, NS(text="x"))])
    assert o1.accepted is not None          # the RR29-29 stamp stands
    assert "u1" not in orch._step_convergence_hashes   # RR32-13
    assert "u1" not in orch._step_failure_sigs
    assert "u2" in orch._step_convergence_hashes        # untouched


def test_rr32_14_wall_expiry_is_inconclusive_not_a_verdict():
    """RR32-14 (HIGH): check_apply returned res.ok and the wall path
    is ok=False/rc=-1 — the future-apply VERDICT leg read a
    CAPYBASE_GIT_WALL expiry as 'does NOT apply cleanly' and the
    strict gate escalated on infrastructure. The check returns None
    on infra; the leg returns probed=False (inconclusive)."""
    from capybase.git_backend import GitBackend
    from capybase.history import FutureApplyResult

    class _FakeGB(GitBackend):
        def __init__(self):  # noqa: D107
            pass

        def _run(self, *a, **k):
            return NS(ok=False, returncode=-1, stdout="",
                      stderr="wall")

    gb = _FakeGB()
    assert gb.check_apply(b"patch") is None   # infra, not False
    # the strict gate keys on .probed — an inconclusive result never
    # escalates
    inc = FutureApplyResult(probed=False, applies=None,
                            future_commit_subject="s", reason="r")
    assert not (inc.probed and not inc.applies)   # the gate's shape


def test_rr32_15_dirty_read_checks_ok():
    """RR32-15: dirty_tracked_files had no .ok check — a wall
    timeout's empty stdout parsed as 'no dirty files', the stash was
    skipped, and the continue refused on a genuinely dirty
    worktree."""
    from capybase.git_backend import GitBackend

    class _FakeGB(GitBackend):
        def __init__(self):  # noqa: D107
            pass

        def _run(self, *a, **k):
            return NS(ok=False, returncode=-1, stdout="",
                      stderr="wall")

    assert _FakeGB().dirty_tracked_files() == []
    src = (REPO / "src/capybase/git_backend.py").read_text()
    i = src.index("def dirty_tracked_files")
    seg = src[i:i + 700]
    assert "if not r.ok:" in seg


def test_rr32_03_defer_seat_carries_the_own_bytes_law():
    """RR32-03: the own-bytes guards landed at the terminal beam's
    two gates — the defer-to-ladder seat returned on `passed` alone:
    a pass earned by verify_file's INTERNAL string repair certified
    a repaired variant while the seat returned the never-earned
    substrate."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    i = src.index('"defer_to_ladder_rescued"')
    seg = src[i - 1400:i]
    assert "coherence_repair_applied" in seg
    assert "borrowed_verdict_own_bytes" in seg


def test_rr32_06_trust_reader_projects_from_the_one_iterator():
    """RR32-06: the acceptance_trust aggregation hand-rolled its
    journal reader (narrow except, no dict check, no
    errors='replace') — a torn line TRUNCATED the tier aggregation
    and the prefix-only tier fed the promotion gate. Projected from
    iter_journal_events now (the EF-M one-iterator law, RF-698)."""
    src = (REPO / "src/capybase/candidate_ref.py").read_text()
    i = src.index('"acceptance_trust"')
    seg = src[i - 700:i]
    assert "iter_journal_events" in seg
    assert "json.loads(_line)" not in seg


# ---------------------------------------------------------------- 10

def test_rr32_10_portfolio_and_noprogress_run_the_law():
    """RR32-10: the true-side portfolio's take and its f1_noprogress
    sibling pre-commit the resurrection law and record their
    landings — the portfolio's take never wrote _takeover_landed_paths
    and never ran the check, recreating the sqlite-0011 staged-not-
    shipped ordering R38-F1 exists to close."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    i = src.index('{"side": side, "via": via, "trigger": trigger,')
    seg = src[i - 700:i]
    assert '_takeover_land(self, path, side, text, sides' in seg
    assert "_restore_pre_probe()" in seg
    j = src.index('"f1_noprogress_rescue",')
    seg2 = src[j - 700:j]
    assert '_takeover_land(' in seg2


# ---------------------------------------------------------------- 11

def test_rr32_11_a_surviving_twin_is_not_a_resurrection():
    """RR32-11: the coverage matcher SUMS matching blocks — the
    surviving copy of a duplicated block satisfied coverage against
    the deleted copy, so a CURRENT take (structurally incapable of
    resurrecting wrt current) was declined on identical-twin content.
    A deletion whose content survives elsewhere in ours removed a
    COPY, not the content."""
    from capybase.merge_intent import detect_resurrection as d
    base = "".join(f"l{i}\n" for i in range(20))
    blk = "def twin():\n    return 1\n\n\ndef twin2():\n    return 2\n"
    dup = base[:50] + blk + base[50:] + blk     # the block TWICE
    ours = dup.replace(blk, "", 1)              # one copy removed
    assert d(dup, ours, ours) == []              # the twin survives
    # the genuine resurrection still fires
    gbase = base[:50] + blk + base[50:]
    gours = gbase.replace(blk, "", 1)
    gtake = gbase.replace("l3\n", "x3\n")
    assert d(gbase, gours, gtake), "the genuine shape still declines"


# ---------------------------------------------------------------- 12

def test_rr32_12_decline_payloads_count_the_resurrected_lines():
    """RR32-12: the decline payloads summed result_line_count (the
    ENTIRE take file) — a 4-line resurrection of a 5,000-line take
    journaled 'lines: 5000'. The canonical block_line_count."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    assert 'sum(b.block_line_count for b in _res)' in src
    assert "sum(b.result_line_count for b in _res)" not in src


# ---------------------------------------------------------------- 17

def test_rr32_17_armed_bar_declines_on_unreadable_sides():
    """RR32-17: the side-share bar initialized to a perfect 1.0 and
    only measured when both stage sides READ — a git-side failure
    left the guard False and the hatch accepted recording
    'side-share 1.00': unknown as the perfect score (the bar is
    RR51-13: graduated fb081396 (the zero-flags law) — default ON; the env kill switch off-hands it.). An ARMED bar with unreadable sides
    declines the hatch with the named reason."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    # graduated (the zero-flags purge): the bar is always armed — the
    # window anchors on the unconditional unreadable-sides decline.
    i = src.index("if not (_hs_cur.strip() and _hs_rep.strip()):")
    seg = src[i:i + 900]
    assert "side share unreadable" in seg
    assert "_unsafe_exclusive = True" in seg


# ------------------------------------------------- 12 (review pass)

def test_rr32_12_review_decline_restores_before_the_emit():
    """RR32-12 (the round's REVIEW pass — the finding the Phase-4
    commit mislabeled as landed): the five post-probe decline arms
    emitted BEFORE _restore_spliced() — a journal sink raising
    mid-emit stranded the last PROBED side on the disk the stopped
    rebase then presented as landed. Restore FIRST, emit guarded
    (RR30-40's shape): the sink's raise never escapes and the
    pre-probe (spliced) buffer is what is left on disk."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.orchestrator import Orchestrator

    class _RaisingJournal(_J):
        def emit(self, ev, payload, **kw):  # noqa: D102
            if ev == "whole_side_repair_declined":
                raise OSError("sink down")
            super().emit(ev, payload, **kw)

    class _FakeGit:
        repo = "/tmp/fake-repo"

        def __init__(self, stages):
            self._stages = stages

        def read_stage_blob(self, path, stage):
            return self._stages[stage].encode()

    class _FailVer:
        def verify_file(self, *a, **k):  # noqa: D102
            return NS(passed=False,
                      hard_failures=[NS(message="err")])

    base = "".join(f"base line {i}\n" for i in range(50))
    cur = base.replace("base line 3\n", "cur line 3\n")
    rep = base.replace("base line 7\n", "rep line 7\n")
    spliced = base.replace("base line 3\n", "broken {{{\n")
    units = [ConflictUnit(
        session_id="s", step_index=1, path="f.c", language="c",
        unit_id="f.c:0:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=spliced,
        marker_span=(0, 1),
    )]
    orch = object.__new__(Orchestrator)
    orch.journal = _RaisingJournal()
    orch.step = 1
    orch.git = _FakeGit({1: base, 2: cur, 3: rep})
    orch.verification = _FailVer()
    orch.resolution_engine = None
    orch.config = NS(future=NS(enable_whole_side_repair_rung=True))
    writes: list[str] = []
    orch._write_worktree_only = (
        lambda path, buffer, *, accepted=None: writes.append(buffer))
    out = orch._try_whole_side_repair_rung(
        "f.c", "c", spliced, units, spliced, wall_deadline=None)
    assert out is None                    # the decline stands
    # RESTORED first: the spliced buffer is the last thing on disk —
    # pre-fix the sink's raise escaped BEFORE the restore, leaving
    # the probed side as the final write (and the exception uncaught)
    assert writes[-1] == spliced
    assert len(writes) == 3               # probe x2 + the restore
    # the raise was swallowed at the decline arm — no probe events lost
    assert [e for e, _ in orch.journal.events] == [
        "whole_side_probe", "whole_side_probe"]
