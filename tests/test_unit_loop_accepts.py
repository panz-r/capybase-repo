"""The unit loop's accept seats — pins.

The loop's contract, stated where the accepts live: the validation on
an outcome is the accepted text's own verdict, an accept marks the
journal with ``candidate_accepted`` the way its siblings do, and a
seat that declines by catching an exception records what it caught.
Synthetic code only; no corpus text.
"""

from types import SimpleNamespace as NS

from capybase.orchestrator import Orchestrator


class _RecJournal:
    def __init__(self):
        self.events = []
        self.fields = []          # (event, payload, kw) per emit
        self.swallowed = []

    def emit(self, event, payload, **kw):
        self.events.append((event, payload))
        self.fields.append((event, payload, kw))

    def emit_swallowed(self, exc, *, seat, path=None, **kw):
        self.swallowed.append((seat, exc))


def _orch(journal):
    orch = object.__new__(Orchestrator)
    orch.journal = journal
    orch.step = 1
    orch.config = NS(journal=NS(enabled=False, store_validations=False))
    orch._journal_validation = Orchestrator._journal_validation.__get__(orch)
    orch._note_swallowed = Orchestrator._note_swallowed.__get__(orch)
    return orch


def _unit():
    return NS(unit_id="src/cfg.py:u1", path="src/cfg.py")


def _engine(temps_text):
    """A stand-in resolution engine drawing one candidate per ask."""
    draws = []

    def propose(unit, context, temperature_override=None, n_samples=1):
        draws.append(temperature_override)
        text = temps_text.get(temperature_override)
        if text is None:
            return []
        return [NS(candidate_id=f"c{temperature_override}",
                   resolved_text=text)]

    standin = NS(propose=propose)
    standin.draws = draws
    return standin


_COMPILE_FAILURES = [NS(validator="compile_gate", message=None)]


# ----------------------------------------------------------- best-of-N seat

def test_best_of_n_seat_validates_like_its_siblings():
    """The best-of-N seat runs each drawn candidate through the shared
    verifier, journals the verdict, and hands a passing candidate to
    the accept seat. Before the fix the seat called a validator
    attribute that exists nowhere: the lookup raised, the bare
    ``except Exception: continue`` ate it, and the seat returned None
    on every entry — two model calls per entry and no accept possible."""
    journal = _RecJournal()
    orch = _orch(journal)
    unit = _unit()
    engine = _engine({0.4: "PASS_04"})
    orch.resolution_engine = engine
    verified = []

    def _verify(u, c, **k):
        verified.append(c.candidate_id)
        return NS(passed=(c.resolved_text == "PASS_04"),
                  hard_failures=[])

    orch.verification = NS(verify=_verify)
    pair = Orchestrator._r3_best_of_n(
        orch, unit, NS(), base_candidate=NS(),
        failures=_COMPILE_FAILURES)
    assert pair is not None, "best-of-N returned None: no accept possible"
    cand, validation = pair
    assert cand.resolved_text == "PASS_04"
    assert validation.passed
    assert engine.draws == [0.4]          # the passing draw wins immediately
    assert verified == ["c0.4"]
    kinds = [e[0] for e in journal.events]
    assert "candidate_validated" in kinds
    assert "r3_best_of_n_accept" in kinds


def test_best_of_n_seat_records_what_it_swallows():
    """A raise inside the seat is noted with ``_note_swallowed`` under
    the seat's name, not eaten silently."""
    journal = _RecJournal()
    orch = _orch(journal)
    unit = _unit()
    engine = _engine({0.4: "text a", 0.6: "text b"})
    orch.resolution_engine = engine

    def _verify(u, c, **k):
        raise RuntimeError("verifier exploded")

    orch.verification = NS(verify=_verify)
    pair = Orchestrator._r3_best_of_n(
        orch, unit, NS(), base_candidate=NS(),
        failures=_COMPILE_FAILURES)
    assert pair is None
    assert engine.draws == [0.4, 0.6]     # the swallow still falls through
    assert any(seat == "r3_best_of_n"
               for seat, _exc in journal.swallowed)


# ----------------------------------------------- F1 no-progress rescue accept

_BASE = "fn keep() {\n    done();\n}\n"
_CUR = _BASE + "cur_only();\n"
_REP = _BASE + "rep_only();\n"
_WT = (_BASE + "<<<<<<< OURS\ncur_only();\n=======\nrep_only();\n"
       ">>>>>>> THEIRS\n")


def _rust_unit():
    from capybase.conflict_model import ConflictSide, ConflictUnit
    return ConflictUnit(
        session_id="s", step_index=1, path="src/lib.rs", language="rust",
        unit_id="src/lib.rs:u1", marker_span=(3, 7),
        base=ConflictSide(label="BASE", text=_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=_CUR),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=_REP),
        original_worktree_text=_WT)


def _rescue_orch(journal, calls, recorded):
    """A bare orchestrator whose collaborators drive
    ``_resolve_unit_core_inner`` to the no-progress rescue: a candidate
    whose hard-failure signature repeats (line number shifts, the
    normalized shape does not), a risk engine that keeps retrying, and
    an F1 probe whose current side compiles cleanly."""
    orch = object.__new__(Orchestrator)
    orch.journal = journal
    orch.step = 1
    orch.config = NS(
        policy=NS(max_wall_time_per_unit_seconds=600.0,
                  max_retries_per_unit=3, cegis_convergence_threshold=2),
        routing=NS(enabled=False),
        model=NS(enable_self_consistency=False, two_pass=False,
                 diverse_sampling=False, temperature=0.2,
                 sampling_temperature=0.4, samples=1, samples_complex=None),
        journal=NS(enabled=False, store_validations=False,
                   store_prompts=False, store_candidates=False,
                   store_raw_responses=False),
        future=NS())
    orch._history_service = None
    orch._history_plan = None
    orch._future_obligation_validator = NS(
        set_obligations=lambda o: None)
    orch._set_future_obligations_prompt_block = lambda u: None
    orch.context_builder = NS(
        build=lambda u: NS(token_estimate=42, retrieval_scores=[],
                           retrieval_explanations=[]),
        last_retrieval_error=None)
    from capybase.conflict_model import CandidateResolution
    broken = CandidateResolution(
        candidate_id="broken", unit_id="u", model_name="fake",
        prompt_version="v",
        resolved_text="fn compute() {\n    let v = 1\n")

    def _propose(u, ctx, **k):
        return [broken]

    def _verify(u, c, **k):
        if (getattr(c, "prompt_version", "") or "") == "f1_noprogress_rescue":
            return NS(passed=True, hard_failures=[], warnings=[])
        calls["verify"] += 1
        fail = NS(validator="rustc", severity="error",
                  message="src/lib.rs:%d: error[E0308]: mismatched kinds"
                          % (11 * calls["verify"]))
        return NS(passed=False, hard_failures=[fail], warnings=[])

    def _verify_file(*a, **k):
        return NS(passed="cur_only" in (k.get("whole_text") or ""))

    orch.resolution_engine = NS(propose=_propose)
    orch.verification = NS(verify=_verify, verify_file=_verify_file)
    orch.risk = NS(decide=lambda *a, **k: NS(
        action="retry", reasons=[], required_followups=[]))
    orch.git = NS(repo="fake-repo")
    orch._f1_compile_clean_mech = NS(
        set_compiling_sides=lambda d, path=None: None)
    orch._pipeline = lambda: NS(execute=lambda stage, ctx: NS(
        action="takeover", mechanism="f1_compile_clean_takeover",
        metadata={"side": "current"}))
    orch._micro_stage_sides = lambda p: (
        {"current": _CUR, "replayed": _REP}, _BASE)
    orch._record_resolution_attempt = (
        lambda *a, **k: recorded.append((a, k)))
    orch._journal_validation = \
        Orchestrator._journal_validation.__get__(orch)
    orch._note_swallowed = Orchestrator._note_swallowed.__get__(orch)
    orch.cost_ledger = NS(totals=lambda: {"model_calls": 0})
    orch._validation_calls = 0
    orch._step_residual_count = lambda: 0
    orch._unit_obligation_count = lambda u: 0
    orch._shared_embedder = None
    return orch


def test_f1_noprogress_rescue_stamps_the_landed_sides_verdict():
    """The validation on the outcome is the accepted text's own. Before
    the fix the no-progress rescue returned with the REJECTED
    candidate's failed verdict still on ``outcome.validation`` — the
    experience store then recorded an accepted side-take labelled with
    the failed unit's features, and the coverage rollup folded those
    hard failures into the session sample."""
    journal = _RecJournal()
    calls = {"verify": 0}
    recorded = []
    orch = _rescue_orch(journal, calls, recorded)
    outcome = Orchestrator._resolve_unit_core_inner(
        orch, _rust_unit(),
        seed_failures=[NS(validator="rustc", severity="error",
                          message="seed: error")],
        wall_deadline=None, max_retries=2)
    assert outcome.mechanism == "f1_noprogress_rescue"
    assert (outcome.accepted is not None
            and outcome.accepted.prompt_version == "f1_noprogress_rescue")
    assert outcome.validation is not None, "no verdict stamped on the accept"
    assert outcome.validation.passed, (
        "the rejected candidate's failed verdict is still on the outcome")
    assert recorded and recorded[0][1]["validation"] is outcome.validation


def test_f1_noprogress_rescue_accept_stamps_retry_count():
    """The accept stamps the retry count like every other accept seat.
    The rescue fires from the no-progress guard — an outcome that took
    failed rounds to reach — so the count cannot legitimately read as
    the unstamped default: the feature vector and the memory record
    both reported "accepted in 0 retries" for it."""
    journal = _RecJournal()
    calls = {"verify": 0}
    recorded = []
    orch = _rescue_orch(journal, calls, recorded)
    outcome = Orchestrator._resolve_unit_core_inner(
        orch, _rust_unit(),
        seed_failures=[NS(validator="rustc", severity="error",
                          message="seed: error")],
        wall_deadline=None, max_retries=2)
    assert outcome.mechanism == "f1_noprogress_rescue"
    assert outcome.retry_count >= 1


# ----------------------------------------- the candidate_accepted event census
# Every accept seat in the loop marks the journal with
# ``candidate_accepted``; the funnel scripts count accepts through it. Each
# test below drives one accept seat and demands the event.

def _loop_orch(journal, *, verify, propose, micro_sides=None,
               threshold=2, max_retries=2):
    """A bare orchestrator whose collaborators drive
    ``_resolve_unit_core_inner``: a stub verifier, a stub engine, and
    the F1 probe plumbing (empty when the drive must not take over)."""
    orch = object.__new__(Orchestrator)
    orch.journal = journal
    orch.step = 1
    orch.config = NS(
        policy=NS(max_wall_time_per_unit_seconds=600.0,
                  max_retries_per_unit=3, cegis_convergence_threshold=threshold),
        routing=NS(enabled=False),
        model=NS(enable_self_consistency=False, two_pass=False,
                 diverse_sampling=False, temperature=0.2,
                 sampling_temperature=0.4, samples=1, samples_complex=None),
        journal=NS(enabled=False, store_validations=False,
                   store_prompts=False, store_candidates=False,
                   store_raw_responses=False),
        future=NS())
    orch.strictness = NS(strict=False, mode="off")
    orch._history_service = None
    orch._history_plan = None
    orch._future_obligation_validator = NS(
        set_obligations=lambda o: None)
    orch._set_future_obligations_prompt_block = lambda u: None
    orch.context_builder = NS(
        build=lambda u: NS(token_estimate=42, retrieval_scores=[],
                           retrieval_explanations=[]),
        last_retrieval_error=None)
    orch.resolution_engine = NS(propose=propose)
    orch.verification = NS(verify=verify, verify_file=verify)
    orch.risk = NS(decide=lambda *a, **k: NS(
        action="retry", reasons=[], required_followups=[]))
    orch.git = NS(repo="fake-repo")
    orch._f1_compile_clean_mech = NS(
        set_compiling_sides=lambda d, path=None: None)
    orch._pipeline = lambda: NS(execute=lambda stage, ctx: NS(
        action="takeover", mechanism="f1_compile_clean_takeover",
        metadata={"side": "current"}))
    orch._micro_stage_sides = micro_sides or (lambda p: ({}, ""))
    orch._record_resolution_attempt = (
        lambda *a, **k: recorded_for(journal).append((a, k)))
    orch._journal_validation = \
        Orchestrator._journal_validation.__get__(orch)
    orch._note_swallowed = Orchestrator._note_swallowed.__get__(orch)
    orch.cost_ledger = NS(totals=lambda: {"model_calls": 0})
    orch._validation_calls = 0
    orch._step_residual_count = lambda: 0
    orch._unit_obligation_count = lambda u: 0
    orch._shared_embedder = None
    return orch


_RECORDED = {}


def recorded_for(journal):
    return _RECORDED.setdefault(id(journal), [])


def _rust_marker_unit(metadata=None, path="src/lib.rs"):
    from capybase.conflict_model import ConflictSide, ConflictUnit
    return ConflictUnit(
        session_id="s", step_index=1, path=path, language="rust",
        unit_id="src/lib.rs:u1", marker_span=(3, 7),
        base=ConflictSide(label="BASE", text=_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=_CUR),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=_REP),
        original_worktree_text=_WT, structural_metadata=metadata or {})


def test_convergence_hatch_accept_emits_candidate_accepted():
    """The convergence escape hatch's accept carries the event its
    sibling accepts carry (and the outcome's retry count, which the
    memory record reads)."""
    from capybase.conflict_model import CandidateResolution
    cand = CandidateResolution(
        candidate_id="cycler", unit_id="u", model_name="fake",
        prompt_version="v", provenance="deterministic_structural",
        resolved_text="fn keep() {\n    done();\n}\ncur_only();\n")

    def _propose(u, ctx, **k):
        return [cand]

    advisory = NS(validator="both_sides_represented", detail={},
                  message="both sides represented")

    def _verify(u, c, **k):
        if getattr(c, "prompt_version", "") != "v":
            return NS(passed=True, hard_failures=[], warnings=[])
        return NS(passed=False, hard_failures=[], warnings=[advisory])

    journal = _RecJournal()
    recorded = recorded_for(journal)
    del recorded[:]
    orch = _loop_orch(
        journal, verify=_verify, propose=_propose,
        micro_sides=lambda p: ({"current": _CUR, "replayed": _REP}, _BASE))
    unit = _rust_marker_unit(
        metadata={"whole_file_sides": {"current": _CUR, "replayed": _REP}})
    outcome = Orchestrator._resolve_unit_core_inner(
        orch, unit, seed_failures=[NS(validator="rustc", severity="error",
                                      message="seed: error")],
        wall_deadline=None, max_retries=2)
    assert outcome.accepted is not None
    assert outcome.reason.startswith("convergence escape hatch")
    kinds = [e[0] for e in journal.events]
    assert "candidate_accepted" in kinds, kinds
    assert outcome.retry_count == 1, outcome.retry_count


def test_the_hatch_s_decline_names_an_unreadable_side_share():
    """The hatch declines before its share bar when the file's sides will
    not read. Its reason named the proof class alone: the note written
    for the unreadable sides was reassigned before any read. The census
    could not tell a proof-class refusal from a git-side abstention."""
    from capybase.conflict_model import CandidateResolution
    cand = CandidateResolution(
        candidate_id="cycler", unit_id="u", model_name="fake",
        prompt_version="v", provenance="plain_llm",
        resolved_text="fn keep() {\n    done();\n}\ncur_only();\n")

    def _propose(u, ctx, **k):
        return [cand]

    advisory = NS(validator="both_sides_represented", detail={},
                  message="both sides represented")

    def _verify(u, c, **k):
        if getattr(c, "prompt_version", "") != "v":
            return NS(passed=True, hard_failures=[], warnings=[])
        return NS(passed=False, hard_failures=[], warnings=[advisory])

    journal = _RecJournal()
    recorded = recorded_for(journal)
    del recorded[:]
    orch = _loop_orch(journal, verify=_verify, propose=_propose)
    outcome = Orchestrator._resolve_unit_core_inner(
        orch, _rust_marker_unit(),
        seed_failures=[NS(validator="rustc", severity="error",
                          message="seed: error")],
        wall_deadline=None, max_retries=2)
    assert outcome.accepted is None
    reasons = [k.get("reason") for _a, k in recorded
               if k.get("mechanism") == "convergence_escape_hatch"
               and k.get("decision") == "skip"]
    assert reasons, "the hatch recorded no decline"
    assert reasons[0].endswith("(side share unreadable)"), reasons[0]


def _stray_at_the_cap(resolved_text, messages):
    """Drive a header unit's loop to its retry cap on a candidate gcc
    refuses with ``messages[0]`` until its code line carries no stray
    ``@``. The candidate's text takes the marker block's place: its first
    line stands where the marker's first line was, the file's fourth (the
    span is 0-based), so the candidate's second line is the compiled
    file's line 5."""
    from capybase.conflict_model import CandidateResolution
    cand = CandidateResolution(
        candidate_id="stray", unit_id="u", model_name="fake",
        prompt_version="v", resolved_text=resolved_text)

    def _propose(u, ctx, **k):
        return [cand]

    calls = {"n": 0}

    def _verify(u, c, **k):
        text = c.resolved_text or ""
        if "//@" not in text:
            return NS(passed=True, hard_failures=[], warnings=[])
        calls["n"] += 1
        fail = NS(validator="gcc", severity="error",
                  message=messages[(calls["n"] - 1) % len(messages)])
        return NS(passed=False, hard_failures=[fail], warnings=[])

    journal = _RecJournal()
    recorded = recorded_for(journal)
    del recorded[:]
    orch = _loop_orch(journal, verify=_verify, propose=_propose,
                      threshold=3, max_retries=3)
    unit = _rust_marker_unit(path="src/loss.hpp")
    unit = unit.model_copy(update={"language": "cpp"})
    outcome = Orchestrator._resolve_unit_core_inner(
        orch, unit, seed_failures=[NS(validator="gcc", severity="error",
                                      message="seed: error")],
        wall_deadline=None, max_retries=3)
    return outcome, journal


def test_header_stray_char_repair_accept_emits_candidate_accepted():
    """The header-cap stray-character repair's accept carries the
    event. gcc names the line, with and without its preamble."""
    strays = ["loss.hpp:5:5: error: stray '@' in program",
              "In function 'int f()':\nloss.hpp:5:5: error: "
              "stray '@' in program"]
    outcome, journal = _stray_at_the_cap(
        "int f() {\n    //@\n#\n    return 1;\n}\n", strays)
    assert outcome.accepted is not None
    assert outcome.reason.startswith("deterministic header repair")
    assert outcome.accepted.resolved_text == (
        "int f() {\n    //\n#\n    return 1;\n}\n")
    kinds = [e[0] for e in journal.events]
    assert "candidate_accepted" in kinds, kinds


def test_header_stray_repair_leaves_the_other_occurrences_alone():
    """A header at its retry cap: the candidate carries a stray '@' on
    one line and the same character in a comment on another. The repair
    removed every copy from the whole text — annotations, doc tags and
    comments went with the flagged one; the re-verify passed, because the
    damage is in what the compiler does not read; and the accept recorded
    a repair. It removes the first occurrence on the line gcc named, as
    the deterministic repair rung does."""
    outcome, _journal = _stray_at_the_cap(
        "int f() {\n"
        "    return 1;//@\n"
        "}\n"
        "/* write to ops@example.com */\n",
        ["loss.hpp:5:5: error: stray '@' in program"])
    assert outcome.accepted is not None
    assert outcome.reason.startswith("deterministic header repair")
    assert outcome.accepted.resolved_text == (
        "int f() {\n"
        "    return 1;//\n"
        "}\n"
        "/* write to ops@example.com */\n")


def test_shatter_rescue_accept_emits_event_and_attempt_record():
    """The context-shattering rescue's accept carries the event and
    rides the attribution funnel's attempt record."""
    from capybase.conflict_model import CandidateResolution
    broken = CandidateResolution(
        candidate_id="broken", unit_id="u", model_name="fake",
        prompt_version="v", resolved_text="fn compute() {\n    let v = 1\n")
    fixed = CandidateResolution(
        candidate_id="shatter-fix", unit_id="u", model_name="fake",
        prompt_version="v",
        resolved_text="fn keep() {\n    done();\n}\ncur_only();\n")

    def _propose(u, ctx, **k):
        return [fixed] if k.get("shatter") else [broken]

    calls = {"n": 0}

    def _verify(u, c, **k):
        if c.candidate_id == "shatter-fix":
            return NS(passed=True, hard_failures=[], warnings=[])
        calls["n"] += 1
        fail = NS(validator="rustc", severity="error",
                  message="src/lib.rs:%d: error[E0308]: mismatched kinds"
                          % (11 * calls["n"]))
        return NS(passed=False, hard_failures=[fail], warnings=[])

    journal = _RecJournal()
    recorded = recorded_for(journal)
    del recorded[:]
    orch = _loop_orch(journal, verify=_verify, propose=_propose)
    outcome = Orchestrator._resolve_unit_core_inner(
        orch, _rust_marker_unit(),
        seed_failures=[NS(validator="rustc", severity="error",
                          message="seed: error")],
        wall_deadline=None, max_retries=2)
    assert outcome.accepted is not None
    assert outcome.accepted.candidate_id == "shatter-fix"
    kinds = [e[0] for e in journal.events]
    assert "candidate_accepted" in kinds, kinds
    assert any(k.get("mechanism") == "shattered_repair"
               for _a, k in recorded), recorded


def test_f1_noprogress_rescue_accept_emits_candidate_accepted():
    """The F1 no-progress takeover's accept carries the event."""
    journal = _RecJournal()
    recorded = recorded_for(journal)
    del recorded[:]
    calls = {"verify": 0}
    recorded[:] = []

    def _verify(u, c, *a, **k):
        if (getattr(c, "prompt_version", "") or "") == "f1_noprogress_rescue":
            return NS(passed=True, hard_failures=[], warnings=[])
        calls["verify"] += 1
        fail = NS(validator="rustc", severity="error",
                  message="src/lib.rs:%d: error[E0308]: mismatched kinds"
                          % (11 * calls["verify"]))
        return NS(passed=False, hard_failures=[fail], warnings=[])

    from capybase.conflict_model import CandidateResolution
    broken = CandidateResolution(
        candidate_id="broken", unit_id="u", model_name="fake",
        prompt_version="v", resolved_text="fn compute() {\n    let v = 1\n")

    def _propose(u, ctx, **k):
        return [broken]

    orch = _loop_orch(
        journal, verify=_verify, propose=_propose,
        micro_sides=lambda p: ({"current": _CUR, "replayed": _REP}, _BASE))
    outcome = Orchestrator._resolve_unit_core_inner(
        orch, _rust_marker_unit(),
        seed_failures=[NS(validator="rustc", severity="error",
                          message="seed: error")],
        wall_deadline=None, max_retries=2)
    assert outcome.mechanism == "f1_noprogress_rescue"
    kinds = [e[0] for e in journal.events]
    assert "candidate_accepted" in kinds, kinds


def test_p2_whole_side_fallback_emits_candidate_accepted():
    """The phase-2 whole-side fallback's accept carries the event its
    empty-fast-fail sibling emits beside its own arm event."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    unit = ConflictUnit(
        session_id="s", step_index=1, path="src/lib.rs", language="rust",
        unit_id="src/lib.rs:u1", marker_span=None,
        base=ConflictSide(label="BASE", text=_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=_CUR),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=_REP),
        original_worktree_text=_CUR)

    def _verify(u, c, *a, **k):
        whole = k.get("whole_text")
        return NS(passed=(whole is not None and "cur_only" in whole),
                  hard_failures=[], warnings=[])

    journal = _RecJournal()
    recorded = recorded_for(journal)
    del recorded[:]
    orch = object.__new__(Orchestrator)
    orch.journal = journal
    orch.step = 1
    orch.strictness = NS(strict=False, mode="off")
    orch.git = NS(repo="fake-repo")
    orch.verification = NS(verify=_verify, verify_file=_verify)
    orch._micro_stage_sides = lambda p: (
        {"current": _CUR, "replayed": _REP}, _BASE)
    orch._record_resolution_attempt = (
        lambda *a, **k: recorded.append((a, k)))
    outcome = Orchestrator._empty_fast_fail_recovery(orch, unit, NS())
    assert outcome is not None
    assert outcome.mechanism == "p2_whole_side_fallback"
    kinds = [e[0] for e in journal.events]
    assert "p2_wholeside_accept" in kinds
    assert "candidate_accepted" in kinds, kinds


# ----------------------------------------------- the file-wall escalation

def test_file_wall_deadline_escalation_routes_through_the_stop_path():
    """The file-level wall-deadline escalation goes through
    ``_stop_decision`` — the ONE auditable stop path — with the same
    budget-class facts the unit wall-budget arm beside it passes.
    Before the fix it escalated with only a candidate_rejected event:
    the one escalation in the loop with no stop_decision row."""
    from capybase.conflict_model import CandidateResolution
    cand = CandidateResolution(
        candidate_id="broken", unit_id="u", model_name="fake",
        prompt_version="v", resolved_text="fn compute() {\n    let v = 1\n")

    def _propose(u, ctx, **k):
        return [cand]

    calls = {"verify": 0}

    def _verify(u, c, *a, **k):
        calls["verify"] += 1
        fail = NS(validator="rustc", severity="error",
                  message="src/lib.rs:%d: error[E0308]: mismatched kinds"
                          % (11 * calls["verify"]))
        return NS(passed=False, hard_failures=[fail], warnings=[])

    journal = _RecJournal()
    recorded = recorded_for(journal)
    del recorded[:]
    orch = _loop_orch(journal, verify=_verify, propose=_propose)
    stops = []
    orch._stop_decision = lambda unit, **facts: stops.append(facts)
    outcome = Orchestrator._resolve_unit_core_inner(
        orch, _rust_marker_unit(),
        seed_failures=[NS(validator="rustc", severity="error",
                          message="seed: error")],
        wall_deadline=0.0, max_retries=2)
    assert outcome.escalated, outcome.reason
    assert "file-level wall deadline" in outcome.reason
    assert stops, "no stop_decision row: the stop path was bypassed"
    assert stops[0]["budget_exhausted"] is True
    assert stops[0]["eligible"] == ("llm",)


def test_unit_wall_record_counts_both_verify_terms(monkeypatch):
    """The unit wall's trigger leaves two verify times out of the unit's
    elapsed: the loop's own and the pre-LLM resolvers'. The record — the
    reason's "excl. Ns verify", the event's verify_seconds and its
    effective_seconds — counted the loop's alone, so on a unit whose
    pre-LLM resolvers verified it overstated the elapsed that fired by
    exactly the other term. The loop reads a controlled clock here: each
    model ask is 30 s, the pre-LLM resolvers' verified time (written by
    seats this harness does not run) stands at 30 s from the first ask."""
    import time

    from capybase.conflict_model import CandidateResolution
    cand = CandidateResolution(
        candidate_id="broken", unit_id="u", model_name="fake",
        prompt_version="v", resolved_text="fn compute() {\n    let v = 1\n")
    real_monotonic = time.monotonic
    clock = {"ahead": 0.0}
    monkeypatch.setattr(
        time, "monotonic", lambda: real_monotonic() + clock["ahead"])

    def _propose(u, ctx, **k):
        clock["ahead"] += 30.0
        if getattr(orch, "_unit_verify_time", None) == 0.0:
            orch._unit_verify_time = 30.0
        return [cand]

    calls = {"verify": 0}

    def _verify(u, c, *a, **k):
        calls["verify"] += 1
        fail = NS(validator="rustc", severity="error",
                  message="src/lib.rs:%d: error[E0308]: mismatched kinds"
                          % (11 * calls["verify"]))
        return NS(passed=False, hard_failures=[fail], warnings=[])

    journal = _RecJournal()
    recorded = recorded_for(journal)
    del recorded[:]
    orch = _loop_orch(journal, verify=_verify, propose=_propose,
                      threshold=50, max_retries=20)
    orch.config.policy.max_wall_time_per_unit_seconds = 25.0
    outcome = Orchestrator._resolve_unit_core_inner(
        orch, _rust_marker_unit(),
        seed_failures=[NS(validator="rustc", severity="error",
                          message="seed: error")],
        wall_deadline=None, max_retries=20)
    assert outcome.escalated and "wall-time budget" in outcome.reason
    assert "excl. 30s verify" in outcome.reason
    fired = [p for e, p in journal.events
             if e == "candidate_rejected" and p.get("via") == "wall_time"]
    assert len(fired) == 1, journal.events
    assert fired[0]["verify_seconds"] == 30.0
    assert fired[0]["effective_seconds"] == 30.0
    assert fired[0]["wall_seconds"] == 60.0


# ------------------------------------- the routing shadow's evidence inputs

_EVIDENCE = {"semantic_counterexamples": ["the take dropped the retry guard"]}


def test_unit_loop_routing_shadow_carries_the_evidence():
    """The unit loop's v0 shadow row is computed from the same
    evidence inputs the row's own state key digests. With a semantic
    counterexample discovered on the unit, v0's choice from the state
    is the semantic repair -- not the fallback tier the evidence-blind
    features produce."""
    journal = _RecJournal()
    recorded = recorded_for(journal)
    del recorded[:]
    calls = {"verify": 0}

    def _verify(u, c, *a, **k):
        calls["verify"] += 1
        fail = NS(validator="rustc", severity="error",
                  message="src/lib.rs:%d: error[E0308]: mismatched kinds"
                          % (11 * calls["verify"]))
        return NS(passed=False, hard_failures=[fail], warnings=[])

    from capybase.conflict_model import CandidateResolution
    cand = CandidateResolution(
        candidate_id="broken", unit_id="u", model_name="fake",
        prompt_version="v", resolved_text="fn compute() {\n    let v = 1\n")

    def _propose(u, ctx, **k):
        return [cand]

    orch = _loop_orch(journal, verify=_verify, propose=_propose)
    Orchestrator._resolve_unit_core_inner(
        orch, _rust_marker_unit(metadata=_EVIDENCE),
        seed_failures=[NS(validator="rustc", severity="error",
                          message="seed: error")],
        wall_deadline=None, max_retries=1)
    shadows = [p for e, p in journal.events if e == "routing_shadow"]
    assert shadows, "no routing_shadow row journaled"
    assert shadows[0]["v0_choice"] == "semantic_repair", shadows[0]
    assert "counterexample" in shadows[0]["v0_reason"]


def test_cascade_seam_routing_shadow_carries_the_evidence():
    """The cascade seam's v0 shadow row: same contract, same
    evidence."""
    journal = _RecJournal()
    recorded = recorded_for(journal)
    del recorded[:]
    orch = object.__new__(Orchestrator)
    orch.journal = journal
    orch.step = 1
    orch._v1_snapshot = None
    orch.cost_ledger = NS(totals=lambda: {"model_calls": 0})
    orch._validation_calls = 0
    orch._step_residual_count = lambda: 0
    orch._unit_obligation_count = lambda u: 0
    out = Orchestrator._cascade_mechanism(
        orch, "structural_resolve", lambda u: None,
        _rust_marker_unit(metadata=_EVIDENCE))
    assert out is None                    # the mechanism declined; shadow ran
    shadows = [p for e, p in journal.events if e == "routing_shadow"]
    assert shadows, "no routing_shadow row journaled"
    assert shadows[0]["v0_choice"] == "semantic_repair", shadows[0]
    assert "counterexample" in shadows[0]["v0_reason"]


# --------------------------------------- the audit vocabulary's one name

def test_wrong_phase_gate_rows_carry_the_attempt_name_and_the_unit():
    """The wrong-phase mechanism_considered rows carry the attempt
    spelling the vocabulary's other rows carry, and the unit's
    attribution. Before the fix the gate row carried the fn spelling
    — for the portfolio, a name no attempt ever carries — with no
    path/unit_id: the only unattributable rows in that vocabulary."""
    journal = _RecJournal()
    recorded = recorded_for(journal)
    del recorded[:]
    calls = {"verify": 0}

    def _verify(u, c, *a, **k):
        calls["verify"] += 1
        fail = NS(validator="rustc", severity="error",
                  message="src/lib.rs:%d: error[E0308]: mismatched kinds"
                          % (11 * calls["verify"]))
        return NS(passed=False, hard_failures=[fail], warnings=[])

    from capybase.conflict_model import CandidateResolution
    cand = CandidateResolution(
        candidate_id="broken", unit_id="u", model_name="fake",
        prompt_version="v", resolved_text="fn compute() {\n    let v = 1\n")

    def _propose(u, ctx, **k):
        return [cand]

    orch = _loop_orch(journal, verify=_verify, propose=_propose)
    Orchestrator._resolve_unit_core_inner(
        orch, _rust_marker_unit(),
        seed_failures=[NS(validator="rustc", severity="error",
                          message="seed: error")],
        wall_deadline=None, max_retries=1)
    rows = [(p, kw) for (e, p, kw) in journal.fields
            if e == "mechanism_considered"]
    assert rows, "no wrong-phase gate rows journaled"
    for payload, kw in rows:
        assert payload["mechanism"] != "source_portfolio", payload
        assert kw.get("path") == "src/lib.rs", (payload, kw)
        assert kw.get("unit_id") == "src/lib.rs:u1", (payload, kw)
    assert any(p["mechanism"] == "source_candidate_portfolio"
               for p, _kw in rows), [p for p, _k in rows]


def test_the_search_declines_under_its_bracket_name():
    """The hard-conflict skip decline names the mechanism the way its
    bracket does. Before the fix the decline row carried one name
    while every attempt row for the same mechanism carried the other
    — one mechanism, two names in the audit."""
    journal = _RecJournal()
    recorded = recorded_for(journal)
    del recorded[:]
    calls = {"verify": 0}

    def _verify(u, c, *a, **k):
        calls["verify"] += 1
        fail = NS(validator="rustc", severity="error",
                  message="src/lib.rs:%d: error[E0308]: mismatched kinds"
                          % (11 * calls["verify"]))
        return NS(passed=False, hard_failures=[fail], warnings=[])

    from capybase.conflict_model import CandidateResolution
    cand = CandidateResolution(
        candidate_id="broken", unit_id="u", model_name="fake",
        prompt_version="v", resolved_text="fn compute() {\n    let v = 1\n")

    def _propose(u, ctx, **k):
        return [cand]

    orch = _loop_orch(journal, verify=_verify, propose=_propose)
    orch._cascade_mechanism = lambda name, fn, unit: None
    orch._route_first = lambda unit: None
    orch.config.routing.enabled = True
    orch._classification_band = lambda u: "hard"
    Orchestrator._resolve_unit_core_inner(
        orch, _rust_marker_unit(), seed_failures=None,
        wall_deadline=None, max_retries=1)
    declines = [(p, kw) for (e, p, kw) in journal.fields
                if e == "combination_declined"]
    assert declines, "the hard-band skip decline did not run"
    assert any(k.get("mechanism") == "combination_search"
               for _p, k in recorded), [(k.get("mechanism"),)
                                        for _a, k in recorded]
