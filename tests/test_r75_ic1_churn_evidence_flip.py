"""R75-IC1 — the churn-fallback evidence flip (duckdb-0020's catch:
FLAG-GRADUATED (RR51-13: default ON, fb081396)).

The live case (TRIAL-R75, ESCALATE, no-compile): the whole-file UU
conflict's Phase-2 tree build FAILED on the staged replayed-only
bytes (the tree's current-era .cpp companion — TableIndex /
ProjectionIndex — cannot compile against the replayed-era idx_t
signatures). Both whole-side probes then passed side-coherently, the
tier-2 adjudicator said "neither" at confidence 1.0 ("both sides
introduced non-overlapping functional changes"), every repair rung
lawfully declined — and the ChurnFallbackTakeover, selection-blind
to all of it, re-shipped the EXACT bytes that had already failed the
session's tree build (near-symmetric churn 9 vs 13 -> replayed).
The oracle keeps CURRENT's signatures plus REPLAYED's additions (a
weave no single side equals — REGISTERED, the 0012 family); but
CURRENT was the only tree-compatible single side in evidence.

Under CAPYBASE_CHURN_EVIDENCE_FLIP, when the fallback's chosen bytes
are byte-identical to a buffer that already failed a tree build this
session AND the other side passed the compile probe, the OTHER side
is taken instead (journal: churn_fallback_evidence_flip). Default
OFF keeps the standing churn law byte-identically.
"""
import json
import os
from types import SimpleNamespace as NS

import pytest

from capybase.orchestrator import _churn_evidence_flip


CASE = os.path.join(
    os.path.dirname(__file__), os.pardir, "extracted-testdata",
    "realworld", "duckdb-history-0020.json")


def _sides():
    with open(CASE) as fh:
        c = json.load(fh)
    return {"current": c["current"], "replayed": c["replayed"]}


def _orch(armed: bool, events: list, failed: dict | None):
    o = NS(config=NS(features=NS(churn_evidence_flip=armed)),
           journal=NS(emit=lambda name, payload, **kw:
                      events.append((name, payload))),
           step=1)
    if failed is not None:
        o._failed_tree_buffers = failed
    return o



def test_r75_ic1_known_failed_bytes_flip_to_the_probe_clean_side():
    """THE LIVE SHAPE: the chosen side's bytes already failed a
    session tree build; the other side is probe-clean — the flip
    returns the other side and journals the evidence event."""
    sides = _sides()
    events: list = []
    out = _churn_evidence_flip(
        _orch(True, events, {"/p": sides["replayed"]}),
        "/p", "replayed", sides["replayed"], sides,
        {"current": True, "replayed": True})
    assert out == "current"
    assert [e[0] for e in events] == ["churn_fallback_evidence_flip"]
    payload = events[0][1]
    assert payload["from_side"] == "replayed"
    assert payload["to_side"] == "current"
    assert "tree build" in payload["evidence"]


def test_r75_ic1_unrecorded_or_different_bytes_do_not_flip():
    """No record for the path, or bytes that never failed — the
    fallback's choice stands (the flip needs exact-bytes evidence)."""
    sides = _sides()
    events: list = []
    # no record at all
    assert _churn_evidence_flip(
        _orch(True, events, {"/other": sides["replayed"]}),
        "/p", "replayed", sides["replayed"], sides,
        {"current": True, "replayed": True}) is None
    # recorded failure is for DIFFERENT bytes
    assert _churn_evidence_flip(
        _orch(True, events, {"/p": sides["current"]}),
        "/p", "replayed", sides["replayed"], sides,
        {"current": True, "replayed": True}) is None
    assert events == []


def test_r75_ic1_other_side_not_compiling_does_not_flip():
    """The flip target must have passed the compile probe — a side
    that never verified is not evidence, it is a guess."""
    sides = _sides()
    events: list = []
    assert _churn_evidence_flip(
        _orch(True, events, {"/p": sides["replayed"]}),
        "/p", "replayed", sides["replayed"], sides,
        {"current": False, "replayed": True}) is None
    assert events == []


def test_r75_ic1_identical_sides_have_nothing_to_flip_to():
    """Byte-identical sides: flipping changes nothing — decline (the
    standing take is not re-derived for a no-op)."""
    text = "same();\n"
    events: list = []
    assert _churn_evidence_flip(
        _orch(True, events, {"/p": text}),
        "/p", "replayed", text,
        {"current": text, "replayed": text},
        {"current": True, "replayed": True}) is None
    assert events == []


def test_r75_ic1_the_live_case_current_is_tree_compatible():
    """REAL-BYTES corroboration of the flip's direction: the corpus
    oracle keeps CURRENT's TableIndex signature (the tree's .cpp
    era) — the flip's target is the tree-compatible side, not merely
    the other side."""
    with open(CASE) as fh:
        c = json.load(fh)
    assert "UpdateTopmostBindings(TableIndex window_idx" in c["current"]
    assert "UpdateTopmostBindings(TableIndex window_idx" in c[
        "expected_resolved"]
    assert "UpdateTopmostBindings(idx_t window_idx" in c["replayed"]
    # and the flip's target is exactly that current side
    sides = {"current": c["current"], "replayed": c["replayed"]}
    events: list = []
    assert _churn_evidence_flip(
        _orch(True, events, {"/p": sides["replayed"]}),
        "/p", "replayed", sides["replayed"], sides,
        {"current": True, "replayed": True}) == "current"


def test_r75_ic1_second_landing_side_takeover_rescue_flips(monkeypatch):
    """THE RE-PROOF'S DRAW (the flip's SECOND landing): the rescue's
    nearest_side choice lands on replayed bytes that already failed a
    session tree build, current is probe-clean — the rescue takes
    CURRENT instead, with the same journal event."""
    import capybase.orchestrator as orch_mod
    from capybase.orchestrator import Orchestrator

    cur = "int f(void) { return cur(); }\n"
    rep = "int f(void) { return rep_rep(); }\n"   # nearer the buffer
    buf = "int f(void) { return rep_rep_spliced(); }\n"

    events: list = []
    orch = Orchestrator.__new__(Orchestrator)
    orch.config = NS(features=NS(churn_evidence_flip=True))
    orch.journal = NS(emit=lambda name, payload, **kw: events.append(
        (name, payload)))
    orch.step = 1
    orch.git = NS(repo="stub-repo")
    orch.verification = NS(verify_file=lambda *a, **k: NS(
        passed=True, hard_failures=[], resolved_text=None))
    orch._write_worktree_only = lambda *a, **k: None
    orch._failed_tree_buffers = {"p.cpp": rep}
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides",
        lambda git, path: ({"current": cur, "replayed": rep}, "base"))
    monkeypatch.setattr(
        orch_mod, "_takeover_resurrection_blocks",
        lambda self, base, cur_t, take_t: None)
    # The rescue's own check resolves through orchestrator's globals; the
    # landing's check runs inside takeover, through takeover's. Patched
    # on the orchestrator alone, the second check ran the real function
    # and the take landed on what it said, not on this patch.
    import capybase.takeover as takeover_mod
    monkeypatch.setattr(
        takeover_mod, "_takeover_resurrection_blocks",
        lambda orch, base, ours, take: None)

    units = [NS(session_id="s", step_index=1, path="p.cpp",
                language="cpp", unit_id="p.cpp:1:0",
                marker_span=(0, 5), original_worktree_text=buf)]
    out = orch._try_side_takeover_rescue(
        "p.cpp", "cpp", buf, units, buf)
    assert out is not None
    assert out[1] == cur                     # the flipped side's text
    flips = [p for n, p in events
             if n == "churn_fallback_evidence_flip"]
    assert len(flips) == 1
    assert flips[0]["from_side"] == "replayed"
    assert flips[0]["to_side"] == "current"
    rescues = [p for n, p in events if n == "side_takeover_rescue"]
    assert rescues and rescues[0]["side"] == "current"


# ---------------------------------------------------------------------------
# TRIAL-R102-b: the flip convicts a side only on POSITIVE BLAME
#
# php-history-0224 (NEAR_MATCH 0.86): the resolver held the right side
# on disk (the whole-side adjudicator: current, confidence 1.0). The
# Phase-2 tree build then died in a SIBLING header
# (zend_vm_opcodes.h:32 — "operator '==' has no left operand"); the
# buffer was recorded as "failed a tree build" before any attribution,
# and this flip read that record as a conviction and swapped in the
# other side — all 40 of upstream's lines gone.
#
# The record says these bytes were IN the tree when a build failed, not
# that they CAUSED it. The write site now records whether the failure
# positively named the merged file; the flip declines when it did not.
# ---------------------------------------------------------------------------

def _orch_blame(events: list, failed: dict | None, blame):
    o = NS(config=NS(features=NS(churn_evidence_flip=True)),
           journal=NS(emit=lambda name, payload, **kw:
                      events.append((name, payload))),
           step=1)
    if failed is not None:
        o._failed_tree_buffers = failed
    if blame is not None:
        o._failed_tree_blame = blame
    return o


_R = "/var/tmp/m15abc-worktrees/capy-rw-tm16iqe7/r"
_MERGED = "Zend/zend.h"


def _build(*lines):
    return "\n".join(lines) + "\n"


def test_r102b_a_sibling_header_failure_does_not_blame_the_merged_file():
    """THE 0224 LINE: the build died in zend_vm_opcodes.h, a sibling
    header — never in the merged Zend/zend.h."""
    from capybase.orchestrator import _tree_failure_blames_file
    out = _build(
        f"make: *** [Makefile:1520: ext/opcache/shared_alloc_mmap.lo] Error 1",
        f"{_R}/Zend/zend_vm_opcodes.h:32:19: error: operator ‘==’ has no "
        "left operand")
    assert _tree_failure_blames_file(out, _MERGED) is False


def test_r102b_positive_blame_reads_true_in_every_path_form():
    from capybase.orchestrator import _tree_failure_blames_file
    p = "src/parser/peg/transformer/transform_drop.cpp"
    for out in (
        _build(f"{_R}/{p}:237:84: error: no matching function"),
        _build(f"{p}:237:84: error: no matching function"),      # relative
        _build(f"{_R}/src/planner/other.cpp:9:1: error: sibling first",
               f"{_R}/{p}:237:84: error: the real one"),         # after a sibling
    ):
        assert _tree_failure_blames_file(out, p) is True, out


def test_r102b_a_same_stem_sibling_is_not_the_merged_file():
    """Basename-aware: a .cpp sharing the merged HEADER's stem is a
    sibling (the stem-only comparison would convict it)."""
    from capybase.orchestrator import _tree_failure_blames_file
    out = _build(f"{_R}/src/function_expression.cpp:9:1: error: x")
    assert _tree_failure_blames_file(out, "src/function_expression.h") is False
    assert _tree_failure_blames_file(out, "src/function_expression.cpp") is True


def test_r102b_a_warning_naming_the_merged_file_is_not_blame():
    """A warning does not fail a build. A -Werror promotion does."""
    from capybase.orchestrator import _tree_failure_blames_file
    p = "src/a.cpp"
    assert _tree_failure_blames_file(_build(
        f"{p}:3:1: warning: unused variable ‘x’ [-Wunused-variable]",
        "src/sib.c:9:1: error: boom"), p) is False
    assert _tree_failure_blames_file(_build(
        f"{p}:3:1: error: implicit declaration of function ‘foo’ "
        "[-Wimplicit-function-declaration]"), p) is True


def test_r102b_the_flip_declines_when_the_failure_does_not_name_the_file():
    """THE 0224 PIN: recorded bytes + no positive blame -> the flip
    declines, the choice stands, the decline is journaled."""
    sides = {"current": "int upstream(void) { return 40; }\n",
             "replayed": "int old(void) { return 2; }\n"}
    events: list = []
    out = _churn_evidence_flip(
        _orch_blame(events, {"/p": sides["current"]}, {"/p": False}),
        "/p", "current", sides["current"], sides,
        {"current": True, "replayed": True})
    assert out is None
    assert [e[0] for e in events] == ["churn_fallback_evidence_flip_declined"]
    assert events[0][1]["reason"] == "tree_failure_does_not_name_merged_file"


def test_r102b_the_flip_still_fires_on_positive_blame():
    """The duckdb-0020 control: the failure DID name the merged file —
    the bytes are convicted, the flip takes the other side."""
    sides = _sides()
    events: list = []
    out = _churn_evidence_flip(
        _orch_blame(events, {"/p": sides["replayed"]}, {"/p": True}),
        "/p", "replayed", sides["replayed"], sides,
        {"current": True, "replayed": True})
    assert out == "current"
    assert [e[0] for e in events] == ["churn_fallback_evidence_flip"]


def test_r102b_a_missing_blame_record_keeps_todays_behavior():
    """Fail-open on absence: hand-set records, the f1 landing, and any
    session without the blame record behave exactly as before."""
    sides = _sides()
    events: list = []
    assert _churn_evidence_flip(
        _orch_blame(events, {"/p": sides["replayed"]}, None),
        "/p", "replayed", sides["replayed"], sides,
        {"current": True, "replayed": True}) == "current"


def test_r102b_the_rescue_keeps_the_nearest_side_on_a_sibling_failure():
    """End-to-end through the rescue (the 0224 landing site): the
    nearest side is chosen and the flip must NOT move it."""
    sides = _sides()
    events: list = []
    from capybase.orchestrator import Orchestrator
    orch = Orchestrator.__new__(Orchestrator)
    orch.config = NS(features=NS(churn_evidence_flip=True,
                                 side_collapse_merge_route=False))
    orch.journal = NS(emit=lambda name, payload, **kw: events.append(
        (name, payload)))
    orch.step = 1
    orch.git = NS(repo="stub-repo")
    orch.verification = NS(verify_file=lambda *a, **k: NS(
        passed=True, hard_failures=[], resolved_text=None))
    orch._write_worktree_only = lambda *a, **k: None
    orch._failed_tree_buffers = {"p.cpp": sides["replayed"]}
    orch._failed_tree_blame = {"p.cpp": False}        # a sibling failed
    import capybase.orchestrator as orch_mod
    from capybase.conflict_model import ConflictUnit
    unit = ConflictUnit(
        session_id="s", step_index=1, path="p.cpp", language="cpp",
        unit_id="p.cpp:1:0", unit_kind="whole_file",
        base=__import__("capybase.conflict_model", fromlist=["x"]).ConflictSide(label="BASE", text="b"),
        current=__import__("capybase.conflict_model", fromlist=["x"]).ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=sides["current"]),
        replayed=__import__("capybase.conflict_model", fromlist=["x"]).ConflictSide(label="REPLAYED_COMMIT_SIDE", text=sides["replayed"]),
        original_worktree_text="b", marker_span=None)
    import capybase.takeover as takeover_mod
    orig_true = orch_mod._true_stage_sides
    orig_res = orch_mod._takeover_resurrection_blocks
    orig_land = takeover_mod._takeover_resurrection_blocks   # the landing's binding
    orch_mod._true_stage_sides = lambda git, path: (sides, "base")
    orch_mod._takeover_resurrection_blocks = lambda *a, **k: None
    takeover_mod._takeover_resurrection_blocks = lambda *a, **k: None
    try:
        out = orch._try_side_takeover_rescue(
            "p.cpp", "cpp", sides["replayed"], [unit], sides["replayed"])
    finally:
        orch_mod._true_stage_sides, orch_mod._takeover_resurrection_blocks = (
            orig_true, orig_res)
        takeover_mod._takeover_resurrection_blocks = orig_land
    # the drifted buffer IS replayed -> nearest side = replayed; the record
    # says replayed failed a (sibling) tree build -> OLD code flipped to
    # current; the guard keeps replayed.
    landed = [p for n, p in events if n == "side_takeover_rescue"]
    assert landed and landed[0]["side"] == "replayed", events
    assert any(n == "churn_fallback_evidence_flip_declined" for n, _ in events)
    assert not any(n == "churn_fallback_evidence_flip" for n, _ in events)


def test_r102b_a_session_tree_failure_leaves_the_blame_record(
        tmp_path):
    """The write seat, driven on a real session: a tree build that
    died in a SIBLING file leaves the buffer record AND the blame
    record ({path: False}), and the flip the records feed declines.
    A blame write with no initializer behind it cannot leave a record
    in a session at all: its first store raises into the seat's
    silent except, the attribute never exists, and the guard reads
    its default for the whole session."""
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    import subprocess as _sp
    _sp.run(["git", "init", "-q", str(tmp_path)], check=True)
    orch = Orchestrator(Config(), repo=str(tmp_path),
                        out=lambda *_a, **_k: None)
    events: list = []
    orch.journal = NS(emit=lambda name, payload, **kw:
                      events.append((name, payload)))
    buf = "int probe_used(void) {\n    return 0;\n}\n"
    # a real build output that names only a SIBLING of the merged file
    out = ("cc -c companion.c\n"
           "companion.c:3:9: error: 'sibling_only' undeclared\n")
    orch._record_failed_tree_build("include/probe.h", buf, False, out)
    assert orch._failed_tree_buffers["include/probe.h"] == buf
    assert orch._failed_tree_blame == {"include/probe.h": False}
    # the records the write left arm the flip's decline
    sides = {"current": "int other_used(void) { return 1; }\n",
             "replayed": buf}
    compiling = {"current": True, "replayed": True}
    assert _churn_evidence_flip(
        orch, "include/probe.h", "replayed", buf, sides,
        compiling) is None
    assert any(n == "churn_fallback_evidence_flip_declined"
               for n, _ in events)
    assert not any(n == "churn_fallback_evidence_flip"
                   for n, _ in events)
