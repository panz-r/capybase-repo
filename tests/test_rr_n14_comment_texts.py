"""RR-N-14 (REVIEW-REPORT round 2, HIGH): the comment ledger's base text
was a member-split HUNK SLICE (RR-F-27 fixed the pass's current/replayed
but left ``unit.base.text``), and the jury sibling fed all three
unit-side hunk slices to ``_run_jury`` — whose ledger rebuild then ran
provenance on a different, sliced ledger than the pass audited.
"""

from __future__ import annotations

import inspect

import capybase.comment_reconciler as cr_mod
from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.orchestrator import Orchestrator


class _Journal:
    def __init__(self) -> None:
        self.events: list = []

    def emit(self, name, payload, **kw):
        self.events.append((name, payload))


_STAGE1 = (
    "def shared_one():\n"
    "    # base comment one\n"
    "    return 1\n"
    "\n"
    "def shared_two():\n"
    "    return 2\n"
)

_ORIGINAL = (
    "def shared_one():\n"
    "    # base comment one\n"
    "    return 1\n"
    "<<<<<<< H\n"
    "    return 10\n"
    "=======\n"
    "    return 20\n"
    ">>>>>>> b\n"
    "def shared_two():\n"
    "    return 2\n"
)

_BUFFER = (
    "def shared_one():\n"
    "    # base comment one\n"
    "    return 10\n"
    "def shared_two():\n"
    "    return 2\n"
)


def _split_unit():
    """A member-split sub-unit: base.text is a SLICE ('' here), the shape
    that made the ledger's base side empty."""
    return ConflictUnit(
        session_id="s", step_index=1, path="f.py", language="python",
        conflict_type="UU", unit_id="f.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="    return 10"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="    return 20"),
        original_worktree_text=_ORIGINAL, marker_span=(3, 7),
    )


class _Git:
    repo = "/tmp/fake-repo"

    def read_stage_blob(self, path, stage):
        assert stage == 1
        return _STAGE1.encode()


class _FakeOrch:
    step = 1

    def __init__(self):
        from capybase.config import Config
        self.config = Config()
        self.config.journal.enabled = False
        self.journal = _Journal()
        self.git = _Git()

    def _conflict_byte_ranges(self, units, buffer):
        return []

    def _note_comment_transport(self, events):
        return False


# the unbound-method driving convention
_FakeOrch._run_comment_pass = next(c.__dict__["_run_comment_pass"]
          for c in Orchestrator.__mro__
          if "_run_comment_pass" in c.__dict__)


def test_rr_n14_comment_pass_ledger_gets_whole_file_base(monkeypatch):
    """THE leg-1 shape: a member-split unit whose base.text is '' — the
    ledger must be built with the STAGE-1 whole-file base (under the old
    code the base side recorded as ''), and current/replayed as the full
    marker-side texts (RR-F-27's contract, unchanged)."""
    calls: list = []
    real_ledger = cr_mod.build_comment_ledger

    def _recording_ledger(*a, **kw):
        calls.append({"a": a, "kw": kw})
        return real_ledger(*a, **kw)
    monkeypatch.setattr(cr_mod, "build_comment_ledger", _recording_ledger)

    orch = _FakeOrch()
    orch._run_comment_pass(
        "f.py", _BUFFER, [], _ORIGINAL, [_split_unit()], "python")
    assert calls, "the ledger was never built"
    kw = calls[-1]["kw"] if calls[-1]["kw"] else {}
    args = calls[-1]["a"]
    # positional: (base, current, replayed, resolved, lang)
    got_base, got_cur, got_rep = args[0], args[1], args[2]
    assert got_base == _STAGE1, "base side is not the stage-1 whole file"
    assert "return 10" in got_cur and "return 20" not in got_cur
    assert "return 20" in got_rep and "return 10" not in got_rep
    assert "shared_two" in got_cur and "shared_two" in got_rep
    # recorder fidelity: the resolved arg is the buffer under pass
    assert args[3] == _BUFFER


def test_rr_n14_stage_blob_unavailable_fails_open(monkeypatch):
    """No stage-1 blob (untracked path / git error) → the unit's own text
    stands (the fail-open contract)."""
    calls: list = []
    real_ledger = cr_mod.build_comment_ledger

    def _recording_ledger(*a, **kw):
        calls.append({"a": a})
        return real_ledger(*a, **kw)
    monkeypatch.setattr(cr_mod, "build_comment_ledger", _recording_ledger)

    orch = _FakeOrch()

    class _NoBlob:
        repo = "/tmp/fake-repo"

        def read_stage_blob(self, path, stage):
            return None
    orch.git = _NoBlob()
    orch._run_comment_pass(
        "f.py", _BUFFER, [], _ORIGINAL, [_split_unit()], "python")
    assert calls
    assert calls[-1]["a"][0] == ""    # the unit's own (empty) base stands


def test_rr_n14_jury_site_feeds_the_same_trio():
    """Leg-2 wiring: _reconcile_comments feeds the jury the trio the
    comment pass builds — the stage-1 blob for base and the marker-side
    texts for current/replayed — through the one helper both seats call.
    The seat and the helper are pinned together."""
    from capybase import jury_pipeline
    src = inspect.getsource(Orchestrator._reconcile_comments)
    jury_pos = src.index("_run_jury(")
    head = src[:jury_pos]
    assert "_marker_side_texts(" in head
    helper = inspect.getsource(jury_pipeline._marker_side_texts)
    assert "read_stage_blob(path, 1)" in helper
    assert '_marker_side_text(original, "current")' in helper
    assert '_marker_side_text(original, "replayed")' in helper
    # and no unit-side slice feeds the jury anymore
    tail = head[head.index("RR-N-14"):]
    assert "unit.current.text" not in tail
    assert "unit.replayed.text" not in tail
