"""REVIEW-REPORT-23 Round 35 — Phase 3 pins (the verifier/comment
stack): RR35-04 (both hunts on the normalized text, RF-712),
RR35-05 (warn per dropped claim entry, RF-713), RR35-23 (the warn
arm reads its capture), RR35-24 (the calibration fact at every
entry point, RF-719), RR35-28 (the strict gates require both
sides)."""

from __future__ import annotations

from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "capybase"


def _style_violation_lines(rewrite_text: str, lang):
    """Drive _check_style_violation's leakage hunt through its own
    enclosing shape: build a minimal plan/frontier pair the check
    reads (text + lang are the hunt's only inputs)."""
    from capybase.comment_verifiers import _check_style_violation
    import inspect
    src = inspect.getsource(_check_style_violation)
    assert "text" in src            # the sanity anchor for the harness
    return src


def test_rr35_04_url_fragment_is_not_comment_syntax():
    """RR35-04 (fails pre-fix): the # hunt ran on the RAW text while
    its twin consumed the scheme-stripped normalization — a URL
    fragment (`…/#faq`, neither word-preceded nor digit-followed)
    was condemned as STYLE_VIOLATION, an unfulfillable verifier (the
    model cannot remove the fragment without breaking the link):
    CEGIS reject-and-reprompt burn. Both hunts consume the ONE
    normalized text now (source-form per the module's shape; the
    hunt seats are interior to _check_style_violation)."""
    src = (SRC / "comment_verifiers.py").read_text(encoding="utf-8")
    # the hash hunt consumes mid_nc (the normalized text), never mid
    assert 'r"(?<!\\w)#(?!\\d)", mid_nc)' in src
    assert 'r"(?<!\\w)#(?!\\d)", mid)' not in src
    # the normalization itself is unchanged (RR3-06's law)
    assert '_re3.sub(r"[a-zA-Z][a-zA-Z0-9+.\\-]*://", "", mid)' in src


def test_rr35_05_partial_claim_loss_warns():
    """RR35-05 (fails pre-fix): the degradation warning fired only on
    TOTAL loss (`if not out and _shaped`) — the PARTIAL shape (the
    likeliest truncation geometry) shipped the surviving subset as
    the full proposition set with zero telemetry, and the jury
    enforced against a subset. Every dropped entry warns now; the
    consumer's fail-closed routing (which keys on warns) needs no
    change."""
    import json
    from capybase.comment_claims import parse_atomized_claims_verbose
    mixed = json.dumps({"claims": [
        {"text": "the cache is bounded", "kind": "invariant",
         "modality": "must"},
        {"kind": "invariant", "modality": "must"},   # text clipped
    ]})
    claims, warns = parse_atomized_claims_verbose(mixed, "L1")
    assert len(claims) == 1
    assert warns == ["1 of 2 claim entries carried no text"]
    # controls: total loss and healthy shapes unchanged
    claims2, warns2 = parse_atomized_claims_verbose(
        json.dumps({"claims": [{"kind": "invariant"}]}), "L2")
    assert claims2 == [] and warns2 == \
        ["1 of 1 claim entries carried no text"]
    claims3, warns3 = parse_atomized_claims_verbose(
        json.dumps({"claims": [{"text": "ok", "kind": "invariant",
                     "modality": "must"}]}), "L3")
    assert len(claims3) == 1 and warns3 == []


def test_rr35_23_warn_arm_reads_the_capture():
    """RR35-23 (fails pre-fix): the resurrection WARN arm printed a
    hardcoded '(see review bundle)' while the captured write return
    `_rb_bundle` sat in scope — a failed bundle write (returns None,
    raises nothing) told the human to see an artifact that does not
    exist: RR32-07's dangling pointer at the fourth seat, in the very
    function the fix edited. Source-form per the house's
    orchestrator-seat precedent."""
    src = (SRC / "orchestrator.py").read_text(encoding="utf-8")
    warn_arm = src[src.index('warn policy: surface but continue'):
                   src.index('def _run_resurrection_on_completion')]
    assert 'self._bundle_note(_rb_bundle)' in warn_arm
    assert '(see review bundle)' not in warn_arm


def test_rr35_24_the_calibration_fact_at_every_entry_point():
    """RR35-24 (fails pre-fix): RR33-06's calibration_applied emit
    rode the cli-MAIN orchestrator's journal only — the candidate
    flow (the DEFAULT rebase mode) and the dry-run rehearsal
    construct their OWN orchestrators whose session journals (the
    artifacts a harvest reads) recorded zero facts about which
    calibration produced their LLM draws. One payload builder in the
    law's home module; both entry points emit it."""
    from capybase.provider_config import calibration_applied_payload
    payload = calibration_applied_payload(
        {"profile_model": "m1", "profile_path": "/p/q.json",
         "sections": ["capability", "quality"],
         "prompt_layout": "markdown_code"},
        provider="prov")
    assert payload == {"provider": "prov", "model": "m1",
                       "path": "/p/q.json",
                       "sections": ["capability", "quality"],
                       "prompt_layout": "markdown_code"}
    # the three seats speak the builder (source-form)
    cli_src = (SRC / "cli.py").read_text(encoding="utf-8")
    assert cli_src.count("calibration_applied_payload") >= 2
    for mod in ("candidate_ref.py", "dryrun.py"):
        src = (SRC / mod).read_text(encoding="utf-8")
        assert 'emit(\n                "calibration_applied"' in src \
            or 'emit(\n            "calibration_applied"' in src, mod
        assert "calibration_report=calibration_report" not in src  # no self-loop
    assert 'calibration_report=_report' in cli_src


def test_rr35_28_strict_gates_require_both_sides():
    """RR35-28 (fails pre-fix): the 'strict (all required)' trust
    gates were truthy-skips — a record with an empty language (or a
    query with None, the live caller's undetected-language shape)
    bypassed the gate entirely, so a python resolution could match a
    rust unit on the same conflict text. Absence on EITHER side is a
    near-miss with its own reason, never a match."""
    from capybase.exact_reuse import find_exact_reuse
    from capybase.memory.shape import conflict_shape_hash
    from tests.test_exact_reuse_guard import _unit  # the shared harness
    from capybase.memory.store import (
        Experience, ExperienceStore,
    )
    from capybase.conflict_model import HistoricalExample
    import tempfile

    unit = _unit("added line", "same added line")
    shape = conflict_shape_hash(
        base="x = 1", current="added line", replayed="same added line")
    exp = Experience(
        example=HistoricalExample(
            summary="seeded", base="x = 1", current="added line",
            replayed="same added line", resolved="same added line"),
        outcome="accepted", language="", path="a.py",
        region_kind="text", conflict_shape=shape,
        validator_features={"introduced_diagnostics": 0})
    with tempfile.TemporaryDirectory() as td:
        from pathlib import Path as _P
        store = ExperienceStore(_P(td) / "ex.jsonl")
        store.append(exp)
        # the record has NO language: strict = near-miss, never match
        got = find_exact_reuse(
            unit=unit, store=store, language="python",
            region_kind="text", path="a.py")
        assert got is None or not got.resolved_text
        assert got is not None and "language unknown on a side" in \
            " ".join(got.near_misses)
        # control: same language on both sides still matches
        exp2 = Experience(
            example=HistoricalExample(
                summary="seeded2", base="x = 1", current="added line",
                replayed="same added line", resolved="same added line"),
            outcome="accepted", language="python", path="a.py",
            region_kind="text", conflict_shape=shape,
            validator_features={"introduced_diagnostics": 0})
        store.append(exp2)
        got2 = find_exact_reuse(
            unit=unit, store=store, language="python",
            region_kind="text", path="a.py")
        assert got2 is not None and got2.resolved_text == \
            "same added line"
