"""Round 39 (REVIEW-REPORT-27) Phase 6 — the stragglers
(RR39-20/21/25/26/27/33; 22 landed in phase 2, 23/24 in phase 3,
28/29 in phase 4).

RR39-20: DependencyPreservationValidator sampled list(set(...))[:12]
— hash-randomized order made the verdict nondeterministic across
processes and polluted the calibration features.

RR39-21: the include_str! undecidable-guard regex missed valid Rust
spellings (whitespace between the name and `!`) — a correct loose-.rs
merge failed spurious syntax.

RR39-25: the consensus tie-break read a foreign candidate's
FactSelfCheck score — per_candidate keyed by candidate_id (RR25-08's
own law: "dedup by OBJECT IDENTITY, never candidate_id — the id is
data").

RR39-26: TokenBudget.from_config converted an explicit
completion_reserve = 0 into 1024 (the `or` ate the one legitimate
value; RR35-13's clamp fixed negatives only).

RR39-27: probe_reachability's empty-response failure persisted as
"endpoint unreachable" — a model-behavior finding (a reasoning model's
ping exhausted inside <think>) sent the operator to debug the network.

RR39-33: Fabric.from_journal split with .splitlines() — RR38-33's
writer/reader pair at the fabric's own second seat: a carrying event
with \\x0c inside its JSON payload silently vanished from the audit
artifact.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import capybase.adapters.abstract_parser  # noqa: F401 — canonical import order
from capybase.conflict_model import TokenBudget
from capybase.evidence_fabric import Fabric


# ---------------------------------------------------------------------------
# RR39-20 — deterministic dependency sampling
# ---------------------------------------------------------------------------

def test_rr39_20_dependency_sample_is_seed_invariant():
    """The capped population must be SORTED (deterministic): under
    PYTHONHASHSEED variance the arbitrary first-12 differed per
    process, a candidate dropping one referenced symbol warned in one
    process and passed in the next, and dropped_symbol_count (a
    calibration feature) carried hash-seed noise."""
    import inspect
    from capybase import verification as V
    src = inspect.getsource(
        V.DependencyPreservationValidator.verify)
    assert "sorted(base_refs)" in src, (
        "the cap samples a SORTED population (pre-fix: list(set(...)) "
        "— hash-salt order)")


def test_rr39_20_sorted_sample_behavior():
    """Behavioral: the validator's snippet query receives the sorted
    population (probe the sampling through the real call with a
    recording stub)."""
    from capybase import verification as V
    from capybase.adapters import structural

    seen: list[list[str]] = []

    def fake_find(names, globs, lang, max_per=1):
        seen.append(list(names))
        return []

    orig = structural.find_symbol_definitions
    structural.find_symbol_definitions = fake_find
    try:
        v = V.DependencyPreservationValidator()
        u = SimpleNamespace(
            path="a.py", language="python",
            base=SimpleNamespace(
                text="".join(f"y = sym_{chr(97 + i)}(x)\n"
                             for i in range(16))),
            current=SimpleNamespace(text="y = sym_a(x)\n"),
            replayed=SimpleNamespace(text="y = sym_a(x)\n"),
        )
        cand = SimpleNamespace(resolved_text="x\n")
        ctx = SimpleNamespace(unit=u, candidate=cand,
                              repo_root=str(tmp_path) if hasattr(
                                  __import__("pytest"), "tmp_path") else "/tmp")
        try:
            v.verify(ctx)
        except Exception:
            pass  # the sampling probe already recorded; later stages
                  # may decline on the stub context — the point is the
                  # population order
    finally:
        structural.find_symbol_definitions = orig
    assert seen and seen[0] == sorted(seen[0]), (
        "the sampled population is sorted (identical under any "
        "PYTHONHASHSEED)")


# ---------------------------------------------------------------------------
# RR39-21 — the include_str! spellings
# ---------------------------------------------------------------------------

def test_rr39_21_spaced_include_str_spelling_guards():
    """`include_str !(…)` is valid Rust tokenization (whitespace
    between the name and `!`): the undecidable guard must fire on it —
    pre-fix only the tight spelling matched and a correct loose-.rs
    merge took a spurious hard syntax failure from the temp-copy
    compile's include resolution."""
    import re
    from capybase import verification as V
    src = __import__("inspect").getsource(V)
    pats = re.findall(r'include_\(\?:str\|bytes\)[^"]*"', src)
    assert pats, "fixture contract: the guard regex seats exist"
    spaced = "fn main() { let s = include_str !(\"x.txt\"); }"
    tight = "fn main() { let s = include_str!(\"x.txt\"); }"
    for pat in pats:
        rx = re.compile(pat[:-1])  # strip the trailing quote
        assert rx.search(spaced), (
            f"the spaced spelling is guarded ({pat})")
        assert rx.search(tight), "the tight spelling stays guarded"


# ---------------------------------------------------------------------------
# RR39-25 — the tie-break keys by object identity
# ---------------------------------------------------------------------------

def test_rr39_25_collided_ids_never_flip_the_tie_break():
    """Four candidates, two text-clusters tied 2-2 whose
    REPRESENTATIVES share a candidate_id (a 24-bit uuid suffix
    collision — RR25-08's own law: "the id is data"): cluster A's
    intent is the 3-of-4 majority (own score 0.75), cluster B's rep is
    the minority (0.25) with higher self-confidence. Pre-fix the
    per_candidate map keyed by candidate_id (last-wins: B's rep
    overwrote A's), the fc leg tied 0.25-0.25, and the confidence leg
    elected the hallucination-signaled candidate."""
    from capybase.consensus import select
    from capybase.conflict_model import CandidateResolution

    def cand(cid, text, conf, intent):
        return CandidateResolution(
            candidate_id=cid, unit_id="u", model_name="m",
            prompt_version="v", resolved_text=text,
            current_side_intent=[intent],
            self_reported_confidence=conf)

    good = cand("X", "int a = 1;\n", 0.3, "load cache")
    good2 = cand("A", "int a = 1;\n", 0.3, "load cache")
    bad = cand("X", "int a = 2;\n", 1.0, "bypass cache")
    bad2 = cand("B", "int a = 2;\n", 1.0, "load cache")
    rep = select([good, good2, bad, bad2])
    assert rep.winner is not None
    assert rep.winner.resolved_text == "int a = 1;\n", (
        "the fact-consistent cluster wins the tie (pre-fix: the "
        "collided id made the map last-wins, the fc leg tied, and "
        "the confidence leg elected the hallucination-signaled "
        "candidate)")


def test_rr39_25_map_keys_by_identity():
    """The map's keys are object identities, one entry per candidate —
    pre-fix the collided id collapsed two entries."""
    from capybase.consensus import fact_consistency
    from capybase.conflict_model import CandidateResolution

    def cand(cid, intent):
        return CandidateResolution(
            candidate_id=cid, unit_id="u", model_name="m",
            prompt_version="v", resolved_text="x\n",
            current_side_intent=[intent])

    c1 = cand("X", "load")
    c2 = cand("A", "load")
    c3 = cand("X", "bypass")
    fc = fact_consistency([c1, c2, c3])
    assert set(fc.per_candidate) == {id(c1), id(c2), id(c3)}, (
        "one entry per candidate OBJECT (pre-fix: last-wins on the "
        "collided id)")


# ---------------------------------------------------------------------------
# RR39-26 — an explicit reserve of zero is fidelity
# ---------------------------------------------------------------------------

def test_rr39_26_explicit_zero_reserve_stores_zero():
    """completion_reserve = 0 is a legitimate configuration (the whole
    window for prompts) — pre-fix the `or` ate it into 1024 and every
    trim gate over-trimmed by 1024 tokens the user budgeted to keep."""
    cfg = SimpleNamespace(context_window=8000, completion_reserve=0)
    tb = TokenBudget.from_config(cfg)
    assert tb.reserved_for_completion == 0
    assert tb.available == 8000


def test_rr39_26_negative_still_clamps_and_default_survives_control():
    """Controls (green both sides): the RR35-13 negative clamp and the
    absent-field default."""
    assert TokenBudget.from_config(
        SimpleNamespace(context_window=8000,
                        completion_reserve=-500)).reserved_for_completion == 0
    assert TokenBudget.from_config(
        SimpleNamespace(context_window=8000)).reserved_for_completion == 1024


# ---------------------------------------------------------------------------
# RR39-27 — the calibration note carries the probe's own detail
# ---------------------------------------------------------------------------

def test_rr39_27_empty_response_notes_the_distinction():
    """An empty reachability response (a reasoning model's 16-token
    ping exhausted inside <think>) is a MODEL-behavior finding — the
    persisted profile note must carry the probe's detail, not the
    static "endpoint unreachable" string that sent the operator to
    debug the network for a healthy server."""
    import inspect
    from capybase import probes as P
    src = inspect.getsource(P.run_calibration)
    assert "calibration aborted: endpoint unreachable" not in src, (
        "the static misdiagnosis string is gone")
    assert "reach.detail" in src, (
        "the note carries the probe's own detail")


def test_rr39_27_probe_detail_shape():
    """The probe's empty-response detail (behavioral control for the
    note's content source)."""
    from capybase.probes import probe_reachability

    class _EmptyClient:
        def complete(self, messages, **kw):
            from capybase.adapters.llm_openai import LLMResponse
            return LLMResponse(text="   ", raw={})

    r = probe_reachability(
        _EmptyClient(), SimpleNamespace(model="m", max_tokens=16))
    assert r.ok is False
    assert "empty response" in (r.detail or "")


# ---------------------------------------------------------------------------
# RR39-33 — the JSONL reader rides the writer's separator
# ---------------------------------------------------------------------------

def test_rr39_33_line_separator_payload_events_survive(tmp_path):
    """A fabric event whose JSON payload carries U+2028/U+2029 inside
    a string must survive the journal round-trip. pydantic's
    model_dump_json (the journal writer) emits these RAW — the JSON
    spec does not require escaping them — and splitlines' wider
    boundary class splits the line there: both halves failed
    json.loads and the carrying event silently vanished from the
    audit artifact the live-eval harvest converts (RR38-33's
    writer/reader pair at the fabric's own second seat)."""
    from pydantic import BaseModel

    class _Event(BaseModel):
        event_type: str
        payload: dict

    events: list[tuple[str, dict]] = []
    fab = Fabric(recorder=lambda et, p: events.append((et, p)))
    obj = "obj\u2028with a line separator"
    fab.declare("mentions", "symbol:s", f"symbol:{obj}")
    jp = tmp_path / "session.jsonl"
    jp.write_text(
        "".join(_Event(event_type=et, payload=p).model_dump_json() + "\n"
                for et, p in events),
        encoding="utf-8")
    back = Fabric.from_journal(jp)
    assert back.claim(
        ("mentions", "symbol:s", f"symbol:{obj}")) is not None, (
        "the U+2028-carrying event round-trips (pre-fix: silently "
        "dropped by the splitlines reader)")
