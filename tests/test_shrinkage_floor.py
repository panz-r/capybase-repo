"""S28-148 — shrinkage-aware wholesale-winner floor (duckdb-0133 class).

The mass-DELETION rewrite sat in the floor's blind spot: duckdb-0133's
churn_ratio was 0.8944 — the wholesale band's 0.90 gate missed by 0.6pp
— so no file-scope mechanism ever evaluated "the target state is ~12x
smaller" and the case escalated at sim 0.08. The shrinkage arm identifies
the winner by DELETION (winner_lines <= 0.70 * base + churn dominance +
the same coverage bar) and — because numbers alone are not safe in the
mid-band — fires ONLY on a measured degenerate output (buffer present,
winner preservation < 0.5). These tests pin the gate matrix on a stub
orchestrator with a proportionally scaled 0133 fixture.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.orchestrator import Orchestrator


class _RecJournal:
    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def emit(self, event, payload, **_kw):
        self.events.append((event, payload))


class _FakeGit:
    repo = "/tmp/fake-repo"

    def __init__(self, stages):
        self._stages = stages

    def read_stage_blob(self, path, stage):
        return self._stages[stage].encode()


def _mk_unit(base):
    return ConflictUnit(
        session_id="s", step_index=1, path="f.c", language="c",
        unit_id="f.c:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=base),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=base),
        original_worktree_text=base, marker_span=(0, 1),
    )


_BASE = "\n".join(f"int fn{i}(void) {{ return {i}; }}" for i in range(60))
# current ≈ base (8 edited lines) — the upstream kept the big file
_CUR = "\n".join(
    (f"int fn{i}(void) {{ return {i} + 1; }}" if i < 8
     else f"int fn{i}(void) {{ return {i}; }}")
    for i in range(60))
# replayed = the PEG-rewrite: deleted ~90% of the base, kept a small core
_REP = "\n".join(f"int fn{i}(void) {{ return {i}; }}" for i in range(6))


def _orch():
    orch = object.__new__(Orchestrator)
    orch.journal = _RecJournal()
    orch.step = 1
    orch.git = _FakeGit({1: _BASE, 2: _CUR, 3: _REP})
    orch.config = SimpleNamespace(
        future=SimpleNamespace(enable_wholesale_winner_floor=True))
    return orch


def test_shrinkage_arm_fires_on_measured_degenerate_output():
    from capybase.merge_intent import full_file_context
    ctx = full_file_context(_BASE, _CUR, _REP)
    assert ctx["churn_ratio"] < 0.90          # the wholesale band MISSES
    assert ctx["replayed_churn"] / max(ctx["base_lines"], 1) >= 0.30
    orch = _orch()
    out = orch._wholesale_winner_floor(
        "f.c", None, [_mk_unit(_BASE)], buffer=_CUR)
    assert out is not None
    unit, cand = out[0]
    assert cand.resolved_text == _REP         # the deletion-rewrite wins
    ev = [p for e, p in orch.journal.events if e == "wholesale_winner_floor"]
    assert ev and ev[0]["trigger"] == "shrinkage"
    assert ev[0]["winner"] == "replayed"


def test_shrinkage_arm_declines_without_a_buffer():
    """Numbers alone are not safe in the mid-band — the arm requires the
    measured degenerate output. buffer=None (the escalation-site shape)
    keeps the pre-S28-148 behavior."""
    orch = _orch()
    out = orch._wholesale_winner_floor(
        "f.c", None, [_mk_unit(_BASE)], buffer=None)
    assert out is None


def test_shrinkage_arm_declines_when_output_weaves_the_winner():
    """A woven merge preserves the winner's churn — never floored."""
    orch = _orch()
    out = orch._wholesale_winner_floor(
        "f.c", None, [_mk_unit(_BASE)], buffer=_REP)
    assert out is None


def test_symmetric_midband_never_floors():
    """Both sides changed comparably (no dominance) → not shrinkage, and
    a degenerate-looking buffer cannot summon the floor either."""
    cur = "\n".join(
        (f"int fn{i}(void) {{ return {i} + 1; }}" if i < 30
         else f"int fn{i}(void) {{ return {i}; }}")
        for i in range(60))
    rep = "\n".join(
        (f"int fn{i}(void) {{ return {i} + 2; }}" if i < 30
         else f"int fn{i}(void) {{ return {i}; }}")
        for i in range(60))
    orch = object.__new__(Orchestrator)
    orch.journal = _RecJournal()
    orch.step = 1
    orch.git = _FakeGit({1: _BASE, 2: cur, 3: rep})
    orch.config = SimpleNamespace(
        future=SimpleNamespace(enable_wholesale_winner_floor=True))
    out = orch._wholesale_winner_floor(
        "f.c", None, [_mk_unit(_BASE)], buffer="totally other text\n")
    assert out is None


def test_side_churn_multiset_fallback_on_huge_files():
    """S28-164: past the line threshold the churn uses the O(n) multiset
    diff — the histogram seam OOMs on the 123K-line php VM-executor
    files and killed the whole orchestrator mid-take."""
    from capybase.merge_intent import side_churn
    base = "\n".join(f"int fn{i}(void) {{ return {i}; }}" for i in range(40000))
    side = "\n".join(
        (f"int new{i}(void) {{ return {i}; }}" if i < 100
         else f"int fn{i}(void) {{ return {i}; }}")
        for i in range(40000))
    n = side_churn(base, side)
    assert n == 200  # 100 removed + 100 added — the multiset answer
    # small files keep the histogram path: same substitution, same count
    small_b = "int a;\nint b;\nint c;\n"
    small_s = "int a;\nint B;\nint c;\n"
    assert side_churn(small_b, small_s) == 2


def test_side_preservation_declines_monster_files():
    """S28-164: difflib(autojunk=False) is quadratic — past the shared
    threshold preservation returns None (callers read n/a) instead of
    hanging on the 123K-line generated sides."""
    from capybase.merge_intent import side_preservation
    big = "\n".join(f"line {i}" for i in range(31000))
    assert side_preservation(big, big + "\nextra\n", big) is None
    small = "a\nb\nc\n"
    assert side_preservation(small, small, small) is None  # no changes
    assert side_preservation("a\nb\n", "a\nB\n", "a\nB\n") == 1.0


# ---------------------------------------------------------------------------
# S28-162: the relaxed floor band (flag-gated A/B)
# ---------------------------------------------------------------------------

def test_relaxed_band_fires_between_081_and_090():
    """With the flag ON, a ratio in [0.81, 0.90) + a measured degenerate
    buffer fires the floor (trigger 'relaxed'); the calibrated band's
    buffer-less eligibility does not extend to it."""
    # c=24 (12 edited lines, both directions), r=160 (full 60-line
    # rewrite + 100 additions) -> ratio (160-24)/160 = 0.85.
    base = "\n".join(f"int fn{i}(void) {{ return {i}; }}" for i in range(60))
    cur = "\n".join(
        (f"int fn{i}(void) {{ return {i} + 1; }}" if i < 12
         else f"int fn{i}(void) {{ return {i}; }}")
        for i in range(60))
    rep = "\n".join(f"int rep{i}(void) {{ return {i}; }}" for i in range(100))
    from capybase.merge_intent import full_file_context
    ctx = full_file_context(base, cur, rep)
    assert 0.81 <= ctx["churn_ratio"] < 0.90, ctx["churn_ratio"]
    orch = _orch()
    orch.git = _FakeGit({1: base, 2: cur, 3: rep})  # local fixture stages
    assert orch._wholesale_winner_floor(
        "f.c", None, [_mk_unit(base)], buffer=cur) is None
    orch.config.future.enable_floor_relaxed_band = True
    out = orch._wholesale_winner_floor(
        "f.c", None, [_mk_unit(base)], buffer=cur)
    assert out is not None
    ev = [p for e, p in orch.journal.events if e == "wholesale_winner_floor"]
    assert ev[-1]["trigger"] == "relaxed"


def test_relaxed_band_requires_a_buffer():
    """The widened bar never inherits the calibrated band's buffer-less
    eligibility: flag on, buffer None -> decline."""
    base = "\n".join(f"int fn{i}(void) {{ return {i}; }}" for i in range(60))
    cur = "\n".join(
        (f"int fn{i}(void) {{ return {i} + 1; }}" if i < 12
         else f"int fn{i}(void) {{ return {i}; }}")
        for i in range(60))
    rep = "\n".join(f"int rep{i}(void) {{ return {i}; }}" for i in range(100))
    orch = _orch()
    orch.git = _FakeGit({1: base, 2: cur, 3: rep})  # local fixture stages
    orch.config.future.enable_floor_relaxed_band = True
    assert orch._wholesale_winner_floor(
        "f.c", None, [_mk_unit(base)], buffer=None) is None


def test_rr54_01_none_buffer_floor_is_escalation_guarded():
    """RR54-01 (CRITICAL): the Phase-1 `_wholesale_winner_floor(...,
    buffer=None)` call ran UNCONDITIONALLY after the terminal-arms/beam
    rescues — a successful surgical rescue (escalated_units == []) was
    silently OVERWRITTEN by the single-side wholesale takeover, because
    buffer=None bypasses the floor's own side-preservation gate (the
    gate the woven-buffer path respects — pinned below). The call is
    guarded with `if escalated_units:` now (matching
    _defer_escalated_units_to_ladder); this STRUCTURAL pin holds the
    guard: the None-buffer call (the only one — the Phase-2 and
    staging-tail sites pass the composed buffer, RR29-60's law) must
    sit under an escalation guard."""
    import ast
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent
           / "src" / "capybase" / "orchestrator.py").read_text()
    tree = ast.parse(src)
    parents: dict[int, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[id(child)] = node
    none_buffer_calls = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "_wholesale_winner_floor"
                and any(kw.arg == "buffer"
                        and isinstance(kw.value, ast.Constant)
                        and kw.value.value is None
                        for kw in node.keywords)):
            none_buffer_calls.append(node)
    assert none_buffer_calls, "the Phase-1 buffer=None call must exist"
    for call in none_buffer_calls:
        # walk to the NEAREST enclosing If testing the bare name
        # `escalated_units` — and that guard must be the floor's OWN:
        # it must NOT contain the terminal arms (the pre-RR54-01 shape
        # had the floor inside the ARMS' outer escalation block, where
        # a successful rescue had already cleared escalated_units and
        # the unguarded inline call still fired)
        guard = None
        cur = parents.get(id(call))
        while cur is not None:
            if isinstance(cur, ast.If) and isinstance(cur.test, ast.Name) \
                    and cur.test.id == "escalated_units":
                guard = cur
                break
            cur = parents.get(id(cur))
        assert guard is not None, (
            "a buffer=None floor call must sit under "
            "`if escalated_units:` (RR54-01)")
        arm_calls = [
            n for n in ast.walk(guard)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr in ("_terminal_path_arms",
                                "_terminal_beam_rescue")]
        assert not arm_calls, (
            "the buffer=None floor call must sit in its OWN escalation "
            "guard, not the terminal-arms block (RR54-01: there the "
            "arms' success clears escalated_units and the unguarded "
            "inline call overwrites the surgical rescue)")


def test_rr54_01_floor_none_buffer_takes_over_woven_stays():
    """RR54-01's probe pair, pinned: on a wholesale_calibrated shape
    (churn >= 0.90, dominant churn >= 0.30 * base) the floor RESPECTS a
    woven both-sides buffer (None — the side-preservation gate) but
    TAKES OVER on buffer=None — the two facts that made the unguarded
    Phase-1 call a silent overwrite of successful surgical rescues."""
    from capybase.conflict_model import ConflictUnit, ConflictSide

    def _side(t):
        return ConflictSide(label="BASE", text=t)

    base = "".join(f"line{i}\n" for i in range(20))
    cur = "new_content\n" * 14 + "line18\nline19\n"
    u = ConflictUnit(
        session_id="s", step_index=0, path="foo.py", unit_id="u1",
        language="python", base=_side(base), current=_side(cur),
        replayed=_side(base), original_worktree_text=base)
    orch = _mk_ns_orch()
    woven = cur + "\n# woven merge preserving both sides\n"
    assert orch._wholesale_winner_floor(
        "foo.py", "python", [u], buffer=woven) is None
    assert orch._wholesale_winner_floor(
        "foo.py", "python", [u], buffer=None) is not None


def _mk_ns_orch():
    """A minimal bare-instance orchestrator for the floor probes (the
    config flag on, a recording journal, no run state) — a FULL
    Config (the SimpleNamespace idiom above lacks fields the floor
    reads on the python-shaped probes)."""
    from capybase.config import Config
    cfg = Config()
    cfg.future.enable_wholesale_winner_floor = True
    orch = object.__new__(Orchestrator)
    orch.journal = _RecJournal()
    orch.step = 1
    # no git: the floor's whole-file context reads the UNIT sides (the
    # _FakeGit shrinkage texts would shadow the python-shaped probe)
    orch.config = cfg
    return orch


def test_stage_unreadable_fallback_declines_multi_unit_files():
    """The stage-unreadable fallback substitutes units[0]'s REGION sides;
    on a multi-unit file those are one conflict's texts, and the floor
    would land a whole-file winner judged on one unit's arms — with
    buffer=None (the escalation-rescue shape) the preservation guard is
    skipped too. More than one unit -> decline; the single-unit wiring
    shape keeps its fallback."""
    orch = object.__new__(Orchestrator)
    orch.journal = _RecJournal()
    orch.step = 1
    orch.git = _FakeGit({})          # stages unreadable -> the fallback
    orch.config = SimpleNamespace(
        future=SimpleNamespace(enable_wholesale_winner_floor=True))
    # units[0]'s region sides carry the calibrated wholesale shape
    # (churn ratio ~0.97, dominant churn 66 >= 0.30 * 60): the gates
    # trip on ONE conflict's texts.
    u1 = _mk_unit(_BASE)
    u1.current = ConflictSide(
        label="CURRENT_UPSTREAM_SIDE",
        text="\n".join(
            (f"int fn0(void) {{ return 0 + 1; }}" if i == 0
             else f"int fn{i}(void) {{ return {i}; }}")
            for i in range(60)))
    u1.replayed = ConflictSide(
        label="REPLAYED_COMMIT_SIDE", text=_REP)
    u2 = _mk_unit(_BASE)
    assert orch._wholesale_winner_floor(
        "f.c", None, [u1, u2], buffer=None) is None
    # the single-unit fallback (the wiring-test shape) still lands
    out = orch._wholesale_winner_floor("f.c", None, [u1], buffer=None)
    assert out is not None and out[0][1].model_name == "wholesale_winner_floor"
