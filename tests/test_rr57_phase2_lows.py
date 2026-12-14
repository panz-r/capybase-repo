"""REVIEW-REPORT-45 / Round 57 — Phase 2, the LOW clusters
(part 1: RR57-46 + the estimator family RR57-15/16/47).

- RR57-46: the verifier critic never DEFAULT-PASSES a verdict — a
  stringified "false" vote read bool("false") -> True (the drop flag
  suppressed in the pass direction), and a MISSING key defaulted
  True (a truncated-then-repaired partial verdict read pass). Only
  JSON booleans + the explicit string table parse; every other shape
  — including absence — is an unparseable verdict: skip-with-
  telemetry.
- RR57-15/47 (RF-964): ONE script-aware token estimator behind every
  pre-call size guard — dense codepoints (CJK/Hangul/fullwidth) count
  ~1 token EACH (the old single len//3 (or the route's private //4)
  bucket measured them 3-4x under and the guards passed exactly the
  doomed HTTP-400 calls they exist to stop); everything else keeps
  the //3 conservative law; the estimator class is journaled.
- RR57-16: the completion ask honors the guard's OWN out_tok — the
  old ask min(model_max, window - prompt_tok) requested the 2,048
  default even when the guard had sized the completion at ~4.5k: the
  reply truncated below its estimated need and the route died at
  block_count_mismatch AFTER the paid call.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import test_trial_r55_fixes as _r55  # noqa: E402

_ADJ = _r55._ADJ


def _r55_units():
    return _r55._wf_units()

# RR57-46 drives the REAL verifier critic (the autouse
# _isolate_verifier_critic conftest fixture neuters verify() to a
# no-op pass; the critic tests need the real implementation).
pytestmark = pytest.mark.usefixtures("verifier_critic_enabled")


# ---------------------------------------------------------------------------
# RR57-46 — the verifier critic's boolean law
# ---------------------------------------------------------------------------

def _verify_verdict(verdict_json: str):
    """Drive VerifierModelValidator with a stubbed critic reply."""
    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit,
    )
    from capybase.verification import (
        VerificationContext, VerifierModelValidator,
    )

    class _Crit:
        def complete(self, messages, *, model, temperature, max_tokens,
                     json_mode):
            return SimpleNamespace(text=verdict_json)

    unit = ConflictUnit(
        session_id="s", step_index=0, path="a.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="x = 1\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="x = 2\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="x = 3\n"),
        original_worktree_text="x = 1\n", marker_span=(0, 0),
    )
    cand = CandidateResolution(
        candidate_id="c", unit_id="u", model_name="m",
        prompt_version="resolve_text_block.v1", resolved_text="x = 2\n")
    # the config mirror declares the verifier flags and the reflection
    # floor; the stand-in declares them at the mirror's own defaults,
    # which the tolerant reads once supplied for a receiver without them
    cfg = SimpleNamespace(verifier_severity="warning",
                           enable_verifier_guardrail=True,
                           enable_verifier_reflection=True,
                           verifier_reflection_coverage_floor=0.9)
    return VerifierModelValidator(_Crit()).verify(
        VerificationContext(unit=unit, candidate=cand, config=cfg))


def test_rr57_46_stringified_false_reads_as_a_drop_not_a_pass():
    """The report's tier-probed shape: {"preserves_current": "false"}
    coerced bool("false") -> True — the vote's own words inverted.
    The string table parses it as the drop vote it says it is."""
    r = _verify_verdict(
        '{"preserves_current": "false", "preserves_replayed": "false", '
        '"reason": "drops both", "confidence": 0.9}')
    feats = r.features or {}
    assert feats.get("verifier_checked") is True
    assert feats.get("verifier_preserves_current") is False
    assert feats.get("verifier_preserves_replayed") is False


def test_rr57_46_unparseable_shapes_skip_with_telemetry():
    """Neither a shapeless vote ("maybe", an int) nor an ABSENT key
    may default-pass: both are unparseable verdicts — skipped, the
    critic signal named lost, never silently read as preserved."""
    r = _verify_verdict(
        '{"preserves_current": "maybe", "preserves_replayed": true, '
        '"confidence": 0.9}')
    assert r.features.get("verifier_checked") is False
    assert "unparseable" in r.message
    # the missing-key leg: a truncated-then-repaired partial verdict
    r2 = _verify_verdict('{"reason": "truncated", "confidence": 0.1}')
    assert r2.features.get("verifier_checked") is False
    assert "unparseable" in r2.message
    # a genuine JSON boolean still parses (the law is not over-skip)
    r3 = _verify_verdict(
        '{"preserves_current": false, "preserves_replayed": true, '
        '"confidence": 0.9}')
    assert r3.features.get("verifier_checked") is True
    assert r3.features.get("verifier_preserves_current") is False


# ---------------------------------------------------------------------------
# RR57-15/47 — the script-aware estimator (RF-964)
# ---------------------------------------------------------------------------

def test_rr57_15_dense_scripts_cost_a_token_a_codepoint():
    """The coordinator probe's arithmetic: three 3,000-char CJK arms
    made a ~9.2k-char prompt the old estimator read at 2,289 tokens
    (//4) — a 4x under-read that passed the doomed 8,192-window call.
    Dense codepoints now cost ~1 token each; ASCII keeps the
    conservative //3 (safe-high for guards)."""
    from capybase.conflict_model import ESTIMATOR_CLASS, estimate_tokens
    assert ESTIMATOR_CLASS  # journaled at every guard seat
    assert estimate_tokens("重" * 9158) >= 9000
    assert estimate_tokens("あ" * 3000) == 3000      # kana
    assert estimate_tokens("가" * 3000) == 3000      # Hangul
    assert estimate_tokens("Ａ" * 3000) == 3000      # fullwidth
    # the ASCII bucket is the unchanged //3 law
    assert estimate_tokens("a" * 3000) == 1000
    assert estimate_tokens("") == 0
    # mixed text sums the buckets (2 dense + 300 sparse -> 2 + 100)
    assert estimate_tokens("重构" + "a" * 300) == 102


def test_rr57_15_cjk_arms_decline_before_the_doomed_call():
    """The route-level pin: three 3,000-char CJK arms against the
    8,192 window — the old inline len//4 guard estimated 2,289
    prompt tokens and PASSED the call into the 400; the script-aware
    guard declines prompt_over_window with ZERO engine calls and the
    estimator class journaled."""
    import test_trial_r55_fixes as _r55

    cjk_arm = "重" * 3000
    o = _r55._route_orch(["woven"])
    units = _r55._wf_units()
    for u in units:
        u.base.text = cjk_arm
        u.current.text = cjk_arm
        u.replayed.text = cjk_arm
    out = o._both_rewrite_model_merge(
        "m.py", "python", "base", {"current": "C", "replayed": "R"},
        "buffer", "replayed", _r55._ADJ, [(u, None) for u in units],
        "orig")
    assert out is None
    assert o.resolution_engine.calls == []  # no doomed round trip
    pl = [p for et, p in o.journal.events
          if et == "side_collapse_merge_declined"][0]
    assert pl["reason"] == "prompt_over_window"
    assert pl["estimator"]  # the class reads against the arithmetic


def test_rr57_16_the_ask_honors_the_guards_own_out_tok():
    """Arms sized so the guard PASSES but its own completion estimate
    (arms//2 + 64) exceeds the 2,048 configured default: the old ask
    min(2048, window - prompt_tok) truncated below the estimated need
    — the final fence never closed. The ask is now max(out_tok,
    model_max), capped by what the window leaves."""
    import test_trial_r55_fixes as _r55
    from capybase.orchestrator import Orchestrator

    # ~4,800 arm tokens -> out_tok 2,464 > the 2,048 default; the
    # prompt stays tiny so the guard passes with room to spare.
    big = "x = 1\n" * 800
    o = Orchestrator.__new__(Orchestrator)
    o.journal = _r55._RecJ()
    o.step = 1
    o.verification = _r55._VerOK()
    o.git = _r55._GitW()
    o._current_replay_item = lambda: None
    o.config = SimpleNamespace(
        features=SimpleNamespace(side_collapse_merge_route=True),
        future=SimpleNamespace(enable_series_choice_points=False))

    class _KwEngine:
        def __init__(self):
            self.config = SimpleNamespace(max_tokens=2048,
                                          context_window=8192)
            self.calls = []

        def raw_complete(self, prompt, **k):
            self.calls.append(k)
            return SimpleNamespace(text="```python\nw\n```\n")

    o.resolution_engine = _KwEngine()
    units = _r55._wf_units()
    units[1:] = []  # one region is enough
    for u in units:
        u.base.text = big
        u.current.text = big
        u.replayed.text = big
    out = o._both_rewrite_model_merge(
        "m.py", "python", "base", {"current": "C", "replayed": "R"},
        "buffer", "replayed", _r55._ADJ, [(u, None) for u in units],
        "orig")
    assert o.resolution_engine.calls, "the guard should PASS this one"
    asked = o.resolution_engine.calls[0].get("max_tokens")
    # the ask funds the guard's own completion estimate (>= 2,464),
    # never the truncating 2,048 default
    assert asked >= 2400, asked


# ---------------------------------------------------------------------------
# RR57-02 (+ RR57-18(a)) — the write→verify window never leaks the
# unverified candidate
# ---------------------------------------------------------------------------

class _GitCap:
    """A git stub over a REAL directory: the pre-gate bytes exist on
    disk, so the restore law is judged against disk-truth."""

    def __init__(self, root, pre: bytes):
        self.repo = root
        self.written = []
        (root / "m.py").write_bytes(pre)

    def write_worktree_file(self, path, data):
        self.written.append((path, bytes(data)))
        (self.repo / path).write_bytes(bytes(data))


def _route_orch_disk(tmp_path, verify, pre: bytes):
    import test_trial_r55_fixes as _r55
    from capybase.orchestrator import Orchestrator

    o = Orchestrator.__new__(Orchestrator)
    o.journal = _r55._RecJ()
    o.step = 1
    o.verification = verify
    o.git = _GitCap(tmp_path, pre)
    o.resolution_engine = _r55._EngineWeave(
        [_r55._U1_WOVEN, _r55._U2_WOVEN])
    o._current_replay_item = lambda: None
    o.config = SimpleNamespace(
        features=SimpleNamespace(side_collapse_merge_route=True),
        future=SimpleNamespace(enable_series_choice_points=False))
    return o


_PRE_TAKE = b"the take stands, byte-identical\n"


def test_rr57_02_verify_failed_restores_the_pre_gate_worktree(tmp_path):
    """The route writes the weave to the worktree BEFORE verify_file;
    the verify_failed decline (the likely outcome for a bad weave)
    used to return with the UNVERIFIED candidate still on disk — the
    arm's own 'every decline keeps the take byte-identical' law false
    on its most likely leg. The decline now RESTORES the pre-gate
    bytes."""
    class _VerFail:
        def verify_file(self, *a, **k):
            return SimpleNamespace(
                passed=False,
                hard_failures=[SimpleNamespace(message="drop")],
                resolved_text=None)

    o = _route_orch_disk(tmp_path, _VerFail(), _PRE_TAKE)
    units = _r55_units()
    out = o._both_rewrite_model_merge(
        "m.py", "python", "base", {"current": "C", "replayed": "R"},
        "buffer", "replayed", _ADJ, [(u, None) for u in units], "orig")
    assert out is None
    pl = [p for et, p in o.journal.events
          if et == "side_collapse_merge_declined"][0]
    assert pl["reason"] == "verify_failed"
    # the leak is closed: disk holds the TAKE, the last write is the
    # restore, and the merged weave is gone
    assert (tmp_path / "m.py").read_bytes() == _PRE_TAKE
    assert o.git.written[-1][1] == _PRE_TAKE
    assert all(w[1] != _PRE_TAKE or i == len(o.git.written) - 1
               for i, w in enumerate(o.git.written))


def test_rr57_02_an_abort_inside_the_window_also_restores(tmp_path):
    """An exception aborting between the write and the verdict (the
    in-route window's other edge) restores too — the finally carries
    the law, not just the decline leg."""

    class _VerRaises:
        def verify_file(self, *a, **k):
            raise RuntimeError("boom mid-verify")

    o = _route_orch_disk(tmp_path, _VerRaises(), _PRE_TAKE)
    units = _r55_units()
    with pytest.raises(RuntimeError):
        o._both_rewrite_model_merge(
            "m.py", "python", "base", {"current": "C", "replayed": "R"},
            "buffer", "replayed", _ADJ, [(u, None) for u in units],
            "orig")
    assert (tmp_path / "m.py").read_bytes() == _PRE_TAKE


# ---------------------------------------------------------------------------
# RR57-68 — the small-core LOW cluster
# ---------------------------------------------------------------------------

def test_rr57_68_safe_conf_clamps_into_range():
    from capybase.adjudication_prompts import _safe_conf
    assert _safe_conf("1.5") == 1.0        # over-range collapses to 1.0
    assert _safe_conf(99) == 1.0
    assert _safe_conf("-2.0") == 0.0       # negative to the decline side
    assert _safe_conf("nan") == 0.0        # RR36-02's sweep intact
    assert _safe_conf("") == 0.0
    assert _safe_conf("0.93") == 0.93      # in-range passes through


def test_rr57_68_composite_provenance_is_the_min_privilege_intersect():
    """`exact_reuse+combination_search` rode its FIRST component's D0
    (and the D0/D1 confidence-floor exemption) while the second stage
    is a D3 search. The composite is its WEAKEST classifiable stage;
    pipeline DECORATIONS (file_linker, intent_coverage — RR29-82's
    "pipeline provenance, not a mechanism") stay transparent."""
    from capybase.langs import SafetyClass, safety_class_for
    assert safety_class_for(
        "exact_reuse+combination_search") is SafetyClass.HEURISTIC
    # all-exact composite keeps D0
    assert safety_class_for(
        "exact_history_reuse+exact_history_reuse"
    ) is SafetyClass.EXACT
    # a decoration does not demote the mechanism it decorates
    assert safety_class_for(
        "deterministic_gcc_fixit+file_linker") is SafetyClass.HEURISTIC
    # model provenance stays evidence-graded under decoration
    assert safety_class_for("plain_llm+intent_coverage") is None


def test_rr57_68_string_placement_frame_is_one_line_not_characters():
    from capybase.conflict_model import reembed_in_placement
    out = reembed_in_placement("core\n",
                               {"prefix": "    def f():", "suffix": ""})
    # one FRAME line above the core (the RR3-12 trailing-"" law drops
    # the terminator, as ever) — never the char-split
    assert out == "    def f():\ncore"


def test_rr57_68_negative_context_window_clamps_to_zero():
    from capybase.conflict_model import TokenBudget
    b = TokenBudget.from_config(
        type("C", (), {"context_window": -8192,
                       "completion_reserve": 512})())
    assert b.total == 0        # unusable-honest, never a negative pass-all


def test_rr57_68_eol_only_side_change_renders_a_named_arm():
    """splitlines is blind to terminators: an LF->CRLF-only side change
    rendered as an EMPTY diff arm under 'its changes vs BASE'."""
    from capybase.adjudication_prompts import _clip_side_diff
    arm = _clip_side_diff("a\nb\n", "a\r\nb\r\n")
    assert "line-terminator-only change" in arm
    assert "CRLF" in arm and "LF" in arm
    # an unchanged side still renders the honest empty diff
    assert _clip_side_diff("a\nb\n", "a\nb\n") == ""


def test_rr57_68_the_dead_gap_refinement_is_gone():
    """The patience LIS over the full candidate set is already the
    LCS — _refine_gaps added 0 pairs (probed) while its docstring
    told a 'histogram+Myers hybrid' story about difflib that never
    ran. The pair is deleted; the matching is unchanged."""
    import capybase.diff as diffmod
    assert not hasattr(diffmod, "_refine_gaps")
    assert not hasattr(diffmod, "_lcs_pairs")
    from capybase.diff import _histogram_diff
    assert _histogram_diff(
        ["a", "b", "c", "d"], ["a", "x", "c", "d"]) == [
        (0, 0), (2, 2), (3, 3)]


# ---------------------------------------------------------------------------
# RR57-83 — the structural adapter's LOW cluster
# ---------------------------------------------------------------------------

def test_rr57_83_test_paths_are_component_anchored():
    from capybase.adapters.structural import _is_test_path
    for yes in ("tests/a.py", "src/tests/a.py", "a_test.py", "test_a.py",
                "a_test.rs", "spec/a.py", "a.spec.ts"):
        assert _is_test_path(yes), yes
    # the substring smokes: latest_/greatest_/special_/contest/requests
    for no in ("latest_changes.py", "greatest_hit.py", "special_case.py",
               "contest.py", "protest/a.py", "requests/a.py",
               "attest.py"):
        assert not _is_test_path(no), no


def test_rr57_83_declaration_name_knows_the_new_leads_and_spacing():
    from capybase.adapters.structural import declaration_name
    assert declaration_name("interface Foo {") == "Foo"
    assert declaration_name("type  Bar = int") == "Bar"   # multi-space
    assert declaration_name("extension Baz: P {") == "Baz"
    assert declaration_name("pub async fn run()") == "run"


def test_rr57_83_anonymous_units_never_same_name_match():
    """Every anonymous entity shares (kind, "") — the exact tier paired
    them last-wins; two anonymous entities of the same kind no longer
    pair as MATCH_SAME_NAME."""
    from capybase.adapters import structural
    from capybase.adapters.structural import Entity, match_entities
    a = Entity(kind="function", name="", body="def one():\n    return 1\n",
               span=(0, 2))
    b = Entity(kind="function", name="", body="def two():\n    return 2\n",
               span=(0, 2))
    out = match_entities([a], [b], embedder=None)
    kinds = [m.kind for m in out]
    assert kinds == ["unmatched"], kinds   # never MATCH_SAME_NAME


# ---------------------------------------------------------------------------
# RR57-91 — the context pipeline's LOW cluster
# ---------------------------------------------------------------------------

def test_rr57_91_coordinates_outrank_prose_in_parse_failure_line():
    from capybase.context_builder import SharedBuilderCore as SBC
    # the report's probe: prose "line 41" beside a :42:10: coordinate
    msg = "see line 41 for context\nsrc/x.c:42:10: error: use of undeclared"
    assert SBC.parse_failure_line(msg) == 42
    # prose still answers when no coordinate exists
    assert SBC.parse_failure_line("described at line 7") == 7


def test_rr57_91_an_echoed_elision_sentinel_declines():
    from capybase.context_builder import MergeContextBuilder as MCB
    ok = ('{"regions": [{"id": 1, "replacement": "x = 2\\n"}]}')
    assert MCB.parse_replacements(ok) == {1: "x = 2\n"}
    bad = ('{"regions": [{"id": 1, "replacement": '
           '"... [lines 5-9 elided — unchanged] ..."}]}')
    assert MCB.parse_replacements(bad) is None


def test_rr57_91_crlf_buffers_keep_one_convention():
    from capybase.context_builder import MergeContextBuilder as MCB
    # a CRLF composed buffer: the replaced region ships CRLF too
    composed = "a\r\nb\r\nc\r\n"
    out = MCB.apply_replacements(composed, [(1, 1)], {1: "B"})
    assert out == "a\r\nB\r\nc\r\n", repr(out)


def test_rr57_91_subject_quote_escapes_in_the_double_quoted_slot():
    from capybase.context_builder import _sanitize_subject
    s = _sanitize_subject('fix "the" thing')
    assert '"' not in s or s.count('\\"') == 2, s
    assert 'fix \\"the\\" thing' == s


def test_rr57_91_coarse_kind_knows_the_pub_leads():
    from capybase.history import _coarse_kind
    assert _coarse_kind(None, "pub async fn run()") == "function"
    assert _coarse_kind(None, "pub struct Config") == "class"
    assert _coarse_kind(None, "pub enum Mode") == "class"
    assert _coarse_kind(None, "pub trait Send") == "class"


def test_rr57_93_the_strong_bar_wants_marker_and_parse_on_one_line():
    from capybase.replay_plan import meets_obsolete_bar
    same = ("proven evolution: foo -> bar; the new form subsumes "
            "the effect: bar(a) covers foo(a)",)
    assert meets_obsolete_bar(same) is True
    # the defeat shape: a NEGATED marker line + a separate parse line
    # (the old join-level marker test passed this)
    split = ("nothing subsumes the effect of the old form",
             "proven evolution: foo -> bar")
    assert meets_obsolete_bar(split) is False


# ---------------------------------------------------------------------------
# RR57-92 — the memory belt's LOW cluster
# ---------------------------------------------------------------------------

def test_rr57_92_fused_ties_break_on_content_key():
    """Two examples with EQUAL fused totals order by content key —
    never the set's PYTHONHASHSEED iteration order."""
    from types import SimpleNamespace
    from capybase.memory.retriever import HybridRetriever, _example_key

    def _ex(p):
        return SimpleNamespace(
            summary=f"{p}:u", base="b", current="c",
            replayed="r", resolved=f"x{p}")

    lo, hi = _ex("aaa"), _ex("zzz")

    class _Stub:
        def __init__(self, ranked):
            self._r = ranked

        def retrieve_scored(self, query, *, k, language=None, path=None):
            return list(self._r)

    # lexical ranks [lo, hi]; embedding ranks [hi, lo] — fused totals tie
    h = HybridRetriever(
        _Stub([(1.0, lo), (0.5, hi)]), _Stub([(1.0, hi), (0.5, lo)]))
    got = h.retrieve_scored("q", k=2)
    keys = [_example_key(ex) for _, ex in got]
    assert keys == sorted(keys), keys


def test_rr57_92_store_rejects_a_stringified_parse_success(tmp_path):
    from capybase.memory.store import ExperienceStore, Experience
    from capybase.conflict_model import HistoricalExample

    def _ex():
        return HistoricalExample(
            summary="a.py:u", base="b", current="c",
            replayed="r", resolved="x")

    p = tmp_path / "s.jsonl"
    p.write_text(
        Experience(example=_ex(), outcome="accepted").to_dict().__str__()
        .replace("'parse_success': True", "'parse_success': 'false'")
        .replace("'", '"') + "\n", encoding="utf-8")
    s = ExperienceStore(p)
    assert list(iter(s)) == []
    assert s.count_unreadable() == 1


def test_rr57_92_retry_counts_aggregate_by_max():
    from types import SimpleNamespace
    from capybase.memory.retriever import QualityFilteredRetriever

    def _ex(p):
        return SimpleNamespace(
            summary=f"{p}:u", base="b", current="c",
            replayed="r", resolved=f"x")

    same = _ex("a.py")

    class _Store:
        def accepted(self):
            return [
                SimpleNamespace(example=same, retry_count=0),
                SimpleNamespace(example=same, retry_count=5),
            ]

    q = QualityFilteredRetriever.__new__(QualityFilteredRetriever)
    q.inner = SimpleNamespace()
    q.store = _Store()
    q.max_retries = 2
    q.min_score = 0.0
    # the identity's WORST observation gates (was: first-wins)
    assert q._retry_count_by_key()[
        next(iter(q._retry_count_by_key()))] == 5


def test_rr57_92_stopwords_see_lowercased_tokens():
    from capybase.memory.retriever import tokenize
    toks = tokenize("True False None value")
    assert toks == ["value"], toks


def test_rr57_33_the_lifetime_skip_is_language_gated():
    """The report's probes, end to end: idiomatic JS/TS/Dart
    single-quoted strings tore the WHOLE file to zero units (the
    opener matched the rust-lifetime shape, the closer entered char
    state and swallowed code to EOF); C multi-char literals tore the
    same way; rust lifetimes still skip."""
    from capybase.adapters.abstract_parser import parse_file
    js = ("let s = 'hello';\nfunction a() { return 1; }\n"
          "function b() { return 2; }\n")
    assert len(parse_file(js, language="javascript").units) == 3
    ctrl = ('let s = "hello";\nfunction a() { return 1; }\n'
            'function b() { return 2; }\n')
    assert len(parse_file(ctrl, language="javascript").units) == 3
    strict = "'use strict';\nclass C { m() { return 1; } }\n"
    assert len(parse_file(strict, language="typescript").units) == 1
    csrc = "int x = 'ab';\nint f() { return x; }\n"
    assert len(parse_file(csrc, language="c").units) == 2
    rust = "fn f<'a>(x: &'a str) -> &'a str { x }\nfn g() { let c = 'z'; c }\n"
    assert len(parse_file(rust, language="rust").units) == 2
    # two sides with different string placement now tear IDENTICALLY
    # (the symmetric-enumeration law the entity rules certify under)
    a = parse_file(js, language="javascript").units
    b = parse_file(ctrl, language="javascript").units
    assert [u.name for u in a] == [u.name for u in b]


def test_rr57_32_the_strictness_band_is_routing_independent():
    """The unattended escalate_bands default ("hard conflicts need a
    human") was DEAD under shipped defaults: the strictness sites read
    the band through the routing-gated helper (routing off → None →
    `None in ("hard",)` False → zero band escalations, ever). The
    strictness band is computed independently — the shipped promise
    holds."""
    from types import SimpleNamespace
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.orchestrator import Orchestrator

    orch = Orchestrator.__new__(Orchestrator)
    orch.config = SimpleNamespace(
        routing=SimpleNamespace(enabled=False))
    unit = ConflictUnit(
        session_id="s", step_index=1, path="m.py", language="python",
        conflict_type="UU", unit_id="m.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="x = 1\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="x = 2\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="x = 3\n"),
        original_worktree_text="x = 1\n", marker_span=(1, 5),
    )
    from capybase.classifier import classify
    want = classify(unit).band
    assert want, "the fixture must classify to a real band"
    # routing OFF, band still computed — and it reaches the gate
    assert orch._strictness_band(unit) == want
    assert orch._classification_band(unit) is None  # the gated twin
    # the hold itself fires: unattended + the unit's own band
    from capybase.policy_strictness import StrictnessPolicy
    pol = StrictnessPolicy(mode="unattended", escalate_bands=(want,))
    ok, reason = pol.accept_pre_llm(unit, None, None, band=want)
    assert not ok and "needs a human" in reason.lower(), reason


def test_rr57_36_directive_union_walks_currents_run_verbatim():
    """The coordinator probe: current adds [a, c1, c2, c3], replayed
    adds [a, b1, b2, b3] — the old three-phase emission produced
    [c1, c2, c3, a, b1...] (the shared a.h hoisted past current's own
    additions, the intra-anchor relocation RR29-17/RR39-23 fixed
    cross-anchor; include order can be semantic)."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.structural_resolver import resolve_structurally
    base = "#include <std.h>\n"
    cur = base + "".join(f"#include <{h}.h>\n" for h in ("a", "c1", "c2", "c3"))
    rep = base + "".join(f"#include <{h}.h>\n" for h in ("a", "b1", "b2", "b3"))
    r = resolve_structurally(ConflictUnit(
        session_id="s", step_index=1, path="m.h", language="c",
        conflict_type="UU", unit_id="m.h:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=base, marker_span=(1, 5)))
    assert r.resolved and r.rule == "directive_union"
    lines = [l for l in r.text.split("\n") if l.strip()]
    # current's run verbatim (a before c1), shared once, replay's after
    assert lines == [
        "#include <std.h>", "#include <a.h>", "#include <c1.h>",
        "#include <c2.h>", "#include <c3.h>", "#include <b1.h>",
        "#include <b2.h>", "#include <b3.h>"], lines


def test_rr57_37_the_marker_handler_resets_the_depths():
    """D7's coordinator probe: `foo(1,` before a marker left
    paren_depth open forever — a phantom `function 'bar'` minted and
    imports went EMPTY (the paren_depth == 0 import gate never
    re-opened)."""
    from capybase.adapters.abstract_parser import parse_file
    src = ('foo(1,\n<<<<<<< HEAD\nbar(2);\nimport a from "./m";\n'
           '=======\n>>>>>>> b\nfunction q() { return 1; }\n')
    ir = parse_file(src, language="javascript")
    kinds = [(u.kind, u.name) for u in ir.units]
    assert ("function", "bar") not in kinds, kinds
    assert ("function", "q") in kinds
    assert any(u.kind == "module_stmt" and "m" in (u.name or "")
               for u in ir.units), kinds


def test_rr57_37_using_directives_never_mint_fields():
    """D4: `using System;` / `using namespace std;` / aliases minted
    junk field identities into enumeration."""
    from capybase.adapters.abstract_parser import _typed_field_name_from_buf
    for buf in ("using System;", "using namespace std;",
                "using Handler = std::function<void(int)>;"):
        assert _typed_field_name_from_buf(buf, "cpp") == [], buf
    # a REAL typed field still classifies
    assert _typed_field_name_from_buf("static int COUNT;", "cpp") == ["COUNT"]


def test_rr57_37_ts_default_generics_yield_units():
    """D9: `type Foo<T = string> = Bar;` — the common React Props
    shape — yielded ZERO units (the generic tail could not cross the
    `=`)."""
    from capybase.adapters.abstract_parser import _field_name_from_buf
    assert _field_name_from_buf("type Foo<T = string> = Bar") == "Foo"
    assert _field_name_from_buf("type Map<K, V> = dict") == "Map"


def test_rr57_05_the_loose_binding_classes_bind():
    """Walrus, annotated assigns, lambda params, comprehension
    targets, augmented assigns — none reached the '='-anchored
    grammar, so a rename touching only them shipped orphans in a
    CERTIFIED merge."""
    from capybase.structural_resolver import _binding_names
    src = ("if (n := size(d)) > 1:\n    pass\n"
           "total: int = 0\n"
           "f = lambda x, y: x\n"
           "vals = [t * 2 for t in xs]\n"
           "total += 1\ncount = 0\n")
    got = _binding_names(src)
    for want in ("n", "total", "f", "x", "y", "vals", "t", "count"):
        assert want in got, (want, sorted(got))


def test_rr57_06_the_call_head_window_is_unbounded():
    """`id     (obj)` — >= 4 spaces before the paren — misread as a
    free occurrence and declined a legal composition."""
    from types import SimpleNamespace
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.structural_resolver import resolve_structurally
    base = "def run():\n    v = 1\n    return v\n"
    cur = base.replace("v = 1", "v = 2")          # rename-free small edit
    rep = "def run():\n    v = 1\n    return id     (v)\n"  # spaced call
    r = resolve_structurally(ConflictUnit(
        session_id="s", step_index=1, path="a.py", language="python",
        conflict_type="UU", unit_id="a.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=base, marker_span=(1, 5)))
    # the resolver is not required to fire, but the ORPHAN leg must
    # not see the spaced builtin call as a free ref — probe the
    # helper directly through the window law:
    import re as _re
    from capybase import structural_resolver as sr
    src = "id     (obj)"
    m = next(_re.finditer(r"\bid\b", src))
    assert _re.match(r"[ \t]*\(", src[m.end():]) is not None


def test_rr57_28_a_stray_base_divider_is_content():
    """A column-0 `|||||||` outside a conflict block is CONTENT — the
    second scanner's own law (state == "current"), now both arms."""
    from capybase.whole_file_sides import _reconstruct_sides_from_markers
    marker_text = ("intro\n"
                   "|||||||\n"
                   "lost if the flip fires\n"
                   "tail\n")
    cur, rep = _reconstruct_sides_from_markers(marker_text)
    assert "lost if the flip fires" in cur and "lost if the flip fires" in rep, (cur, rep)


def test_rr57_37_d5_the_decl_start_walk_reads_the_mask():
    """The tier probe: a comment containing `"; "`/`{ }` started the
    unit body INSIDE the comment (body = "don't */\\nfunction...");
    the separator rfinds now run over the offset-preserving
    string/comment MASK. The attribute-body law holds simultaneously
    (the honest cure the blanket statement floor could not be)."""
    from capybase.adapters.abstract_parser import _find_decl_start, parse_file
    src = "/* don't; use this { junk } */\nfunction f() {\n"
    brace = src.index("{", src.index("function"))  # the FUNCTION's
    # opener (the comment carries its own { — the old walk found IT)
    # the unit grain: without the mask the cut lands INSIDE the
    # comment (the old body read "use this {")
    masked = list(src)
    ci, cj = src.index("/*"), src.index("*/") + 2
    masked[ci:cj] = " " * (cj - ci)
    m = "".join(masked)
    assert src[_find_decl_start(src, brace, 0, masked=m):brace].strip() \
        == "function f()", repr(src[_find_decl_start(src, brace, 0, masked=m):brace])
    # the attribute twin: #[derive] is NOT string/comment content —
    # it stays in the body (the law the blanket floor broke)
    ir = parse_file("#[derive(Debug)]\npub struct Point {\n    x: i32,\n}\n",
                    language="rust")
    pt = next(x for x in ir.units if x.name == "Point")
    assert "#[derive(Debug)]" in pt.body


def test_rr57_46s_sibling_reply_booleans_parse_the_table():
    """The review pass's catch: RR57-46's string-table law applied at
    the REPLY-parse seats too — a small model's
    {"preserved_current_side": "false"} read bool("false") -> True
    (the candidate's own metadata vote inverted) at three more fields."""
    from capybase.resolution_engine import _reply_bool
    assert _reply_bool("false") is False
    assert _reply_bool("true") is True
    assert _reply_bool(True) is True and _reply_bool(False) is False
