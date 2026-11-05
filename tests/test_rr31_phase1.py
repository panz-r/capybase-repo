"""REVIEW-REPORT-19 Round 31 — Phase 1 pins (the deterministic-seat
silent-decision family): RR31-01 (raw-table disjointness recheck),
RR31-02 (content-verified tail coverage), RR31-04 (both-sides-deletion
corroboration), RR31-07 (first-occurrence reorder alignment), RR31-18
(zero-budget escape proof-class gate), RR31-23 (action-failed
latch-first clone), RR31-24 (portfolio pre-probe restore)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent


def _unit(base, cur, rep):
    from capybase.conflict_model import ConflictSide, ConflictUnit
    return ConflictUnit(
        session_id="s", step_index=1, path="m.py", language="python",
        unit_id="m.py:1:0",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=base)


# ---------------------------------------------------------------- 01

def test_rr31_01_raw_splice_collision_declines():
    """RR31-01 (fails pre-fix): the normalized gates fold _TOKEN_EQUIV
    pairs (NULL→nullptr) into no-change, so a side's lint edit is
    diff-INVISIBLE to the disjointness classification while the RAW
    splice still consumes it — at a collision anchor the walk emitted
    both sides' replacements by sort order: the replayed DELETION
    silently overrode current's lint rewrite (valid-but-wrong), and a
    both-write collision spliced garbage ('nullptr0'). The raw table
    now re-runs the same three gates; a raw collision declines."""
    from capybase.structural_resolver import _try_token_disjoint
    base = "int x = NULL ;\nint y = 1 ;\n"
    cur = "int x = nullptr ;\nint y = 2 ;\n"
    # victim: replayed deletes the same token the lint rewrote
    assert _try_token_disjoint(base, cur, "int x = ;\nint y = 1 ;\n") is None
    # both-write variant: replayed rewrites the same token — garbage
    assert _try_token_disjoint(base, cur, "int x = 0 ;\nint y = 1 ;\n") is None
    # control (green both sides): genuinely disjoint edits still merge
    assert _try_token_disjoint(
        "int a = 1 ;\nint b = 2 ;\n", "int a = 9 ;\nint b = 2 ;\n",
        "int a = 1 ;\nint b = 9 ;\n") == "int a = 9 ;\nint b = 9 ;\n"
    # control (green both sides): a lint-only side keeps its existing
    # decline at the no-op gate (cur_ops empty after the fold)
    assert _try_token_disjoint(
        "int x = NULL ;\n", "int x = nullptr ;\n",
        "int x = 0 ;\n") is None


# ---------------------------------------------------------------- 02

def test_rr31_02_tail_carve_out_demands_content_verification():
    """RR31-02 (fails pre-fix): the tail carve-out tested only
    r_end == span_end and offset >= len(emitted) — any interior
    shrinkage lowers len(emitted) and passes the offset test while
    the deleted base lines SURVIVE shifted inside the emitted block:
    the replayed tail deletion silently vanishes from the merge. The
    shrinkage branch now demands the emitted block EQUAL the
    unchanged base prefix."""
    from capybase.structural_resolver import _region_covered
    base = [f"b{i}" for i in range(10)]
    # victim: interior shrinkage (b3,b4 deleted by the spanning side),
    # b8,b9 survive shifted; replayed tail-deletes [8,10)
    assert _region_covered(
        ["b0", "b1", "b2", "b5", "b6", "b7", "b8", "b9"],
        0, 10, 8, 10, [], base) is False
    # control (green both sides): a verified tail deletion — the
    # emitted block IS the unchanged base prefix — stays covered
    assert _region_covered(
        ["b0", "b1", "b2", "b3", "b4", "b5", "b6", "b7"],
        0, 10, 8, 10, [], base) is True


def test_rr31_02_walk_overlapping_tail_deletion_under_shrinkage_declines():
    """RR31-02 walk leg (fails pre-fix): current rewrites the span
    shrunk while replayed deletes the span's tail — the carve-out
    called the deletion covered and the zealous walk shipped
    'X\\nY\\nl4' (the replayed deletion subsumed by an UNVERIFIED
    rewrite); the content law declines so the conflict escalates."""
    from capybase.structural_resolver import _try_zealous_merge
    assert _try_zealous_merge(
        "l0\nl1\nl2\nl3\nl4\n", "X\nY\nl4\n", "l0\nl1\nl4\n") is None
    # control (green both sides): disjoint one-sided edits still merge
    assert _try_zealous_merge(
        "A\nB\nC\nD\nE\n", "A\nX\nC\nD\nE\n",
        "A\nB\nC\nY\nE\n") == "A\nX\nC\nY\nE\n"


# ---------------------------------------------------------------- 04

_04_BASE = ("class Svc:\n"
            "    def load(self):\n        return 1\n\n"
            "    def save(self):\n        return 2\n\n"
            "    def audit(self):\n        return 3\n")


def test_rr31_04_uncorroborated_both_sides_deletion_keeps(monkeypatch):
    """RR31-04 (fails pre-fix): deletion was computed as ABSENCE from
    the tree-sitter enumerations — a recovery quirk recurring on both
    sides (the same broken shape) drops a LIVE entity from both maps,
    reads as deleted_by_both, and the walk's continue silently omits
    it from the shipped merge. The deletion is now corroborated
    against the raw side texts: the entity's header still present →
    parse gap → the conservative KEEP (fail-visible dead code)."""
    from capybase.adapters import structural
    from capybase.structural_resolver import _try_entity_disjoint
    cur = _04_BASE.replace("    def save(self):\n        return 2\n",
                           "    def save(self):\n        return 22\n")
    rep = _04_BASE.replace("    def load(self):\n        return 1\n",
                           "    def load(self):\n        return 11\n")
    real = structural.enumerate_entities

    def quirk(text, lang, **kw):
        ents = real(text, lang, **kw)
        if ents is None:
            return None
        if "return 22" in text or "return 11" in text:  # the two sides
            return [e for e in ents if "audit" not in e.identity] or ents
        return ents

    monkeypatch.setattr(structural, "enumerate_entities", quirk)
    out = _try_entity_disjoint(_unit(_04_BASE, cur, rep))
    assert out is not None and "def audit" in out, out


def test_rr31_04_true_both_sides_deletion_still_dropped():
    """RR31-04 control (green both sides): a deletion CORROBORATED by
    the raw texts (the header gone from both sides) stays an honored
    agreed deletion — the RR29-42 law unchanged."""
    from capybase.structural_resolver import _try_entity_disjoint
    cur = _04_BASE.replace(
        "    def audit(self):\n        return 3\n",
        "    def debug_a(self):\n        return 9\n")
    rep = _04_BASE.replace(
        "    def audit(self):\n        return 3\n",
        "    def debug_b(self):\n        return 8\n")
    out = _try_entity_disjoint(_unit(_04_BASE, cur, rep))
    assert out is not None and "def audit" not in out, out


# ---------------------------------------------------------------- 07

def test_rr31_07_duplicate_front_cannot_hide_the_swap():
    """RR31-07 (fails pre-fix): the reorder leg's consuming-iterator
    subsequence accepted ANY order-preserving embedding — a
    current-side duplicate in front of a swap supplied a second
    occurrence to embed through (cur [B,A,B] vs rep [A,B] passed
    while the mirror [B,A,A] declined). First-occurrence alignment:
    the victim now counts drift bytes like its mirror."""
    from capybase.oversized import one_sided_replayed_bytes
    a = "def alpha():\n    return 1\n"
    b = "def beta():\n    return 2\n"
    # victim: duplicate B in FRONT of the swap — was zero (vanish)
    assert one_sided_replayed_bytes(b + a + b, a + b, "python") > 0
    # control (green both sides): the mirror shape keeps declining
    assert one_sided_replayed_bytes(b + a + a, a + b, "python") > 0
    # control (green both sides): legitimate current-side insertions
    # around an agreed order stay zero
    x = "def xtra():\n    return 9\n"
    y = "def ytra():\n    return 8\n"
    assert one_sided_replayed_bytes(x + a + y + b, a + b, "python") == 0
    assert one_sided_replayed_bytes(a + b, a + b, "python") == 0


# ---------------------------------------------------------------- 18

def test_rr31_18_escape_gate_order_and_composition():
    """RR31-18 wiring (fails pre-fix): the zero-budget escape consults
    the RR30-09 proof-class gate and journals the decline BEFORE the
    accept condition — advisory NAMES alone let a one-side
    DELETE_MODIFY/STRUCTURAL_CODE copy accept at attempt 0, before
    the hardened convergence hatch (which needs >=2 cycles) is ever
    reached."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    esc = src.index("Zero-budget escape: when the unit-count cap")
    gate = src.index(
        "_hatch_blocks_unsafe_exclusive(validation.warnings)", esc)
    decline = src.index('"zero_budget_escape_declined"', esc)
    accept = src.index("not self._strictness_blocks_pre_llm(", esc)
    assert esc < gate < decline < accept


def test_rr31_18_delete_modify_rides_an_advisory_name_yet_blocks():
    """RR31-18 composition (green both sides): the unsafe proof
    classes ride ADVISORY validator names — the old escape's only
    test (``not _zb_non_advisory``) accepted them at attempt 0; the
    class gate is the seat's second, decisive read."""
    from capybase.orchestrator import (
        _ZB_ADVISORY, _hatch_blocks_unsafe_exclusive)
    from capybase.verification import VerificationWarning
    assert "preservation_heuristic" in _ZB_ADVISORY
    w = VerificationWarning(
        validator="preservation_heuristic", message="one-side copy",
        detail={"exclusive_proof_class": "DELETE_MODIFY"})
    assert _hatch_blocks_unsafe_exclusive([w]) is True


# ---------------------------------------------------------------- 23

class _23Journal:
    def __init__(self):
        self.events = []

    def emit(self, *a, **kw):
        raise OSError(28, "No space left on device")


def _23_orch(tmp_path):
    from tests.test_scaffold_floor_m12 import _orch
    orch = _orch(tmp_path, "rr31-23")
    fake = SimpleNamespace(
        succeeded=True, buffer="int main(){return 0;}\n",
        final_plan=SimpleNamespace(actions=[
            SimpleNamespace(operation="rewrite",
                            text="invariant", lineage_id="L1")]))
    orch._run_comment_pass = lambda *a, **k: fake
    orch._run_jury = lambda *a, **k: ["enforce-outcome"]
    orch.config.future.jury_mode = "enforce"
    return orch


def test_rr31_23_action_failed_latches_through_a_broken_sink(tmp_path):
    """RR31-23 (fails pre-fix): the enforcement-ACTION handler opened
    with an unguarded journal.emit — when the action raise came with a
    broken sink, the handler's own emit raised identically and the
    chained escape skipped the latch and the return (the RR30-40
    shape, one handler down). Latch and clear FIRST, emit guarded."""
    orch = _23_orch(tmp_path)

    def _boom(*a, **k):
        raise RuntimeError("apply fault")
    orch._apply_jury_enforcement = _boom
    orch.journal.emit = _23Journal().emit  # the sink is broken TOO
    from capybase.jury_enforce import HumanReviewOutcome
    orch._pending_jury_degraded = [HumanReviewOutcome(
        route="human_review", claim_id="c1", lineage_id="L1",
        effective_verdict="unknown", reason="pre-fault degrade")]
    res = orch._reconcile_comments(
        "m.py", "buf", [], "<<<<<<<\na\n=======\nb\n>>>>>>>\n", [],
        "python")
    assert res is None                          # None returned, no raise
    assert "m.py" in orch._jury_blocked_paths   # the latch stood
    assert getattr(orch, "_pending_jury_degraded", []) == []


def test_rr31_23_action_failed_with_healthy_sink_journals(tmp_path):
    """RR31-23 control (green both sides): a healthy sink still gets
    the fail-closed trio — latched, journaled, None returned."""
    orch = _23_orch(tmp_path)
    events = []
    orch.journal.emit = lambda name, payload, **kw: events.append(name)

    def _boom(*a, **k):
        raise RuntimeError("apply fault")
    orch._apply_jury_enforcement = _boom
    res = orch._reconcile_comments(
        "m.py", "buf", [], "<<<<<<<\na\n=======\nb\n>>>>>>>\n", [],
        "python")
    assert res is None
    assert "m.py" in orch._jury_blocked_paths
    assert "jury_enforce_action_failed" in events


# ---------------------------------------------------------------- 24

_LOCK = "".join(f"pkg {i} 1.0\n" for i in range(6))
_CUR_LOCK = _LOCK.replace("pkg 3 1.0\n", "pkg 3 2.0\n")
_REP_LOCK = _LOCK.replace("pkg 5 1.0\n", "pkg 5 3.0\n")


def _24_units():
    from capybase.conflict_model import ConflictSide, ConflictUnit
    return [ConflictUnit(
        session_id="s", step_index=1, path="Cargo.lock", language="toml",
        unit_id="Cargo.lock:0:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=_LOCK),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=_CUR_LOCK),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=_REP_LOCK),
        original_worktree_text=_CUR_LOCK, marker_span=(0, 1))]


class _24Git:
    repo = "/tmp/rr31-24-no-repo"

    def read_stage_blob(self, path, stage):
        return {1: _LOCK, 2: _CUR_LOCK, 3: _REP_LOCK}[stage].encode()


class _RaiseOnNth:
    """verify_file passes until the nth call, then raises (the probe
    explode the restore contract must survive)."""

    def __init__(self, n):
        self.n = n
        self.calls = 0

    def verify_file(self, path, language, original, units, **kw):
        self.calls += 1
        if self.calls >= self.n:
            raise RuntimeError("verify exploded")
        return SimpleNamespace(passed=True, hard_failures=[],
                               resolved_text=None)


def _24_orch(ver):
    from capybase.orchestrator import Orchestrator
    orch = object.__new__(Orchestrator)
    orch.resolution_engine = None
    orch.journal = SimpleNamespace(
        emit=lambda *a, **k: None, store_prompt=lambda *a, **k: None)
    orch.step = 1
    orch.git = _24Git()
    orch.verification = ver
    orch.config = SimpleNamespace(
        future=SimpleNamespace(
            enable_true_side_asymmetry_takeover=True,
            enable_midband_subsumption_takeover=True,
            enable_lockfile_takeover=True))
    writes = []
    orch._write_worktree_only = (
        lambda path, text, *, accepted=None: writes.append(text))
    orch._writes = writes
    return orch


def test_rr31_24_verify_explosion_restores_pre_probe_content():
    """RR31-24 (fails pre-fix): the portfolio's probe loop wrote each
    side to disk before verifying — a verify_file raise escaped to the
    caller's belt with the LAST PROBED SIDE on disk (staged by the
    end-of-step flow). The pre-probe content is restored before the
    raise propagates; this leg pins the FALLBACK source (repo file
    unreadable → the per-unit buffer)."""
    import pytest
    orch = _24_orch(_RaiseOnNth(1))  # repo path never exists on disk
    with pytest.raises(RuntimeError):
        orch._try_true_side_portfolio(
            "Cargo.lock", "toml", _CUR_LOCK, _24_units(),
            per_unit_buffer=_LOCK, phase1_fast_path=True)
    # the restore ran: the pre-probe buffer is the LAST write
    assert orch._writes[-1] == _LOCK, orch._writes


def test_rr31_24_first_probe_explosion_also_restores():
    """RR31-24 leg 2: the raise on the FIRST probe restores too, and
    the restore source is the REPO FILE read once before the loop
    (production's primary path — the buffer fallback is the
    missing-file edge pinned in leg 1)."""
    import pytest
    orch = _24_orch(_RaiseOnNth(1))
    repo = Path(orch.git.repo)  # /tmp/rr31-24-no-repo (never created)
    # point the fake git at a real dir holding the pre-probe file
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        orch.git.repo = td
        (Path(td) / "Cargo.lock").write_text(_REP_LOCK)  # drifted disk
        with pytest.raises(RuntimeError):
            orch._try_true_side_portfolio(
                "Cargo.lock", "toml", _CUR_LOCK, _24_units(),
                per_unit_buffer=_LOCK, phase1_fast_path=True)
        assert orch._writes[-1] == _REP_LOCK, orch._writes
