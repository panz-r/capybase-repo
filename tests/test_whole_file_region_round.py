"""S31F-2 (S31T8-FORENSICS, the root): the whole-file region round.

For a marker_span=None unit the legacy model leg re-resolves from the
region-scale sides display while demanding the complete file — an
incoherent frame whose reasonable answer (a region) verbatim-ships as
the entire file (polars-0014: 50 → 17 shrinking fragments, 0.034).
This round repairs against the COMPOSED BUFFER: the failing region ±
context, the corrected region back, SPLICED — resolved_text stays a
full file and the prompt's splice promise is true by construction.
"""

from __future__ import annotations

import inspect
from pathlib import Path

from capybase.config import Config
from capybase.conflict_model import (
    CandidateResolution, ConflictSide, ConflictUnit,
)
from capybase.orchestrator import Orchestrator


class _Journal:
    def __init__(self) -> None:
        self.events = []

    def emit(self, name, payload, **kw):
        self.events.append((name, payload))


class _Engine:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.prompts = []

    def raw_complete(self, prompt, **kw):
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        return type("R", (), {"text": self.response})()


class _Fail:
    def __init__(self, message):
        self.message = message


class _FakeOrch:
    step = 1

    def __init__(self, response=None, error=None):
        self.config = Config()
        self.journal = _Journal()
        self.repo = Path(".")
        self.engine = _Engine(response, error)
        self.resolution_engine = self.engine
        self._whole_file_scale_lines = (
            Orchestrator._whole_file_scale_lines.__get__(self))
        self._synthetic_unit_mechanism = (
            Orchestrator._synthetic_unit_mechanism.__get__(self))
        # TRIAL-R97-a: the round's deadline check reads the ACTIVE
        # clock (the real method bound; a fixture with no deposits
        # keeps the calendar semantics the pins exercise).
        self._wall_active_now = (
            Orchestrator._wall_active_now.__get__(self))


def _base(n: int = 100) -> str:
    lines = [f"fn f{i}() -> i32 {{ {i} }}" for i in range(n)]
    if n > 49:
        lines[49] = "fn broken( -> i32 {"  # the defect at line 50
    return "\n".join(lines)


def _unit(sides=("cur side", "rep side")) -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path="src/big.rs",
        language="rust", unit_id="src/big.rs:1:0",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=sides[0]),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=sides[1]),
        original_worktree_text="", marker_span=None,
        unit_kind="whole_file",
    )


def _accepted(unit, text):
    cand = CandidateResolution(
        candidate_id="src/big.rs:1:0:seed", unit_id=unit.unit_id,
        model_name="test", prompt_version="t", resolved_text=text,
        provenance="empty_side")
    return [(unit, cand)]


def _round(fake, accepted, failures):
    return Orchestrator._whole_file_region_round(
        fake, "src/big.rs", "", accepted, failures, 0)


_ERR = "src/big.rs:50:5: error: expected `}`"

_FIXED_WINDOW = "\n".join(
    [f"fn f{i}() -> i32 {{ {i} }}" for i in range(37, 49)]
    + ["fn fixed() -> i32 { 49 }"]
    + [f"fn f{i}() -> i32 {{ {i} }}" for i in range(50, 62)])


def _json(text: str) -> str:
    import json
    return json.dumps({"resolved_text": text})


def test_region_answer_splices_back_into_full_file():
    fake = _FakeOrch(response=_json(_FIXED_WINDOW))
    unit = _unit()
    acc = _accepted(unit, _base())
    out = _round(fake, acc, [_Fail(_ERR)])
    assert out is not None
    new_text = out[0][1].resolved_text
    new_lines = new_text.split("\n")
    assert len(new_lines) == 100  # still the whole file
    assert new_lines[49] == "fn fixed() -> i32 { 49 }"
    assert new_lines[0] == "fn f0() -> i32 { 0 }"
    assert new_lines[99] == "fn f99() -> i32 { 99 }"
    assert "llm_whole_file_region" == out[0][1].provenance
    evt = [p for n, p in fake.journal.events
           if n == "whole_file_region_round"][0]
    assert evt["answer_shape"] == "region_splice"
    assert evt["window"] == [38, 62]
    # the prompt keeps its promises: the excerpt is numbered, the
    # splice rule is stated, and the model is never shown the sides
    # display that caused the fragment class
    p = fake.engine.prompts[0]
    assert "ERRORHERE>" in p
    assert "REPLACES" in p and "ENTIRE file is then compiled" in p
    assert "CURRENT_UPSTREAM_SIDE body" not in p


def test_full_file_scale_answer_taken_verbatim():
    full = "\n".join(
        f"fn g{i}() -> i32 {{ {i} }}" for i in range(100))
    fake = _FakeOrch(response=_json(full))
    unit = _unit()
    out = _round(fake, _accepted(unit, _base()), [_Fail(_ERR)])
    assert out is not None
    assert out[0][1].resolved_text == full
    evt = [p for n, p in fake.journal.events
           if n == "whole_file_region_round"][0]
    assert evt["answer_shape"] == "full_file_verbatim"


def test_declines_no_error_line_small_base_garbage_markers():
    unit = _unit()
    # no file:line in any failure
    fake = _FakeOrch(response=_json(_FIXED_WINDOW))
    assert _round(fake, _accepted(unit, _base()),
                  [_Fail("cargo check: 7 new error(s)")]) is None
    # base under 40 lines: the legacy frame is coherent there
    assert _round(fake, _accepted(unit, _base(30)), [_Fail(_ERR)]) is None
    # unparseable answer
    fake2 = _FakeOrch(response="not json at all {{{")
    assert _round(fake2, _accepted(unit, _base()), [_Fail(_ERR)]) is None
    # the answer reintroduces conflict markers
    bad = "\n".join(
        ["<<<<<<< HEAD"] + _FIXED_WINDOW.split("\n") + ["======="])
    fake3 = _FakeOrch(response=_json(bad))
    assert _round(fake3, _accepted(unit, _base()), [_Fail(_ERR)]) is None
    # endpoint failure
    fake4 = _FakeOrch(error=RuntimeError("down"))
    assert _round(fake4, _accepted(unit, _base()), [_Fail(_ERR)]) is None
    # grossly different region shape (not a region fix)
    shapey = "\n".join(["x"] * 3)
    fake5 = _FakeOrch(response=_json(shapey))
    assert _round(fake5, _accepted(unit, _base()), [_Fail(_ERR)]) is None


def test_wall_deadline_passed_declines():
    import time
    fake = _FakeOrch(response=_json(_FIXED_WINDOW))
    unit = _unit()
    assert Orchestrator._whole_file_region_round(
        fake, "src/big.rs", "", _accepted(unit, _base()), [_Fail(_ERR)],
        0, wall_deadline=time.monotonic() - 1) is None


def test_wiring_the_round_precedes_the_legacy_re_resolve():
    # the wiring pin: _whole_file_repair routes marker_span=None units
    # through the region round BEFORE the legacy _resolve_unit leg (and
    # after the deterministic-only gate, so deterministic callers never
    # pay a model call)
    src = inspect.getsource(Orchestrator._whole_file_repair)
    i_gate = src.index("deterministic_only or _skip_model_re_resolve")
    i_round = src.index("_whole_file_region_round")
    i_legacy = src.index("seed_cand = _old_cand")
    assert i_gate < i_round < i_legacy
    assert "unit.marker_span is None" in src[i_round - 400:i_round]


def test_verbatim_arm_clears_the_survivor_bar_not_the_base_bar():
    """S31F-review (the shrinking-drift hole): the round returns from
    _whole_file_repair directly — it never crosses the _resolve_unit
    fragment guard. A verbatim answer of 0.8×base where base is itself
    0.5×survivor would ship 0.4×survivor — the fragment class at
    reduced severity. The round must clear the SURVIVOR bar itself."""
    unit = _unit()
    # base = 50 lines; survivor = 100 (base is itself half-scale)
    base = "\n".join(
        ["fn broken( -> i32 {"] +
        [f"fn f{i}() -> i32 {{ {i} }}" for i in range(1, 50)])
    survivor = "\n".join(
        f"fn s{i}() -> i32 {{ {i} }}" for i in range(100))
    unit.structural_metadata["whole_file_sides"] = {
        "current": "", "replayed": survivor}
    fake = _FakeOrch(response=_json(base.replace(
        "fn broken( -> i32 {", "fn ok() -> i32 { 0 }")))
    acc = _accepted(unit, base)
    out = _round(fake, acc, [_Fail(_ERR)])
    # the answer is 50 lines = 1.0×base (verbatim arm) but only
    # 0.5×survivor == the bar — a 40-line answer must DECLINE
    assert out is not None  # 50 == 0.5×100: at the bar, passes
    shrunk = "\n".join(base.split("\n")[:40])
    fake2 = _FakeOrch(response=_json(shrunk.replace(
        "fn broken( -> i32 {", "fn ok() -> i32 { 0 }")))
    out2 = _round(fake2, acc, [_Fail(_ERR)])
    assert out2 is None  # 40 < 0.5×100: declined at the survivor bar
    names = [n for n, _ in fake2.journal.events]
    assert names == ["whole_file_fragment_declined"]
    assert fake2.journal.events[0][1]["site"] == "region_round"


def test_echoed_prefixes_strip_only_on_the_echo_signature():
    """S31F-REVIEW4: the number-prefix strip fires ONLY when the
    answer's first line echoes the window's first number — a verbatim
    answer whose content legitimately starts with 'N:' lines (YAML
    keys, map literals) must survive unmangled."""
    # an ECHOED answer: every line carries our numbering (window
    # starts at line 38) — stripped, splices clean
    echoed = "\n".join(
        f"{38 + k}: {ln}" for k, ln in enumerate(_FIXED_WINDOW.split("\n")))
    fake = _FakeOrch(response=_json(echoed))
    unit = _unit()
    out = _round(fake, _accepted(unit, _base()), [_Fail(_ERR)])
    assert out is not None
    new_lines = out[0][1].resolved_text.split("\n")
    assert len(new_lines) == 100
    assert new_lines[49] == "fn fixed() -> i32 { 49 }"
    # a LEGITIMATE numbered answer: the file's own content starts with
    # '2023:' keys (not our window's 38) — nothing is stripped
    yamlf = "\n".join(
        f"2023: value {i}" for i in range(80))  # ≥0.8×base: verbatim arm
    fake2 = _FakeOrch(response=_json(yamlf))
    out2 = _round(fake2, _accepted(unit, _base()), [_Fail(_ERR)])
    assert out2 is not None
    assert out2[0][1].resolved_text.split("\n")[0] == "2023: value 0"


def _declines(fake):
    return [p["reason"] for n, p in fake.journal.events
            if n == "whole_file_region_round_declined"]


def test_every_decline_of_the_round_leaves_a_journal_line():
    """A spent model call's verdict must not vanish: each arm that
    returns None journals the round's decline with its reason."""
    unit = _unit()
    shapes = [
        ("no file:line", _FakeOrch(response=_json(_FIXED_WINDOW)),
         _accepted(unit, _base()), [_Fail("cargo check: 7 new error(s)")],
         "no failure carries a usable line"),
        ("small base", _FakeOrch(response=_json(_FIXED_WINDOW)),
         _accepted(unit, _base(30)), [_Fail(_ERR)],
         "small file"),
        ("endpoint failure", _FakeOrch(error=RuntimeError("down")),
         _accepted(unit, _base()), [_Fail(_ERR)],
         "model call failed: RuntimeError: down"),
        ("empty text", _FakeOrch(response="   "),
         _accepted(unit, _base()), [_Fail(_ERR)],
         "no text"),
        ("not json", _FakeOrch(response="not json at all {{{"),
         _accepted(unit, _base()), [_Fail(_ERR)],
         "not JSON"),
        ("empty resolved_text", _FakeOrch(response='{"resolved_text": ""}'),
         _accepted(unit, _base()), [_Fail(_ERR)],
         "resolved_text was empty"),
        ("region shape", _FakeOrch(response=_json("\n".join(["x"] * 3))),
         _accepted(unit, _base()), [_Fail(_ERR)],
         "not a region fix"),
        ("markers", _FakeOrch(response=_json("<<<<<<< HEAD\n" + _FIXED_WINDOW)),
         _accepted(unit, _base()), [_Fail(_ERR)],
         "conflict markers"),
    ]
    for label, fake, acc, failures, reason in shapes:
        assert _round(fake, acc, failures) is None, label
        got = _declines(fake)
        assert len(got) == 1, (label, got)
        assert reason in got[0], (label, got[0])
        payload = [p for n, p in fake.journal.events
                   if n == "whole_file_region_round_declined"][0]
        assert payload["path"] == "src/big.rs"
    # a passed wall: declined before any buffer is built
    import time
    fake = _FakeOrch(response=_json(_FIXED_WINDOW))
    assert Orchestrator._whole_file_region_round(
        fake, "src/big.rs", "", _accepted(unit, _base()), [_Fail(_ERR)],
        0, wall_deadline=time.monotonic() - 1) is None
    assert _declines(fake) == ["past the wall deadline"]
    # a successful round journals no decline
    fake = _FakeOrch(response=_json(_FIXED_WINDOW))
    assert _round(fake, _accepted(unit, _base()), [_Fail(_ERR)]) is not None
    assert _declines(fake) == []
