"""REVIEW-REPORT-18 Phase 8 pins — the extension-I residuals
(RR30-26..39: digest bound, scalar classification, the consult-decision
records, the model-seat exclusion, packet digests, and the EF-family
tolerance/parity sweep).

Victim pins stash-verified RED pre-fix on the seven-file stash
(decision_seats.py, verification.py, composition_guard.py,
orchestrator.py, evidence_attribution.py, evidence_replay.py,
evidence_explain.py, sibling_evidence.py, semantic_shadow.py);
controls green both sides.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from tests.test_composition_guard_r31 import _orch
from tests.test_r35_f1 import STRUCTURAL, _add_add_world, _stash
from tests.test_stall_frame_fork import _FakeOrch, _fork


# ---------------------------------------------------------------- 26

def test_rr30_26_digest_bounds_single_huge_lines():
    """RR30-26 (fails pre-fix): each half's FIRST admitted line was
    unguarded — a single 3,000-char line (minified JSON, a generated
    data row) returned 3,000+ chars, hit the packet guard's
    packet_budget_exhausted at the chokepoint, and silently skipped
    the seat exactly where the line-aligned digest was supposed to
    make evidence fit."""
    from capybase.decision_seats import _digest
    out = _digest("x" * 3000, 1200)
    assert len(out) <= 1200 + 60          # content bounded + marker
    assert "…" in out                     # the cut is MARKED
    # both ends huge: head and tail each clamp
    both = "A" * 2000 + "\n" + "\n".join(f"m{i}" for i in range(50)) \
        + "\n" + "B" * 2000
    assert len(_digest(both, 1200)) <= 1200 + 60
    # control: the normal multi-line digest is unchanged
    multi = "\n".join(f"line {i}" for i in range(200))
    m = _digest(multi, 1200)
    assert "lines total, middle elided" in m and len(m) <= 1300


# ---------------------------------------------------------------- 27

def _s27_ctx(base, cur, rep, path="Cargo.toml", lang="toml"):
    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit,
    )
    from capybase.verification import VerificationContext
    unit = ConflictUnit(
        session_id="s", step_index=1, path=path, language=lang,
        unit_id="u:0:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=base, marker_span=(0, 1))
    return VerificationContext(
        unit=unit,
        candidate=CandidateResolution(
            candidate_id="c1", unit_id="u:0:0", model_name="t",
            prompt_version="t", resolved_text=cur),
        config=SimpleNamespace(preservation_deletion_carveout=True,
                               reject_if_copies_one_side=True))


_S27_TABLE = (
    '[features]\nalpha = ["a"]\nbeta = ["a", "b"]\n',
    '[features]\nalpha = ["a", "c"]\nbeta = ["a", "b", "c"]\n',
    '[features]\nalpha = ["a", "z"]\nbeta = ["a", "b", "d"]\n',
)


def test_rr30_27_multi_anchor_toml_is_not_safe_scalar():
    """RR30-27 (fails pre-fix): the extension arm claimed the whole
    FORMAT — a two-anchor features-table reorganization classified
    SAFE_SCALAR ('defensible either/or') although the loser's rows are
    an additive-loss shape the extension is not proof of."""
    from capybase.change_accounting import derive_missing_obligations
    from capybase.verification import (
        PreservationHeuristicValidator, _classify_exclusive_choice,
    )
    b, c, r = _S27_TABLE
    ctx = _s27_ctx(b, c, r)
    missing = derive_missing_obligations(b, c, r, c)
    assert all(o.exclusive for o in missing)         # the precondition
    assert _classify_exclusive_choice(ctx, missing) == "GENERIC_EXCLUSIVE"
    res = PreservationHeuristicValidator().verify(ctx)
    assert res.features["exclusive_proof_class"] == "GENERIC_EXCLUSIVE"


def test_rr30_27_version_string_stays_safe_scalar():
    """RR30-27 control (green both sides): the version-string
    specimen — both sides changed the SAME key — keeps its
    defensible-choice pass."""
    from capybase.change_accounting import derive_missing_obligations
    from capybase.verification import (
        PreservationHeuristicValidator, _classify_exclusive_choice,
    )
    b = '[package]\nname = "x"\nversion = "1.0.0"\n'
    c = '[package]\nname = "x"\nversion = "1.1.0"\n'
    r = '[package]\nname = "x"\nversion = "2.0.0"\n'
    ctx = _s27_ctx(b, c, r)
    missing = derive_missing_obligations(b, c, r, c)
    assert _classify_exclusive_choice(ctx, missing) == "SAFE_SCALAR"
    res = PreservationHeuristicValidator().verify(ctx)
    assert res.passed is True
    assert res.features["preservation_result"] == "choice_required"


# ---------------------------------------------------------------- 28+29

def test_rr30_28_taken_add_add_records_the_consult_decision(
        tmp_path, monkeypatch):
    """RR30-28 (fails pre-fix): the add/add take IS a consult decision
    riding the buffer, but the seam never recorded it into
    _intent_consult_decided — the fork's only decline check — so the
    exactly-one-clean probe could overwrite the consult-endorsed take
    with the OTHER side's whole frame (duckdb-0143's harm pattern one
    seat over)."""
    from capybase.orchestrator import StepResult
    import capybase.decisions as _dec
    unit, cand = _add_add_world()
    orch = _orch(tmp_path, "rr30-28")
    orch.config.features.add_add_consult = True
    _stash(orch)

    def _fake_ask(client, question, unit_key=None):
        return SimpleNamespace(
            ok=True,
            answer=SimpleNamespace(choice="take_replayed_file",
                                   probabilities=None))
    monkeypatch.setattr(_dec, "ask_question", _fake_ask)
    orch._write_and_stage(
        "new.py", STRUCTURAL, StepResult(step_index=1),
        accepted=[(unit, cand)])
    # the record exists, PATH-keyed (RR31-32: session-scoped like the
    # question latch — a later step's fork cannot side-swap a decision
    # the seat can never re-make)
    assert "new.py" in orch._intent_consult_decided


def test_rr30_28_fork_declines_over_a_consult_endorsed_take():
    """RR30-28 fork leg (fails pre-fix without the seam record): a
    seeded add/add decision declines the deterministic frame take —
    the consult's buffer stands byte-identical."""
    fake = _FakeOrch(clean_texts={None} | set())  # a clean frame exists
    fake.clean_texts = {fake.cur_text}
    # RR31-32: path-keyed (session-scoped)
    fake._intent_consult_decided = {fake.path}
    assert _fork(fake) is False
    assert (fake.repo / fake.path).read_text() == fake.merged_text


def test_rr30_29_abstention_is_not_an_endorsement():
    """RR30-29 (fails pre-fix): on this wire an abstain is the choice
    STRING NONE_OF_THE_ABOVE — the bare `is not None` predicate
    recorded it as a DECIDED endorsement and the fork declined a
    reachable rescue on a non-decision."""
    from capybase.composition_guard import intent_consult_decided
    assert intent_consult_decided("NONE_OF_THE_ABOVE") is False
    assert intent_consult_decided(None) is False
    assert intent_consult_decided("keep_deterministic_answer") is True
    assert intent_consult_decided("take_rewrite_replayed") is True


# ---------------------------------------------------------------- 30+31

def test_rr30_30_model_merged_landing_declines_the_consult(
        tmp_path, monkeypatch):
    """RR30-30 (fails pre-fix): the R32-F2 template's model-seat
    exclusion was not cloned — the consult fired on an empty-base file
    whose buffer was a MODEL merge, and a confident wholesale take
    replaced the model's build-passed weave."""
    from capybase.composition_guard import add_add_consult
    unit, cand = _add_add_world()
    orch = _orch(tmp_path, "rr30-30")
    orch.config.features.add_add_consult = True
    _stash(orch)
    # model_name == the configured model id: the model seat spoke
    from capybase.orchestrator import CandidateResolution
    model_cand = CandidateResolution(
        candidate_id="c1", unit_id=unit.unit_id,
        model_name=orch.config.model.model,
        prompt_version="v", resolved_text=STRUCTURAL)
    assert add_add_consult(orch, "new.py", [(unit, model_cand)],
                           STRUCTURAL) is None
    # the provenance twin: model_context_merge
    mc2 = SimpleNamespace(model_name="other", provenance="model_context_merge")
    assert add_add_consult(orch, "new.py", [(unit, mc2)],
                           STRUCTURAL) is None
    # control: a deterministic/structural landing still consults
    assert add_add_consult(orch, "new.py", [(unit, cand)],
                           STRUCTURAL) is not None


def test_rr30_31_packet_carries_bounded_side_digests(
        tmp_path, monkeypatch):
    """RR30-31 (fails pre-fix): the packet's state carried only the
    path and two line counts — the seat judged WHICH construction
    governs from a size coin flip. The context now carries bounded
    verbatim digests of each side."""
    from capybase.composition_guard import add_add_consult
    unit, cand = _add_add_world()
    orch = _orch(tmp_path, "rr30-31")
    orch.config.features.add_add_consult = True
    _stash(orch)
    captured = {}

    def _fake_ask(client, question, unit_key=None):
        captured["q"] = question
        return SimpleNamespace(
            ok=True, answer=SimpleNamespace(
                choice="NONE_OF_THE_ABOVE", probabilities=None))
    import capybase.decisions as _dec
    monkeypatch.setattr(_dec, "ask_question", _fake_ask)
    add_add_consult(orch, "new.py", [(unit, cand)], STRUCTURAL)
    ctx_text = "\n".join(captured["q"].context)
    assert "the current construction (digest):" in ctx_text
    assert "the replayed construction (digest):" in ctx_text
    assert "return 1" in ctx_text and "return 2" in ctx_text  # verbatim
    assert captured["q"].packet_chars() < 6000


# ---------------------------------------------------------------- 32..34, 39

def _rr30_journal(tmp_path, events, name="j.jsonl"):
    p = tmp_path / name
    p.write_text("\n".join(json.dumps(e) for e in events) + "\n")
    return p


def test_rr30_32_legacy_claim_schema_never_crashes_the_cli(tmp_path):
    """RR30-32 (fails pre-fix): AcceptancePolicy.decide_keys raises
    IndexError on a claim whose subject lacks the unit: prefix —
    _claim_key admits it, the parse guard passes, and the bare policy
    call crashed `attribute()` out of the CLI, bypassing the honesty
    guard. Replay's RR19-45 law, mirrored: reported unresolved."""
    from capybase.evidence_attribution import attribute, _derive
    from capybase.evidence_fabric import Fabric
    from unittest.mock import Mock
    # a policy whose decide_keys raises on a prefix-less subject —
    # the AcceptancePolicy shape, faked to isolate the seam
    class RaisingPolicy:
        name = "raising"
        version = "1"

        def decide_keys(self, fab, keys, *, current=None):
            if any(not str(k[0]).startswith("unit:") for k in keys):
                raise IndexError("tuple index out of range")
            from capybase.evidence_fabric import Decision
            return Decision(result="auto", policy_name=self.name,
                            policy_version=self.version,
                            input_claims=tuple(keys), evidence_ids=(),
                            rule_path="")
    dec = Mock(policy_name="raising", input_claims=(("x", "y", "z"),),
               result="auto", rule_path="")
    out = _derive(Fabric(), [dec], {"raising": RaisingPolicy})
    assert out[0]["result"] is None          # unresolved, not a crash
    # end-to-end: a journal with one normal decision reports
    journal = _rr30_journal(tmp_path, [
        {"event_type": "decision_made",
         "payload": {"result": "auto", "policy_name": "raising",
                     "policy_version": "1",
                     "input_claims": [["x", "y", "z"]],
                     "evidence_ids": [], "rule_path": ""}},
    ])
    rep = attribute(journal)
    assert isinstance(rep, dict) and rep["decisions"] == 1


def test_rr30_33_fabric_skipped_records_are_not_support(tmp_path):
    """RR30-33 (fails pre-fix): a torn journal (lost claim_created)
    kept producer X's evidence_observed in the RAW scan while the
    fabric skipped it WHOLE — base and counterfactuals identical,
    zero flips, redundant_support: true over evidence the evidentiary
    base never contained."""
    from capybase.evidence_attribution import attribute
    journal = _rr30_journal(tmp_path, [
        # the claim is never declared...
        {"event_type": "evidence_observed",
         "payload": {"record": {"id": "r1", "producer": "probe_s"},
                     "claims": [["validates", "plan:1", "patch:2"]]}},
        # ...and a consuming decision exists
        {"event_type": "decision_made",
         "payload": {"result": "auto", "policy_name": "p",
                     "policy_version": "1",
                     "input_claims": [["validates", "plan:1",
                                       "patch:2"]],
                     "evidence_ids": ["r1"], "rule_path": ""}},
    ])
    rep = attribute(journal)
    assert rep["fabric_skipped_records"] == 1        # named, counted
    probe = next(p for p in rep["producers"]
                 if p["producer"] == "probe_s")
    assert probe["unconsumed"] is True               # never redundant
    assert probe["redundant_support"] is False


def test_rr30_34_policy_names_normalize_like_replay(tmp_path):
    """RR30-34 (fails pre-fix): attribution resolved policy names
    EXACTLY while the replay sibling re-derived the RR26-32-normalized
    full set — a mixed-case journal certified baseline_agreed over a
    subset with no marker."""
    from capybase.evidence_attribution import _derive
    from capybase.evidence_fabric import Fabric
    from unittest.mock import Mock
    class EchoPolicy:
        name = "RepairPolicy"
        version = "1"
        def decide_keys(self, fab, keys, *, current=None):
            from capybase.evidence_fabric import Decision
            return Decision(result="ok", policy_name=self.name,
                            policy_version=self.version,
                            input_claims=tuple(keys), evidence_ids=(),
                            rule_path="r")
    dec = Mock(policy_name="repair_policy",
               input_claims=(("validates", "plan:1", "patch:2"),),
               result="ok", rule_path="r")
    out = _derive(Fabric(), [dec],
                  {"RepairPolicy": EchoPolicy})
    assert out[0]["result"] == ("ok", "r")   # resolved, not None


def test_rr30_39_one_reader_three_consumers(tmp_path):
    """RR30-39 (fails pre-fix): explain and attribution carried
    hand-rolled tolerant readers — a non-dict payload line took a
    different path in each. All three now project from the canonical
    iter_journal_events."""
    from capybase.journal import iter_journal_events
    from capybase.evidence_attribution import _load
    from capybase.evidence_explain import _iter_journal
    lines = [
        json.dumps({"event_type": "decision_made",
                    "payload": {"result": "auto", "policy_name": "p",
                                "policy_version": "1",
                                "input_claims": [], "evidence_ids": [],
                                "rule_path": ""}}),
        json.dumps({"event_type": "evidence_observed",
                    "payload": "not-a-dict"}),
        json.dumps({"event_type": "other", "payload": {"a": 1}}),
    ]
    p = tmp_path / "j.jsonl"
    p.write_text("\n".join(lines) + "\n")
    canonical = [(et, pl) for _s, et, pl in iter_journal_events(p)
                 if et != "decision_made"]
    attr_events, attr_decisions = _load(p)
    # RR38-40: _iter_journal now returns the unreadable census third
    exp_events, exp_decisions, _exp_unr = _iter_journal(p)
    assert canonical == attr_events == exp_events
    assert len(attr_decisions) == len(exp_decisions) == 1


# ---------------------------------------------------------------- 35+36

def test_rr30_35_pure_insert_sites_decline_named():
    """RR30-35 (fails pre-fix): an empty needle matches every
    position — three identical pure inserts became a site with s0="",
    the ordinal picked the ordinal-th line of the file, and a
    FourWayExample(s0="", s1=<inserted>) shipped as a 'unique
    contiguous match'."""
    from capybase.sibling_evidence import (
        SITE_DEGENERATE, correlate_site, mine_repeated_sites,
    )
    from types import SimpleNamespace
    before = "a\nb\nc\nd\n"
    after = "X\na\nX\nb\nc\nd\n"
    rep = mine_repeated_sites("f.txt", before, after, min_repeats=2)
    degenerate = [s for s in rep.sites if not s.s0]
    assert degenerate                       # the shape is mined...
    site = SimpleNamespace(s0="", s1="INSERTED\n", ordinal=0,
                           repeats=2)
    outcome, ex = correlate_site(site, before, after)
    assert outcome == SITE_DEGENERATE and ex is None   # ...and declines


def test_rr30_36_independence_counts_content_not_spelling():
    """RR30-36 (fails pre-fix): FamilySite.arguments stored the RAW
    regex group — validate(x)/validate( x ) counted as two
    independents and padded a 2-support family to the generalized
    tier."""
    from capybase.sibling_evidence import (
        TIER_EXACT_SHAPE, mine_call_families, support_tier,
    )
    # interleaved unchanged lines keep the diff ops SINGLE-LINE
    # (the v1 miner's shape)
    before = ("validate(x)\nkeep1\nvalidate( x )\nkeep2\n"
              "validate(y)\nother_call(q)\n")
    after = ("validate(x, cfg)\nkeep1\nvalidate( x , cfg)\nkeep2\n"
             "validate(y, cfg)\nother_call(q)\n")
    fams = mine_call_families("f.py", before, after, min_repeats=3)
    val = next(f for f in fams if f.callee_before == "validate")
    assert val.independent == 2             # {x, y}, padding collapsed
    assert support_tier(val.independent) == TIER_EXACT_SHAPE


# ---------------------------------------------------------------- 37

def test_rr30_37_from_dict_mirrors_the_level_invariants():
    """RR30-37 (fails pre-fix): from_dict validated list-ness,
    int-ness, and strict ascent only — levels_run=[] and [-1] both
    deserialized past the constructor's documented invariants."""
    from capybase.semantic_shadow import ShadowVerdict
    base = {"subject": "s", "normal_accepted": True,
            "would_accept": True, "would_reject": False,
            "silent_wrong_merge": False, "counterexample_ids": [],
            "levels_run": [0, 2]}
    assert ShadowVerdict.from_dict(base) is not None      # control
    for bad in ([], [-1]):
        d = dict(base)
        d["levels_run"] = bad
        with pytest.raises(ValueError):
            ShadowVerdict.from_dict(d)


# ---------------------------------------------------------------- 38

def test_rr30_38_establishers_are_only_establishing_classes(tmp_path):
    """RR30-38 (fails pre-fix): 'established despite them by' listed
    every beside-producer — HEURISTIC and ADVISORY included — so a
    human auditing the explanation credited a linter with
    establishing what only the verifier proved."""
    from capybase.evidence_explain import explain_session
    journal = _rr30_journal(tmp_path, [
        {"event_type": "claim_created",
         "payload": {"claim": ["validates", "region:R1", "file:F1"]}},
        {"event_type": "evidence_observed",
         "payload": {"record": {"id": "r1", "producer": "verifier_p",
                                "evidence_class": "PROOF",
                                "polarity": "SUPPORT",
                                "assertion": "it holds"},
                     "claims": [["validates", "region:R1", "file:F1"]]}},
        {"event_type": "evidence_observed",
         "payload": {"record": {"id": "r2", "producer": "linter_p",
                                "evidence_class": "HEURISTIC",
                                "polarity": "SUPPORT",
                                "assertion": "smells fine"},
                     "claims": [["validates", "region:R1", "file:F1"]]}},
        # a model proposal rides beside them — the branch the
        # establisher line renders under
        {"event_type": "evidence_observed",
         "payload": {"record": {"id": "r3", "producer": "model_p",
                                "evidence_class": "MODEL_PROPOSAL",
                                "polarity": "SUPPORT",
                                "assertion": "guess"},
                     "claims": [["validates", "region:R1", "file:F1"]]}},
    ])
    text = explain_session(journal)
    line = [l for l in text.splitlines()
            if "established despite them by" in l]
    assert line, text
    assert "verifier_p" in line[0]
    assert "linter_p" not in line[0]


import pytest  # noqa: E402  (used by the 37 pin above)
