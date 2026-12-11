"""Tests for conflict-chain detection (#9 step 7).

Detects related conflicts across the rebase: 2+ conflicts sharing a region
coordinate (path + kind + name) in distinct replayed commits. Used by the dry-run
report (#9 step 10) + escalation messaging.
"""

from __future__ import annotations

from capybase.conflict_chain import (
    ConflictChain,
    ConflictChainReport,
    ConflictObservation,
    detect_conflict_chains,
)


def _obs(commit_index, path="cfg.py", kind="function", name="parse", escalated=False):
    return ConflictObservation(
        commit_index=commit_index, path=path, kind=kind,
        name=name, escalated=escalated,
    )


# ---------------------------------------------------------------------------
# detection
# ---------------------------------------------------------------------------


def test_no_observations_yields_empty_report():
    assert detect_conflict_chains([]).empty


def test_single_conflict_is_not_a_chain():
    """A chain needs 2+ distinct commits sharing the coordinate."""
    report = detect_conflict_chains([_obs(2)])
    assert report.empty


def test_same_region_across_commits_forms_chain():
    """parse_config conflicts in commits 2, 4, 5 → one chain."""
    report = detect_conflict_chains([
        _obs(2, name="parse_config"),
        _obs(4, name="parse_config"),
        _obs(5, name="parse_config"),
    ])
    assert not report.empty
    assert len(report.chains) == 1
    chain = report.chains[0]
    assert chain.commit_indices == (2, 4, 5)
    assert chain.name == "parse_config"


def test_two_distinct_regions_form_two_chains():
    report = detect_conflict_chains([
        _obs(1, name="alpha"), _obs(3, name="alpha"),
        _obs(1, name="beta"), _obs(4, name="beta"),
    ])
    assert len(report.chains) == 2
    names = {c.name for c in report.chains}
    assert names == {"alpha", "beta"}


def test_same_region_same_commit_does_not_chain():
    """Two conflicts in the SAME commit at the same coordinate aren't a chain
    (a chain spans distinct commits — a migration, not one commit's two hunks)."""
    report = detect_conflict_chains([_obs(2, name="parse"), _obs(2, name="parse")])
    assert report.empty


def test_unknown_coordinate_skipped():
    """Conflicts with no structural coordinate (unknown kind + no name) can't
    form a chain — skipped."""
    report = detect_conflict_chains([
        ConflictObservation(commit_index=1, path="cfg.py", kind="unknown", name=""),
        ConflictObservation(commit_index=2, path="cfg.py", kind="unknown", name=""),
    ])
    assert report.empty


def test_unknown_commit_index_skipped():
    """Conflicts whose replayed commit is unknown can't chain (no position)."""
    report = detect_conflict_chains([
        _obs(None, name="parse"), _obs(None, name="parse"),
    ])
    assert report.empty


# ---------------------------------------------------------------------------
# escalation tracking + characterization
# ---------------------------------------------------------------------------


def test_escalated_chain_flagged():
    """A chain with an escalated conflict is flagged as strategic."""
    report = detect_conflict_chains([
        _obs(1, name="parse"),
        _obs(3, name="parse", escalated=True),
    ])
    assert not report.empty
    assert report.has_escalated_chain
    assert report.chains[0].escalated_count == 1


def test_characterization_human_readable():
    report = detect_conflict_chains([
        _obs(2, name="parse_config"), _obs(5, name="parse_config"),
    ])
    chain = report.chains[0]
    s = chain.characterization()
    assert "parse_config" in s
    assert "cfg.py" in s
    # 1-based commit positions for humans (indices 2,5 → commits 3, 6).
    assert "3, 6" in s


def test_coordinate_label():
    report = detect_conflict_chains([_obs(1, name="load"), _obs(2, name="load")])
    chain = report.chains[0]
    assert "load" in chain.coordinate
    assert "cfg.py" in chain.coordinate


def test_chains_sorted_largest_first():
    """The chain spanning the most commits is listed first."""
    report = detect_conflict_chains([
        # alpha: 2 commits
        _obs(1, name="alpha"), _obs(2, name="alpha"),
        # beta: 3 commits
        _obs(1, name="beta"), _obs(3, name="beta"), _obs(5, name="beta"),
    ])
    assert report.chains[0].name == "beta"
    assert report.chains[1].name == "alpha"


# ---------------------------------------------------------------------------
# #idea 13: strategy recommendations
# ---------------------------------------------------------------------------


def _chain(commit_indices, *, name="parse", escalated=0, path="cfg.py", kind="function"):
    return ConflictChain(
        path=path, kind=kind, name=name,
        commit_indices=tuple(commit_indices),
        escalated_count=escalated,
    )


def test_escalated_chain_recommends_manual():
    """A chain with an escalation recommends resolving manually."""
    chain = _chain([1, 3], escalated=1)  # 0-based → 1-based commits 2,4
    rec = chain.recommendation()
    assert "manually" in rec
    assert "parse" in rec
    # RR21-21 EVOLVED by RR21-35: the min-max range ('2-4') asserted
    # every commit in the span escalated and swallowed untouched
    # commits between non-contiguous members — the actual commits are
    # LISTED now, with the escalated share named.
    assert "commit(s) 2, 4 escalated" in rec
    assert "1 of 2 conflict(s)" in rec


def test_wide_chain_recommends_holistic():
    """A chain spanning ≥4 commits recommends holistic branch-level resolution."""
    chain = _chain([1, 2, 3, 4, 5])  # 5 commits, no escalation
    rec = chain.recommendation()
    assert "holistic" in rec.lower()
    assert "5 commits" in rec


def test_multi_commit_chain_recommends_squash():
    """A 3-commit CONTIGUOUS chain recommends squashing the specific
    commit range. (RR17-44: the old fixture [2, 4, 5] was
    non-contiguous and pinned the destructive range "3-6" — advice
    that would have swallowed unrelated commit 4.)"""
    chain = _chain([2, 3, 4])  # 3 contiguous commits, no escalation
    rec = chain.recommendation()
    assert "squash" in rec.lower()
    assert "3-5" in rec  # 1-based: commits 3,4,5 → range 3-5


def test_rename_chain_recommends_split():
    """A chain whose name suggests a rename recommends splitting."""
    chain = _chain([1, 2], name="rename parse to load_config")
    rec = chain.recommendation()
    assert "split" in rec.lower() or "rename" in rec.lower()


def test_default_two_commit_chain_recommends_manual():
    """A 2-commit chain with no escalation falls through to manual resolve."""
    chain = _chain([1, 2])
    rec = chain.recommendation()
    assert "manually" in rec


def test_dryrun_summary_renders_chain_recommendation():
    """summary_history() shows each chain with its specific recommendation."""
    from capybase.dryrun import RehearsalReport, RehearsalStep

    # RR17-44: contiguous (the old [2, 4, 5] fixture was
    # non-contiguous and its advice became the reorder/group form)
    chain = _chain([2, 3, 4])  # 3 commits → squash recommendation
    report = RehearsalReport(
        would_succeed=True, target="main", head_before="aaa", head_after="bbb",
        session_id="s", history_active=True,
    )
    report.steps = [RehearsalStep(step=1, accepted=True)]
    report.conflict_chains = [chain.characterization()]
    report.conflict_chain_objects = [chain]
    out = report.summary_history()
    assert "conflict chain" in out
    assert "squash" in out.lower()
    # The overall recommended action uses the chain's recommendation too.
    assert "squash" in report._recommended_action().lower()


def test_rr15_18_conflict_count_not_commit_count():
    """RR15-18 (fails pre-fix): characterization() used
    len(commit_indices) — the COMMIT tally — as the conflict total,
    printing impossible math ("2 conflicts ... (3 escalated)") when
    one commit carries multiple hunks. conflict_count counts
    OBSERVATIONS (one per hunk); the summary reads the true total."""
    from types import SimpleNamespace as NS
    from capybase.conflict_chain import detect_conflict_chains
    obs = [
        NS(path="p.py", kind="function", name="f",
           commit_index=0, escalated=True),
        NS(path="p.py", kind="function", name="f",
           commit_index=0, escalated=True),
        NS(path="p.py", kind="function", name="f",
           commit_index=1, escalated=True),
    ]
    ch = detect_conflict_chains(obs).chains[0]
    text = ch.characterization()
    assert text.startswith("3 conflict(s) in")
    assert ch.conflict_count == 3 and ch.escalated_count == 3
    # control: one hunk per commit — both tallies agree
    obs2 = [
        NS(path="q.py", kind="function", name="g",
           commit_index=0, escalated=False),
        NS(path="q.py", kind="function", name="g",
           commit_index=1, escalated=False),
    ]
    ch2 = detect_conflict_chains(obs2).chains[0]
    assert ch2.conflict_count == 2
    assert "2 conflict(s) in" in ch2.characterization()


def test_rr17_44_non_contiguous_chains_never_advise_a_range_squash():
    """RR17-44 (fails pre-fix): a non-contiguous chain's min-max
    range named commits that were never in the chain — 'consider
    squashing commits 1-10' for a [0, 4, 9] chain advises destroying
    the 7 unrelated intermediate commits. Squash advice now requires
    contiguity; a non-contiguous chain gets the safe reorder/group
    form naming the actual commits."""
    chain = _chain([0, 4, 9])            # 1-based: 1, 5, 10
    rec = chain.recommendation()
    assert "squash" not in rec.lower()   # pre-fix: 'squashing 1-10'
    assert "reordering or grouping" in rec
    assert "1, 5, 10" in rec             # the actual commits named
    # the contiguous control keeps the range-squash advice
    contig = _chain([0, 1, 2])
    rec2 = contig.recommendation()
    assert "squashing commits 1-3" in rec2


def test_rr21_35_escalated_advice_names_the_actual_commits():
    """RR21-35 (fails pre-fix): the escalated recommendation formatted
    a min-max RANGE — a chain at commits 1, 2, 8 with only 8
    escalated read 'conflicts at commit(s) 1-8 escalated', asserting
    that untouched commits 3-7 and cleanly-resolved 1-2 all escalated
    (probe pre-fix: exactly that string). The advice names the ACTUAL
    commits and the escalated share now — the same honesty law
    RR17-44 applied to the squash advice (non-contiguous chains list,
    never range)."""
    chain = _chain([0, 1, 7], escalated=1)  # 1-based commits 1, 2, 8
    rec = chain.recommendation()
    assert "manually" in rec
    assert "1 of 3 conflict(s) across commit(s) 1, 2, 8 escalated" in rec
    assert "1-8" not in rec               # the false range is gone
    # the contiguous all-escalated shape reads the same way
    chain2 = _chain([2, 3], escalated=2)
    rec2 = chain2.recommendation()
    assert "2 of 2 conflict(s) across commit(s) 3, 4 escalated" in rec2


def test_rr24_29_recommendation_denominator_is_conflicts_not_commits():
    """RR24-29: 3 escalations across 2 commits (two conflicts in
    commit 1, one in commit 2) printed '3 of 2 conflict(s)' —
    impossible math; the denominator is the CONFLICT tally (the
    same law characterization already follows per RR15-18)."""
    from capybase.conflict_chain import ConflictChain

    chain = ConflictChain(
        path="src/config.py", kind="function", name="parse_config",
        commit_indices=(0, 1), escalated_count=3, conflict_count=3)
    rec = chain.recommendation()
    assert "(3 of 3 conflict(s) across commit(s) 1, 2 escalated)" in rec

    # the zero-tally fallback keeps the commit count (never a bare 0)
    fb = ConflictChain(
        path="a.py", kind="function", name="f",
        commit_indices=(2, 5), escalated_count=1, conflict_count=0)
    assert "(1 of 2 conflict(s) across commit(s) 3, 6 escalated)" \
        in fb.recommendation()


# ---------------------------------------------------------------------------
# a detector that could not run is UNKNOWN, never a pass
# ---------------------------------------------------------------------------


class _ExplodingCommitIndex:
    """An observation whose history lookup explodes mid-walk."""

    kind = "function"
    name = "parse"
    path = "cfg.py"
    escalated = False

    @property
    def commit_index(self):
        raise RuntimeError("history walk exploded")


def test_a_raising_detector_is_carried_not_read_as_no_chains():
    """(fails pre-fix): the detector's blanket returned a bare empty
    report — the SUCCESS shape — so a detector regressed to
    always-empty read as 'no chains' everywhere, and the wrapper's
    conflict_chain_detector_error journaling (built for a raise) could
    never fire. The error rides the report; the wrapper journals it."""
    from types import SimpleNamespace

    from capybase.orchestrator import Orchestrator

    report = detect_conflict_chains([_ExplodingCommitIndex()])
    assert report.empty
    # the carry: the failure is ON the report for the readers to surface
    assert getattr(report, "detector_error", ""), (
        "a detector that raised returned the success shape "
        "(an empty report, no error)")

    class _Rec:
        def __init__(self):
            self.events = []

        def emit(self, name, payload=None, **kw):
            self.events.append((name, payload or {}))

    orch = SimpleNamespace(
        journal=_Rec(), step=3,
        _conflict_observations=[_ExplodingCommitIndex()])
    out = Orchestrator.detect_conflict_chains(orch)
    assert getattr(out, "detector_error", "")
    marks = [p for n, p in orch.journal.events
             if n == "conflict_chain_detector_error"]
    assert marks and "RuntimeError" in marks[0]["error"]
