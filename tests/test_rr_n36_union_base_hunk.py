"""RR-N-36: the union rules' hunk-scoped base.

The old fallback fed docs_union/list_union the WHOLE stage-1 base
file against hunk-slice sides: docs_union's removal check read the
whole file as "removed by current" (every unrefined changelog hunk
declined), and list_union's additions filter mis-scoped (a replayed
name appearing anywhere in the base file filtered as already
present). The base is now hunk-scoped: the recorded diff3_refined
base, or the sequence-alignment recovery of the sides' shared
context.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.orchestrator import Orchestrator


class _Journal:
    def __init__(self):
        self.events: list = []

    def emit(self, event, payload, **kw):
        self.events.append((event, payload))


class _FakeOrch:
    step = 1

    def __init__(self):
        self.journal = _Journal()
        self.verification = SimpleNamespace(
            verify=lambda unit, cand: SimpleNamespace(
                passed=True, hard_failures=[], features={}, warnings=[]))
        self.attempts: list = []

    def _record_resolution_attempt(self, outcome, mechanism="",
                                   decision="", reason="", **kw):
        self.attempts.append(
            {"mechanism": mechanism, "decision": decision,
             "reason": reason})

    def _strictness_blocks_pre_llm(self, unit, cand, validation, name):
        return False


_FakeOrch._record_decline = Orchestrator.__dict__["_record_decline"]
_FakeOrch._try_docs_union = Orchestrator.__dict__["_try_docs_union"]
_FakeOrch._try_list_union = Orchestrator.__dict__["_try_list_union"]
_FakeOrch._union_hunk_base = Orchestrator.__dict__["_union_hunk_base"]

_P = "# Changelog\n"
_H = ("## v0.20 (unreleased)\n"
      "- Fixed the parser. (issue 1)\n- Sped up the reader. (issue 2)\n")
_S = "\n## v0.19\n- Old entry A.\n- Old entry B.\n"


def _unit(path, base, cur, rep):
    return ConflictUnit(
        session_id="s", step_index=1, path=path, language="markdown",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=cur, marker_span=(0, 8),
        structural_metadata={},
    )


def test_rr_n36_docs_union_fires_on_unrefined_hunk():
    """The discriminator: a marker-kind CHANGELOG unit with NO
    diff3_refined — the whole-file base made docs_union's removal
    check see ~the entire file as removed ('side removes existing
    entries') and the rule never fired. The hunk-scoped base lets
    the union run: both sides' additions land, the hunk's context
    survives."""
    orch = _FakeOrch()
    cur = _H + "- Added the writer option. (issue 3)\n"
    rep = _H + "- Added the reader option. (issue 4)\n"
    u = _unit("CHANGELOG.md", _P + _H + _S, cur, rep)
    out = orch._try_docs_union(u)
    assert out is not None, orch.attempts
    assert out.accepted is not None
    text = out.accepted.resolved_text
    assert "issue 3" in text and "issue 4" in text
    assert "issue 1" in text and "issue 2" in text   # the hunk base


def test_rr_n36_list_union_cross_section_name_not_filtered():
    """The list discriminator: the replayed addition's name appears
    in ANOTHER section of the whole base file — the whole-file
    additions filter read it as already-present and declined
    ('replayed side adds nothing'); the hunk-scoped base sees it as
    an addition and the union fires."""
    orch = _FakeOrch()
    base = ("# Core\nAlice\nBob\n\n"
            "# Contributors\nCarol\n")
    cur = "# Core\nAlice\nBob\nDave\n"
    rep = "# Core\nAlice\nBob\nCarol\n"
    u = _unit("AUTHORS", base, cur, rep)
    out = orch._try_list_union(u)
    assert out is not None, orch.attempts
    text = out.accepted.resolved_text
    assert "Dave" in text and "Carol" in text


def test_rr_n36_ambiguous_context_stays_conservative():
    """The recovery's guard: when the sides DISAGREE on the context
    (current rewrote a context line), the alignment finds no single
    shared region and the base stays whole-file — the union declines
    exactly as before (the removal-carrying declines the corpus
    measured stay declines)."""
    orch = _FakeOrch()
    cur = _H.replace("Sped up", "Slowed") + "- Added the writer. (3)\n"
    rep = _H + "- Added the reader. (4)\n"
    u = _unit("CHANGELOG.md", _P + _H + _S, cur, rep)
    out = orch._try_docs_union(u)
    assert out is None
    assert orch.attempts[0]["decision"] == "skip"
