"""S30-180 — cross-unit caller/signature coherence.

sea-orm-0019: the caller unit resolved structurally to current's 2-arg
call while the signature unit's accepted merge has 3 params; the file
gate died on E0061 and the whole-file repair then fixed the WRONG end.
These pin the detector, the caller-reopening rung, and the arity-pair
repair feedback.
"""
from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import (
    ConflictSide, ConflictUnit, CandidateResolution,
)
from capybase.orchestrator import (
    _ARITY_ERROR_RE, Orchestrator, _arity_pair_note,
    _cross_unit_arity_mismatches,
    _scan_fn_definitions, _scan_free_calls,
)
from capybase.verification import VerificationFailure


# ---------------------------------------------------------------------------
# the scanner
# ---------------------------------------------------------------------------


def test_scanner_counts_params_args_and_excludes_non_calls():
    sig = ("async fn write_chunk<'a, T, L>(\n"
           "    chunk_id: Option<Tag>,\n"
           "    payload: Payload,\n"
           "    link: &'a L,\n"
           ") -> Result<WriteReceipt<T>, LinkError>\n")
    assert _scan_fn_definitions(sig) == [("write_chunk", 3, 0)]
    assert _scan_fn_definitions("fn zero() {}\n") == [("zero", 0, 0)]
    # trailing commas, generics, defaults of neither kind
    assert _scan_fn_definitions("pub fn make<T>(x: T, y: usize,) {}\n") == [
        ("make", 2, 0)]
    # free calls; methods/turbofish/def-sites/macros excluded; strings safe
    assert _scan_free_calls("f(g(1, 2), 3)\n") == [("f", 2, 0), ("g", 2, 0)]
    assert _scan_free_calls("obj.write_chunk(1, 2);\n") == []
    assert _scan_free_calls("foo::<T>(1, 2);\n") == []
    assert _scan_free_calls("fn write_chunk(a, b) {}\n") == []
    assert _scan_free_calls('run("a,b", 2)\n') == [("run", 2, 0)]
    assert _scan_free_calls("write_chunk(tag, body, link)\n") == [
        ("write_chunk", 3, 0)]


# ---------------------------------------------------------------------------
# the mismatch detector (the 0019 shape)
# ---------------------------------------------------------------------------

_WT = (
    "mod m {\n"
    "    fn helper() {}\n"
    "}\n"
    "<<<<<<< A\n"
    "        write_chunk(builder.assemble(&self.outbox), link).await\n"
    "=======\n"
    "        write_chunk(self.chunk_id, builder.assemble(&self.outbox), link)\n"
    ">>>>>>> B\n"
    "    }\n"
    "}\n"
    "\n"
    "<<<<<<< A\n"
    "async fn write_chunk<'a, T, L>(payload: Payload, link: &L)\n"
    "=======\n"
    "async fn write_chunk<T>(\n"
    "    chunk_id: Option<Tag>,\n"
    "    payload: Payload,\n"
    "    link: &Socket,\n"
    ")\n"
    ">>>>>>> B\n"
    "where\n"
    "    L: Link<'a>,\n"
    "{\n"
    "    todo!()\n"
    "}\n"
)
_SIG3 = ("async fn write_chunk<'a, T, L>(\n"
         "    chunk_id: Option<Tag>,\n"
         "    payload: Payload,\n"
         "    link: &'a L,\n"
         ")\n")


def _unit(uid, span, cur, rep, language="rust"):
    return ConflictUnit(
        session_id="s", step_index=0, path="f.rs", language=language,
        conflict_type="UU", unit_id=uid, unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=_WT, marker_span=span)


def _cand(uid, text, provenance="plain_llm"):
    return CandidateResolution(
        candidate_id=f"c:{uid}", unit_id=uid, model_name="m",
        prompt_version="v", resolved_text=text, provenance=provenance)


def test_detector_fires_on_the_0019_shape():
    caller = _unit("u:0", (4, 8), "        write_chunk(builder.assemble(&self.outbox), link).await\n",
                   "        write_chunk(self.chunk_id, builder.assemble(&self.outbox), link)\n")
    sig = _unit("u:1", (12, 19), "async fn write_chunk<'a, T, L>(payload: Payload, link: &L)\n",
                "async fn write_chunk<T>(\n    chunk_id: Option<Tag>,\n    payload: Payload,\n    link: &Socket,\n)\n")
    accepted = [
        (caller, _cand("u:0", "        write_chunk(builder.assemble(&self.outbox), link).await\n")),
        (sig, _cand("u:1", _SIG3)),
    ]
    findings = _cross_unit_arity_mismatches(_WT, accepted, None or _compose(_WT, accepted))
    assert len(findings) == 1
    f = findings[0]
    assert f["callee"] == "write_chunk" and f["params"] == 3 and f["args"] == 2
    assert f["def_idx"] == 1 and f["call_idx"] == 0


def _compose(original, accepted):
    from capybase.adapters.parsers import splice_all_resolutions
    return splice_all_resolutions(
        original, [(u.marker_span, c.resolved_text) for u, c in accepted])


def test_detector_ignores_same_unit_and_context_calls():
    # Same-unit def+call: the unit's own business. The name is three
    # characters or longer on purpose: the detector skips shorter names, and
    # a one-letter name never reached the same-unit skip this test describes.
    u0 = _unit("u:0", (4, 8), "a();\n", "b();\n")
    u1 = _unit("u:1", (12, 19), "fn x() {}\n", "fn x() {}\n")
    both = _cand("u:0", "fn queue(a, b) {}\nqueue(1)\n")  # def+call in ONE unit
    accepted = [(u0, both), (u1, _cand("u:1", "fn z() {}\n"))]
    assert _cross_unit_arity_mismatches(_WT, accepted, _compose(_WT, accepted)) == []
    # Context call (outside every unit range): not ours.
    # (built by leaving the call in the fixed context via unit texts
    # that don't call; the detector must return nothing)
    acc2 = [(u0, _cand("u:0", "    let _ = 1;\n")),
            (u1, _cand("u:1", "fn ctx_only() {}\n"))]
    assert _cross_unit_arity_mismatches(_WT, acc2, _compose(_WT, acc2)) == []


def test_detector_rust_only_and_single_unit_decline():
    u0 = _unit("u:0", (4, 8), "a();\n", "b();\n", language="cpp")
    u1 = _unit("u:1", (12, 19), "int f(int a, int b);\n", "int f(int a);\n", language="cpp")
    acc = [(u0, _cand("u:0", "f(1);\n")), (u1, _cand("u:1", "int f(int a, int b) {}\n"))]
    assert _cross_unit_arity_mismatches(_WT, acc, _compose(_WT, acc)) == []


# ---------------------------------------------------------------------------
# the caller-reopening rung
# ---------------------------------------------------------------------------


class _RecJournal:
    def __init__(self):
        self.events = []

    def emit(self, event, payload=None, **kw):
        self.events.append((event, payload))


def _rung_orch(tmp_path, *, verify_passes=True, resolve_outcome=None):
    orch = object.__new__(Orchestrator)
    orch.journal = _RecJournal()
    orch.step = 1
    calls = {"verify": [], "closure": 0, "resolve": []}

    def _verify(unit, cand):
        calls["verify"].append(cand.resolved_text)
        return SimpleNamespace(passed=verify_passes, hard_failures=[])

    def _closure(unit, cand):
        calls["closure"] += 1
        return cand

    def _resolve_unit(unit, *, seed_failures=None, **kw):
        calls["resolve"].append(seed_failures)
        return resolve_outcome

    orch.verification = SimpleNamespace(verify=_verify)
    orch._apply_deterministic_closure = _closure
    orch._resolve_unit = _resolve_unit
    orch.git = SimpleNamespace(repo=str(tmp_path))
    return orch, calls


def test_rung_swaps_the_caller_to_the_arity_matching_side(tmp_path):
    orch, calls = _rung_orch(tmp_path)
    caller = _unit("u:0", (4, 8),
                   "        write_chunk(builder.assemble(&self.outbox), link).await\n",
                   "        write_chunk(self.chunk_id, builder.assemble(&self.outbox), link)\n")
    sig = _unit("u:1", (12, 19), "x\n", "y\n")
    accepted = [
        (caller, _cand("u:0", "        write_chunk(builder.assemble(&self.outbox), link).await\n")),
        (sig, _cand("u:1", _SIG3)),
    ]
    buf = _compose(_WT, accepted)
    out = orch._try_coherence_reopen("f.rs", "rust", _WT, [caller, sig], accepted, buf)
    assert out is not None
    new_text = out[0][1].resolved_text
    assert "self.chunk_id" in new_text  # the 3-arg side took the caller
    assert out[0][1].provenance == "deterministic_source_replayed_only"
    assert calls["verify"], "the swap is verify-gated"
    events = [e for e, _ in orch.journal.events if e == "coherence_reopen"]
    assert events
    payload = [p for e, p in orch.journal.events
               if e == "coherence_reopen"][0]
    assert payload["action"] == "side_swap" and payload["side"] == "replayed"
    # hash guard: a second call on the same buffer is free
    calls["verify"].clear()
    assert orch._try_coherence_reopen(
        "f.rs", "rust", _WT, [caller, sig], accepted, buf) is None
    assert calls["verify"] == []


def test_rung_falls_back_to_a_seeded_model_reresolve(tmp_path):
    ok_cand = _cand("u:0", "        write_chunk(tag, body, link)\n")
    outcome = SimpleNamespace(accepted=ok_cand,
                              validation=SimpleNamespace(passed=True))
    orch, calls = _rung_orch(tmp_path, resolve_outcome=outcome)
    # BOTH caller sides call with 2 args — no deterministic match exists.
    caller = _unit("u:0", (4, 8),
                   "        write_chunk(a, link).await\n",
                   "        write_chunk(b, link)\n")
    sig = _unit("u:1", (12, 19), "x\n", "y\n")
    accepted = [
        (caller, _cand("u:0", "        write_chunk(a, link).await\n")),
        (sig, _cand("u:1", _SIG3)),
    ]
    buf = _compose(_WT, accepted)
    out = orch._try_coherence_reopen("f.rs", "rust", _WT, [caller, sig], accepted, buf)
    assert out is not None and out[0][1] is ok_cand
    assert calls["resolve"] and calls["resolve"][0]
    seed_msg = calls["resolve"][0][0].message
    assert "3 parameter" in seed_msg and "2 argument" in seed_msg
    payload = [p for e, p in orch.journal.events
               if e == "coherence_reopen"][0]
    assert payload["action"] == "model_reresolve"
    # the fallback is once per session (the tier's single model slot)
    orch._phase2_model_used = False
    calls["resolve"].clear()
    accepted2 = [
        (caller, _cand("u:0", "        write_chunk(a, link).await\n")),
        (sig, _cand("u:1", _SIG3)),
    ]
    buf2 = _compose(_WT, accepted2) + "\n// changed\n"
    out2 = orch._try_coherence_reopen("f.rs", "rust", _WT, [caller, sig], accepted2, buf2)
    assert out2 is None and calls["resolve"] == []


def test_rung_declines_on_a_coherent_composition(tmp_path):
    orch, calls = _rung_orch(tmp_path)
    caller = _unit("u:0", (4, 8), "a\n", "b\n")
    sig = _unit("u:1", (12, 19), "x\n", "y\n")
    accepted = [
        (caller, _cand("u:0", "        write_chunk(tag, p, link)\n")),
        (sig, _cand("u:1", _SIG3)),
    ]
    buf = _compose(_WT, accepted)
    assert orch._try_coherence_reopen(
        "f.rs", "rust", _WT, [caller, sig], accepted, buf) is None
    assert orch.journal.events == []


# ---------------------------------------------------------------------------
# the arity-pair repair feedback
# ---------------------------------------------------------------------------


def test_arity_pair_note_renders_both_ends():
    caller = _unit("u:0", (4, 8),
                   "        write_chunk(builder.assemble(&self.outbox), link).await\n", "r\n")
    sig = _unit("u:1", (12, 19), "c\n", "r2\n")
    accepted = [
        (caller, _cand("u:0", "        write_chunk(builder.assemble(&self.outbox), link).await\n")),
        (sig, _cand("u:1", _SIG3)),
    ]
    failure = VerificationFailure(
        validator="build_test", severity="error",
        message="error: this function takes 3 arguments but 2 arguments "
                "were supplied")
    note = _arity_pair_note([failure], _WT, accepted)
    assert "write_chunk" in note and "The definition:" in note
    assert "The call site:" in note
    assert "COHERENT end" in note
    assert _arity_pair_note([], _WT, accepted) == ""
    # the S30-180b review pin: rustc's SINGULAR phrasing (observed
    # verbatim on 0019's own cargo output — "1 argument WAS supplied")
    # must trigger the note too, and the label must not claim cross-unit
    # for a pair the note itself cannot localize to units.
    caller1 = _unit("u:0", (4, 8),
                    "        write_chunk(link).await\n", "r\n")
    accepted1 = [
        (caller1, _cand("u:0", "        write_chunk(link).await\n")),
        (sig, _cand("u:1", _SIG3)),
    ]
    singular = VerificationFailure(
        validator="build_test", severity="error",
        message="error: this function takes 3 arguments but 1 argument "
                "was supplied")
    note1 = _arity_pair_note([singular], _WT, accepted1)
    assert "The definition:" in note1 and "The call site:" in note1
    assert "cross-unit arity mismatch" not in note1
    m = _ARITY_ERROR_RE.search("takes 2 arguments but 1 argument was supplied")
    assert m and m.group(1) == "2" and m.group(2) == "1"


def test_cross_unit_classifier_matches_arity_patterns():
    # import the pattern tuple indirectly through the classifier's source
    # (the classifier is inline; assert the strings it checks exist)
    import capybase.orchestrator as om
    src = open(om.__file__).read()
    assert '"arguments were supplied"' in src
    # S30-180b: the count-agnostic regex is the classifier's second
    # source — covers taken-counts 1 and >=5 and the singular verb form
    # the hardcoded substrings missed.
    assert "or _ARITY_ERROR_RE.search(_wf_failures_text) is not None" in src
