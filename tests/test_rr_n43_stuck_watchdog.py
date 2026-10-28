"""RR-N-43 — the stuck-continue watchdog's progress predicate.

The old inline clause `(_pos_now is None and rebase_in_progress())`
counted None as progress UNCONDITIONALLY. rebase_in_progress only
checks the state DIRECTORY; rebase_progress needs its counter FILES —
a rebase-merge dir present without msgnum/end disagrees forever, so a
persistently-None progress read made _progressed always True, reset
_stuck_continues every iteration, and left the watchdog unable to
fire: an unbounded spin on `git rebase --continue`. The predicate is
extracted (the _file_retry_knees precedent) so its law is pinnable.
"""

from capybase.orchestrator import _continue_made_progress


def test_rr_n43_persistent_none_is_not_progress():
    """THE discriminator: prev None, now None, rebase in progress, HEAD
    unmoved — the state-dir-present/counter-files-missing disagreement.
    The old clause returned True here, resetting the stuck counter on
    every iteration; the watchdog could never escalate."""
    assert _continue_made_progress(
        "aaa", "aaa", None, None, True) is False


def test_rr_n43_transient_none_after_known_position_tolerated():
    """The s27-67 glitch tolerance, now bounded to ONE step: None after a
    known position while the rebase is in progress is progress-UNKNOWN —
    a mid-write state file read must not escalate a healthy rebase."""
    assert _continue_made_progress(
        "aaa", "aaa", None, (2, 5), True) is True


def test_rr_n43_head_movement_is_progress_even_with_positions_none():
    """HEAD advancement is progress regardless of the position signal —
    in the pathological persistent-None state a continue that lands the
    next commit is still real progress."""
    assert _continue_made_progress(
        "bbb", "aaa", None, None, True) is True


def test_rr_n43_position_advance_is_progress():
    """cython-0020's dropped-empty law, first-time pinned: a dropped
    empty pick consumes its slot WITHOUT moving HEAD — the position
    counter advancing is progress; only an unmoved head AND an unmoved
    position is wedged (the old head-only guard killed a healthy
    four-pick rebase at the third drop)."""
    assert _continue_made_progress(
        "aaa", "aaa", (3, 5), (2, 5), True) is True


def test_rr_n43_first_position_read_is_progress():
    """A position APPEARING (prev unread/None, now present) is progress —
    the orchestrator's own rebases take their first progress read
    mid-loop, after the loop initialized prev_pos to None."""
    assert _continue_made_progress(
        "aaa", "aaa", (2, 5), None, True) is True


def test_rr_n43_stuck_position_and_stuck_head_is_no_progress():
    """The original wedged shape, unchanged by the fix: a real position
    that does not advance and a HEAD that does not move is NOT progress
    — three consecutive such iterations escalate (pins the predicate
    against over-loosening in the other direction)."""
    assert _continue_made_progress(
        "aaa", "aaa", (2, 5), (2, 5), True) is False
