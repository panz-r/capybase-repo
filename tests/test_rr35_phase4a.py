"""REVIEW-REPORT-23 Round 35 — Phase 4a pins (RF-715's small-law
bundle): RR35-08 (the dead decode guard), RR35-09 (load_case's tree
revalidation), RR35-10 (the skipped-vs-ran note), RR35-11 (the
deciding signal named), RR35-12 (the SA6 mirror), RR35-13 (the
negative reserve), RR35-14 (refined_sides), RR35-15 (the declined
feed), RR35-16 (the dead routing key deleted), RR35-17 (the corpus
comment), RR35-37's residue (the DriftReport enumeration)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src" / "capybase"


def test_rr35_08_the_decode_guard_fires_on_the_mangled_seat():
    """RR35-08: the old encode guard was provably dead (the text
    arrives replace-decoded; .encode('utf-8') can never fail) — a
    Latin-1 byte with no NUL passed both checks and was stored as
    U+FFFD. Source-form: the honest signal is the replacement
    character itself (the decode replaced something)."""
    src = (SRC / "semantic_corpus.py").read_text(encoding="utf-8")
    assert '"\\ufffd" in text' in src
    assert "text.encode(\"utf-8\")" not in src   # the dead guard gone


def test_rr35_09_load_case_refuses_an_empty_or_missing_tree(tmp_path):
    """RR35-09 (fails pre-fix): load_case revalidated the meta and
    the counterexample but not the trees — a cleaned case (tree files
    removed, meta.json kept) materialized EMPTY commits under the
    'the store is not a bypass' law's own banner."""
    from capybase.semantic_corpus import SemanticCorpus
    store = SemanticCorpus(tmp_path)
    from capybase.counterexample import (
        Counterexample, ProbeRef)
    from capybase.semantic_assurance import BehaviorClass
    cx = Counterexample(
        counterexample_id="rr35-09", probe=ProbeRef(
            probe_id="p-1", command=("true",)),
        classification=BehaviorClass.REPLAY_ONLY,
        violated_obligations=("ob-1",),
        involved_entities=("f",))
    store.add_case(
        case_id="c1",
        s_tree={"a.txt": "s"}, r_tree={"a.txt": "r"},
        t_tree={"a.txt": "t"}, bad_c_tree={"a.txt": "bad"},
        resolution_tree={"a.txt": "res"}, counterexample=cx)
    # healthy control loads
    fix = store.load_case("c1")
    assert fix.s_tree == {"a.txt": "s"}
    # clean ONE tree leg: the case is garbled, refused (pre-fix: the
    # empty dict materialized empty commits)
    import shutil
    shutil.rmtree(store._case_dir("c1") / "r")
    with pytest.raises(ValueError, match="r.*tree is empty or missing"):
        store.load_case("c1")


def test_rr35_10_the_note_reports_what_happened():
    """RR35-10 (fails pre-fix): the profile note asserted a baseline
    comparison for ALL THREE ok=False shapes — including early-exit
    ('DOE skipped, near-perfect model') and --dry-run elision."""
    from capybase.probes import ProbeResult
    # source-form: the branch exists and names the skipped detail
    src = (SRC / "probes.py").read_text(encoding="utf-8")
    assert '"skipped" in (mech_result.detail or "")' in src
    assert "mechanisms skipped (" in src


def test_rr35_11_the_deciding_signal_is_named():
    """RR35-11: CalibrationReport.ok's docstring said 'reachability'
    while the code means 'the max_tokens probe succeeded' — the CLI
    then printed 'endpoint unreachable' for a reachable server whose
    model answers unparseably, sending the operator to debug the
    wrong thing. Both seats name the deciding signal now."""
    src = (SRC / "probes.py").read_text(encoding="utf-8")
    assert "whether the max_tokens" in src
    assert "reachability succeeded" not in src
    cli_src = (SRC / "cli.py").read_text(encoding="utf-8")
    assert "max_tokens probe failed" in cli_src


def test_rr35_12_the_truncated_input_is_garbled():
    """RR35-12 (fails pre-fix): GeneratedInput.from_dict fabricated
    value=None from a truncated store dict under the borrowed class
    label — the SA6 required-key law its twin (ProbeSpec.from_dict)
    states one screen over."""
    from capybase.semantic_probes import GeneratedInput
    with pytest.raises(ValueError, match="truncated entry is garbled"):
        GeneratedInput.from_dict({
            "input_class": "boundary:zero",
            "origin_kind": "boundary", "provenance": "p",
            "region": "r", "detail": "d"})       # no 'value'
    ok = GeneratedInput.from_dict({
        "value": [1, 2], "input_class": "boundary:zero",
        "origin_kind": "boundary", "provenance": "p",
        "region": "r", "detail": "d"})
    assert ok.value == [1, 2]


def test_rr35_13_a_negative_reserve_never_inflates():
    """RR35-13 (fails pre-fix): `int(x or 1024)` replaced only FALSY
    values — TOML completion_reserve = -500 survived, and
    available = window - (-500) = 8500 EXCEEDED the window: every
    trim gate under-trimmed into server-side truncation."""
    from capybase.conflict_model import TokenBudget
    from types import SimpleNamespace as NS
    budget = TokenBudget.from_config(NS(context_window=8000,
                                        completion_reserve=-500))
    assert budget.reserved_for_completion == 0
    assert budget.total - budget.reserved_for_completion == 8000
    # healthy + falsy controls unchanged
    b2 = TokenBudget.from_config(NS(context_window=8000,
                                    completion_reserve=1024))
    assert b2.reserved_for_completion == 1024
    b3 = TokenBudget.from_config(NS(context_window=8000))
    assert b3.reserved_for_completion == 1024


def test_rr35_14_refined_sides_requires_the_keys():
    """RR35-14 (fails pre-fix): a diff3_refined dict missing side
    keys read as ('', '', '') — three EMPTY refined sides — where the
    docstring promises None ('the raw sides are the truth'); a
    placement-only dict spliced empties into resolutions."""
    from capybase.conflict_model import ConflictSide, ConflictUnit

    def _side(text):
        return ConflictSide(label="BASE", text=text)

    unit = ConflictUnit(
        session_id="s", step_index=1, path="a.py", language="python",
        conflict_type="UU", unit_id="a.py:1:0",
        unit_kind="text_marker_block",
        base=_side("b"), current=_side("c"), replayed=_side("r"),
        original_worktree_text="",
        structural_metadata={"diff3_refined": {"prefix": "x"}},
    )
    assert unit.refined_sides is None       # pre-fix: ("", "", "")
    unit2 = ConflictUnit(
        session_id="s", step_index=1, path="a.py", language="python",
        conflict_type="UU", unit_id="a.py:2:0",
        unit_kind="text_marker_block",
        base=_side("b"), current=_side("c"), replayed=_side("r"),
        original_worktree_text="",
        structural_metadata={"diff3_refined": {
            "current": "c", "base": "b", "replayed": "r"}},
    )
    assert unit2.refined_sides == ("c", "b", "r")


def test_rr35_15_the_declined_feed_reaches_the_census(tmp_path):
    """RR35-15 (fails pre-fix): S29-302 added prompt_chars to BOTH
    emits 'so the census can correlate endpoint rejections with ask
    sizes' — the census consumed the error feed only, so a
    declined-only oversized-prompt session rendered 'prompt chars
    max: 0'."""
    from capybase.repair_census import census
    j = tmp_path / "j.jsonl"
    j.write_text(json.dumps({
        "seq": 1, "timestamp": "2026-11-06T00:00:00",
        "session_id": "sess1", "event_type":
        "causal_repair_model_declined",
        "payload": {"prompt_chars": 48000,
                    "reason": "vocabulary miss"}}) + "\n")
    report = census([j])
    assert report["funnel"]["model"]["declines"] == 1
    assert report["funnel"]["model"]["prompt_chars_max"] == 48000


def test_rr35_16_the_dead_routing_key_is_deleted():
    """RR35-16: routing()['multi_edit_atomic'] had ZERO consumers
    while the RR25-18 comment documented the gap it claimed to have
    closed — a contract that existed only in comments. The key is
    deleted (the probe still runs and scores); MOVED-LAW carried in
    test_repair_calibration."""
    from capybase.repair_calibration import probe_repair_profile

    class _Ok:
        def __call__(self, convo):
            return "ok"

    prof = probe_repair_profile(_Ok(), "m")
    assert "multi_edit_atomic" not in prof.routing()
    for live in ("chooser", "template_fill", "typed_plan",
                 "replace_region", "freeform"):
        assert live in prof.routing()


def test_rr35_17_the_same_line_families_share_one_rule():
    """RR35-17: conflict #11's comment said 'the upstream/higher
    value' while its scored truth is the REPLAYED value — 'upstream'
    and 'higher' are different values there; the two same-line
    families share ONE rule (the HIGHER value, whichever side) and
    the comment now states it."""
    src = (SRC / "calibration_corpus.py").read_text(encoding="utf-8")
    assert "the HIGHER one (RR35-17" in src
    # the two families' scored truths both carry the higher value
    assert "expected='VERSION = 3'" in src          # 3 > 2 (replayed)
    assert "expected='max_connections = 20'" in src  # 20 > 15 (current)


def test_rr35_37_residue_the_class_docstring_names_all_four():
    """RR35-37's live residue: the DriftReport class docstring still
    named the trio after a2bc6109 fixed observe's contract — the only
    stale enumeration in the module, more wrong than before the
    partial fix."""
    src = (SRC / "drift.py").read_text(encoding="utf-8")
    # the CLASS DOCSTRING itself (the first triple-quoted block) —
    # the module body carries a2bc6109's already-fixed field notes
    body = src[src.index("class DriftReport"):]
    q = chr(34) * 3
    doc = body[body.index(q):]
    doc = doc[:doc.index(q, 3) + 3]
    assert '"none"' in doc and "escalated" in doc
