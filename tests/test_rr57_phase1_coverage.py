"""REVIEW-REPORT-45 / Round 57 — Phase 1, wave 5: THE COVERAGE LAW
(RR57-75/76/80).

- RR57-75: the entity-feed dampener sees the TEAR class — a
  substantive source (>= 5 non-blank lines) parsing to ZERO units
  returns None (every consumer's degrade path), never an empty IR
  the analyzers certify as "container had no entities" (the
  RR57-33 tear scored confidence 1.0 — the parser's HIGH grade
  became a passing coverage floor).
- RR57-76: the coverage analyzers enumerate RECURSIVELY — a side
  adding `def b` INSIDE class C enters the denominator (the old
  top-level-only walk scored ratio 1.0 when the method dropped).
- RR57-80: `unanimous` requires STRUCTURAL PARTICIPATION — the
  ratios are pinned 1.0 when the parser is absent (C/C++: outside
  STRUCTURAL_LANGUAGES), and the guardrail squash riding the token
  check alone silenced a correct critic flag into accept-and-ship.
"""

from __future__ import annotations


def test_rr57_75_zero_unit_tear_returns_none():
    """A substantive source parsing to zero units (the synthetic tear:
    a patched parser returning an empty IR at confidence 1.0) hits
    every consumer's degrade path — enumerate_entities yields None."""
    from capybase.adapters import abstract_parser, structural

    src = "\n".join(f"function f{i}() {{ return {i}; }}" for i in range(6))
    real = abstract_parser.parse_file

    class _TearIR:
        units = []
        parse_confidence = 1.0

    def torn(source, language=None):
        return _TearIR()

    abstract_parser.parse_file = torn
    try:
        assert structural.enumerate_entities(src, "javascript") is None
    finally:
        abstract_parser.parse_file = real
    # a tiny source keeps the empty answer (a genuine near-empty file)
    assert structural.enumerate_entities("", "javascript") == []


def test_rr57_76_method_level_additions_enter_the_denominator():
    """The report's probe shape: a side adds `def b` INSIDE class C and
    the resolution drops it — the coverage report names the drop (the
    old top-level-only walk returned added=0, dropped=[], ratio 1.0)."""
    from capybase.adapters.structural import preservation_coverage
    base = ("class C:\n"
            "    def a(self):\n"
            "        return 1\n")
    side = ("class C:\n"
            "    def a(self):\n"
            "        return 1\n"
            "    def b(self):\n"
            "        return 2\n")
    resolved = base  # the resolution DROPPED def b
    rep = preservation_coverage(base, side, resolved, "python")
    assert rep is not None
    assert rep.added >= 1, rep
    dropped_names = [e.name for e in rep.dropped]
    assert "b" in dropped_names, (rep.added, dropped_names)


def test_rr57_80_unanimous_requires_structural_participation():
    """The dataclass law: pinned-1.0 ratios without the entity math are
    not unanimous (the guardrail squash cannot ride tokens alone)."""
    from capybase.resolution_engine import DeterministicPreservation
    dp = DeterministicPreservation(
        cur_ratio=1.0, rep_ratio=1.0,
        dropped_cur_additions=False, dropped_replayed_additions=False,
        cur_dropped_names=[], rep_dropped_names=[],
        structural_participated=False)
    assert dp.unanimous is False
    dp2 = DeterministicPreservation(
        cur_ratio=1.0, rep_ratio=1.0,
        dropped_cur_additions=False, dropped_replayed_additions=False,
        cur_dropped_names=[], rep_dropped_names=[],
        structural_participated=True)
    assert dp2.unanimous is True
