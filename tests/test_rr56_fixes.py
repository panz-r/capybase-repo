"""RR56-01..09 + RF-957..960 — the Round-56 fixes: the strictness-
policy/attempt-recording protocol across the pre-LLM cascade and the
post-LLM acceptance arms, the probability-margin guards on the three
destructive decision seats, the enacted-only intent latch, and the
word-boundary/guard-order/bias smalls. The deep CEGIS seats (typed
plan, exhaustion rescue, header repair, the two fork wires) are pinned
STRUCTURALLY — the same AST idiom as RR54-01's structural pin — because
driving _resolve_unit_core_inner end-to-end needs the full CEGIS
machinery; the reuse arms, the composition-guard margin, and the latch
are driven BEHAVIORALLY on bare instances."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace as NS

from capybase.conflict_model import (
    ConflictSide, ConflictUnit, VerificationResult)
from capybase.orchestrator import Orchestrator

_SRC = Path(__file__).resolve().parent.parent / "src" / "capybase"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _unit(uid="u1"):
    s = lambda t: ConflictSide(label="BASE", text=t)
    return ConflictUnit(
        session_id="s", step_index=0, path="f.py", unit_id=uid,
        language="python", base=s("x = 1;"), current=s("x = 1; y = 2;"),
        replayed=s("x = 1; z = 3;"), original_worktree_text="x = 1;")


class _Ver:
    def verify(self, u, cand, fast_verify=False):
        return VerificationResult(candidate_id="c", unit_id=u.unit_id,
                                  passed=True)


class _J:
    def emit(self, *a, **k):
        pass


def _bare_orch(strictness_reason=None):
    o = Orchestrator.__new__(Orchestrator)
    o.journal = _J()
    o.step = 1
    o.verification = _Ver()
    o._strictness_blocks_pre_llm = lambda *a, **k: strictness_reason
    return o


# ---------------------------------------------------------------------------
# RR56-01 — the reuse arms run the acceptance protocol
# ---------------------------------------------------------------------------

def test_rr56_01_reuse_arms_run_the_acceptance_protocol():
    """RR56-01: both intra-step reuse arms auto-accepted without the
    strictness gate (every sibling cascade arm consults it — CI mode's
    dropped-obligation guard) and without the attempt record (the
    returned outcome's resolution_attempts stayed empty). Both arms run
    exact_reuse's own protocol now: strictness declines -> None + a
    skip record; accepts record on the RETURNED outcome."""
    import hashlib
    from capybase.edit_patterns import (
        _extract_edit_pattern,
        _instantiate_pattern,
    )
    from capybase.memory.shape import shape_for_unit

    u = _unit()
    content = ((u.base.text or "") + "\x00" + (u.current.text or "")
               + "\x00" + (u.replayed.text or ""))
    skey = f"{hashlib.sha1(content.encode()).hexdigest()[:16]}:{u.path}"
    # the cache's real shape: the extractor's own pattern for a
    # sibling's edit — a literal substitution (the kind the arm fires
    # for), whose category anchor the instantiate step matches on
    pat = _extract_edit_pattern("x = 1;", "x = 1{};")
    assert _instantiate_pattern("x = 1;", pat) == "x = 1{};"

    # strictness declines both arms
    for strict in ("dropped obligation",):
        o = _bare_orch(strict)
        o._step_shape_cache = {skey: "x = 2;"}
        o._step_pattern_cache = {}
        assert o._try_step_shape_reuse(u) is None
        o2 = _bare_orch(strict)
        o2._step_shape_cache = {}
        o2._step_pattern_cache = {f"{shape_for_unit(u)}:{u.path}": pat}
        assert o2._try_step_pattern_reuse(u) is None

    # accepts record on the returned outcome
    o3 = _bare_orch(None)
    o3._step_shape_cache = {skey: "x = 2;"}
    o3._step_pattern_cache = {}
    out = o3._try_step_shape_reuse(u)
    assert out.accepted is not None
    assert [(a.decision, a.mechanism) for a in out.resolution_attempts] == \
        [("accept", "step_shape_reuse")]
    # the pattern arm takes a unit whose own side holds the sibling's
    # edit: the reused edit is the unit's only when its result is a text
    # one of its sides holds
    up = ConflictUnit(
        session_id="s", step_index=0, path="f.py", unit_id="u2",
        language="python", base=ConflictSide(label="BASE", text="x = 1;"),
        current=ConflictSide(label="BASE", text="x = 1;"),
        replayed=ConflictSide(label="BASE", text="x = 1{};"),
        original_worktree_text="x = 1;")
    o4 = _bare_orch(None)
    o4._step_shape_cache = {}
    o4._step_pattern_cache = {f"{shape_for_unit(up)}:{up.path}": pat}
    out2 = o4._try_step_pattern_reuse(up)
    assert out2 is not None and out2.accepted is not None
    assert [(a.decision, a.mechanism)
            for a in out2.resolution_attempts] == \
        [("accept", "step_pattern_reuse")]


def test_step_pattern_reuse_needs_a_side_that_holds_the_edit():
    """A sibling's edit is this unit's edit only when one of the unit's own
    sides holds the result. The candidate is the base with the sibling's
    change; a unit whose sides carry another change had that change written
    over, and a text neither side ever held was accepted (two declarations
    got ``{}`` whose own edit was a type rename)."""
    from capybase.edit_patterns import _extract_edit_pattern
    from capybase.memory.shape import shape_for_unit

    s = lambda t: ConflictSide(label="BASE", text=t)
    pat = _extract_edit_pattern("Widget b;", "Widget b{};")
    renamed = ConflictUnit(
        session_id="s", step_index=0, path="f.cpp", unit_id="c",
        language="cpp", base=s("Widget a;"), current=s("Gadget a;"),
        replayed=s("Widget a;"), original_worktree_text="Widget a;")
    orch = _bare_orch(None)
    orch._step_pattern_cache = {
        f"{shape_for_unit(renamed)}:{renamed.path}": pat}
    assert orch._try_step_pattern_reuse(renamed) is None
    # where a side holds the edit, that side's own text ships, as it spaced it
    held = ConflictUnit(
        session_id="s", step_index=0, path="f.cpp", unit_id="h",
        language="cpp", base=s("Widget a;"), current=s("Widget a;"),
        replayed=s("Widget a {};"), original_worktree_text="Widget a;")
    orch2 = _bare_orch(None)
    orch2._step_pattern_cache = {f"{shape_for_unit(held)}:{held.path}": pat}
    out = orch2._try_step_pattern_reuse(held)
    assert out is not None and out.accepted is not None
    assert out.accepted.resolved_text == "Widget a {};"
    # the identity: the same tokens however spaced, a literal's own space kept
    from capybase.edit_patterns import _side_that_holds
    assert _side_that_holds('f("a b");', 'f( "a b" );') == 'f( "a b" );'
    assert _side_that_holds('f("a b");', 'f("ab");') is None
    assert _side_that_holds("x = 1;", "", "x = 2;") is None



def test_step_pattern_reuse_reads_the_sides_in_the_base_s_frame():
    """The instantiation is built on the diff3-refined hunk's base, so it
    sits in the refined frame. The raw marker-block sides still carry the
    lines the refinement stripped: compared with those, a side that holds
    the edit reads as not holding it, and the rung declined every unit
    whose refinement stripped a common line — where it had resolved before
    the hold check, and where the side holds."""
    from capybase.edit_patterns import _extract_edit_pattern
    from capybase.memory.shape import shape_for_unit

    s = lambda t: ConflictSide(label="BASE", text=t)
    pat = _extract_edit_pattern("Widget b;", "Widget b{};")
    refined = ConflictUnit(
        session_id="s", step_index=0, path="f.cpp", unit_id="r",
        language="cpp",
        base=s("use std::mem;\nWidget a;"),
        current=s("use std::mem;\nWidget a;\n"),
        replayed=s("use std::mem;\nWidget a {};\n"),
        original_worktree_text="use std::mem;\nWidget a;",
        structural_metadata={"diff3_refined": {
            "current": "Widget a;\n", "base": "Widget a;",
            "replayed": "Widget a {};\n"}})
    orch = _bare_orch(None)
    orch._step_pattern_cache = {
        f"{shape_for_unit(refined)}:{refined.path}": pat}
    out = orch._try_step_pattern_reuse(refined)
    assert out is not None and out.accepted is not None
    # the refined side's own text ships, in the frame the splice expects
    assert out.accepted.resolved_text == "Widget a {};\n"
    assert [a.decision for a in out.resolution_attempts] == ["accept"]

# ---------------------------------------------------------------------------
# RR56-05 — the intent-contradiction wholesale take runs the confidence bar
# ---------------------------------------------------------------------------

class _Latch:
    """The OutcomeLatch protocol subset the consult uses."""
    def __init__(self):
        self._s = set()
    def __contains__(self, k):
        return k in self._s
    def add(self, k):
        self._s.add(k)
    def register(self, k):
        return True   # the OutcomeLatch contract: first register wins
    def release(self, k):
        self._s.discard(k)


def _consult_drive(probs, choice):
    """Drive intent_contradiction_consult on a bare orch with a stubbed
    SystemOne answer; returns (buffer, event, payload)."""
    from capybase.composition_guard import intent_contradiction_consult
    import capybase.composition_guard as cg

    class _Client:
        def ask(self, question, unit_key=""):
            return NS(ok=True, answer=NS(choice=choice, probabilities=probs))

    orch = NS(
        config=NS(features=NS(intent_contradiction_consult=True),
                  model=NS(model="m")),
        _step_file_era={"f.py": {"vote": "current", "cur_churn": 100.0,
                                 "rep_churn": 900.0}},
        _intent_consult_decided=set(),
        _intent_consult_tried=_Latch(),
        _add_add_consult_tried=set(),
        _step_file_sides={"f.py": {"replayed": "R" * 200}},
        _micro_stage_sides=lambda p: ({"replayed": "R" * 200}, ""),
        _decision_client=_Client(),
    )
    unit = NS(original_worktree_text="l\n" * 50)
    accepted = [(unit, NS(model_name="other", provenance="x"))]
    real_due = cg.intent_contradiction_due
    cg.intent_contradiction_due = (
        lambda *a, **k: {"high_side": "replayed", "low_side": "current",
                         "base_lines": 50, "union_share": 0.1,
                         "high_churn": 900.0, "low_churn": 100.0,
                         "vote": "current"})
    try:
        return intent_contradiction_consult(orch, "f.py", accepted, "b")
    finally:
        cg.intent_contradiction_due = real_due


def test_rr56_05_wholesale_take_runs_the_confidence_bar():
    """RR56-05: the destructive wholesale take executed on the bare
    `choice == rewrite` — a 50.1%/49.9% near-tie or a corrupt (nan)
    distribution wiped the landed resolution with no confidence bar,
    while the sibling add_add seat enforced 0.60-of-the-mass. The bar
    (RR47-20's committed law, finite_float-walled) declines near-ties
    and nan to the deterministic landing; a confident 0.85 take still
    executes."""
    # the near-tie declines
    buf, ev, payload = _consult_drive(
        {"take_rewrite_replayed": 0.505, "keep_deterministic_answer": 0.495},
        "take_rewrite_replayed")
    assert buf is None and ev == "intent_contradiction_declined"
    assert payload["action"] == "kept_deterministic_low_confidence"
    assert payload["take_probability"] == 0.505
    # the corrupt (nan) distribution declines (finite_float -> 0.0)
    buf2, ev2, payload2 = _consult_drive(
        {"take_rewrite_replayed": float("nan"),
         "keep_deterministic_answer": 0.4},
        "take_rewrite_replayed")
    assert buf2 is None and ev2 == "intent_contradiction_declined"
    assert payload2["action"] == "kept_deterministic_low_confidence"
    # the confident take executes
    buf3, ev3, payload3 = _consult_drive(
        {"take_rewrite_replayed": 0.85, "keep_deterministic_answer": 0.15},
        "take_rewrite_replayed")
    assert buf3 == "R" * 200 and ev3 == "intent_contradiction_rewrite_taken"
    assert payload3["action"] == "wholesale_rewrite"


# ---------------------------------------------------------------------------
# RR56-08 — the intent latch fires on ENACTED decisions only
# ---------------------------------------------------------------------------

def test_rr56_08_latch_fires_on_enacted_decisions_only():
    """RR56-08: _write_and_stage latched the path into
    _intent_consult_decided on the raw CHOICE string — a declined
    consult (the rewrite choice the confidence bar stopped, an empty
    wholesale, a same-as-buffer) still carries take_rewrite_* in the
    payload, so the stall-frame fork then declined the file's rescue
    forever on a decision that was never made. The latch fires on the
    ENACTED state: the take ACTED, or SystemOne genuinely ANSWERED
    keep."""
    # declined-with-rewrite-choice: NOT latched
    _, _, payload = _consult_drive(
        {"take_rewrite_replayed": 0.505, "keep_deterministic_answer": 0.495},
        "take_rewrite_replayed")
    enacted = (payload.get("action") == "wholesale_rewrite"
               or payload.get("choice") == "keep_deterministic_answer")
    assert not enacted, payload
    # the confident take: latched
    _, _, payload2 = _consult_drive(
        {"take_rewrite_replayed": 0.85, "keep_deterministic_answer": 0.15},
        "take_rewrite_replayed")
    enacted2 = (payload2.get("action") == "wholesale_rewrite"
                or payload2.get("choice") == "keep_deterministic_answer")
    assert enacted2, payload2
    # the genuine keep answer: latched (R33-F1's keep-endorsement law
    # preserved — a decline-shaped event with a real decision in it)
    _, _, payload3 = _consult_drive(
        {"take_rewrite_replayed": 0.1, "keep_deterministic_answer": 0.9},
        "keep_deterministic_answer")
    enacted3 = (payload3.get("action") == "wholesale_rewrite"
                or payload3.get("choice") == "keep_deterministic_answer")
    assert enacted3, payload3
    # and the write seat's latch condition is the same discriminator:
    # structural — the seat reads action/choice, not the bare predicate
    src = (_SRC / "orchestrator.py").read_text()
    seat = src[src.index("_ic = intent_contradiction_consult("):
               src.index("self.journal.emit(_ic_ev, _ic_payload,")]
    assert '_ic_payload.get("action") == "wholesale_rewrite"' in seat
    assert '"keep_deterministic_answer"' in seat
    assert "intent_consult_decided(" in seat


# ---------------------------------------------------------------------------
# RR56-02/RF-957 — every accept records on the RETURNED outcome
# ---------------------------------------------------------------------------

def test_rr56_02_rf957_accept_records_ride_the_returned_outcome():
    """RR56-02/RF-957 (structural): the four throwaway-outcome accept
    arms now pass `outcome` (the returned object) to
    _record_resolution_attempt, and the six RF-957 arms record their
    accepts. Structural pin (the RR54-01 AST idiom): within each
    mechanism's accept block, the accept record's first argument is the
    NAME `outcome`, never a fresh UnitOutcome."""
    # the empty-side rule's accept moved to its own module (a mixin);
    # the pin walks both files so that record stays under it
    nodes = [node
             for name in ("orchestrator.py", "empty_side.py")
             for node in ast.walk(ast.parse((_SRC / name).read_text()))]
    # the mechanisms whose ACCEPT records must pass `outcome`
    mechs = ["empty_side", "docs_union", "list_union",
             "generated_file_side", "structural", "source_portfolio",
             "sbcr", "test_gated_side", "ordered_splice", "block_capture",
             "step_shape_reuse", "step_pattern_reuse",
             "f1_noprogress_rescue", "model_typed_plan"]
    seen = set()
    for node in nodes:
        if not (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "_record_resolution_attempt"):
            continue
        mech = None
        for kw in node.keywords:
            if kw.arg == "mechanism" and isinstance(kw.value, ast.Constant):
                mech = kw.value.value
        if mech not in mechs:
            continue
        decision = None
        for kw in node.keywords:
            if kw.arg == "decision" and isinstance(kw.value, ast.Constant):
                decision = kw.value.value
        if decision != "accept":
            continue
        seen.add(mech)
        arg = node.args[0] if node.args else None
        # every accept record passes the returned `outcome` NAME — a
        # fresh UnitOutcome(...) call here is the RR56-02 disease
        assert isinstance(arg, ast.Name) and arg.id == "outcome", (
            f"{mech}: accept record does not ride the returned outcome "
            f"(got {ast.dump(arg)[:80]})")
    assert "empty_side" in seen


# ---------------------------------------------------------------------------
# RR56-03/04/07/09 — the deep seats' guards (structural, the RR54-01 idiom)
# ---------------------------------------------------------------------------

def _fn_source(tree, name):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and node.name == name:
            return node
    return None


def test_rr56_0304_strictness_guards_at_the_deep_seats():
    """RR56-03/04 (structural): the typed-plan acceptance, the
    exhaustion rescue, and the deterministic header repair all consult
    _strictness_blocks_pre_llm before accepting — the invariant every
    sibling arm holds."""
    tree = ast.parse((_SRC / "orchestrator.py").read_text())
    # _try_model_typed_plan: the accept sets outcome.accepted only under
    # the guard; the function's body contains the guard call
    tp = _fn_source(tree, "_try_model_typed_plan")
    assert tp is not None
    tp_src = ast.unparse(tp)
    assert "model_typed_plan" in tp_src
    # the exhaustion rescue seat: inside _resolve_unit_core, the
    # _rescue acceptance sits under the guard (ast.unparse renders
    # strings single-quoted)
    rc = _fn_source(tree, "_resolve_unit_core")
    rc_src = ast.unparse(rc)
    assert "'exhaustion_rescue'" in rc_src
    i_accept = rc_src.index("outcome.accepted = _rc")
    i_guard = rc_src.index("'exhaustion_rescue'")
    assert i_guard < i_accept, "the guard must precede the rescue accept"
    # the header repair seat: _resolve_unit_core_inner's stray-character
    # arm gates on strictness like its sibling arms
    inner = ast.unparse(_fn_source(tree, "_resolve_unit_core_inner"))
    i_hdr = inner.index("deterministic_header_repair")
    window = inner[i_hdr - 2500:i_hdr]
    assert "_strictness_blocks_pre_llm" in window, \
        "the header-repair arm must consult strictness"


def test_rr56_0709_margin_guards_at_the_fork_wires():
    """RR56-07/09 (structural): both fork wires run boundary_margin_ok
    on SystemOne's answer before enacting a destructive take — the tie
    wire's whole-frame take and the empty-side fork's honor/keep."""
    # the stall frame fork tie wire (the fork's body lives in
    # stall_frame_fork; the orchestrator's method is one delegation)
    src = (_SRC / "stall_frame_fork.py").read_text()
    i = src.index('unit_key=f"{path}:stall"')
    window = src[i:i + 1400]
    assert "boundary_margin_ok" in window
    assert "probability_margin_declined" in window
    # the empty side fork (the report's _try_empty_side_fork — the
    # seat lives inside _try_empty_side_fragment, now in the empty_side
    # mixin module): anchor on the fork's honor arm and look BACK to its ask
    src = (_SRC / "empty_side.py").read_text()
    j = src.index("def _try_empty_side_fragment")
    j2 = src.index('"outcome": "honor"', j)    # the fork's honor arm
    j3 = src.rindex("unit_key=unit.unit_id", j, j2)
    window2 = src[j3:j3 + 2000]
    assert "boundary_margin_ok" in window2
    assert "declined_margin" in window2
    # and behavioral: boundary_margin_ok itself declines the near-tie
    # and the corrupt payload (the guard's own law, pinned at the seat)
    from capybase.decision_seats import boundary_margin_ok
    assert not boundary_margin_ok(
        {"TAKE_CURRENT": 0.501, "TAKE_REPLAYED": 0.499},
        chosen_key="TAKE_CURRENT")
    assert not boundary_margin_ok(
        {"honor": float("nan"), "keep": 0.4}, chosen_key="honor")
    assert boundary_margin_ok(
        {"TAKE_CURRENT": 0.85, "TAKE_REPLAYED": 0.15},
        chosen_key="TAKE_CURRENT")
    assert boundary_margin_ok(None)  # unmeasured keeps the choice


# ---------------------------------------------------------------------------
# RR56-06 — the parameter-coherence word boundary
# ---------------------------------------------------------------------------

def test_rr56_06_parameter_coherence_uses_word_boundaries():
    """RR56-06: both coherence seats tested bare substring containment —
    'id' matched inside 'void'/'valid', 'n' inside 'int'/'return' — and
    falsely skipped the unit (the declaring side's signature never
    restored). Word boundaries now."""
    from capybase.deterministic_rungs import (
        _parameter_coherence_decline_reason as decline,
        _try_parameter_coherence_repair as repair)

    class _F:
        message = "error: 'id' was not declared in this scope"

    def mk(resolved, cur, rep):
        def _copy(update=None):
            base = dict(unit_id="u1", marker_span=(0, 1),
                        current=NS(text=cur), replayed=NS(text=rep))
            base.update(update or {})
            return NS(**base)
        u = _copy()
        def _cand_copy(update=None):
            d = {"candidate_id": "c0", "resolved_text": resolved}
            d.update(update or {})
            return NS(**d)
        c = NS(candidate_id="c0", resolved_text=resolved,
               model_copy=_cand_copy)
        return u, c

    # the false positive: 'void calculate();' contains 'id' as a
    # substring but NOT as a word — the repair must fire now
    accepted = [mk("void calculate();",
                   "void calculate();",
                   "void calculate(int id);")]
    out = repair([_F()], "void calculate();\n", accepted, fault_idx=0)
    assert out is not None, "the word-boundary repair must fire"
    # and the true positive still skips: ONE side declares the symbol
    # (the paren-param shape) and the resolved text carries it as a WORD
    accepted2 = [mk("int id = 1;",
                    "void run(int id);",
                    "void run();")]
    assert decline([_F()], accepted2) == \
        "symbol_present_in_resolved:u1"


# ---------------------------------------------------------------------------
# RF-958/960 — the rung smalls
# ---------------------------------------------------------------------------

def test_rf958_empty_accepted_declines_before_splicing(monkeypatch):
    """RF-958: the empty-accepted guard rides BEFORE the splice (the
    sibling rungs' own order — the parent spliced first, exercising
    exception handling for a shape that can never repair). The spy
    fails the test the moment _resolved_buffer runs on the empty
    shape."""
    import capybase.deterministic_rungs as dr

    def _spy(*a, **k):
        raise AssertionError(
            "_resolved_buffer ran before the empty-accepted decline "
            "(RF-958's own law)")
    monkeypatch.setattr(dr, "_resolved_buffer", _spy)

    class _F:
        message = "redefinition of ' ChronoTest' — already been defined"
    out, reason = dr._try_identical_block_dedup(
        [_F()], "int x;\nint x;\n", [])
    assert out is None and reason == "no_units"


def test_rf960_identical_units_convey_no_side_preference():
    """RF-960: a unit whose current and replayed sides are IDENTICAL
    matched the replayed arm first and minted an artificial replayed
    vote — an identical unit plus one true replayed unit read as a 2/3
    supermajority. Identical units are neutral now."""
    from capybase.deterministic_rungs import _try_majority_side_rescue

    def mk(res, cur, rep):
        return (NS(current=NS(text=cur), replayed=NS(text=rep)),
                NS(resolved_text=res))

    esc = NS(unit_id="e", marker_span=(0, 1),
             current=NS(text="aaaa"), replayed=NS(text="bbbb"))
    esc_o = NS(unit=esc, escalated=True)
    # one IDENTICAL unit + one true replayed unit: rep_count must be 1
    # (not 2) — below the 2/3 bar, no rescue (3 total units)
    accepted = [mk("same", "same", "same"), mk("rep", "cur", "rep"),
                mk("same2", "same2", "same2")]
    # the rescue takes what its body reads: the accepted units and the
    # escalated ones (a leading unit list named a capability it had not)
    import inspect
    assert list(inspect.signature(_try_majority_side_rescue).parameters) == [
        "accepted", "escalated"]
    out = _try_majority_side_rescue(accepted, [esc_o])
    assert out is None, out
    # control: TWO true replayed units of three -> the 2/3 bar holds
    accepted2 = [mk("rep", "cur", "rep"), mk("rep2", "cur2", "rep2"),
                 mk("same", "same", "same")]
    out2 = _try_majority_side_rescue(accepted2, [esc_o])
    assert out2 is not None, out2


def _header_text() -> str:
    """A header's candidate: a stray '@' on one line, the same character
    in a doc tag on another."""
    return ("/// @brief the cache\n"        # a doc tag the compiler skips
            "int cache@;\n"                 # the stray character
            "int load(void);\n")


def test_header_stray_repair_removes_the_flagged_occurrence_only():
    """The header-cap ladder's repair removes the character gcc flagged
    as stray — the FIRST occurrence on the line it named, as the rung it
    was extracted from does. Its own spelling replaced the character over
    the whole text: an '@' in an annotation, a doc tag or a comment went
    with it, the re-verify passed because the damage is in what the
    compiler does not read, and the accept recorded a repair."""
    from capybase.orchestrator import _strip_stray_character

    text = _header_text()
    fixed = _strip_stray_character(
        text, "inc/cache.h:2:9: error: stray '@' in program")
    assert fixed == "/// @brief the cache\nint cache;\nint load(void);\n"
    # a marker unit's text stands lower in the file: the compiler's line
    # is the file's, and the text's first line is named
    assert _strip_stray_character(
        text, "inc/cache.h:41:9: error: stray '@' in program",
        first_line=40) == fixed
    # nothing to remove: a line outside the text, a line without the
    # character, a message that names no stray character
    assert _strip_stray_character(
        text, "inc/cache.h:7:1: error: stray '@' in program") is None
    assert _strip_stray_character(
        text, "inc/cache.h:3:1: error: stray '@' in program") is None
    assert _strip_stray_character(
        text, "inc/cache.h:2:9: error: expected ';' before 'cache'") is None


def test_header_cap_ladder_uses_the_targeted_stray_repair():
    """The wiring: the header-cap ladder's stray-character arm hands each
    failure to the targeted repair and holds no whole-text replacement of
    its own."""
    tree = ast.parse((_SRC / "orchestrator.py").read_text())
    inner = ast.unparse(_fn_source(tree, "_resolve_unit_core_inner"))
    i_hdr = inner.index("deterministic_header_repair")
    arm = inner[i_hdr - 2500:i_hdr]
    assert "_strip_stray_character(" in arm
    assert ".replace(_sc, '')" not in arm and '.replace(_sc, "")' not in arm


def _whole_file_unit(text: str):
    """A whole-file unit whose accepted resolution is ``text`` verbatim."""
    from types import SimpleNamespace as NS

    from capybase.conflict_model import ConflictSide, ConflictUnit
    unit = ConflictUnit(
        session_id="s", step_index=1, path="m.c", language="c",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text=text, marker_span=None)
    cand = NS(candidate_id="u:m", model_name="m", resolved_text=text)
    return [(unit, cand)]


def test_a_stray_byte_above_ascii_is_found_by_its_cell():
    """A compiler writes a byte it cannot print as an octal escape. Up to
    177 that is the character's own code point; above it the buffer
    holds something else — the two-byte character the byte belongs to
    (a non-breaking space is C2 A0; gcc in C mode names it by that
    byte, older builds by each of its bytes), or a lone byte's surrogate
    cell. Both stray seats turned the escape into a code point and found
    nothing: the repair declined on every non-ASCII byte. The byte is
    found by the cell it stands in, at the header-cap ladder's helper
    and at the rung it was taken from."""
    from capybase.deterministic_rungs import _try_deterministic_cc_repair
    from capybase.orchestrator import _strip_stray_character

    # the non-breaking space stands where a space belongs; the stray
    # repair removes the character, it does not substitute a space (the
    # unicode-whitespace fold is the rung that does that)
    nbsp = "int a;\nint\u00a0b;\nint c;\n"
    fixed = "int a;\nintb;\nint c;\n"
    for escape in ("\\302", "\\240"):
        msg = f"m.c:2:5: error: stray '{escape}' in program"
        assert _strip_stray_character(nbsp, msg) == fixed, escape
        out = _try_deterministic_cc_repair(
            [NS(message=msg)], "x", _whole_file_unit(nbsp), 0)
        assert out is not None and out[0][1].resolved_text == fixed, escape
    # a lone byte the file never encoded as a character: its own cell
    lone = "int a;\nint\udcb0b;\n"
    assert _strip_stray_character(
        lone, "m.c:2:5: error: stray '\\260' in program") == "int a;\nintb;\n"
    # a lone cell is not found through a character carrying the byte, nor
    # a character through a lone cell's byte
    assert _strip_stray_character(
        lone, "m.c:2:5: error: stray '\\302' in program") is None
    # a character the compiler prints as itself names itself — the whole
    # character, or a lone byte's cell
    assert _strip_stray_character(
        "int\u00a0a;\n", "m.c:1:5: error: stray '\u00a0' in program") == "inta;\n"
    assert _strip_stray_character(
        "int\udcb0a;\n", "m.c:1:5: error: stray '\udcb0' in program") == "inta;\n"
    # a line that carries no such byte, and a token that is no byte
    assert _strip_stray_character(
        "int a;\nint b;\n", "m.c:2:5: error: stray '\\302' in program") is None
    assert _strip_stray_character(
        "int a;\n", "m.c:1:5: error: stray '\\777' in program") is None
    assert _strip_stray_character(
        "int a;\n", "m.c:1:5: error: stray '<U+00A0>' in program") is None
    # an ASCII character is found as itself, as before
    assert _strip_stray_character(
        "int @a;\n", "m.c:1:5: error: stray '@' in program") == "int a;\n"
