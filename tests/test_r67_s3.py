"""Pin for the exact-reuse near-miss reason text.

The guard above the seat refuses only a MISSING (None) resolution — an
empty resolved text is a legitimate deletion that replays (RR24-65's
law) — so the near-miss reason for a None resolution must name the
resolution missing, not "empty". Synthetic fixture code throughout.

A store row carrying a null resolved never reaches the finder through
the JSONL loader (the loader turns it into a named-skip row), so the
pin hands the finder a hand-built accepted record — the shape the
guard's own `is None` arm anticipates.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import (
    ConflictSide,
    ConflictUnit,
    HistoricalExample,
)
from capybase.exact_reuse import find_exact_reuse
from capybase.memory.shape import conflict_shape_hash
from capybase.memory.store import Experience


def _unit(base, current, replayed, *, language="python", path="cfg.py"):
    return ConflictUnit(
        session_id="s", step_index=0, path=path, language=language,
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=base, marker_span=(0, 0),
    )


def test_missing_resolved_prior_near_miss_says_missing():
    """A same-shape accepted prior whose resolved text is None declines
    as a near-miss whose reason names the resolution MISSING, not
    "empty": only None is defective (an empty string is an intentional
    deletion the gate lets replay), so "empty" would tell the journal's
    reader an intentional deletion was refused when the case before it
    is a record that never carried a resolution."""
    base, cur, rep = ("def load():\n    return 1",
                      "def load():\n    return 2",
                      "def load():\n    return 3")
    exp = Experience(
        example=HistoricalExample(
            summary="cfg.py:u1", base=base, current=cur, replayed=rep,
            resolved="", source="s1",
        ),
        outcome="accepted", language="python", path="cfg.py",
        region_kind="function", conflict_shape=conflict_shape_hash(
            base=base, current=cur, replayed=rep),
        validator_features={},
    )
    # The MISSING resolution the guard's `is None` arm names — built
    # past the example model's str validation, as no writer can append
    # it through the store loader today.
    broken = Experience(
        example=exp.example.model_copy(update={"resolved": None}),
        outcome=exp.outcome, language=exp.language, path=exp.path,
        region_kind=exp.region_kind, conflict_shape=exp.conflict_shape,
        validator_features=exp.validator_features,
    )
    store = SimpleNamespace(accepted=lambda: [broken])
    r = find_exact_reuse(unit=_unit(base, cur, rep), store=store,
                         language="python", region_kind="function",
                         path="cfg.py")
    assert r is not None and r.skip_reason == "no full match", \
        r.near_misses if r is not None else None
    assert any("missing resolved text" in nm for nm in r.near_misses), \
        r.near_misses
    assert not any("empty resolved text" in nm for nm in r.near_misses)
