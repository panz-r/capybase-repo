"""R31-F1 — ONE SPLICE OP-TABLE (RF-695), the both-sides-deleted
census (R31-OBS-2), and the depth-authority consolidation (RF-694).

The unified table: one raw diff per side + the has-real-edit fold
flag; classification and splice consume the SAME table (the old
seat classified the normalized diff and spliced the raw one — two
coordinate systems joined by an unchecked boundary). The declines
channel (the truncation_out out-param idiom) carries the
raw_splice_collision and both_sides_deleted events to the
orchestrator's structural seat."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

REPO = Path(__file__).resolve().parent.parent


class _J:
    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def emit(self, ev, payload, **kw):
        self.events.append((ev, payload))

    def store_prompt(self, *a, **k):
        pass


def _seat():
    from capybase.orchestrator import Orchestrator
    orch = object.__new__(Orchestrator)
    orch.journal = _J()
    orch.step = 1
    orch.git = None            # the whole_file_sides probe is advisory
    orch.resolution_engine = None
    orch._record_resolution_attempt = lambda *a, **k: None
    orch.config = NS(
        future=NS(), features=NS(structural_resolution=True),
        model=NS(model="m"), journal=NS(enabled=False))
    # a hard-failing verification rides the decline path through
    # the CEGIS feedback builder (validator/message/detail all read)
    _fail = NS(validator="ccs_syntax", message="x", detail={})
    orch.verification = NS(
        verify_file=lambda *a, **k: NS(
            passed=False, hard_failures=[_fail], resolved_text=None),
        verify=lambda *a, **k: NS(
            passed=False, hard_failures=[_fail],
            warnings=[], features={}))
    return orch


def _unit(base, cur, rep):
    from capybase.conflict_model import ConflictSide, ConflictUnit
    return ConflictUnit(
        session_id="s", step_index=1, path="m.py", language="python",
        unit_id="m.py:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=base, marker_span=(0, 1))


_SVC_BASE = ("class Svc:\n"
             "    def load(self):\n        return 1\n\n"
             "    def audit(self):\n        return 3\n")


def test_r31f1_raw_splice_collision_journals_at_the_seat():
    """R31-F1 wiring: the token-disjoint seat's raw collision — the
    class RR31-01 declined SILENTLY as a pure function — names itself
    at the structural seat, census-visible."""
    orch = _seat()
    out = orch._try_structural_resolve(_unit(
        "int x = NULL ;\nint y = 1 ;\n",
        "int x = nullptr ;\nint y = 2 ;\n",
        "int x = ;\nint y = 1 ;\n"))
    assert out is None                       # the decline stands
    colls = [p for e, p in orch.journal.events
             if e == "raw_splice_collision"]
    assert colls and colls[0]["rule"] == "token_disjoint"
    assert isinstance(colls[0]["anchor"], int)


def test_r31f1_both_sides_deleted_census_at_the_seat():
    """R31-OBS-2 wiring: a corroborated agreed deletion names the
    dropped IDENTITY at the structural seat — a deterministic merge
    that drops base entities is census-visible, never silent."""
    orch = _seat()
    orch._try_structural_resolve(_unit(
        _SVC_BASE,
        _SVC_BASE.replace("    def audit(self):\n        return 3\n",
                          "    def debug_a(self):\n        return 9\n"),
        _SVC_BASE.replace("    def audit(self):\n        return 3\n",
                          "    def debug_b(self):\n        return 8\n")))
    drops = [p for e, p in orch.journal.events
             if e == "both_sides_deleted"]
    assert drops and drops[0]["identity"] == ["method", "audit"]
    assert drops[0]["rule"] == "entity_disjoint"


def test_census_stays_silent_when_the_identifier_gate_declines():
    """The both-sides-deletion census is SUCCESS-ONLY: the channel
    promises what an ACCEPTED resolution performed. The entity walk
    emitted its census at the moment it returned a merge, but the
    dispatch's identifier gate can still drop that merge (here the
    composition orphans the deleted method's caller) — the journal
    then carried deletions no accepted resolution performed. The
    dispatch stages the census and promotes it only past the gate;
    the accepted rule is a LATER one and the channel stays silent
    about the declined entity merge."""
    from capybase.structural_resolver import resolve_structurally
    base = ("class Svc:\n"
            "    def load(self):\n        return audit(self)\n\n"
            "    def audit(self):\n        return 3\n")
    cur = base.replace(
        "    def audit(self):\n        return 3\n",
        "    def debug_a(self):\n        return 9\n")
    rep = base.replace(
        "    def audit(self):\n        return 3\n",
        "    def debug_b(self):\n        return 8\n")
    channel: list = []
    res = resolve_structurally(_unit(base, cur, rep), declines=channel)
    # the entity merge was gate-declined: the accepted rule is NOT
    # entity_disjoint (load still calls the deleted audit)
    assert not (res.resolved and res.rule == "entity_disjoint")
    assert not [p for e, p in channel
                if e == "both_sides_deleted"
                and p.get("rule") == "entity_disjoint"]


def test_r31f1_census_names_only_corroborated_drops(monkeypatch):
    """R31-OBS-2 discipline: the parse-gap shape (the entity present
    in both raw texts, absent from both enumerations) KEEPS the
    entity — the corroboration filter — and the census stays empty:
    only corroborated deletions may name themselves."""
    from capybase.adapters import structural
    from capybase.structural_resolver import resolve_structurally
    cur = _SVC_BASE.replace(
        "    def load(self):\n        return 1\n",
        "    def load(self):\n        return 11\n")
    rep = _SVC_BASE.replace(
        "    def audit(self):\n        return 3\n",
        "    def audit(self):\n        return 33\n")
    real = structural.enumerate_entities

    def quirk(text, lang, **kw):
        ents = real(text, lang, **kw)
        if ents is None:
            return None
        if "return 11" in text or "return 33" in text:
            return [e for e in ents if "load" not in e.identity] or ents
        return ents

    monkeypatch.setattr(structural, "enumerate_entities", quirk)
    declines: list = []
    res = resolve_structurally(_unit(_SVC_BASE, cur, rep),
                               declines=declines)
    assert res.resolved, res.rule
    assert "def load" in (res.text or "")      # the conservative keep
    assert declines == []                      # nothing corroborated


def test_r31f1_one_table_channel_contents_frozen():
    """R31-F1 behavior freeze at the rule: the four RR31-01 shapes
    keep their verdicts through the unified table, and the channel
    contents discriminate — collisions journal, merges and the
    lint-only decline do not."""
    from capybase.structural_resolver import _try_token_disjoint as f
    base = "int x = NULL ;\nint y = 1 ;\n"
    cur = "int x = nullptr ;\nint y = 2 ;\n"
    d1: list = []
    assert f(base, cur, "int x = ;\nint y = 1 ;\n", declines=d1) is None
    assert d1 == [("raw_splice_collision",
                   {"anchor": d1[0][1]["anchor"],
                    "rule": "token_disjoint"})]
    d2: list = []
    assert f(base, cur, "int x = 0 ;\nint y = 1 ;\n",
             declines=d2) is None
    assert d2 and d2[0][0] == "raw_splice_collision"
    d3: list = []
    assert f("int a = 1 ;\nint b = 2 ;\n", "int a = 9 ;\nint b = 2 ;\n",
             "int a = 1 ;\nint b = 9 ;\n",
             declines=d3) == "int a = 9 ;\nint b = 9 ;\n"
    assert d3 == []                           # a clean merge journals nothing
    d4: list = []
    assert f("int x = NULL ;\n", "int x = nullptr ;\n",
             "int x = 0 ;\n", declines=d4) is None
    assert d4 == []        # the lint-only decline is not a collision


def test_r31f1_hoist_series_derives_from_the_one_authority():
    """RF-694: the hoist guard's before-line series DERIVES from
    _brace_depths (the module's one depth producer) — the hand-rolled
    masked loop is gone, and the RR31-03 verdicts survive the
    consolidation."""
    src = (REPO / "src/capybase/verification.py").read_text()
    i = src.index("def hoist_local_declaration")
    seg = src[i:i + 3500]
    assert "_da = _brace_depths(lines)" in seg
    assert "[0] + _da[:-1]" in seg
    assert "_mlines = _mask_strings_and_comments(" not in seg
    from capybase.verification import hoist_local_declaration as hoist
    buf = ("void f(void) {\n    if (c) {\n        g(x);\n"
           "        char* s = \"{\";\n    }\n    h(x);\n"
           "    int x = 0;\n}\n")
    assert hoist(buf, "x", use_idx_hint=2) is None
