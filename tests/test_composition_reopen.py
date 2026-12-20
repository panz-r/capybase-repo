"""The suite-failure re-pose of a resolution the flow produced without a
model (composition_reopen): a composition, or a side taken verbatim.

A deterministic seat — the combination search, a union rule, a structural
weave, the portfolio that takes a side — resolves without reading the
conflict. When the build passes and the suite then fails, every rung before
this one repairs within a window, needs a file in its cluster, offers the
other side and one thin weave over a take, or offers a whole side; none
gives the model the conflict with its context to merge properly. This rung
stands after them: it poses each such unit with the resolve prompt the unit
would get on a fresh resolve and, closing its data, the resolution the suite
rejected — its lines numbered as the merged file holds them, the line the
suite named marked, the suite's words beside it — and asks the model to
resolve the conflict again. The answer is spliced like any resolution,
whole-file verified, and judged by the same build-and-suite gate. A
candidate lands only when the gate passes on it; every decline restores the
pre-rung bytes and the unit's accepted candidate. Latched once per step.
Nothing here vets its own candidate beyond the splice checks every
resolution passes through the whole-file gauntlet; the gate decides.

The build can reject a composition before the suite ever runs, and a
whole-file repair round then replaces it with a compile error in view and
no word of the tests. Such a unit is posed again too: its outcome's own
history still holds the composition's acceptance.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace as NS

from capybase.adapters.llm_openai import LLMResponse
from capybase.adapters.parsers import splice_all_resolutions
from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ContextBundle,
    ConflictUnit,
)
from capybase.config import Config
from capybase.unit_outcomes import StepResult, UnitOutcome

PATH = "lib.py"
CUR = "    if not label:\n        raise ValueError\n"
REP = "    label = label.strip()\n"
UNION = CUR + REP                 # the blind union: the current lines, then the replayed one
MERGED = REP + CUR                # a real merge: the other order
ORIGINAL = ("def make(label, raw):\n<<<<<<< A\n" + CUR + "=======\n" + REP
            + ">>>>>>> B\n    return raw\n")
SPAN = (1, 7)
EVIDENCE = ["test failed: clean_then_check"]
SUITE_FAILED = "suite gate failed: " + EVIDENCE[0]

#: what a stand-in model returns when it has nothing to offer
REFUSAL = json.dumps({"resolved_text": "", "needs_human": True,
                      "explanation": "nothing to offer"})


def _unit(unit_id: str = "lib.py:1:0", cur: str = CUR, rep: str = REP, *,
          span=SPAN, original: str = ORIGINAL,
          base: "str | None" = None) -> ConflictUnit:
    """``base``: the conflict's own base region when it is known (``""`` is
    a conflict where both sides only added lines), None when only the whole
    base file is at hand and the region's is not (the default)."""
    return ConflictUnit(
        session_id="s", step_index=1, path=PATH, language="python",
        conflict_type="UU", unit_id=unit_id, unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base or "",
                          blob_oid=None if base is not None else "0" * 40),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=original, marker_span=span,
    )


def _accepted(unit: ConflictUnit, text: str, provenance: str) -> UnitOutcome:
    return UnitOutcome(unit=unit, accepted=CandidateResolution(
        candidate_id=f"{unit.unit_id}:{provenance}", unit_id=unit.unit_id,
        model_name="seat", prompt_version="p", resolved_text=text,
        provenance=provenance))


def _spliced(text: str) -> str:
    return splice_all_resolutions(ORIGINAL, [(SPAN, text)])


#: a file with two composed blocks, so a path can hold two posed units
TWO_BLOCKS = (ORIGINAL.rstrip("\n") + "\n<<<<<<< A\n" + CUR + "=======\n"
              + REP + ">>>>>>> B\n")
SPAN2 = (8, 13)


def _two_units():
    first = _unit(original=TWO_BLOCKS)
    second = _unit("lib.py:8:0", span=SPAN2, original=TWO_BLOCKS)
    on_disk = splice_all_resolutions(
        TWO_BLOCKS, [(SPAN, UNION), (SPAN2, UNION)])
    return first, second, on_disk


def _four_blocks():
    """A file with four composed blocks, and each block's marker span."""
    lines, spans = ["def make(label, raw):"], []
    for _ in range(4):
        start = len(lines)
        lines += ["<<<<<<< A", *CUR.split("\n")[:-1], "=======",
                  *REP.split("\n")[:-1], ">>>>>>> B", "    return raw"]
        spans.append((start + 1, start + 7))
    return "\n".join(lines) + "\n", spans


class _Journal:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []
        self.kept: list[tuple] = []

    def emit(self, name, payload, **kw):
        self.events.append((name, dict(payload)))

    def store_prompt(self, unit_id, attempt, text):
        self.kept.append(("asked", unit_id, text))

    def store_response(self, unit_id, attempt, text):
        self.kept.append(("answered", unit_id, text))


def _engine(reply, finish="stop"):
    """A real engine — the real response coercer reads the reply — with one
    canned completion and a record of every ask."""
    from capybase.resolution_engine import ResolutionEngine
    cfg = Config()
    cfg.model.model = "fake"
    eng = ResolutionEngine(cfg.model, client=None)
    eng.asks = []
    text = json.dumps(reply) if isinstance(reply, dict) else reply

    def _complete(prompt, *, json_mode=False, max_tokens=None, **kw):
        eng.asks.append(prompt)
        if isinstance(text, Exception):
            raise text
        return LLMResponse(text=text, finish_reason=finish)
    eng.raw_complete = _complete
    return eng


class _FakeOrch:
    """The minimum self the rung touches; every gate is scripted."""

    def __init__(self, tmp: Path, *, reason: str = SUITE_FAILED,
                 evidence=(EVIDENCE[0],), verify=(), gate=(), engine=None,
                 on_disk: str | None = None, gate_lines=()):
        self.step = 1
        self.journal = _Journal()
        # a failed gate's own failure lines, one script entry per gate run:
        # the rung reads them as a set when it judges whether a pose the
        # gate still fails is progress
        self._gate_lines = list(gate_lines)
        # the landing writes a resolved file through the git backend's
        # write_worktree_file; the fake answers it with a plain write under
        # the repo — a Path.write_bytes, so a test can still make it fail
        self.git = NS(repo=str(tmp),
                      write_worktree_file=lambda path, data:
                      (tmp / path).write_bytes(data))
        self.verification = NS(verify_file=self._verify)
        self.resolution_engine = engine or _engine({"resolved_text": MERGED})
        self.context_builder = NS(
            build=lambda unit: ContextBundle(primary_text=unit.original_worktree_text))
        self._seam_entry_reason = reason
        self._last_gate_reason = reason
        self._seam_entry_error_lines = list(evidence)
        # a later gate (a probe's) has overwritten the gate's own lines
        self._last_gate_error_lines = ["test failed: a_later_gates_line"]
        self._verify = list(verify) or [True]
        self._gate = list(gate) or [True]
        self.records: list[tuple] = []
        self._micro_patched_paths: list = []
        (tmp / PATH).write_text(_spliced(UNION) if on_disk is None else on_disk)

    def _verify(self, path, language, original, spans, **kw):
        passed = self._verify.pop(0)
        return NS(passed=passed, hard_failures=[] if passed else ["build failed"],
                  resolved_text=None)

    def _micro_re_gate(self, result):
        ok = self._gate.pop(0)
        on_disk = (Path(self.git.repo) / PATH).read_text()
        self.records.append(("gate", tuple(self._micro_patched_paths), on_disk))
        if self._gate_lines:
            self._last_gate_error_lines = list(self._gate_lines.pop(0))
        return ok

    def _record_resolution_attempt(self, ou, **kw):
        self.records.append(("attempt", ou.unit.unit_id, kw["decision"]))


def _result(*outcomes):
    return StepResult(step_index=1, outcomes=list(outcomes))


def _events(orch, name):
    return [p for n, p in orch.journal.events if n == name]


def _declines(orch):
    from capybase.composition_reopen import DECLINED
    return [(p["candidate"], p["stage"], p["reason"]) for p in _events(orch, DECLINED)]


# ---------------------------------------------------------------------------
# which units are composed
# ---------------------------------------------------------------------------


def test_a_unit_a_deterministic_seat_composed_is_offered():
    from capybase.composition_reopen import composed_units
    ou = _accepted(_unit(), UNION, "combination_search")
    assert [u.unit_id for _o, u, _c in composed_units(_result(ou).outcomes)] == ["lib.py:1:0"]


def test_a_unit_the_model_resolved_is_not_offered_again():
    from capybase.composition_reopen import composed_units
    ou = _accepted(_unit(), MERGED, "plain_llm")
    assert composed_units(_result(ou).outcomes) == []


def test_a_unit_the_flow_took_from_one_side_is_offered():
    """php-history-0050: the suite failed on the one region the flow had
    taken from a side verbatim. The side-take reopen runs before this rung
    and offers the other side and one thin weave; when it declines, the
    unit is posed here with the whole context, like any other the flow
    resolved without a model."""
    from capybase.composition_reopen import composed_units
    for provenance in ("deterministic_source_current_only",
                       "deterministic_empty_side"):
        ou = _accepted(_unit(), REP, provenance)
        assert composed_units(_result(ou).outcomes) == [(ou, ou.unit, ou.accepted)]


def test_a_decorated_stamp_is_read_by_its_base():
    from capybase.composition_reopen import composed_units
    llm = _accepted(_unit(), MERGED, "plain_llm+shattered_splice")
    assert composed_units(_result(llm).outcomes) == []
    det = _accepted(_unit(), UNION, "deterministic_source_replayed_only+deletion_union")
    assert composed_units(_result(det).outcomes) == [(det, det.unit, det.accepted)]


def test_a_unit_outside_the_two_classes_is_not_offered():
    from capybase.composition_reopen import composed_units
    for provenance in ("manual", "patch_map_transport", ""):
        ou = _accepted(_unit(), UNION, provenance)
        assert composed_units(_result(ou).outcomes) == []


def test_a_superseded_or_unaccepted_unit_is_not_offered():
    from capybase.composition_reopen import composed_units
    gone = _accepted(_unit(), UNION, "combination_search")
    gone.superseded = True
    empty = _accepted(_unit("lib.py:1:1"), UNION, "combination_search")
    empty.accepted = None
    assert composed_units(_result(gone, empty).outcomes) == []


#: what a build repair leaves behind: neither side, nor the composition
REPAIRED = "    if label.strip():\n        raise ValueError\n"


def _replaced(text: str = REPAIRED, provenance: str = "plain_llm") -> UnitOutcome:
    """A unit a composing seat resolved and a whole-file repair round then
    re-resolved. The shipped text is the repair's; the outcome's own history
    still holds the composition's acceptance."""
    from capybase.conflict_model import ResolutionAttempt
    unit = _unit()
    ou = _accepted(unit, text, provenance)
    ou.resolution_attempts.append(ResolutionAttempt(
        mechanism="sbcr", decision="accept", reason="combination search resolved",
        candidate=CandidateResolution(
            candidate_id=f"{unit.unit_id}:sbcr", unit_id=unit.unit_id,
            model_name="seat", prompt_version="p", resolved_text=UNION,
            provenance="combination_search")))
    return ou


def test_a_composition_a_later_repair_replaced_is_offered_again():
    """The build rejects a composition first, and a repair round replaces it
    before the suite ever runs. The repair saw a compile error and no word
    of the tests: the unit is still a rejected composition."""
    from capybase.composition_reopen import composed_units
    for provenance in ("plain_llm", "deterministic_dead_code_repair"):
        ou = _replaced(provenance=provenance)
        assert composed_units(_result(ou).outcomes) == [(ou, ou.unit, ou.accepted)]


def test_a_side_a_composition_was_replaced_with_is_offered_on_the_record():
    """The repair left one side verbatim where a composition stood: the
    composition's acceptance is still in the history, and the unit is
    posed like any other."""
    from capybase.composition_reopen import composed_units
    ou = _replaced(text=CUR)
    assert composed_units(_result(ou).outcomes) == [(ou, ou.unit, ou.accepted)]


def test_a_composition_that_was_declined_leaves_no_claim():
    """A composing seat that declined produced nothing the suite rejected:
    the model's own resolution stands and is not offered again."""
    from capybase.composition_reopen import composed_units
    ou = _replaced()
    ou.resolution_attempts[0].decision = "skip"
    ou.resolution_attempts[0].candidate = None
    assert composed_units(_result(ou).outcomes) == []


def test_the_compositions_own_candidate_is_offered_once():
    from capybase.composition_reopen import composed_units
    ou = _replaced(text=UNION, provenance="combination_search")
    assert composed_units(_result(ou).outcomes) == [(ou, ou.unit, ou.accepted)]


def test_every_composing_seat_is_a_registered_provenance():
    from capybase.composition_reopen import COMPOSING_PROVENANCES
    from capybase.provenance import PROVENANCE_VALUES
    assert set(COMPOSING_PROVENANCES) <= set(PROVENANCE_VALUES)
    assert {"combination_search", "deterministic_framed_union"} <= set(COMPOSING_PROVENANCES)


def test_the_reposes_own_provenance_is_registered_as_a_models():
    from capybase.composition_reopen import WEAVE_PROVENANCE
    from capybase.provenance import (
        LLM_PROVENANCES,
        PROVENANCE_LABELS,
        PROVENANCE_VALUES,
    )
    assert WEAVE_PROVENANCE in PROVENANCE_VALUES
    assert WEAVE_PROVENANCE in PROVENANCE_LABELS
    assert WEAVE_PROVENANCE in LLM_PROVENANCES


# ---------------------------------------------------------------------------
# when the rung fires
# ---------------------------------------------------------------------------


def test_nothing_fires_unless_the_indictment_is_the_suites(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path, reason="pre-continue build failed with an attributed error")
    ou = _accepted(_unit(), UNION, "combination_search")
    assert try_reopen_composed(orch, _result(ou)) is False
    assert orch.resolution_engine.asks == [] and orch.journal.events == []


def test_the_rung_asks_once_per_step(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path, gate=[False, True])
    ou = _accepted(_unit(), UNION, "combination_search")
    res = _result(ou)
    assert try_reopen_composed(orch, res) is False
    assert try_reopen_composed(orch, res) is False
    assert len(orch.resolution_engine.asks) == 1


def test_an_empty_take_is_not_offered(tmp_path):
    """The empty-side rule can resolve a unit to nothing; there is no
    previous resolution to show, and an answer could only be a side."""
    from capybase.composition_reopen import composed_units
    ou = _accepted(_unit(), "", "deterministic_empty_side")
    assert composed_units(_result(ou).outcomes) == []


def test_a_suite_failure_with_no_composed_unit_declines_by_name(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path)
    ou = _accepted(_unit(), MERGED, "plain_llm")
    before = (tmp_path / PATH).read_bytes()
    assert try_reopen_composed(orch, _result(ou)) is False
    assert _declines(orch) == [(None, "entry", "no_composed_unit")]
    assert orch.resolution_engine.asks == []
    assert (tmp_path / PATH).read_bytes() == before


# ---------------------------------------------------------------------------
# the model's merge
# ---------------------------------------------------------------------------


def test_the_models_merge_lands_through_the_same_gate(tmp_path):
    from capybase.composition_reopen import REOPENED, WEAVE_PROVENANCE, try_reopen_composed
    orch = _FakeOrch(tmp_path)
    ou = _accepted(_unit(), UNION, "combination_search")
    assert try_reopen_composed(orch, _result(ou)) is True
    assert (tmp_path / PATH).read_text() == _spliced(MERGED)
    assert ou.accepted.provenance == WEAVE_PROVENANCE
    assert ou.accepted.resolved_text == MERGED and ou.superseded is False
    assert orch.records[0] == ("attempt", "lib.py:1:0", "accept")
    assert orch.records[1][0:2] == ("gate", ("lib.py",))
    assert [p["candidate"] for p in _events(orch, REOPENED)] == ["model"]


def test_the_ask_is_the_resolve_prompt_with_the_suites_own_evidence(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    from capybase.resolution_engine import SUITE_EVIDENCE_HEADING
    orch = _FakeOrch(tmp_path)
    ou = _accepted(_unit(), UNION, "combination_search")
    try_reopen_composed(orch, _result(ou))
    (prompt,) = orch.resolution_engine.asks
    assert SUITE_EVIDENCE_HEADING in prompt
    assert EVIDENCE[0] in prompt                 # the seam's lines, once captured
    assert "a_later_gates_line" not in prompt    # not a probe's
    assert "raise ValueError" in prompt and "label.strip()" in prompt
    assert "Side obligations" in prompt          # the resolve prompt's own annotations
    assert "End with ONE ```json fenced" in prompt


def test_a_suite_that_named_no_test_is_said_to_have_named_none(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path, evidence=())
    ou = _accepted(_unit(), UNION, "combination_search")
    try_reopen_composed(orch, _result(ou))
    (prompt,) = orch.resolution_engine.asks
    assert "named no test" in prompt and "a_later_gates_line" not in prompt


def test_the_evidence_never_says_the_merge_compiled(tmp_path):
    """The suite's failure can itself be a compile failure: the build gate
    may be vacuous and the suite builds the tests first. The prompt states
    what the flow knows — the build passed, the suite then failed — and
    calls the failure the suite's, not a test's."""
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path, evidence=("lib.py:9:2: expected ';' after class definition",))
    ou = _accepted(_unit(), UNION, "combination_search")
    try_reopen_composed(orch, _result(ou))
    (prompt,) = orch.resolution_engine.asks
    assert "a previous resolution of this conflict passed the build" in prompt
    assert "compiled" not in prompt
    assert "makes these tests pass" not in prompt


def test_the_ask_does_not_tell_the_model_to_repair_the_line(tmp_path):
    """The suite's failure is evidence about the previous resolution, not an
    order to change a line of it: the ask says the model may resolve the
    conflict differently, and never asks for a fix."""
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path)
    ou = _accepted(_unit(), UNION, "combination_search")
    try_reopen_composed(orch, _result(ou))
    (prompt,) = orch.resolution_engine.asks
    assert "Resolve the conflict again from the two sides above" in prompt
    assert "not a text to patch" in prompt and "fix the line" not in prompt.lower()


def test_a_shared_introduction_is_in_the_ask(tmp_path):
    """The re-pose is the resolve prompt, so it carries what the resolve
    prompt carries — here the token both sides introduce."""
    from capybase.composition_reopen import try_reopen_composed
    cur = "#define KIND_TABLE    (-20) /* a table handle */\n"
    rep = "#define KIND_CONTEXT  (-20) /* a call context handle */\n"
    original = ("#define KIND_INT (-7)\n<<<<<<< A\n" + cur + "=======\n" + rep
                + ">>>>>>> B\n#define KIND_BLOB (-9)\n")
    unit = _unit("h:1:0", cur, rep, span=(1, 5), original=original)
    unit.language = "c"
    on_disk = "#define KIND_INT (-7)\n" + cur + rep + "#define KIND_BLOB (-9)\n"
    orch = _FakeOrch(tmp_path, on_disk=on_disk)
    ou = _accepted(unit, cur + rep, "combination_search")
    try_reopen_composed(orch, _result(ou))
    (prompt,) = orch.resolution_engine.asks
    assert "SHARED INTRODUCTIONS" in prompt and "-20" in prompt


def test_only_the_posed_unit_changes(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    first, second, on_disk = _two_units()
    orch = _FakeOrch(tmp_path, on_disk=on_disk)
    posed = _accepted(first, UNION, "combination_search")
    kept = _accepted(second, REP, "plain_llm")
    assert try_reopen_composed(orch, _result(posed, kept)) is True
    assert (tmp_path / PATH).read_text() == splice_all_resolutions(
        TWO_BLOCKS, [(SPAN, MERGED), (SPAN2, REP)])
    assert kept.accepted.provenance == "plain_llm"


# ---------------------------------------------------------------------------
# which unit is asked first: the one a failing line lies in
# ---------------------------------------------------------------------------


def _two_composed(**kw):
    first, second, on_disk = _two_units()
    orch = _FakeOrch(kw.pop("tmp_path"), on_disk=on_disk, **kw)
    return orch, _accepted(first, UNION, "combination_search"), _accepted(second, UNION, "combination_search")


def test_the_unit_a_failing_line_lies_in_is_posed_first(tmp_path):
    """Two composed blocks; the suite's line falls in the second. More
    composed units than the step may pose would leave it unasked in file
    order, so the line puts it first — and its merge lands."""
    from capybase.composition_reopen import try_reopen_composed
    # the second unit's text is composed lines 5-7; the line is the last
    orch, posed, also = _two_composed(tmp_path=tmp_path,
                                      evidence=("lib.py:7:1: expected ';'",))
    assert try_reopen_composed(orch, _result(posed, also)) is True
    assert also.accepted.resolved_text == MERGED
    assert posed.accepted.resolved_text == UNION
    assert (tmp_path / PATH).read_text() == splice_all_resolutions(
        TWO_BLOCKS, [(SPAN, UNION), (SPAN2, MERGED)])


def test_the_unit_a_failing_line_lies_in_is_located_in_the_file_the_suite_judged(
        tmp_path):
    """A line number in the suite's words is true of the file it judged.
    A pass had written four lines above the two blocks, so the line the
    suite named lies in the first unit there, and in the second one in a
    fresh composition of the accepted texts. The marks read the judged
    file and the order read the composition: the second unit was asked
    first, and the first — the one the suite named — was never asked."""
    from capybase.composition_reopen import ORDERED, try_reopen_composed
    first, second, _on_disk = _two_units()
    # the two units resolved to different texts: each run stands alone
    woven = MERGED + "    pass\n"
    judged = "# a pass wrote this\n" * 4 + splice_all_resolutions(
        TWO_BLOCKS, [(SPAN, MERGED), (SPAN2, UNION)])
    orch = _FakeOrch(tmp_path, on_disk=judged,
                     evidence=("lib.py:7:1: expected ';'",),
                     engine=_engine({"resolved_text": woven}))
    orch._seam_entry_file_shas = {
        PATH: hashlib.sha1(judged.encode()).hexdigest()}
    posed = _accepted(first, MERGED, "combination_search")
    also = _accepted(second, UNION, "combination_search")
    assert try_reopen_composed(orch, _result(posed, also)) is True
    assert posed.accepted.resolved_text == woven
    assert also.accepted.resolved_text == UNION
    # the located unit is the first in file order: nothing was reordered
    assert [p for p in _events(orch, ORDERED) if p["stage"] == "entry"] == []
    assert len(orch.resolution_engine.asks) == 1


def test_a_line_just_past_a_unit_still_locates_it(tmp_path):
    """A compiler reports a construct's error a few lines past it."""
    from capybase.composition_reopen import try_reopen_composed
    orch, posed, also = _two_composed(tmp_path=tmp_path,
                                      evidence=("lib.py:9:1: expected ';'",))
    assert try_reopen_composed(orch, _result(posed, also)) is True
    assert also.accepted.resolved_text == MERGED


def test_a_line_of_another_file_does_not_reorder_the_units(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch, posed, also = _two_composed(
        tmp_path=tmp_path, evidence=("src/other.c:7:1: error: duplicate case value",))
    assert try_reopen_composed(orch, _result(posed, also)) is True
    assert posed.accepted.resolved_text == MERGED
    assert also.accepted.resolved_text == UNION


def test_a_line_of_a_same_named_file_in_a_subdirectory_does_not_reorder_the_units(
        tmp_path):
    """The unit's file lies at the tree's root and a file of the same name
    lies in a subdirectory. The suite's line named the latter; its path
    merely ended like the unit's, and a unit was put first on the strength
    of a line of another file."""
    from capybase.composition_reopen import try_reopen_composed
    orch, posed, also = _two_composed(
        tmp_path=tmp_path, evidence=("src/lib.py:7:1: expected ';'",))
    assert try_reopen_composed(orch, _result(posed, also)) is True
    assert posed.accepted.resolved_text == MERGED
    assert also.accepted.resolved_text == UNION


def test_a_line_no_unit_lies_in_keeps_the_file_order(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch, posed, also = _two_composed(tmp_path=tmp_path,
                                      evidence=("lib.py:400:1: error: far away",))
    assert try_reopen_composed(orch, _result(posed, also)) is True
    assert posed.accepted.resolved_text == MERGED
    assert also.accepted.resolved_text == UNION


def test_a_replaced_composition_is_posed_with_the_suites_evidence(tmp_path):
    """The ask is the fresh resolve's: both sides and the suite's words,
    not the repair's compile error."""
    from capybase.composition_reopen import (
        REOPENED,
        WEAVE_PROVENANCE,
        try_reopen_composed,
    )
    from capybase.resolution_engine import SUITE_EVIDENCE_HEADING
    orch = _FakeOrch(tmp_path, on_disk=_spliced(REPAIRED))
    ou = _replaced()
    assert try_reopen_composed(orch, _result(ou)) is True
    (prompt,) = orch.resolution_engine.asks
    assert SUITE_EVIDENCE_HEADING in prompt and EVIDENCE[0] in prompt
    assert "raise ValueError" in prompt and "label.strip()" in prompt
    assert (tmp_path / PATH).read_text() == _spliced(MERGED)
    assert ou.accepted.provenance == WEAVE_PROVENANCE
    assert [p["units"] for p in _events(orch, REOPENED)] == [["lib.py:1:0"]]


def test_a_gate_that_still_fails_leaves_the_repair_standing(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path, gate=[False], on_disk=_spliced(REPAIRED))
    ou = _replaced()
    before = (tmp_path / PATH).read_bytes()
    assert try_reopen_composed(orch, _result(ou)) is False
    assert (tmp_path / PATH).read_bytes() == before
    assert ou.accepted.resolved_text == REPAIRED
    assert ou.accepted.provenance == "plain_llm"
    assert _declines(orch) == [("model", "gate", "the gate still fails")]


def test_the_standing_repair_again_declines_as_the_same_text(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path, on_disk=_spliced(REPAIRED),
                     engine=_engine({"resolved_text": REPAIRED}))
    ou = _replaced()
    assert try_reopen_composed(orch, _result(ou)) is False
    assert _declines(orch) == [("model", "reply", "same_text")]


# ---------------------------------------------------------------------------
# the declines
# ---------------------------------------------------------------------------


def test_a_gate_that_still_fails_restores_the_bytes_and_the_candidates(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path, gate=[False, True])
    ou = _accepted(_unit(), UNION, "combination_search")
    before = (tmp_path / PATH).read_bytes()
    assert try_reopen_composed(orch, _result(ou)) is False
    assert (tmp_path / PATH).read_bytes() == before
    assert ou.accepted.resolved_text == UNION
    assert ou.accepted.provenance == "combination_search"
    assert _declines(orch) == [("model", "gate", "the gate still fails")]
    assert ("attempt", "lib.py:1:0", "skip") in orch.records


def test_a_merge_that_does_not_compile_never_reaches_the_gate(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path, verify=[False])
    ou = _accepted(_unit(), UNION, "combination_search")
    before = (tmp_path / PATH).read_bytes()
    assert try_reopen_composed(orch, _result(ou)) is False
    assert (tmp_path / PATH).read_bytes() == before
    assert [r for r in orch.records if r[0] == "gate"] == []
    assert _declines(orch) == [("model", "verify", "build failed")]


def test_an_empty_reply_declines_by_its_kind_and_the_file_is_never_written(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path, engine=_engine({"resolved_text": "", "needs_human": True}))
    ou = _accepted(_unit(), UNION, "combination_search")
    before = (tmp_path / PATH).read_bytes()
    assert try_reopen_composed(orch, _result(ou)) is False
    assert (tmp_path / PATH).read_bytes() == before
    assert _declines(orch) == [("model", "reply", "empty")]


def test_a_refusal_that_comes_with_text_declines_by_its_own_name(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path, engine=_engine(
        {"resolved_text": "    pass\n", "needs_human": True}))
    ou = _accepted(_unit(), UNION, "combination_search")
    before = (tmp_path / PATH).read_bytes()
    assert try_reopen_composed(orch, _result(ou)) is False
    assert (tmp_path / PATH).read_bytes() == before
    assert _declines(orch) == [("model", "reply", "model_refusal")]


def test_the_composition_again_declines_as_the_same_text(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path, engine=_engine({"resolved_text": UNION}))
    ou = _accepted(_unit(), UNION, "combination_search")
    assert try_reopen_composed(orch, _result(ou)) is False
    assert _declines(orch) == [("model", "reply", "same_text")]


def test_a_side_verbatim_declines_as_a_take(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path, engine=_engine({"resolved_text": REP}))
    ou = _accepted(_unit(), UNION, "combination_search")
    assert try_reopen_composed(orch, _result(ou)) is False
    assert _declines(orch) == [("model", "reply", "side_echo")]


def test_a_truncated_reply_declines_by_name(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path, engine=_engine(
        '{"resolved_text": "    label =', finish="length"))
    ou = _accepted(_unit(), UNION, "combination_search")
    assert try_reopen_composed(orch, _result(ou)) is False
    assert _declines(orch) == [("model", "reply", "truncated")]


def test_a_failed_model_call_declines_and_the_rung_survives(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path, engine=_engine(RuntimeError("endpoint down")))
    ou = _accepted(_unit(), UNION, "combination_search")
    assert try_reopen_composed(orch, _result(ou)) is False
    assert _declines(orch) == [("model", "prompt", "model_call_failed")]


def test_the_ask_and_its_reply_are_kept_under_the_unit(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path)
    orch.config = NS(journal=NS(enabled=True, store_prompts=True))
    ou = _accepted(_unit(), UNION, "combination_search")
    try_reopen_composed(orch, _result(ou))
    asked = [k for k in orch.journal.kept if k[0] == "asked"]
    answered = [k for k in orch.journal.kept if k[0] == "answered"]
    assert len(asked) == 1 and asked[0][1] == "lib.py:1:0" and EVIDENCE[0] in asked[0][2]
    assert len(answered) == 1 and "label.strip()" in answered[0][2]


def test_nothing_is_kept_when_the_journal_stores_no_prompts(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path)
    orch.config = NS(journal=NS(enabled=False, store_prompts=False))
    ou = _accepted(_unit(), UNION, "combination_search")
    try_reopen_composed(orch, _result(ou))
    assert orch.journal.kept == []


def test_a_second_composed_unit_is_posed_when_the_first_merge_fails_the_gate(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    first, second, on_disk = _two_units()
    orch = _FakeOrch(tmp_path, verify=[True, True], gate=[False, True],
                     on_disk=on_disk)
    posed = _accepted(first, UNION, "combination_search")
    also = _accepted(second, UNION, "deterministic_framed_union")
    assert try_reopen_composed(orch, _result(posed, also)) is True
    assert len(orch.resolution_engine.asks) == 2
    assert also.accepted.resolved_text == MERGED
    assert posed.accepted.resolved_text == UNION


#: the gate's failure lines on a tree where two composed units each break
#: a different test
TWO_FAILURES = ["test failed: clean_then_check", "test failed: other_check"]
FIXED = "    if label.strip():\n        raise ValueError\n"


def _two_posed(tmp_path, *, gate, gate_lines, evidence=TWO_FAILURES):
    """Two composed units and an engine that answers the first pose with
    one text and the second with another."""
    first, second, on_disk = _two_units()
    replies = [json.dumps({"resolved_text": MERGED}),
               json.dumps({"resolved_text": FIXED})]
    eng = _engine({"resolved_text": MERGED})

    def _complete(prompt, *, json_mode=False, max_tokens=None, **kw):
        eng.asks.append(prompt)
        return LLMResponse(text=replies.pop(0), finish_reason="stop")
    eng.raw_complete = _complete
    orch = _FakeOrch(tmp_path, evidence=tuple(evidence), verify=[True, True],
                     gate=gate, engine=eng, on_disk=on_disk,
                     gate_lines=gate_lines)
    return (orch, _accepted(first, UNION, "combination_search"),
            _accepted(second, UNION, "combination_search"))


def test_a_pose_that_removes_failures_and_adds_none_is_kept(tmp_path):
    """The gate's evidence is a set of failures. Two composed units break
    the suite, and no single re-opening could pass a gate that still judged
    the other: each was restored and the failing composition shipped. A
    pose whose failures are a strict subset of the tree's is progress: it
    is kept, and the next unit is posed against the fewer failures."""
    from capybase.composition_reopen import KEPT, try_reopen_composed
    orch, posed, also = _two_posed(
        tmp_path, gate=[False, True],
        gate_lines=[["test failed: other_check"], []])
    assert try_reopen_composed(orch, _result(posed, also)) is True
    assert len(orch.resolution_engine.asks) == 2
    assert posed.accepted.resolved_text == MERGED
    assert also.accepted.resolved_text == FIXED
    # the second pose was spliced with the first answer standing in it
    assert (tmp_path / PATH).read_text() == splice_all_resolutions(
        TWO_BLOCKS, [(SPAN, MERGED), (SPAN2, FIXED)])
    kept, = _events(orch, KEPT)
    assert kept["candidate"] == "model" and kept["units"] == ["lib.py:1:0"]
    assert "none new, 1 gone" in kept["reason"]
    attempts = [r for r in orch.records if r[0] == "attempt"]
    assert attempts == [("attempt", "lib.py:1:0", "accept"),
                        ("attempt", "lib.py:8:0", "accept")]


def test_a_pose_that_adds_a_failure_or_removes_none_is_not_kept(tmp_path):
    """Progress is a strict subset: a pose that adds a failure is not kept
    (its own test fixed, another broken), nor one that removes none."""
    from capybase.composition_reopen import KEPT, try_reopen_composed
    for lines in (["test failed: other_check", "test failed: a_new_one"],
                  ["test failed: clean_then_check", "test failed: other_check"]):
        orch, posed, also = _two_posed(
            tmp_path, gate=[False, True], gate_lines=[list(lines), []])
        assert try_reopen_composed(orch, _result(posed, also)) is True
        assert posed.accepted.resolved_text == UNION      # restored, as before
        assert also.accepted.resolved_text == FIXED
        assert _events(orch, KEPT) == []
        assert ("model", "gate", "the gate still fails") in _declines(orch)


def test_kept_progress_stands_when_no_pose_passes_the_gate(tmp_path):
    """The rung answers False — the gate did not pass — and the tree it
    leaves is the better one, with the gate's verdict on it: a later rung
    and the reason composed after judge that tree, not the one the rung
    entered on."""
    from capybase.composition_reopen import KEPT, try_reopen_composed
    unit = _unit()
    orch = _FakeOrch(tmp_path, evidence=tuple(TWO_FAILURES), gate=[False],
                     gate_lines=[["test failed: other_check"]],
                     on_disk=_spliced(UNION))
    ou = _accepted(unit, UNION, "combination_search")
    assert try_reopen_composed(orch, _result(ou)) is False
    assert (tmp_path / PATH).read_text() == _spliced(MERGED)
    assert ou.accepted.resolved_text == MERGED
    assert orch._last_gate_error_lines == ["test failed: other_check"]
    kept, = _events(orch, KEPT)
    assert "the gate still fails" in kept["reason"]
    assert [r for r in orch.records if r[0] == "attempt"] == [
        ("attempt", "lib.py:1:0", "accept")]


def _four_composed(tmp_path, *, base=None, engine=None):
    """Four composed units of one file. The suite's words at entry name
    nine failures; the rung reads the first eight to locate a unit, and
    they name one in the first unit alone — the line lying in the fourth
    stands ninth. So the first pose or mirror is kept (the gate then
    names the fourth's line alone, none new among all nine), and with
    the words moved the fourth is the located one. The gate passes the
    next candidate. The composed file holds the units' lines at 2-4,
    6-8, 10-12 and 14-16."""
    blocks, spans = _four_blocks()
    units = [_unit(f"lib.py:{span[0]}:0", span=span, original=blocks,
                   base=base) for span in spans]
    on_disk = splice_all_resolutions(blocks, [(span, UNION) for span in spans])
    orch = _FakeOrch(
        tmp_path, evidence=("lib.py:3:1: expected ';'",
                            *(f"test failed: check_{k}" for k in range(7)),
                            "lib.py:15:1: expected ';'"),
        verify=[True, True], gate=[False, True], on_disk=on_disk,
        gate_lines=[["lib.py:15:1: expected ';'"], []],
        engine=engine or _engine({"resolved_text": MERGED}))
    return (orch, [_accepted(u, UNION, "combination_search") for u in units])


def test_after_a_kept_pose_the_next_ask_goes_to_the_unit_the_gate_now_names(
        tmp_path):
    """Four composed units, and the step poses three. At entry the words
    the rung reads locate the first unit alone; its pose is kept — the
    gate's failures on that tree are a strict subset — and the one left
    lies in the fourth, past the three the entry order poses. The asks
    that follow walked that order still — the second and the third,
    neither named by a line now — and the fourth went unasked. After a
    keep the remaining order is derived again: on the kept tree's words,
    and within what the step has left to spend."""
    from capybase.composition_reopen import KEPT, try_reopen_composed
    orch, outcomes = _four_composed(tmp_path)
    eng = orch.resolution_engine
    replies = [json.dumps({"resolved_text": MERGED})] * 2

    def _complete(prompt, *, json_mode=False, max_tokens=None, **kw):
        eng.asks.append(prompt)
        return LLMResponse(text=replies.pop(0), finish_reason="stop")

    eng.raw_complete = _complete
    assert try_reopen_composed(orch, _result(*outcomes)) is True
    assert len(eng.asks) == 2
    assert [o.accepted.resolved_text for o in outcomes] == [
        MERGED, UNION, UNION, MERGED]
    kept, = _events(orch, KEPT)
    assert kept["candidate"] == "model" and kept["units"] == ["lib.py:2:0"]


def test_after_a_kept_mirror_the_next_mirror_is_the_unit_the_gate_now_names(
        tmp_path):
    """The mirrors walk the same order. A union kept on progress is
    followed by the mirror of the unit the remaining failure lies in,
    within the step's mirror budget — not by the next union of the
    entry order."""
    from capybase.composition_reopen import KEPT, REOPENED, try_reopen_composed
    orch, outcomes = _four_composed(tmp_path, base="", engine=_engine(REFUSAL))
    assert try_reopen_composed(orch, _result(*outcomes)) is True
    assert orch.resolution_engine.asks == []
    assert [o.accepted.resolved_text for o in outcomes] == [
        MERGED, UNION, UNION, MERGED]
    assert [p["units"] for p in _events(orch, KEPT)] == [["lib.py:2:0"]]
    assert [p["units"] for p in _events(orch, REOPENED)] == [["lib.py:23:0"]]


# ---------------------------------------------------------------------------
# a step with composed units in more than one file
# ---------------------------------------------------------------------------

OTHER = "other.py"


def _in_file(unit: ConflictUnit, path: str, unit_id: str) -> ConflictUnit:
    """The same conflict, in another file of the step."""
    return unit.model_copy(update={"path": path, "unit_id": unit_id})


def _two_files(tmp_path, **kw):
    """A step with two composed blocks in each of two files."""
    first, second, on_disk = _two_units()
    orch = _FakeOrch(tmp_path, on_disk=on_disk, **kw)
    (tmp_path / OTHER).write_text(on_disk)
    posed = [_accepted(u, UNION, "combination_search") for u in (
        first, second,
        _in_file(first, OTHER, "other.py:1:0"),
        _in_file(second, OTHER, "other.py:8:0"))]
    return orch, posed


def _gated_units(orch):
    """The units whose merge reached the gate, in the order they were
    posed."""
    from capybase.composition_reopen import DECLINED
    return [p["units"][0] for p in _events(orch, DECLINED)
            if p["candidate"] == "model" and p["stage"] == "gate"]


def test_the_step_poses_at_most_three_units_however_many_files_hold_them(tmp_path):
    """The cap is the step's. Two composed blocks in each of two files were
    four asks — each one model call and, when its answer compiles, one
    gate — where the contract says three."""
    from capybase.composition_reopen import MAX_POSED, try_reopen_composed
    orch, posed = _two_files(tmp_path, verify=[True] * 4, gate=[False] * 4)
    assert try_reopen_composed(orch, _result(*posed)) is False
    assert len(orch.resolution_engine.asks) == MAX_POSED
    assert (tmp_path / PATH).read_text() == _two_units()[2]
    assert (tmp_path / OTHER).read_text() == _two_units()[2]


def test_a_file_a_failing_line_locates_is_served_before_the_others(
        tmp_path, monkeypatch):
    """The step's asks are shared by its files, so they go where the suite
    pointed: a located unit in the second file, behind unlocated units of
    the first, was never asked."""
    import capybase.composition_reopen as mod
    monkeypatch.setattr(mod, "MAX_POSED", 1)
    # the second file's unit is composed lines 2-4; the line is inside it
    from capybase.composition_reopen import ORDERED, try_reopen_composed
    orch, posed = _two_files(tmp_path, verify=[True], gate=[False],
                             evidence=("other.py:3:1: expected ';'",))
    assert try_reopen_composed(orch, _result(*posed)) is False
    assert len(orch.resolution_engine.asks) == 1
    assert _gated_units(orch) == ["other.py:1:0"]
    # and the journal says why the second file went first
    served = [p for p in _events(orch, ORDERED)
              if p["reason"] == "a failing line lies in a unit of this file"]
    assert [p["path"] for p in served] == ["other.py"]


def test_a_file_a_failing_line_locates_only_in_the_judged_file_is_served_first(
        tmp_path, monkeypatch):
    """The order of the files read a fresh composition too. A pass had
    written twenty lines above the second file's blocks: in the file the
    suite judged, its line lies in that file's first unit; in a fresh
    composition it is too far from every unit to locate one. The files
    kept their order, and the step's one ask went to the first file."""
    import capybase.composition_reopen as mod
    monkeypatch.setattr(mod, "MAX_POSED", 1)
    from capybase.composition_reopen import ORDERED, try_reopen_composed
    first, second, _on_disk = _two_units()
    # the second file's first unit resolved to another text than the
    # rest: its run alone stands in that file
    judged = "# a pass wrote this\n" * 20 + splice_all_resolutions(
        TWO_BLOCKS, [(SPAN, MERGED), (SPAN2, UNION)])
    orch = _FakeOrch(tmp_path, on_disk=judged, verify=[True], gate=[False],
                     evidence=("other.py:23:1: expected ';'",),
                     engine=_engine({"resolved_text": MERGED + "    pass\n"}))
    (tmp_path / OTHER).write_text(judged)
    orch._seam_entry_file_shas = {
        OTHER: hashlib.sha1(judged.encode()).hexdigest()}
    posed = [
        _accepted(u, UNION, "combination_search") for u in
        (first, second, _in_file(second, OTHER, "other.py:8:0"))]
    posed.insert(2, _accepted(_in_file(first, OTHER, "other.py:1:0"),
                              MERGED, "combination_search"))
    assert try_reopen_composed(orch, _result(*posed)) is False
    assert len(orch.resolution_engine.asks) == 1
    assert _gated_units(orch) == ["other.py:1:0"]
    served = [p for p in _events(orch, ORDERED)
              if p["reason"] == "a failing line lies in a unit of this file"]
    assert [p["path"] for p in served] == ["other.py"]


def test_the_step_mirrors_at_most_two_unions_however_many_files_hold_them(tmp_path):
    """A mirror costs no model call and one gate when it compiles. Two
    unions in each of two files were four gates where the contract says
    two."""
    from capybase.composition_reopen import MAX_MIRRORED, try_reopen_composed
    blocks = [_unit(span=SPAN, original=TWO_BLOCKS, base=""),
              _unit("lib.py:8:0", span=SPAN2, original=TWO_BLOCKS, base="")]
    first, second, on_disk = _two_units()
    orch = _FakeOrch(tmp_path, on_disk=on_disk, verify=[True] * 4,
                     gate=[False] * 4, engine=_engine(REFUSAL))
    (tmp_path / OTHER).write_text(on_disk)
    posed = [_accepted(u, UNION, "combination_search") for u in (
        *blocks, _in_file(blocks[0], OTHER, "other.py:1:0"),
        _in_file(blocks[1], OTHER, "other.py:8:0"))]
    assert try_reopen_composed(orch, _result(*posed)) is False
    mirrors = [d for d in _declines(orch)
               if d == ("mirror", "gate", "the gate still fails")]
    assert len(mirrors) == MAX_MIRRORED


def test_a_splice_that_raises_declines_its_unit_not_the_rung(tmp_path, monkeypatch):
    """The re-pose poses units one at a time. A splice that raised — a span
    the candidate's lines cannot be placed in — ended every remaining ask
    of every file of the step: the rung was journaled as declined by an
    error. The unit's own splice is its own to fail; the next unit is
    still asked."""
    import capybase.composition_reopen as mod
    from capybase.composition_reopen import try_reopen_composed
    first, second, on_disk = _two_units()
    orch = _FakeOrch(tmp_path, verify=[True], gate=[True], on_disk=on_disk)
    posed = _accepted(first, UNION, "combination_search")
    also = _accepted(second, UNION, "combination_search")
    real = mod.splice_all_resolutions
    spliced = []

    def _once_bad(original, spans):
        spliced.append(spans)
        if len(spliced) == 1:
            raise ValueError("span no longer holds its marker")
        return real(original, spans)
    monkeypatch.setattr(mod, "splice_all_resolutions", _once_bad)
    assert try_reopen_composed(orch, _result(posed, also)) is True
    assert len(spliced) == 2
    assert posed.accepted.resolved_text == UNION
    assert also.accepted.resolved_text == MERGED
    assert _declines(orch) == [
        ("model", "splice", "ValueError: span no longer holds its marker")]


def test_a_mirror_splice_that_raises_declines_the_mirror_not_the_rung(
        tmp_path, monkeypatch):
    """The mirror costs no model call, and its splice was bare: one that
    raised — a span the mirrored lines cannot be placed in — reached the
    run loop's belt, and the step's asks ended with the unit never posed.
    The mirror's splice is the mirror's own to fail: it declines by name
    and the model's ask follows it."""
    import capybase.composition_reopen as mod
    from capybase.composition_reopen import try_reopen_composed
    woven = MERGED + "    pass\n"
    orch = _FakeOrch(tmp_path, verify=[True], gate=[True],
                     on_disk=_spliced(UNION),
                     engine=_engine({"resolved_text": woven}))
    ou = _accepted(_unit(base=""), UNION, "combination_search")
    real = mod.splice_all_resolutions
    spliced = []

    def _once_bad(original, spans):
        spliced.append(spans)
        if len(spliced) == 1:            # the mirror's; the model's follows
            raise ValueError("span no longer holds its marker")
        return real(original, spans)
    monkeypatch.setattr(mod, "splice_all_resolutions", _once_bad)
    assert try_reopen_composed(orch, _result(ou)) is True
    assert len(spliced) == 2
    assert ou.accepted.resolved_text == woven
    assert (tmp_path / PATH).read_text() == _spliced(woven)
    assert _declines(orch) == [
        ("mirror", "splice", "ValueError: span no longer holds its marker")]


def test_a_write_that_fails_half_way_puts_the_file_back(tmp_path, monkeypatch):
    """The gauntlet builds from disk, so a candidate is written for it. A
    write that failed half-way raised before the gauntlet's own try: the
    truncated file stood and nothing put the snapshot back. The write is
    inside that try now: the candidate declines as one that did not
    verify, and the pre-rung bytes return with the verdict."""
    from capybase.composition_reopen import try_reopen_composed
    from capybase.test_execution import gate_stash
    from tests.gate_verdict import gate_said
    before = _spliced(UNION)
    woven = MERGED + "    pass\n"
    orch = _FakeOrch(tmp_path, verify=[True, True], gate=[False, False],
                     on_disk=before, engine=_engine({"resolved_text": woven}))
    gate_said(orch, "test failed: a_value")
    entry = gate_stash(orch)
    real = Path.write_bytes
    writes = []

    def _half(self, data):
        writes.append(len(data))
        if len(writes) == 1:             # the mirror's or the model's candidate
            real(self, data[:len(data) // 2])
            raise OSError("no space left on device")
        return real(self, data)
    monkeypatch.setattr(Path, "write_bytes", _half)
    # the unit's union has a mirror: that candidate's write is the one
    # that fails, and the model's ask follows it
    ou = _accepted(_unit(base=""), UNION, "combination_search")
    assert try_reopen_composed(orch, _result(ou)) is False
    assert len(writes) > 1               # the rung went on; nothing escaped it
    assert (tmp_path / PATH).read_text() == before
    assert gate_stash(orch) == entry
    assert _declines(orch)[0] == ("mirror", "verify", "OSError: no space left on device")


def test_a_landing_write_that_fails_half_way_puts_the_file_back(
        tmp_path, monkeypatch):
    """The mirror passed the gauntlet, and the landing wrote it over the
    file before its own try: a write that failed half-way raised from
    there with the truncated file standing and no restore run. The write
    is inside the landing's try now: the rung declines by name, the
    pre-rung bytes are back with the verdict on them, and the unit keeps
    the resolution it had."""
    from capybase.composition_reopen import REOPENED, try_reopen_composed
    from capybase.test_execution import gate_stash
    from tests.gate_verdict import gate_said
    before = _spliced(UNION)
    woven = MERGED + "    pass\n"
    orch = _FakeOrch(tmp_path, verify=[True, True], gate=[False, False],
                     on_disk=before, engine=_engine({"resolved_text": woven}))
    gate_said(orch, "test failed: a_value")
    entry = gate_stash(orch)
    real = Path.write_bytes
    writes = []

    def _half(self, data):
        writes.append(len(data))
        if len(writes) == 3:             # the mirror's landing: its gauntlet
            real(self, data[:len(data) // 2])   # and restore came first
            raise OSError("no space left on device")
        return real(self, data)
    monkeypatch.setattr(Path, "write_bytes", _half)
    ou = _accepted(_unit(base=""), UNION, "combination_search")
    assert try_reopen_composed(orch, _result(ou)) is False
    assert (tmp_path / PATH).read_text() == before
    assert ou.accepted.resolved_text == UNION
    assert orch._micro_patched_paths == []
    assert gate_stash(orch) == entry
    assert _declines(orch) == [
        (None, "error", "OSError: no space left on device")]
    assert _events(orch, REOPENED) == []


def test_a_unit_declined_before_its_call_spends_none_of_the_steps_asks(tmp_path):
    """The cap counts the calls: a unit whose prompt could not be built
    never reached the model, and its place goes to another."""
    orch, posed = _two_files(tmp_path, verify=[True] * 4, gate=[False] * 4)

    from capybase.composition_reopen import try_reopen_composed
    def _build(unit):
        if unit is posed[0].unit:
            raise ValueError("no context")
        return ContextBundle(primary_text=unit.original_worktree_text)
    orch.context_builder = NS(build=_build)
    assert try_reopen_composed(orch, _result(*posed)) is False
    assert _gated_units(orch) == ["lib.py:8:0", "other.py:1:0", "other.py:8:0"]
    assert len(orch.resolution_engine.asks) == 3


# ---------------------------------------------------------------------------
# a unit the flow took from one side
# ---------------------------------------------------------------------------

TAKE = "deterministic_source_replayed_only"


def test_a_taken_sides_ask_says_that_it_is_that_side(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path, on_disk=_spliced(REP),
                     engine=_engine({"resolved_text": MERGED}))
    ou = _accepted(_unit(), REP, TAKE)
    try_reopen_composed(orch, _result(ou))
    prompt, block = _asked(orch)
    assert "That resolution is the REPLAYED side, verbatim." in block
    assert "Side obligations" in prompt and "CURRENT_UPSTREAM_SIDE body" in prompt


def test_a_taken_units_merge_lands_through_the_same_gate(tmp_path):
    from capybase.composition_reopen import REOPENED, WEAVE_PROVENANCE, try_reopen_composed
    orch = _FakeOrch(tmp_path, on_disk=_spliced(REP),
                     engine=_engine({"resolved_text": MERGED}))
    ou = _accepted(_unit(), REP, TAKE)
    assert try_reopen_composed(orch, _result(ou)) is True
    assert (tmp_path / PATH).read_text() == _spliced(MERGED)
    assert ou.accepted.provenance == WEAVE_PROVENANCE
    assert [p["units"] for p in _events(orch, REOPENED)] == [["lib.py:1:0"]]


def test_the_take_and_the_other_side_are_refused_as_answers(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    for answer, why in ((REP, "same_text"), (CUR, "side_echo")):
        orch = _FakeOrch(tmp_path, on_disk=_spliced(REP),
                         engine=_engine({"resolved_text": answer}))
        ou = _accepted(_unit(), REP, TAKE)
        assert try_reopen_composed(orch, _result(ou)) is False
        assert _declines(orch) == [("model", "reply", why)]


# ---------------------------------------------------------------------------
# the mirror of a union of two additions, judged before the model is asked
# ---------------------------------------------------------------------------

ADD_CUR = "    sqlite3ResolveSelfReference(pParse, pTab, pExpr);\n    if( pParse->nErr ) goto exit;\n"
ADD_REP = "    sqlite3StringToId(pExpr);\n"


def test_the_other_order_of_a_union_of_two_additions_is_derived():
    """sqlite-history-0060: both sides added lines where the base held
    none; the combination search shipped one order and the human's
    resolution is the other. Nothing in the inputs orders the two
    additions, so the other order is a candidate too."""
    from capybase.composition_reopen import mirror_union
    unit = _unit(cur=ADD_CUR, rep=ADD_REP, base="")
    mirror, order = mirror_union(unit, _accepted(unit, ADD_CUR + ADD_REP, "combination_search").accepted, "")
    assert mirror == ADD_REP + ADD_CUR and order == "deterministic_source_rep_cur"
    mirror, order = mirror_union(unit, _accepted(unit, ADD_REP + ADD_CUR, "combination_search").accepted, "")
    assert mirror == ADD_CUR + ADD_REP and order == "deterministic_source_cur_rep"


def test_a_text_that_is_not_such_a_union_has_no_mirror():
    from capybase.composition_reopen import mirror_union
    unit = _unit(base="")
    for text in (MERGED + "    pass\n", CUR, REP, "", CUR + REP + CUR):
        assert mirror_union(unit, _accepted(unit, text, "combination_search").accepted, "") is None


def test_no_mirror_without_the_base_region_or_where_the_base_held_lines():
    """A base line between the additions orders them, and an unknown base
    may hold one: the mirror is derived from an empty base region alone."""
    from capybase.composition_reopen import mirror_union
    union = _accepted(_unit(base=""), UNION, "combination_search")
    assert mirror_union(union.unit, union.accepted, None) is None
    unit = _unit(cur="    keep = 1\n" + CUR, rep="    keep = 1\n" + REP,
                 base="    keep = 1\n")
    cand = _accepted(unit, CUR + REP, "combination_search").accepted
    assert mirror_union(unit, cand, "    keep = 1\n") is None


def test_a_union_the_suite_rejected_is_mirrored_before_any_model_is_asked(tmp_path):
    from capybase.composition_reopen import REOPENED, try_reopen_composed
    unit = _unit(base="")
    orch = _FakeOrch(tmp_path, on_disk=_spliced(UNION))
    ou = _accepted(unit, UNION, "combination_search")
    assert try_reopen_composed(orch, _result(ou)) is True
    assert orch.resolution_engine.asks == []
    assert (tmp_path / PATH).read_text() == _spliced(MERGED)
    assert ou.accepted.resolved_text == MERGED
    assert ou.accepted.provenance == "deterministic_source_rep_cur"
    assert orch.records[0] == ("attempt", "lib.py:1:0", "accept")
    assert [p["candidate"] for p in _events(orch, REOPENED)] == ["mirror"]


def test_a_union_standing_fourth_in_its_file_is_mirrored(tmp_path):
    """A mirror costs no model call and was confined to the units the ask
    would pose: a union of two additions standing fourth or later in its
    file's order was never mirrored, though both mirror gates were unspent.
    The mirrors walk the whole order of the file; the step's mirror budget
    alone bounds them."""
    from capybase.composition_reopen import MAX_POSED, REOPENED, try_reopen_composed
    assert MAX_POSED < 4
    blocks, spans = _four_blocks()
    units = [_unit(f"lib.py:{span[0]}:0", span=span, original=blocks,
                   base="" if i == 3 else "    label = raw\n")
             for i, span in enumerate(spans)]
    # the first three held lines in their base region: no mirror is theirs
    on_disk = splice_all_resolutions(blocks, [(span, UNION) for span in spans])
    orch = _FakeOrch(tmp_path, on_disk=on_disk, engine=_engine(REFUSAL))
    posed = [_accepted(u, UNION, "combination_search") for u in units]
    assert try_reopen_composed(orch, _result(*posed)) is True
    assert orch.resolution_engine.asks == []
    assert posed[3].accepted.resolved_text == MERGED
    assert [p["candidate"] for p in _events(orch, REOPENED)] == ["mirror"]


def test_a_mirror_that_fails_the_gate_gives_way_to_the_model(tmp_path):
    from capybase.composition_reopen import REOPENED, try_reopen_composed
    unit = _unit(base="")
    orch = _FakeOrch(tmp_path, verify=[True, True], gate=[False, True],
                     on_disk=_spliced(UNION))
    ou = _accepted(unit, UNION, "combination_search")
    assert try_reopen_composed(orch, _result(ou)) is True
    assert _declines(orch) == [("mirror", "gate", "the gate still fails")]
    assert len(orch.resolution_engine.asks) == 1
    assert [p["candidate"] for p in _events(orch, REOPENED)] == ["model"]
    assert ou.accepted.provenance == "model_composition_reopen"


def test_a_mirror_that_does_not_compile_is_never_gated(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    woven = MERGED + "    pass\n"
    unit = _unit(base="")
    orch = _FakeOrch(tmp_path, verify=[False, True], on_disk=_spliced(UNION),
                     engine=_engine({"resolved_text": woven}))
    ou = _accepted(unit, UNION, "combination_search")
    assert try_reopen_composed(orch, _result(ou)) is True
    assert _declines(orch) == [("mirror", "verify", "build failed")]
    gates = [r for r in orch.records if r[:2] == ("gate", ("lib.py",))]
    assert [g[2] for g in gates] == [_spliced(woven)]       # the model's, not the mirror's


def test_a_mirror_that_lands_and_then_the_step_ends_leaves_the_union_out(tmp_path):
    """The mirror passes the gate: the model is not asked, and nothing of
    the union stands."""
    from capybase.composition_reopen import try_reopen_composed
    unit = _unit(base="")
    orch = _FakeOrch(tmp_path, on_disk=_spliced(UNION),
                     engine=_engine({"resolved_text": "    pass\n"}))
    ou = _accepted(unit, UNION, "combination_search")
    assert try_reopen_composed(orch, _result(ou)) is True
    assert "    pass" not in (tmp_path / PATH).read_text()


def test_without_a_known_base_region_no_mirror_is_tried(tmp_path):
    """The unit's base is a whole file and the region's own was not
    derived: the mirror is not derived from what is not known."""
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path)
    ou = _accepted(_unit(), UNION, "combination_search")
    try_reopen_composed(orch, _result(ou))
    assert not [d for d in _declines(orch) if d[0] == "mirror"]
    assert len(orch.resolution_engine.asks) == 1


# ---------------------------------------------------------------------------
# what the ask shows: the resolution the suite rejected, and where it failed
# ---------------------------------------------------------------------------

LINE = "lib.py:3:10: error: undefined name"


def _judged(tmp_path, on_disk: str | None = None, **kw):
    """An orchestrator whose file is the one the suite judged: the seam
    hashed it when it took the suite's words."""
    orch = _FakeOrch(tmp_path, on_disk=on_disk, **kw)
    orch._seam_entry_file_shas = {
        PATH: hashlib.sha1((tmp_path / PATH).read_bytes()).hexdigest()}
    return orch


def _asked(orch, n=0) -> tuple[str, str]:
    """``(prompt, block)`` of the n-th ask."""
    from capybase.composition_reopen import PREVIOUS_HEADING
    prompt = orch.resolution_engine.asks[n]
    return prompt, prompt[prompt.index(PREVIOUS_HEADING):
                          prompt.index("Your resolved_text REPLACES")]


def _row(tag: str, line: int, text: str, *, marked=False) -> str:
    return f"{tag:>2} {line:>6}| {'>>> ' if marked else ''}{text}"


def test_the_ask_shows_the_resolution_the_suite_rejected(tmp_path):
    """The ask is still the unit's resolve prompt — sides, obligations,
    file context, contract — and it ends with what the flow shipped for
    the conflict. The suite's words stand beside that resolution, once."""
    from capybase.composition_reopen import try_reopen_composed
    orch = _FakeOrch(tmp_path)
    ou = _accepted(_unit(), UNION, "combination_search")
    try_reopen_composed(orch, _result(ou))
    prompt, block = _asked(orch)
    assert "    if not label:" in block and "    label = label.strip()" in block
    assert "The flow resolved this conflict without a model" in block
    assert "CURRENT_UPSTREAM_SIDE body" in prompt and "Side obligations" in prompt
    assert "Surrounding file context" in prompt and "End with ONE ```json fenced" in prompt
    # the block closes the data; the intro only says the ask carries it
    assert prompt.index("Surrounding file context") < prompt.index(block[:40])
    assert prompt.index(block[:40]) < prompt.index("Your resolved_text REPLACES")
    assert prompt.index("That resolution is shown, with") < prompt.index(block[:40])
    assert prompt.count(EVIDENCE[0]) == 1 and EVIDENCE[0] in block
    assert "a_later_gates_line" not in prompt


def test_each_line_is_tagged_with_the_side_that_holds_it(tmp_path):
    """A resolution that is one side's lines reads as that at a glance."""
    from capybase.composition_reopen import try_reopen_composed
    orch = _judged(tmp_path)
    ou = _accepted(_unit(), UNION, "combination_search")
    try_reopen_composed(orch, _result(ou))
    _, block = _asked(orch)
    assert _row("C", 2, "    if not label:") in block
    assert _row("C", 3, "        raise ValueError") in block
    assert _row("R", 4, "    label = label.strip()") in block


def test_a_line_neither_side_holds_is_tagged_as_such(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _judged(tmp_path, on_disk=_spliced(CUR + "    pass\n"))
    ou = _accepted(_unit(), CUR + "    pass\n", "combination_search")
    try_reopen_composed(orch, _result(ou))
    _, block = _asked(orch)
    assert _row("-", 4, "    pass") in block


def test_the_line_the_suite_named_is_marked(tmp_path):
    """The suite names a line of this file and that line is one of the
    resolution's: the ask marks it, numbers it as the merged file does, and
    puts the suite's words beside it."""
    from capybase.composition_reopen import MARK, try_reopen_composed
    orch = _judged(tmp_path, evidence=(LINE,))
    ou = _accepted(_unit(), UNION, "combination_search")
    try_reopen_composed(orch, _result(ou))
    _, block = _asked(orch)
    assert _row("C", 3, "        raise ValueError", marked=True) in block
    assert block.count(MARK) == 1
    assert "at file line 3, inside this resolution" in block and LINE in block
    assert "the marked line" in block


def test_a_text_that_is_a_common_fragment_does_not_place_a_unit(tmp_path):
    """Where the file is not a fresh composition, a unit is placed by the
    one run of its lines in it. A line that is a fragment of many longer
    lines is not chased through the file: the search is bounded, and the
    unit stays unplaced rather than placed on a late guess."""
    from capybase.composition_reopen import _RUN_HITS, placements
    original = "x\n<<<<<<< A\nab\n=======\nc\n>>>>>>> B\ny\n"
    unit = _unit(cur="ab\n", rep="c\n", span=(1, 5), original=original)
    acc = [(unit, _accepted(unit, "ab\n", "deterministic_source_current_only").accepted)]
    judged = "z ab z\n" * _RUN_HITS + "ab\n"
    assert placements(original, acc, judged) == {}
    assert placements(original, acc, "z ab z\n" * 3 + "ab\n") == {"lib.py:1:0": 4}


def test_no_line_is_marked_when_the_file_is_not_the_one_the_suite_judged(tmp_path):
    """A line number in the suite's words is true of the file it judged.
    Without the seam's hash of that file — or when the file's bytes have
    moved on — no line is marked and the ask says so."""
    from capybase.composition_reopen import MARK, try_reopen_composed
    for orch in (_FakeOrch(tmp_path, evidence=(LINE,)),
                 _FakeOrch(tmp_path, evidence=(LINE,),
                           on_disk=_spliced(UNION) + "x = 1\n")):
        if (tmp_path / PATH).read_text().endswith("x = 1\n"):
            orch._seam_entry_file_shas = {
                PATH: hashlib.sha1(_spliced(UNION).encode()).hexdigest()}
        ou = _accepted(_unit(), UNION, "combination_search")
        try_reopen_composed(orch, _result(ou))
        _, block = _asked(orch)
        assert MARK not in block and "no line is marked" in block
        assert _row("C", 1, "    if not label:") in block   # numbered from its first line
        assert LINE in block


def test_a_line_of_another_file_is_not_marked(tmp_path):
    from capybase.composition_reopen import MARK, try_reopen_composed
    other = "src/other.c:7:1: error: duplicate case value"
    orch = _judged(tmp_path, evidence=(other,))
    ou = _accepted(_unit(), UNION, "combination_search")
    try_reopen_composed(orch, _result(ou))
    _, block = _asked(orch)
    assert MARK not in block and "The suite named no line of this file" in block
    assert other in block and "any line of it" in block


def test_a_failing_line_outside_the_resolution_is_shown_where_it_lies(tmp_path):
    from capybase.composition_reopen import MARK, try_reopen_composed
    orch = _judged(tmp_path, evidence=("lib.py:1:1: error: bad definition",))
    ou = _accepted(_unit(), UNION, "combination_search")
    try_reopen_composed(orch, _result(ou))
    _, block = _asked(orch)
    assert MARK not in block
    assert ("at file line 1, outside this resolution — a line this merge "
            "leaves as it is") in block
    assert "error: bad definition" in block
    assert "def make(label, raw):" in block      # the file's own line, shown


def test_a_failing_line_inside_another_resolved_conflict_is_said_to_be(tmp_path):
    """The line lies in the second block, so that unit is asked first; its
    answer does not compile, and the first unit's ask then says where the
    suite failed: not in this resolution."""
    from capybase.composition_reopen import try_reopen_composed
    first, second, on_disk = _two_units()
    orch = _judged(tmp_path, on_disk=on_disk, verify=[False, True],
                   evidence=("lib.py:6:1: error: in the second block",))
    try_reopen_composed(orch, _result(
        _accepted(first, UNION, "combination_search"),
        _accepted(second, UNION, "combination_search")))
    _, block = _asked(orch, 1)
    assert ("at file line 6, outside this resolution — inside another "
            "resolved conflict of this file") in block


def test_the_suites_words_are_grouped_by_the_line_they_name(tmp_path):
    """One line named eight times over is one entry: the merged file's line
    keeps the room a cascade of instantiations would have taken."""
    from capybase.composition_reopen import try_reopen_composed
    orch = _judged(tmp_path, evidence=tuple(
        f"lib.py:3:1: error: instantiation {i}" for i in range(8)))
    ou = _accepted(_unit(), UNION, "combination_search")
    try_reopen_composed(orch, _result(ou))
    _, block = _asked(orch)
    assert "named 8 times" in block
    assert "instantiation 0" in block and "instantiation 1" in block
    assert "instantiation 2" not in block
    assert block.count("error: instantiation") == 2


def test_a_resolution_whose_lines_are_not_in_the_judged_file_is_numbered_from_its_own(tmp_path):
    """A repair's text can differ from what the file holds line for line.
    Nothing is marked; the resolution is still shown, from its first line."""
    from capybase.composition_reopen import MARK, try_reopen_composed
    orch = _judged(tmp_path, on_disk=_spliced(UNION), evidence=(LINE,))
    ou = _accepted(_unit(), CUR + "    return raw\n", "combination_search")
    try_reopen_composed(orch, _result(ou))
    _, block = _asked(orch)
    assert MARK not in block and "numbered from its first line" in block
    assert _row("C", 1, "    if not label:") in block
    assert "at file line 3, outside this resolution" in block


def test_a_suite_that_named_nothing_is_said_to_have_named_none(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    orch = _judged(tmp_path, evidence=())
    ou = _accepted(_unit(), UNION, "combination_search")
    try_reopen_composed(orch, _result(ou))
    _, block = _asked(orch)
    assert "The suite named no test: it died before reporting one." in block


def test_the_block_is_never_trimmed(tmp_path):
    """The ask is accounted like the sides: a window too small for
    everything trims the file context, never the rejected resolution."""
    from capybase.composition_reopen import try_reopen_composed
    from capybase.conflict_model import TokenBudget
    eng = _engine({"resolved_text": MERGED})
    eng.config.context_window = 1900
    eng.token_budget = TokenBudget(total=1900, reserved_for_completion=200)
    orch = _FakeOrch(tmp_path, engine=eng)
    orch.context_builder = NS(build=lambda unit: ContextBundle(
        primary_text="x = 1\n" * 400))
    ou = _accepted(_unit(), UNION, "combination_search")
    try_reopen_composed(orch, _result(ou))
    prompt, block = _asked(orch)
    assert "    if not label:" in block and "    label = label.strip()" in block
    assert "Resolve the conflict again" in block and EVIDENCE[0] in block
    assert prompt.count("x = 1") < 400


#: a composition of sixty lines in a block of its own: each of its lines is
#: one line of the file, a0..a29 then b0..b29
_LONG_CUR = "".join(f"    a{i} = {i}\n" for i in range(30))
_LONG_REP = "".join(f"    b{i} = {i}\n" for i in range(30))
_LONG_ORIGINAL = ("def f():\n<<<<<<< A\n" + _LONG_CUR + "=======\n"
                  + _LONG_REP + ">>>>>>> B\n    return 1\n")
_LONG_LINE = "lib.py:41:5: error: no member"      # b9 = 9, the fortieth composed line


def _long(window: int):
    unit = _unit("lib.py:1:0", _LONG_CUR, _LONG_REP, span=(1, 63),
                 original=_LONG_ORIGINAL)
    on_disk = splice_all_resolutions(
        _LONG_ORIGINAL, [((1, 63), _LONG_CUR + _LONG_REP)])
    from capybase.conflict_model import TokenBudget
    eng = _engine({"resolved_text": "    return 2\n"})
    eng.config.context_window = window
    eng.token_budget = TokenBudget(total=window, reserved_for_completion=200)
    return unit, on_disk, eng


def test_the_whole_resolution_is_shown_when_the_ask_fits(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    unit, on_disk, eng = _long(window=8192)
    orch = _FakeOrch(tmp_path, on_disk=on_disk, engine=eng,
                     evidence=(_LONG_LINE,))
    orch._seam_entry_file_shas = {
        PATH: hashlib.sha1((tmp_path / PATH).read_bytes()).hexdigest()}
    try_reopen_composed(orch, _result(_accepted(unit, _LONG_CUR + _LONG_REP,
                                                "combination_search")))
    _, block = _asked(orch)
    assert "    a0 = 0" in block and "    b29 = 29" in block
    assert "lines not shown" not in block
    assert _row("R", 41, "    b9 = 9", marked=True) in block


def test_an_ask_too_long_for_the_window_shows_the_failing_lines_and_says_what_it_leaves(tmp_path):
    """The model's window is the smaller thing here, not the design: the
    resolution is shown whole when it fits and, when it does not, around the
    line the suite named — with the count of what was left out."""
    from capybase.composition_reopen import try_reopen_composed
    unit, on_disk, eng = _long(window=2600)
    orch = _FakeOrch(tmp_path, on_disk=on_disk, engine=eng,
                     evidence=(_LONG_LINE,))
    orch._seam_entry_file_shas = {
        PATH: hashlib.sha1((tmp_path / PATH).read_bytes()).hexdigest()}
    try_reopen_composed(orch, _result(_accepted(unit, _LONG_CUR + _LONG_REP,
                                                "combination_search")))
    _, block = _asked(orch)
    assert _row("R", 41, "    b9 = 9", marked=True) in block
    assert "(27 lines not shown)" in block and "(8 lines not shown)" in block
    assert "    a0 = 0" not in block and "    b29 = 29" not in block


def test_an_ask_that_fits_in_no_form_declines_over_the_window(tmp_path):
    from capybase.composition_reopen import try_reopen_composed
    unit, on_disk, eng = _long(window=2000)
    orch = _FakeOrch(tmp_path, on_disk=on_disk, engine=eng,
                     evidence=(_LONG_LINE,))
    orch._seam_entry_file_shas = {
        PATH: hashlib.sha1((tmp_path / PATH).read_bytes()).hexdigest()}
    assert try_reopen_composed(orch, _result(_accepted(
        unit, _LONG_CUR + _LONG_REP, "combination_search"))) is False
    assert _declines(orch) == [("model", "prompt", "prompt_over_window")]


def test_no_configured_window_declines_no_ask(tmp_path):
    """A config that states no context window states no cap: the ask is made
    whatever it weighs, and the reply's budget is the guard's own estimate
    or the configured maximum, whole. The guard read an unstated window as
    8192, and declined the ask over a window nobody named."""
    from capybase.composition_reopen import try_reopen_composed
    unit, on_disk, eng = _long(window=0)
    budgets = []
    inner = eng.raw_complete

    def _complete(prompt, *, json_mode=False, max_tokens=None, **kw):
        budgets.append(max_tokens)
        return inner(prompt, json_mode=json_mode, max_tokens=max_tokens, **kw)

    eng.raw_complete = _complete
    orch = _FakeOrch(tmp_path, on_disk=on_disk, engine=eng,
                     evidence=(_LONG_LINE,))
    orch.context_builder = NS(build=lambda u: ContextBundle(
        primary_text="x = 1\n" * 30_000))
    orch._seam_entry_file_shas = {
        PATH: hashlib.sha1((tmp_path / PATH).read_bytes()).hexdigest()}
    try_reopen_composed(orch, _result(_accepted(
        unit, _LONG_CUR + _LONG_REP, "combination_search")))
    assert "prompt_over_window" not in [d[2] for d in _declines(orch)]
    assert len(eng.asks) == 1
    assert budgets == [8192]            # the configured maximum, whole


def test_an_ask_is_fitted_to_the_guards_own_number(tmp_path):
    """The engine's reserve can be the smaller holdback: sides large enough
    leave less room than the reserve keeps. The fitter then makes room to
    the guard's number, and a unit whose context could give way is asked
    instead of declined over the window."""
    from capybase.composition_reopen import try_reopen_composed
    unit, on_disk, eng = _long(window=3400)
    orch = _FakeOrch(tmp_path, on_disk=on_disk, engine=eng)
    orch.context_builder = NS(build=lambda u: ContextBundle(
        primary_text="x = 1\n" * 400))
    orch._seam_entry_file_shas = {
        PATH: hashlib.sha1((tmp_path / PATH).read_bytes()).hexdigest()}
    try_reopen_composed(orch, _result(_accepted(unit, _LONG_CUR + _LONG_REP,
                                                "combination_search")))
    assert len(eng.asks) == 1 and "prompt_over_window" not in [
        p["reason"] for p in _declines(orch)]
    prompt = eng.asks[0]
    assert "    b9 = 9" in prompt and 0 < prompt.count("x = 1") < 400


def test_a_declined_pose_does_not_leave_its_verdict_standing(tmp_path):
    """A mirror's gate and a model's say their piece on files the rung then
    puts back. The verdict on the tree the rung entered on goes back with
    them, or the reason of an escalation reads a verdict about a tree that
    is gone."""
    from capybase.composition_reopen import try_reopen_composed
    from capybase.test_execution import gate_stash
    from tests.gate_verdict import gate_said

    unit = _unit(base="")
    orch = _FakeOrch(tmp_path, verify=[True, True], gate=[False, False],
                     on_disk=_spliced(UNION),
                     engine=_engine({"resolved_text": MERGED + "    pass\n"}))
    gate_said(orch, "test failed: the seam gate's words")
    entry = gate_stash(orch)

    def _micro_re_gate(result):
        gate_said(orch, "lib.py:9:9: error: a declined candidate's")
        orch._last_tests_compiler_indictment = False
        orch.records.append(("gate", (), ""))
        return False
    orch._micro_re_gate = _micro_re_gate
    assert try_reopen_composed(orch, _result(_accepted(unit, UNION, "combination_search"))) is False
    assert (tmp_path / PATH).read_text() == _spliced(UNION)
    assert gate_stash(orch) == entry


def test_the_seam_hashes_each_merged_file_with_the_suites_words(tmp_path):
    import inspect

    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._run_inner)
    entry = src.index("self._seam_entry_error_lines = list(")
    assert "self._seam_entry_file_shas = self._seam_file_shas(result)" in src[entry:entry + 600]
    assert "self._seam_entry_file_shas = {}" in inspect.getsource(
        Orchestrator._reset_step_state)
    (tmp_path / "lib.py").write_bytes(b"x = 1\n")
    stub = NS(git=NS(repo=str(tmp_path)),
              _step_merged_paths=lambda result, **kw: ["lib.py", "absent.py"])
    assert Orchestrator._seam_file_shas(stub, None) == {
        "lib.py": hashlib.sha1(b"x = 1\n").hexdigest()}


# ---------------------------------------------------------------------------
# through the real run loop
# ---------------------------------------------------------------------------

OK_LINE = "ALL TESTS PASSED"
SUITE = f"python3 -B check.py && echo {OK_LINE}"   # -B: no bytecode cache


def _repo(tmp_path: Path) -> Path:
    """Both sides insert lines at the same spot. The current side checks
    that a label is non-empty; the replayed side strips it first. The suite
    needs the strip BEFORE the check: each side alone fails it, the blind
    union (check, then strip) fails it, and the other order passes."""
    from tests.conftest import git
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "lib.py").write_text("def make(label, raw):\n    return raw\n")
    # the suite speaks TAP, so the gate's feed names the failed test
    (repo / "check.py").write_text(
        "import lib\n"
        "def raises(v):\n"
        "    try:\n"
        "        lib.make(v, 'x')\n"
        "        return False\n"
        "    except ValueError:\n"
        "        return True\n"
        "ok = raises('  ') and raises('') and lib.make('  y', 'x') == 'x'\n"
        "print('ok 1 - clean_then_check' if ok else 'not ok 1 - clean_then_check')\n"
        "raise SystemExit(0 if ok else 1)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-qb", "feat")
    (repo / "lib.py").write_text("def make(label, raw):\n" + REP + "    return raw\n")
    git(repo, "commit", "-qam", "feat: strip the label")
    git(repo, "checkout", "-q", "main")
    (repo / "lib.py").write_text("def make(label, raw):\n" + CUR + "    return raw\n")
    git(repo, "commit", "-qam", "main: reject an empty label")
    git(repo, "checkout", "-q", "feat")
    return repo


def _cfg() -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.journal.store_snapshots = False
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.tests.suite = SUITE
    cfg.tests.suite_ok = OK_LINE
    return cfg


class _Client:
    """Only the re-pose gets an answer; every other ask — a fresh resolve,
    a repair — is refused."""

    def __init__(self, answer: str) -> None:
        self.answer, self.reposes = answer, 0

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        from capybase.resolution_engine import SUITE_EVIDENCE_HEADING
        prompt = messages[-1]["content"] if messages else ""
        if SUITE_EVIDENCE_HEADING in prompt:
            self.reposes += 1
            return LLMResponse(text=json.dumps({"resolved_text": self.answer}))
        return LLMResponse(text=REFUSAL)


def _report_events(report):
    from tests.test_causal_repair_loop import _journal
    return _journal(report)


def test_the_run_loop_mirrors_a_union_the_suite_rejected(tmp_path):
    """Both sides insert lines at one spot and the suite needs the replayed
    side's line first. The union fails the suite; its mirror is judged
    before any model is asked, and lands."""
    from capybase.candidate_ref import promote_candidate, run_candidate_rebase
    from capybase.composition_reopen import REOPENED
    from capybase.resolution_engine import ResolutionEngine
    from tests.conftest import git

    cfg = _cfg()
    repo = _repo(tmp_path)
    client = _Client(REFUSAL)          # a model with nothing to offer
    report = run_candidate_rebase(
        cfg, repo, "main", resolution_engine=ResolutionEngine(cfg.model, client=client))
    assert report.would_succeed, report.summary()
    events = _report_events(report)
    (landed,) = [e["payload"] for e in events if e["event_type"] == REOPENED]
    assert landed["candidate"] == "mirror" and landed["units"] == ["lib.py:1:0"]
    assert client.reposes == 0         # the model was never asked to re-pose
    gates = [e["payload"] for e in events if e["event_type"] == "suite_gate"]
    assert gates[0]["outcome"] == "fail" and gates[-1]["outcome"] == "pass"
    assert promote_candidate(repo, approve=True).promoted
    shipped = git(repo, "show", "feat:lib.py").stdout
    assert shipped.index("label.strip()") < shipped.index("if not label:")


#: a conflict neither order of the additions resolves: only the replayed
#: line between the current side's two lets the suite pass
A1 = '    tmp = label + "!"\n'
A2 = '    if tmp != label + "!":\n        raise ValueError\n'
B = "    label = label.lower()\n"
INTERLEAVE = A1 + B + A2


def _repo_interleaved(tmp_path: Path) -> Path:
    """The current side adds two lines that compare the label with a copy
    taken before; the replayed side lowers the label. The suite rejects a
    label that had uppercase — which only the interleave does: each order
    of the two additions compares like with like and never raises."""
    from tests.conftest import git
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "lib.py").write_text("def make(label, raw):\n    return raw\n")
    (repo / "check.py").write_text(
        "import lib\n"
        "def raises(v):\n"
        "    try:\n"
        "        lib.make(v, 'x')\n"
        "        return False\n"
        "    except ValueError:\n"
        "        return True\n"
        "ok = raises('Ab') and not raises('ab') and lib.make('ab', 'x') == 'x'\n"
        "print('ok 1 - upper_is_rejected' if ok else 'not ok 1 - upper_is_rejected')\n"
        "raise SystemExit(0 if ok else 1)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-qb", "feat")
    (repo / "lib.py").write_text("def make(label, raw):\n" + B + "    return raw\n")
    git(repo, "commit", "-qam", "feat: lower the label")
    git(repo, "checkout", "-q", "main")
    (repo / "lib.py").write_text("def make(label, raw):\n" + A1 + A2 + "    return raw\n")
    git(repo, "commit", "-qam", "main: reject a label that changed case")
    git(repo, "checkout", "-q", "feat")
    return repo


def test_the_run_loop_reposes_a_composition_the_suite_rejected(tmp_path):
    """Neither order of the additions passes, so the mirror fails like the
    union; the model is then asked with the whole conflict, and its
    interleave lands."""
    from capybase.candidate_ref import promote_candidate, run_candidate_rebase
    from capybase.composition_reopen import REOPENED
    from capybase.resolution_engine import ResolutionEngine
    from tests.conftest import git

    cfg = _cfg()
    repo = _repo_interleaved(tmp_path)
    client = _Client(INTERLEAVE)
    report = run_candidate_rebase(
        cfg, repo, "main", resolution_engine=ResolutionEngine(cfg.model, client=client))
    assert report.would_succeed, report.summary()
    events = _report_events(report)
    names = [e["event_type"] for e in events]
    assert names.count(REOPENED) == 1 and client.reposes == 1
    (landed,) = [e["payload"] for e in events if e["event_type"] == REOPENED]
    assert landed["candidate"] == "model"
    declined = [(e["payload"]["candidate"], e["payload"]["reason"])
                for e in events if e["event_type"] == "composition_reopen_declined"]
    assert ("mirror", "the gate still fails") in declined
    # every rung before it ran and declined: both whole sides fail the suite
    fork = [i for i, n in enumerate(names) if n == "stall_coherence_decision"]
    assert fork and fork[0] < names.index(REOPENED)
    probes = [e["payload"] for e in events if e["event_type"] == "stall_frame_probe"]
    assert not any(p["passed"] for p in probes)
    gates = [e["payload"] for e in events if e["event_type"] == "suite_gate"]
    assert gates[-1]["outcome"] == "pass"
    assert promote_candidate(repo, approve=True).promoted
    shipped = git(repo, "show", "feat:lib.py").stdout
    assert shipped.index('tmp = label + "!"') < shipped.index("label.lower()")
    assert shipped.index("label.lower()") < shipped.index('if tmp != label + "!"')
    # the ask carried the rejected resolution in the file the suite judged:
    # the seam's hash of that file survived every earlier rung's restore,
    # and the block numbers its lines as the merged file does
    session = Path(report.state_path).parent / "session"
    asked = [p.read_text() for p in sorted((session / "prompts").glob("lib.py*"))]
    (repose,) = [t for t in asked if "PREVIOUS RESOLUTION OF THIS CONFLICT" in t]
    assert "The file the suite judged is not at hand" not in repose
    assert "could not be found in the file as the suite judged it" not in repose
    first = (_row("C", 2, '    tmp = label + "!"'),
             _row("R", 2, "    label = label.lower()"))
    assert any(row in repose for row in first), [ln for ln in repose.split("\n") if "|" in ln][
        [i for i, ln in enumerate(repose.split("\n")) if "PREVIOUS RESOLUTION" in ln][0]:][:6]


def _repo_two_breaks(tmp_path: Path) -> Path:
    """Two functions, far enough apart for two conflict blocks, with the
    same conflict in each: the current side checks that a label is
    non-empty, the replayed side strips it first. The suite checks both.
    The blind union in either function fails that function's test, so the
    composed file fails two, and no single re-posing can pass the gate
    while the other function still holds its union."""
    from tests.conftest import git
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "lib.py").write_text(
        "def make(label, raw):\n    return raw\n\n\n"
        "def pad(value, times):\n"
        "    out = []\n"
        "    for _ in range(times):\n"
        "        out.append(value)\n"
        "    return out\n\n\n"
        "def build(label, raw):\n    return raw\n")

    def raises(name, fn):
        return (f"def {name}(v):\n    try:\n        lib.{fn}(v, 'x')\n"
                "        return False\n    except ValueError:\n"
                "        return True\n")
    (repo / "check.py").write_text(
        "import lib\n" + raises("raises_make", "make")
        + raises("raises_build", "build")
        + "ok1 = raises_make('  ') and raises_make('')\n"
        "ok2 = raises_build('  ') and raises_build('')\n"
        "print('ok 1 - make_clean_then_check' if ok1 "
        "else 'not ok 1 - make_clean_then_check')\n"
        "print('ok 2 - build_clean_then_check' if ok2 "
        "else 'not ok 2 - build_clean_then_check')\n"
        "raise SystemExit(0 if ok1 and ok2 else 1)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-qb", "feat")
    (repo / "lib.py").write_text(
        "def make(label, raw):\n" + REP + "    return raw\n\n\n"
        "def pad(value, times):\n"
        "    out = []\n"
        "    for _ in range(times):\n"
        "        out.append(value)\n"
        "    return out\n\n\n"
        "def build(label, raw):\n" + REP + "    return raw\n")
    git(repo, "commit", "-qam", "feat: strip the labels")
    git(repo, "checkout", "-q", "main")
    (repo / "lib.py").write_text(
        "def make(label, raw):\n" + CUR + "    return raw\n\n\n"
        "def pad(value, times):\n"
        "    out = []\n"
        "    for _ in range(times):\n"
        "        out.append(value)\n"
        "    return out\n\n\n"
        "def build(label, raw):\n" + CUR + "    return raw\n")
    git(repo, "commit", "-qam", "main: reject the empty labels")
    git(repo, "checkout", "-q", "feat")
    return repo


def test_the_run_loop_keeps_a_repose_that_removes_one_of_two_failures(tmp_path):
    """Two composed units each break a different test. Each single-unit
    candidate alone left the gate failing on the other, so each was
    restored and the failing composition shipped. The first is progress
    (one failure where there were two, none new) and is kept; the second
    is judged against the one failure left and passes. Here the mirror of
    each union is the right merge, so no model is asked."""
    from capybase.candidate_ref import promote_candidate, run_candidate_rebase
    from capybase.resolution_engine import ResolutionEngine
    from tests.conftest import git

    kept_name, reopened_name = "composition_reopen_kept", "composition_reopened"
    cfg = _cfg()
    repo = _repo_two_breaks(tmp_path)
    client = _Client(MERGED)
    report = run_candidate_rebase(
        cfg, repo, "main", resolution_engine=ResolutionEngine(cfg.model, client=client))
    assert report.would_succeed, report.summary()
    events = _report_events(report)
    names = [e["event_type"] for e in events]
    assert names.count(kept_name) == 1 and names.count(reopened_name) == 1
    assert (names.index(kept_name) < names.index(reopened_name)
            and client.reposes == 0)
    [kept] = [e["payload"] for e in events if e["event_type"] == kept_name]
    assert kept["candidate"] == "mirror" and kept["units"] == ["lib.py:1:0"]
    assert "1 failures where the tree before had 2" in kept["reason"]
    [landed] = [e["payload"] for e in events
                if e["event_type"] == reopened_name]
    assert landed["candidate"] == "mirror" and landed["units"] == ["lib.py:1:1"]
    gates = [e["payload"] for e in events if e["event_type"] == "suite_gate"]
    assert gates[0]["outcome"] == "fail" and gates[-1]["outcome"] == "pass"
    assert sorted(gates[0]["failing"]) == [
        "test failed: build_clean_then_check",
        "test failed: make_clean_then_check"]

    def gate_before(event: str):
        """The gate's own event nearest before ``event``'s: the rung's
        rungs before it re-gate on their own candidates."""
        at = names.index(event)
        return events[max(i for i in range(at) if names[i] == "suite_gate")]["payload"]
    kept_gate = gate_before(kept_name)  # the tree the first mirror made
    assert kept_gate["outcome"] == "fail"
    assert kept_gate["failing"] == ["test failed: build_clean_then_check"]
    assert gate_before(reopened_name)["outcome"] == "pass"
    assert promote_candidate(repo, approve=True).promoted
    shipped = git(repo, "show", "feat:lib.py").stdout
    assert shipped.count("label = label.strip()") == 2
    assert shipped.count("if not label:") == 2
    assert shipped.index("label = label.strip()") < shipped.index("if not label:")


def test_the_run_loop_reposes_a_side_take_the_suite_rejected(tmp_path):
    """A one-line conflict neither side answers: the flow takes a side, the
    suite fails, the side-take reopen's flip and thin weave both fail, and
    the model is then asked with the whole conflict."""
    from capybase.candidate_ref import promote_candidate, run_candidate_rebase
    from capybase.composition_reopen import REOPENED
    from capybase.resolution_engine import ResolutionEngine
    from tests.test_side_take_reopen import _repo as _take_repo, _show

    class Client:
        """Only the re-pose gets an answer; the fresh resolve, the repairs
        and the side-take reopen's weave are all refused."""

        def __init__(self) -> None:
            self.reposes = 0

        def complete(self, messages, *, model, temperature, max_tokens, json_mode):
            from capybase.resolution_engine import SUITE_EVIDENCE_HEADING
            prompt = messages[-1]["content"] if messages else ""
            if SUITE_EVIDENCE_HEADING in prompt:
                self.reposes += 1
                return LLMResponse(text=json.dumps({"resolved_text": "    return 3\n"}))
            return LLMResponse(text=REFUSAL)

    cfg = _cfg()
    repo = _take_repo(tmp_path, expect=3)
    client = Client()
    report = run_candidate_rebase(
        cfg, repo, "main", resolution_engine=ResolutionEngine(cfg.model, client=client))
    assert report.would_succeed, report.summary()
    events = _report_events(report)
    assert [e["event_type"] for e in events].count(REOPENED) == 1 and client.reposes == 1
    take_rung = [e["payload"] for e in events if e["event_type"] == "side_take_reopen_declined"]
    assert take_rung                                  # that rung ran first, and declined
    assert promote_candidate(repo, approve=True).promoted
    assert "return 3" in _show(repo, "feat:lib.py")


def test_nothing_lands_when_the_model_refuses_the_repose(tmp_path):
    from capybase.candidate_ref import promote_candidate, run_candidate_rebase
    from capybase.composition_reopen import REOPENED
    from capybase.resolution_engine import ResolutionEngine

    cfg = _cfg()
    repo = _repo_interleaved(tmp_path)
    client = _Client("")
    report = run_candidate_rebase(
        cfg, repo, "main", resolution_engine=ResolutionEngine(cfg.model, client=client))
    assert not report.would_succeed
    events = _report_events(report)
    assert not [e for e in events if e["event_type"] == REOPENED]
    assert not promote_candidate(repo, approve=True).promoted


def test_a_kept_pose_moves_the_frame_the_next_ask_numbers_lines_in(tmp_path):
    """A pose the gate keeps changes the file. The next pose's prompt kept
    the file as it stood before the keep: it numbered the resolution's
    lines in that frame and marked the suite's line in it — a frame that
    no longer exists. After the keep the ask reads the kept file: the
    resolution is numbered where that file holds it, and the gate's
    words on it are the suite's words."""
    from capybase.composition_reopen import KEPT, MARK, try_reopen_composed
    # the first block's second line, in the file as the suite judged it:
    # the located block is asked first
    located = "lib.py:3:10: error: undefined name"
    orch, posed, also = _two_posed(
        tmp_path, gate=[False, True],
        gate_lines=[["test failed: other_check"], []],
        evidence=("test failed: other_check", located))
    orch._seam_entry_file_shas = {
        PATH: hashlib.sha1((tmp_path / PATH).read_bytes()).hexdigest()}
    # the kept answer is one line longer than the union it replaces, so
    # the second resolution moves down a line in the kept file
    replies = [json.dumps({"resolved_text": MERGED + "    pass\n"}),
               json.dumps({"resolved_text": FIXED})]

    def _complete(prompt, *, json_mode=False, max_tokens=None, **kw):
        orch.resolution_engine.asks.append(prompt)
        return LLMResponse(text=replies.pop(0), finish_reason="stop")

    orch.resolution_engine.raw_complete = _complete
    assert try_reopen_composed(orch, _result(posed, also)) is True
    assert len([1 for e, _p in orch.journal.events if e == KEPT]) == 1
    assert len(orch.resolution_engine.asks) == 2
    _, block = _asked(orch, 1)
    # the kept tree's words name no line of this file: none is marked
    assert MARK not in block and "any line of it" in block
    assert "test failed: other_check" in block
    assert located not in block       # a failure the kept tree no longer has
    # the resolution is numbered where the kept file holds it: one line
    # lower than in the file the suite judged at the seam
    assert _row("C", 6, "    if not label:") in block
    assert _row("C", 5, "    if not label:") not in block
    assert _row("C", 1, "    if not label:") not in block


def test_a_kept_pose_is_followed_by_asks_that_carry_the_gates_words_on_that_tree(
        tmp_path):
    """The gate that keeps a pose judged the kept tree, and its words are
    true of that tree: the failures it still has, and not the ones it no
    longer has. The asks that follow carried the seam's entry words — a
    failure the kept tree had fixed among them — and, with no words true
    of the kept file, placed none of its lines. The gate's words on the
    kept tree are the evidence from the keep on, and they mark lines in
    the kept file."""
    from capybase.composition_reopen import KEPT, MARK, try_reopen_composed
    # each block's second line, in the file as the suite judged it
    first_line = "lib.py:3:5: error: undefined name"
    second_line = "lib.py:6:5: error: undefined name"
    fixed = "test failed: clean_then_check"
    # the first block's answer is as long as what it replaces, and it
    # clears its own located line; the second block's stays
    orch, posed, also = _two_posed(
        tmp_path, gate=[False, True], gate_lines=[[second_line], []],
        evidence=(fixed, first_line, second_line))
    orch._seam_entry_file_shas = {
        PATH: hashlib.sha1((tmp_path / PATH).read_bytes()).hexdigest()}
    assert try_reopen_composed(orch, _result(posed, also)) is True
    assert len([1 for e, _p in orch.journal.events if e == KEPT]) == 1
    assert len(orch.resolution_engine.asks) == 2
    # before the keep the ask carries the seam's words, every failure
    _p, first = _asked(orch, 0)
    assert fixed in first and first_line in first and second_line in first
    assert _row("C", 3, "        raise ValueError", marked=True) in first
    # after it: the keeping gate's words, which mark the line in the kept
    # file
    _, block = _asked(orch, 1)
    assert second_line in block
    assert first_line not in block and fixed not in block
    assert MARK in block
    assert _row("C", 6, "        raise ValueError", marked=True) in block
    assert _row("C", 1, "    if not label:") not in block
