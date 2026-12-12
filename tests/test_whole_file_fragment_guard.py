"""S31F-1 (polars-0014's 0.03): the whole-file fragment guard.

A marker_span=None unit's accepted text IS the file — a region-scale
model answer ships as the entire file (polars-0014: 17 lines stood in
for a ~1000-line file; the oracle built, we scored 0.034). The guard
at ``_resolve_unit``'s single exit declines fragment-shaped accepts
for every caller: the unit loop, the hatch, the WF re-resolve,
Layer 3, the post-stop round, the zero-resolution rescue.
"""

from __future__ import annotations

from pathlib import Path

from capybase.config import Config
from capybase.conflict_model import (
    CandidateResolution, ConflictSide, ConflictUnit,
)
from capybase.orchestrator import Orchestrator, UnitOutcome


class _Journal:
    def __init__(self) -> None:
        self.events = []

    def emit(self, name, payload, **kw):
        self.events.append((name, payload))


class _Git:
    def __init__(self, repo: Path):
        self.repo = repo


class _FakeOrch:
    step = 1

    def __init__(self, *, ratio: float | None = None,
                 sides: dict | None = None):
        self.config = Config()
        if ratio is not None:
            self.config.policy.whole_file_fragment_ratio = ratio
        self.journal = _Journal()
        self.repo = Path(".")
        self.git = _Git(self.repo)
        self._sides = sides
        # the guard's decline routes through the stop-decision consult;
        # the fake records the rows it is asked for
        self.stop_rows: list[dict] = []
        self._whole_file_scale_lines = (
            Orchestrator._whole_file_scale_lines.__get__(self))
        self._synthetic_unit_mechanism = (
            Orchestrator._synthetic_unit_mechanism.__get__(self))

    def _stop_decision(self, unit, **facts):
        self.stop_rows.append({"unit": unit.unit_id, **facts})


def _unit(*, marker_span=None, sides=None) -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path="src/big.rs",
        language="rust", unit_id="src/big.rs:1:0",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text="",
        marker_span=marker_span,
        unit_kind="whole_file",
        structural_metadata={"whole_file_sides": sides} if sides else {},
    )


def _cand(text: str) -> CandidateResolution:
    return CandidateResolution(
        candidate_id="src/big.rs:1:0:frag", unit_id="src/big.rs:1:0",
        model_name="test", prompt_version="t", resolved_text=text,
        provenance="plain_llm",
    )


# a 200-line surviving side: comfortably over the 40-line floor
_SURVIVOR = "\n".join(f"fn f{i}() -> i32 {{ {i} }}" for i in range(200))
# a region-scale answer (one indented impl method, five lines), in
# synthetic Rust — the guard reads its line count, nothing else
_FRAGMENT = (
    "    fn bin_width(&self) -> f64 {\n"
    "        let span = self.hi - self.lo;\n"
    "        let safe = if span > 0.0 { span } else { 1.0 };\n"
    "        safe / self.bin_count as f64\n"
    "    }\n")


def _outcome(unit, cand) -> UnitOutcome:
    o = UnitOutcome(unit=unit)
    o.accepted = cand
    return o


def test_fragment_declined_with_journal():
    fake = _FakeOrch(sides={"current": "", "replayed": _SURVIVOR})
    unit = _unit(sides={"current": "", "replayed": _SURVIVOR})
    out = Orchestrator._guard_whole_file_outcome(
        fake, unit, _outcome(unit, _cand(_FRAGMENT)))
    assert out.accepted is None
    assert out.escalated is True
    assert "fragment guard" in (out.reason or "")
    names = [n for n, _ in fake.journal.events]
    assert names == ["whole_file_fragment_declined"]
    payload = fake.journal.events[0][1]
    assert payload["cand_lines"] == 5
    assert payload["survivor_lines"] == 200
    assert payload["ratio"] == 0.025


def test_full_size_keep_passes_untouched():
    fake = _FakeOrch(sides={"current": "", "replayed": _SURVIVOR})
    unit = _unit(sides={"current": "", "replayed": _SURVIVOR})
    out = Orchestrator._guard_whole_file_outcome(
        fake, unit, _outcome(unit, _cand(_SURVIVOR)))
    assert out.accepted is not None
    assert fake.journal.events == []


def test_marker_span_unit_never_guarded():
    # marker-span resolutions get SPLICED into the file — region-scale
    # text is coherent there (the polars-0014 guard must not leak into
    # the ordinary marker-block path)
    fake = _FakeOrch(sides={"current": "", "replayed": _SURVIVOR})
    unit = _unit(marker_span=(10, 20),
                 sides={"current": "", "replayed": _SURVIVOR})
    out = Orchestrator._guard_whole_file_outcome(
        fake, unit, _outcome(unit, _cand(_FRAGMENT)))
    assert out.accepted is not None
    assert fake.journal.events == []


def test_empty_resolution_and_tiny_sides_inert():
    fake = _FakeOrch(sides={"current": "", "replayed": _SURVIVOR})
    unit = _unit(sides={"current": "", "replayed": _SURVIVOR})
    # empty = the delete class — never guarded (its own path)
    out = Orchestrator._guard_whole_file_outcome(
        fake, unit, _outcome(unit, _cand("")))
    assert out.accepted is not None
    # tiny sides: legitimate shrinks stay unguarded
    small = _FakeOrch(sides={"current": "", "replayed": "a\nb\nc\n"})
    small_unit = _unit(sides={"current": "", "replayed": "a\nb\nc\n"})
    out2 = Orchestrator._guard_whole_file_outcome(
        small, small_unit, _outcome(small_unit, _cand("a\n")))
    assert out2.accepted is not None
    assert fake.journal.events == [] and small.journal.events == []


def test_ratio_zero_disables_and_failopen_holds():
    fake = _FakeOrch(ratio=0.0,
                     sides={"current": "", "replayed": _SURVIVOR})
    unit = _unit(sides={"current": "", "replayed": _SURVIVOR})
    out = Orchestrator._guard_whole_file_outcome(
        fake, unit, _outcome(unit, _cand(_FRAGMENT)))
    assert out.accepted is not None
    # no stash and a broken git: the stage fallback fails, guard inert
    class _BrokenGit:
        @property
        def repo(self):
            raise RuntimeError("no repo")

    fake2 = _FakeOrch()
    fake2.git = _BrokenGit()
    unit2 = _unit()
    out2 = Orchestrator._guard_whole_file_outcome(
        fake2, unit2, _outcome(unit2, _cand(_FRAGMENT)))
    assert out2.accepted is not None


def test_wrapper_guards_the_loop_exit():
    # the wiring pin: _resolve_unit = loop + guard, so EVERY caller
    # (hatch, WF re-resolve, Layer 3, post-stop, zero-resolution)
    # crosses the guard at one place
    fake = _FakeOrch(sides={"current": "", "replayed": _SURVIVOR})
    unit = _unit(sides={"current": "", "replayed": _SURVIVOR})
    raw = _outcome(unit, _cand(_FRAGMENT))
    fake._resolve_unit_loop = lambda u, **kw: raw
    fake._guard_whole_file_outcome = (
        Orchestrator._guard_whole_file_outcome.__get__(fake))
    out = Orchestrator._resolve_unit(fake, unit)
    assert out.accepted is None
    assert out.escalated is True
    assert [n for n, _ in fake.journal.events] == [
        "whole_file_fragment_declined"]


def test_synthetic_mechanism_units_exempt():
    """S31F-REVIEW2 (zenodo-hdiff-0057, the regression find): synthetic
    mechanism units (`:true_side_stage` and kin) carry marker_span=None
    with mechanism-INTERNAL semantics — the model-leg accepts are the
    mechanism's own validation artifacts and never verbatim-ship (0057:
    the portfolio shipped the deterministic 168-line side swap while the
    stage's hatch-accepted 17-line fragment rode the outcomes; PASS 1.0).
    Guarding them would escalate a passing flow."""
    fake = _FakeOrch(sides={"current": "a" * 40 + "\n" * 40,
                            "replayed": _SURVIVOR})
    unit = _unit(sides={"current": "a" * 40 + "\n" * 40,
                        "replayed": _SURVIVOR})
    unit.unit_id = "src/big.rs:true_side_stage"
    out = Orchestrator._guard_whole_file_outcome(
        fake, unit, _outcome(unit, _cand(_FRAGMENT)))
    assert out.accepted is not None  # exempt: never guarded
    assert fake.journal.events == []
