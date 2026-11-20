"""TRIAL-R83's two commissioned refinements (php-0244's chain of
custody: a merge that BUILT — rescued 3× through the session's own
gate — was starved by the rescue repeat-cap on a flaky SIBLING
header's error and then replaced by the tier-1 churn-dominance
side-copy; the union bar honestly flagged the content-light result
at 48% while the oracle read 0.969).

1. THE BUILT-ONCE YIELD: tier-1 churn dominance's premise ("no
   compiling merge exists; the dominant side IS the merge") is
   refuted by session gate-pass cache entries — the takeover yields;
   the later stages or the honest escalation own the case.

2. THE SIBLING-ONLY EXEMPTION: when the failure that led to a
   rescue names NO error in the merge's own file (a flaky sibling
   header), the flap is environment, not content — the rescue
   neither counts toward the repeat cap nor is blocked by it
   (redis-0032's oscillation law is untouched for content-attributed
   flaps).

Pins behavioral, parent-RED (both guards absent).
"""
from __future__ import annotations

from types import SimpleNamespace as NS


def _dominance_ctx(**kw):
    """The php-0244 churn shape: current ≈ base + 20 churn lines,
    replayed 101 — tier-1 dominance fires on this without the guard."""
    from capybase.pipeline import RepairExhaustedContext
    base = "\n".join(f"line{i}" for i in range(200))
    cur = base + "\n" + "\n".join(f"c{i}" for i in range(10))
    rep = "\n".join(f"r{i}{l}" for i, l in enumerate(base.split("\n"))) \
        + "\n" + "\n".join(f"x{i}" for i in range(40))
    return RepairExhaustedContext(
        path="f.c", language="c", step_index=1,
        sides={"current": cur, "replayed": rep},
        base_text=base, **kw)


def test_tier1_yields_to_gate_pass_evidence():
    """THE LIVE SHAPE: the dominance takeover declines when the
    session's gate-pass cache holds entries (a merge built).
    Parent-RED: the takeover fired regardless."""
    from capybase.mechanisms import F1Tier1Takeover
    m = F1Tier1Takeover()
    out = m.engage(_dominance_ctx(gate_pass_evidence=2))
    assert out is None


def test_tier1_still_fires_without_evidence():
    """The no-evidence class keeps the takeover (the doctrine's
    lawful territory — nothing here ever compiled)."""
    from capybase.mechanisms import F1Tier1Takeover
    m = F1Tier1Takeover()
    out = m.engage(_dominance_ctx(gate_pass_evidence=0))
    assert out is not None and out.action == "takeover"


# ---------------------------------------------------------------- fix 2

class _Ver:
    def verify_file(self, *a, **kw):
        return NS(passed=True, hard_failures=[])


class _Jrn:
    def __init__(self):
        self.events = []

    def emit(self, et, payload, **kw):
        self.events.append((et, payload))


def _stub(cache, counts):
    return NS(
        _gate_pass_cache={"f.c": cache},
        _gate_pass_rescue_counts=counts,
        verification=_Ver(), journal=_Jrn(), step=1,
        git=NS(repo="/tmp/repo"),  # repo_root=str() in the lookup
        _gate_pass_cache_lookup=None,  # placeholder, unused on self
    )


def _units():
    from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
    return [ConflictUnit(
        session_id="p", step_index=1, path="f.c", language="c",
        unit_id="f.c:1:1",
        base=ConflictSide(label="BASE", text="b\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="c\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="r\n"),
        original_worktree_text="<<<<<<< A\nc\n=======\nr\n>>>>>>> B\n",
        marker_span=(0, 4))]


def _lookup(stub, **kw):
    from capybase.orchestrator import Orchestrator
    return Orchestrator._gate_pass_cache_lookup(
        stub, "f.c", "c", "orig", _units(), "failed-buf", **kw)


def test_the_cap_blocks_without_the_flag():
    """redis-0032's law untouched: counts at 3, sibling_only=False →
    the decline fires (journaled) and no rescue happens."""
    stub = _stub([("sha1", "good-buffer\n")], {("f.c", "sha1"): 3})
    out = _lookup(stub)
    assert out is None
    assert any(et == "gate_pass_cache_declined"
               and p.get("reason") == "rescue_repeat_cap"
               for et, p in stub.journal.events)


def test_the_sibling_exemption_rescues_past_the_cap():
    """THE LIVE SHAPE: same counts at 3 but sibling_only_failure=True
    → the rescue proceeds (the exemption journaled) and the count
    does NOT increment. Parent-RED: the flag didn't exist."""
    stub = _stub([("sha1", "good-buffer\n")], {("f.c", "sha1"): 3})
    out = _lookup(stub, sibling_only_failure=True)
    assert out is not None  # (accepted, buffer, validation)
    assert any(et == "gate_pass_cache_sibling_exempt"
               for et, p in stub.journal.events)
    assert stub._gate_pass_rescue_counts[("f.c", "sha1")] == 3  # uncounted


def test_content_rescues_still_count():
    """Without the flag, a successful rescue increments (the
    oscillation law's counter)."""
    stub = _stub([("sha1", "good-buffer\n")], {})
    out = _lookup(stub)
    assert out is not None
    assert stub._gate_pass_rescue_counts[("f.c", "sha1")] == 1
