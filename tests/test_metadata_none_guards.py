"""RR15-44: structural_metadata's None contract across verification.py.

pydantic normalizes ``structural_metadata`` None -> {} at CONSTRUCTION
(RR15-16) but never on attribute assignment — a mutated unit carries
the None straight into the validators, and nine bare ``.get()`` read
sites crashed with AttributeError before the ``or {}`` law landed
(live-probed on _classify_exclusive_choice pre-fix).
"""

from __future__ import annotations

from types import SimpleNamespace as NS

from capybase.conflict_model import ConflictUnit
from capybase.verification import _classify_exclusive_choice


def _none_meta_unit() -> ConflictUnit:
    u = ConflictUnit.model_construct(
        session_id="s", step_index=0, path="a.py", language="python",
        unit_id="u0", structural_metadata={})
    u.structural_metadata = None  # the unvalidated mutation
    assert u.structural_metadata is None
    return u


def test_rr15_44_classify_exclusive_choice_takes_none():
    """The report's head victim: both metadata reads (conflict_features,
    merge_direction) crashed before the guard."""
    ctx = NS(unit=_none_meta_unit())
    assert _classify_exclusive_choice(ctx, []) == "GENERIC_EXCLUSIVE"


def test_rr15_44_all_metadata_reads_are_guarded():
    """Source freeze: every structural_metadata read in verification.py
    goes through the None-coalescing form — no bare ``.get(``/index on
    the attribute anywhere in the module (the nine RR15-44 sites:
    _classify_exclusive_choice x2, PreservationHeuristicValidator x2,
    the diff3_refined reads x2, the conflict_features reads, the
    AstPreservationValidator fingerprint, the engine's own read)."""
    from pathlib import Path
    _repo = Path(__file__).resolve().parent.parent
    src = (_repo / "src" / "capybase" / "verification.py").read_text()
    for i, line in enumerate(src.splitlines(), 1):
        st = line.strip()
        if "structural_metadata" in st and ".get(" in st:
            assert "or {}" in st, f"unguarded read at line {i}: {st}"
        if "structural_metadata[" in st:
            assert "or {}" in st, f"unguarded index at line {i}: {st}"
