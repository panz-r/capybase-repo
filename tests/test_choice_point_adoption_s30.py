"""S30-72: THE FIRST ORCHESTRATOR ADOPTION SEAT — M13-9's
retention law wired into the whole-file side-take portfolio: when
the portfolio holds >= 2 QUALIFYING candidates (margin + braces
passed — the same acceptance level; filtered-out sides are
rejected, never retained), the unused valid alternative is
retained as a SeriesChoicePoint on the journal's session store,
with content fingerprints as the adoption-time CAS stand-in for
tree OIDs; the retention journals (never silent); the identity law
holds (the same pick re-derived refuses as a duplicate)."""

from __future__ import annotations

from capybase.choice_points import ChoicePointStore
from capybase.orchestrator import (
    _retain_series_choice_point,
    _try_whole_file_portfolio,
)


class _StubJournal:
    """A journal stand-in: records emits, accepts the store."""

    def __init__(self):
        self.events = []

    def emit(self, kind, payload, step_index=0, path=""):
        self.events.append((kind, payload, path))


def test_the_retention_law_at_the_first_seat():
    j = _StubJournal()
    sides_bufs = [
        ("wf_side:current", "def a():\n    return 1\n"),
        ("wf_side:replayed", "def a():\n    return 2\n"),
    ]
    _retain_series_choice_point(
        j, 3, "src/a.py", sides_bufs, "wf_side:current",
        "a" * 64, evidence={"seat": "whole_file_portfolio",
                            "intent_coverage": {"current": 0.9}})
    store = j.series_choice_points
    assert isinstance(store, ChoicePointStore)
    points = store.points()
    assert len(points) == 1
    p = points[0]
    assert p.replay_item == "src/a.py"
    assert p.accepted_identity == "wf_side:current"
    assert [a.candidate_identity
            for a in p.alternatives] == ["wf_side:replayed"]
    # the identity law: the same pick re-derived refuses quietly at
    # the seat (already retained)
    _retain_series_choice_point(
        j, 4, "src/a.py", sides_bufs, "wf_side:current", "a" * 64,
        evidence={"seat": "whole_file_portfolio"})
    assert len(store.points()) == 1
    # the retention journaled — never silent
    kinds = [k for k, _, _ in j.events]
    assert kinds.count("series_choice_point_retained") == 1
    kind, payload, path = j.events[0]
    assert payload["picked_side"] == "wf_side:current"
    assert payload["alternative_sides"] == ["wf_side:replayed"]
    assert payload["evidence"]["seat"] == "whole_file_portfolio"
    assert path == "src/a.py"


def test_a_single_qualifier_retains_nothing():
    j = _StubJournal()
    _retain_series_choice_point(
        j, 0, "a.py", [("current", "x\n")], "current", "b" * 64)
    assert not hasattr(j, "series_choice_points") or \
        j.series_choice_points.points() == ()
    assert j.events == []


def test_the_seat_is_flag_gated():
    """The portfolio seat retains ONLY when the flag reaches it:
    the default parameter is False (the orchestrator's caller
    passes the config flag)."""
    import inspect
    from capybase.orchestrator import _try_whole_file_portfolio as f
    sig = inspect.signature(f)
    assert sig.parameters["retain_choice_points"].default is False
    # the config flag exists and defaults OFF (FutureConfig is a
    # pydantic model — the field lives on instances)
    from capybase.config import FutureConfig
    assert FutureConfig().enable_series_choice_points is False


class _SlotsJournal:
    """A journal that REFUSES new attributes (slots-style) but
    still emits — the decline must be observable, never silent."""

    __slots__ = ("events",)

    def __init__(self):
        self.events = []

    def emit(self, kind, payload, step_index=0, path=""):
        self.events.append((kind, payload, path))


def test_the_decline_is_observable_never_silent():
    j = _SlotsJournal()
    sides_bufs = [
        ("flip:replayed", "def a():\n    return 2\n"),
        ("take:current", "def a():\n    return 1\n"),
    ]
    _retain_series_choice_point(
        j, 0, "a.py", sides_bufs, "flip:replayed", "p" * 64,
        evidence={"seat": "both_rewrite_adjudication"})
    kinds = [k for k, _, _ in j.events]
    assert kinds == ["series_choice_point_declined"]
    assert j.events[0][1]["reason"] == "journal_refuses_attrs"


def test_a_real_error_never_reads_as_already_retained():
    """The narrowed catch: only the duplicate-identity decline is
    quiet — a REAL ValueError (e.g. a tie candidate missing its
    tree OID) re-raises instead of silently skipping."""
    j = _StubJournal()
    sides_bufs = [
        ("wf_side:current", "def a():\n    return 1\n"),
        ("wf_side:replayed", "def a():\n    return 2\n"),
    ]
    # first retain to create the store
    _retain_series_choice_point(
        j, 0, "a.py", sides_bufs, "wf_side:current", "p" * 64)
    # a duplicate identity declines quietly (the identity law)
    _retain_series_choice_point(
        j, 1, "a.py", sides_bufs, "wf_side:current", "p" * 64)
    assert len(j.series_choice_points.points()) == 1
    assert len(j.events) == 1
    # now corrupt the store to raise a NON-duplicate ValueError
    class _BrokenStore:
        def retain_from_ranking(self, *a, **k):
            raise ValueError("no tree OID for tie-set candidate")
    j.series_choice_points = _BrokenStore()
    try:
        _retain_series_choice_point(
            j, 2, "a.py", sides_bufs, "wf_side:current", "p" * 64)
    except ValueError as e:
        assert "tree OID" in str(e)    # re-raised, not swallowed
    else:
        raise AssertionError("a real error was swallowed")


def test_the_journal_carries_the_pick_evidence():
    """The intent-coverage values ride in the retention event —
    the pick's ranking evidence, observable."""
    j = _StubJournal()
    sides_bufs = [
        ("wf_side:current", "def a():\n    return 1\n"),
        ("wf_side:replayed", "def a():\n    return 2\n"),
    ]
    _retain_series_choice_point(
        j, 0, "a.py", sides_bufs, "wf_side:current", "p" * 64,
        evidence={"seat": "whole_file_portfolio",
                  "intent_coverage": {"current": 0.9123,
                                      "replayed": 0.85}})
    payload = j.events[0][1]
    assert payload["evidence"]["intent_coverage"] == {
        "current": 0.9123, "replayed": 0.85}


def test_the_flag_is_read_from_the_future_config():
    """THE WIRING LAW: the seat's caller reads the flag from
    config.FUTURE (where the harness arms it) — reading the top
    config would make the flag effectively always False (pydantic
    raises for unknown attrs; the getattr default would swallow
    it). Pinned on the real config shape."""
    import inspect
    from capybase.config import Config
    src = inspect.getsource(
        __import__("capybase.orchestrator",
                   fromlist=["x"]))
    # the wiring line must traverse .future
    assert 'getattr(self.config, "future", None)' in src or \
        "self.config.future" in src
    cfg = Config()
    assert hasattr(cfg.future, "enable_series_choice_points")
    assert cfg.future.enable_series_choice_points is False


def test_the_series_identity_upgrade_and_the_path_fallback():
    """S30-82: the points' replay_item is the pick's SERIES sha
    (REBASE_HEAD) when supplied — the plan and the attribution are
    COMMIT-keyed, so the points must be too — with the path
    identity as the fail-closed fallback (and riding
    plan_fingerprint either way); the journal payload NAMES the
    identity kind."""
    # the series-sha identity
    j = _StubJournal()
    _retain_series_choice_point(
        j, 3, "src/a.py",
        [("wf_side:current", "def a():\n    return 1\n"),
         ("wf_side:replayed", "def a():\n    return 2\n")],
        "wf_side:current", "a" * 64,
        replay_item="f" * 40,
        evidence={"seat": "whole_file_portfolio"})
    p = j.series_choice_points.points()[0]
    assert p.replay_item == "f" * 40          # THE UPGRADE
    assert p.plan_fingerprint == "wf-portfolio@src/a.py"
    kind, payload, _path = j.events[0]
    assert payload["replay_item"] == "f" * 40
    assert payload["identity"] == "series_sha"
    # and a SECOND pick at a DIFFERENT sha retains separately (the
    # identity law now discriminates by series position)
    _retain_series_choice_point(
        j, 4, "src/a.py",
        [("wf_side:current", "def a():\n    return 1\n"),
         ("wf_side:replayed", "def a():\n    return 2\n")],
        "wf_side:current", "a" * 64,
        replay_item="e" * 40,
        evidence={"seat": "whole_file_portfolio"})
    assert len(j.series_choice_points.points()) == 2
    # the path fallback (no replay_item): the pre-upgrade shape
    j2 = _StubJournal()
    _retain_series_choice_point(
        j2, 3, "src/a.py",
        [("wf_side:current", "x"), ("wf_side:replayed", "y")],
        "wf_side:current", "a" * 64)
    p2 = j2.series_choice_points.points()[0]
    assert p2.replay_item == "src/a.py"
    _k, payload2, _p = j2.events[0]
    assert payload2["identity"] == "path_fallback"


def test_the_pick_identity_is_read_only_when_retaining():
    """THE S30-82b REVIEW FIX, source-pinned: the pick identity is
    a git subprocess — the portfolio caller reads it ONLY when the
    retention flag is on (it was paid on every portfolio call,
    flag-off runs included). First-occurrence-based, loud if it
    breaks."""
    import inspect
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator)
    i = src.index("_try_whole_file_portfolio(")
    window = src[i:i + 700]
    assert "replay_item=(self._current_replay_item()" in window
    assert "if _wf_retain else" in window


def test_the_alternatives_carry_their_material():
    """S30-86: the store's alternatives gain the WHOLE-FILE buffer
    they realize (the probe realizes it verbatim); the journal
    payload stays counts/labels — the text never rides an event."""
    j = _StubJournal()
    _retain_series_choice_point(
        j, 3, "src/a.py",
        [("wf_side:current", "def a():\n    return 1\n"),
         ("wf_side:replayed", "def a():\n    return 2\n")],
        "wf_side:current", "a" * 64,
        replay_item="f" * 40,
        evidence={"seat": "whole_file_portfolio"})
    p = j.series_choice_points.points()[0]
    assert len(p.alternatives) == 1
    assert p.alternatives[0].candidate_identity == \
        "wf_side:replayed"
    assert p.alternatives[0].material == "def a():\n    return 2\n"
    # the event carries NO text — counts and labels only
    _kind, payload, _path = j.events[0]
    assert "def a" not in str(payload)
    assert payload["alternatives"] == 1
