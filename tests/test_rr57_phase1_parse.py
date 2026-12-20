"""REVIEW-REPORT-45 / Round 57 — Phase 1, wave 1: the PARSE-FAMILY
CAMPAIGN at the advisory route (RR57-01/12/13/14 + the
_component_merge_ask half of RR57-40).

- RR57-01: `_component_merge_ask` takes the LONGEST fence (the old
  fences[-1] staged the reply's tail snippet as the whole merged
  component); the v2 route declines embedded_fence and binds each
  region to content, not position.
- RR57-12: an order-blind reply's SWAPPED regions decline
  region_mismatch — each region must carry at least one line from
  EACH of ITS OWN unit's arms (the old identity-only gates passed
  both swapped fences and spliced them crossed).
- RR57-13: the ENVELOPE — a single-region markdown merge embedding a
  fenced example rides whole (the naive non-greedy regex tore the
  document around its own example and blamed the model).
- RR57-14: a BASE-ECHO region is not a weave (the gate consulted only
  the two sides; the laziest degenerate reply lost both sides' work
  under a taken-weave provenance)."""

from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.orchestrator import Orchestrator
from tests.test_trial_r55_fixes import (
    _ADJ,
    _U1_ARMS,
    _U1_WOVEN,
    _U2_WOVEN,
    _route_orch,
    _wf_units,
)


def _merge(o, units, orig="orig"):
    return o._both_rewrite_model_merge(
        "m.py", "python", "base", {"current": "C", "replayed": "R"},
        "buffer", "replayed", _ADJ, [(u, None) for u in units], orig)


def test_rr57_12_swapped_regions_decline_region_mismatch():
    """The report's end-to-end probe: the model returns the two
    regions' weaves SWAPPED — each identity gate passed (checked
    against its own unit's arms only) and the positional zip spliced
    them crossed. The content binding declines; nothing stages."""
    o = _route_orch([_U2_WOVEN, _U1_WOVEN])  # swapped
    assert _merge(o, _wf_units()) is None
    kinds = [et for et, _ in o.journal.events]
    assert kinds == ["side_collapse_merge_declined"]
    assert o.journal.events[0][1]["reason"] == "region_mismatch"
    assert o.journal.events[0][1]["unit_id"] == "m.py:1:0"
    assert not o.git.written


def test_rr57_14_base_echo_is_not_a_weave():
    """A region unchanged from BASE — the laziest degenerate reply —
    loses both sides' work; the gate consults the base arm now."""
    o = _route_orch([_U1_ARMS[0], _U2_WOVEN])  # region 1 = the base arm
    assert _merge(o, _wf_units()) is None
    assert o.journal.events[0][1]["reason"] == "not_a_weave"
    assert not o.git.written


def test_rr57_13_embedded_fence_envelope_takes_the_whole_doc():
    """The report's probe: a one-region markdown merge embedding a
    fenced python example — the naive regex counted got=2 (the
    document's halves) and the count gate blamed the model. The
    envelope (first fence line to last) carries the whole document;
    the merge takes and stages it."""
    s = lambda label, t: ConflictSide(label=label, text=t)
    base = "doc_line = 0\n"
    cur = "cur_work = 1\n"
    rep = "rep_work = 2\n"
    u = ConflictUnit(
        session_id="s", step_index=1, path="README.md",
        unit_id="README.md:1:0", language="markdown",
        base=s("BASE", base), current=s("CURRENT_UPSTREAM_SIDE", cur),
        replayed=s("REPLAYED_COMMIT_SIDE", rep),
        original_worktree_text="head\n<<<<<<< A\n" + base + "=======\n"
                               + base + ">>>>>>> B\ntail\n",
        marker_span=(1, 5))
    region = ("# Build\n\ncur_work = 1\n\n```python\nprint('x')\n```\n"
              "\nrep_work = 2\n")
    o = _route_orch([region])
    out = o._both_rewrite_model_merge(
        "README.md", "markdown", "base",
        {"current": "C", "replayed": "R"}, "buffer", "replayed", _ADJ,
        [(u, None)], "head\n<<<<<<< A\n" + base + "=======\n" + base
        + ">>>>>>> B\ntail\n")
    assert out is not None and out[0] == "model_merge"
    assert "cur_work = 1" in out[2] and "rep_work = 2" in out[2]
    assert "print('x')" in out[2]  # the embedded example rides whole
    kinds = [et for et, _ in o.journal.events]
    assert "side_collapse_merge_taken" in kinds


def test_rr57_01_component_merge_takes_the_longest_fence():
    """The old fences[-1] staged a trailing snippet as the merged
    component; the longest fence wins (a whole-body weave dominates
    any aside)."""
    import pathlib
    seg = pathlib.Path(
        "src/capybase/orchestrator.py").read_text()
    seg = seg[seg.index("def _component_merge_ask"):]
    seg = seg[:seg.index("\n    def ")]
    # the longest-fence law, pinned at the source grain (the RR54-01
    # idiom): the seat's own return is max(fences, key=len)
    assert "max(fences, key=len)" in seg
    assert "return fences[-1]" not in seg


# ------------------------------------------------------------------
# RR57-63 + RR57-40's truncation/echo faces
# ------------------------------------------------------------------

def test_rr57_63_prompt_arms_are_fence_safe():
    """A side embedding markdown fences renders the prompt's OWN three
    open/close pairs — no interior fence corruption (the report's
    probe counted 8 where 4 belong)."""
    from capybase.adjudication_prompts import (
        _fence_safe, _whole_side_adjudication_prompt)
    F = chr(96) * 3
    assert _fence_safe(f"x{F}y") == f"x{chr(180) * 3}y"
    p = _whole_side_adjudication_prompt(
        "x.md", "markdown", "base",
        {"current": "doc\n" + F + "python\nprint(1)\n" + F + "\n",
         "replayed": "rep\n"})
    assert p.count(F) == 6  # exactly three open/close pairs


def test_rr57_40_truncated_reply_is_not_a_merge():
    """finish_reason=length cut mid-merge — the echoed-input fence
    would win and the other side's edit silently drop."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    s = lambda label, t: ConflictSide(label=label, text=t)
    u = ConflictUnit(
        session_id="s", step_index=1, path="a.py", unit_id="a.py:1:0",
        language="python", base=s("BASE", "b"),
        current=s("CURRENT_UPSTREAM_SIDE", "c"),
        replayed=s("REPLAYED_COMMIT_SIDE", "r"),
        original_worktree_text="", marker_span=None)
    o = Orchestrator.__new__(Orchestrator)
    o.journal = _RecJournal()
    o.step = 1
    F = chr(96) * 3
    cur_b, rep_b = "def a():\n    return 1\n", "def a():\n    return 2\n"
    o.resolution_engine = SimpleNamespace(
        config=SimpleNamespace(max_tokens=2048),
        raw_complete=lambda p, **k: SimpleNamespace(
            text=F + "python\n" + cur_b + F + "\n..." + F
            + "python\ndef a():\n    re",
            finish_reason="length"))
    assert o._component_merge_ask(u, "a", cur_b, rep_b) is None


def test_rr57_40_echo_reply_is_not_a_merge():
    """A component equal to an INPUT body is an echo — the other
    side's edit must not silently drop."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    s = lambda label, t: ConflictSide(label=label, text=t)
    u = ConflictUnit(
        session_id="s", step_index=1, path="a.py", unit_id="a.py:1:0",
        language="python", base=s("BASE", "b"),
        current=s("CURRENT_UPSTREAM_SIDE", "c"),
        replayed=s("REPLAYED_COMMIT_SIDE", "r"),
        original_worktree_text="", marker_span=None)
    o = Orchestrator.__new__(Orchestrator)
    o.journal = _RecJournal()
    o.step = 1
    F = chr(96) * 3
    cur_b, rep_b = "def a():\n    return 1\n", "def a():\n    return 2\n"
    o.resolution_engine = SimpleNamespace(
        config=SimpleNamespace(max_tokens=2048),
        raw_complete=lambda p, **k: SimpleNamespace(
            text=F + "python\n" + cur_b + F + "\n", finish_reason="stop"))
    assert o._component_merge_ask(u, "a", cur_b, rep_b) is None


# ------------------------------------------------------------------
# A declined component merge is journaled
# ------------------------------------------------------------------

class _RecJournal:
    def __init__(self):
        self.events = []

    def emit(self, name, payload=None, **kw):
        self.events.append((name, dict(payload or {})))


def test_every_declined_component_merge_names_component_and_reason():
    """The caller of the component merge ask journals the exception and
    the success alone. A reply the ask declined — cut mid-merge, no
    closed fence, one side echoed back, a fence bound to neither side's
    own lines — left the component out of a partial merge with no row
    naming the component or the reason it dropped."""
    s = lambda label, t: ConflictSide(label=label, text=t)
    u = ConflictUnit(
        session_id="s", step_index=1, path="a.py", unit_id="a.py:1:0",
        language="python", base=s("BASE", "b"),
        current=s("CURRENT_UPSTREAM_SIDE", "c"),
        replayed=s("REPLAYED_COMMIT_SIDE", "r"),
        original_worktree_text="", marker_span=None)
    F = chr(96) * 3
    cur_b, rep_b = "def a():\n    return 1\n", "def a():\n    return 2\n"
    faces = {
        "truncated": F + "python\n" + cur_b + F + "\n...",
        "unfenced": "no fence in sight",
        "echoing": F + "python\n" + cur_b + F,
        # a body carrying neither side's own line
        "unbound": F + "python\ndef a():\n    return 3\n" + F,
    }
    for reason, text in faces.items():
        o = Orchestrator.__new__(Orchestrator)
        o.journal = _RecJournal()
        o.step = 1
        cut = reason == "truncated"
        o.resolution_engine = SimpleNamespace(
            config=SimpleNamespace(max_tokens=2048),
            raw_complete=lambda p, _t=text, _cut=cut, **k: SimpleNamespace(
                text=_t, finish_reason="length" if _cut else "stop"))
        assert o._component_merge_ask(u, "comp-a", cur_b, rep_b) is None, reason
        rows = [(n, p.get("component"), p.get("reason"))
                for n, p in o.journal.events
                if n == "decomposed_component_declined"]
        assert rows == [("decomposed_component_declined", "comp-a", reason)], (
            reason, o.journal.events)
