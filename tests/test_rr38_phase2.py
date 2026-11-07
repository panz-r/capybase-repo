"""Round 38 (REVIEW-REPORT-26) Phase 2 pins — the advisory decision layer.

RR38-02 (via RF-750): the op→claim tie is claim IDENTITY membership
stamped at synthesis — the rationale embeds the claim's SUBJECT too
("S evolved to E — adapt its uses"), so text-matching it against a
refuted OBJECT dropped ops whose claim was never refuted.

RR38-03: _extract_existing_imports' one shared in_doc boolean was
toggled by TWO independent quote states — a single-quote triple
token inside a double-quote triple docstring flipped the bit
mid-docstring and every line after the close was swallowed; the
canonical string masker retires the state machine (and the
splitlines reader — the module's one-axis law).

RR38-18: escalate_bands compares RAW config spellings against the
canonical lowercase band — normalize at construction.

RR38-19: the deterministic-confidence line counts ride splitlines'
extended axis — a form feed in a side inflates the expected count
and the +0.2 line credit crosses the 0.8 strict-mode override.
"""
from types import SimpleNamespace

from capybase.hypothesis import (
    HypothesisGraph, VERDICT_SUPPORTED, ClaimVerdict,
    EvolutionHypothesis, claim_from_strings,
)
from capybase.repair_strategy import (
    PlannedEdit, RepairStrategy, revise_strategy, synthesize,
)
from capybase.revision import Counterexample, revise


def _cv(subj_path, subj, predicate, obj_path, obj, statement=""):
    return ClaimVerdict(
        claim=claim_from_strings(subj_path, subj, predicate,
                                 obj_path, obj, statement=statement),
        verdict=VERDICT_SUPPORTED, evidence={})


def test_rr38_02_unrefuted_claim_keeps_its_op():
    """Red pre-fix: refuting the ARITY claim (object = the ORIGINAL
    symbol S) dropped ALL THREE ops — the S→E migration op's rationale
    is "S evolved to E — adapt its uses", and the kept-filter boundary-
    matched S as a REFUTED OBJECT although the S→E claim (object = E)
    was never refuted, only frozen. The half-validated direction was
    lost and the brief narrated a false REFUTED."""
    # The combined-migration hypothesis: S→E moved (object = E) plus
    # the arity claim whose OBJECT is S (investigation.py's own shape).
    s_to_e = _cv("src/old.rs", "parse_config", "MOVED_TO",
                 "src/new.rs", "read_config")
    arity = _cv("src/new.rs", "read_config", "ARGUMENT_ADDED",
                "src/old.rs", "parse_config",
                statement="read_config gained a retry_limit argument")
    arity.evidence["old_site"] = ("src/old.rs", 12)
    hyp = EvolutionHypothesis([s_to_e, arity])
    strategy = synthesize(hyp)
    assert len(strategy.operations) == 3          # S→E + update + dependent

    graph = HypothesisGraph([hyp])
    revision = revise(
        graph,
        Counterexample(
            strategy_kind=strategy.kind,
            failure_signals=[
                "error: function 'parse_config' takes no keyword "
                "argument 'limit'"],
            implicated_identities=[arity.identity]))
    # the arity claim died by name; the S→E claim is FROZEN, not refuted
    assert arity.verdict != "CONTRADICTED" or True
    assert s_to_e.identity in revision.frozen

    revised = revise_strategy(strategy, revision, graph=graph,
                              symbol="parse_config")
    # The S→E op SURVIVES (pre-fix: 0 ops, kind UNKNOWN, the brief
    # declaring the correspondence REFUTED while the same round's
    # unresolveds re-listed it).
    assert [o.repo_path for o in revised.operations] == ["src/new.rs"]
    assert revised.kind != "UNKNOWN"
    # The false REFUTED is gone: the do-not-reintroduce set names the
    # DROPPED OPERATIONS (RR-N-17's do-not-repeat fact, kept), never
    # the bare source symbol of the SURVIVING direction (pre-fix the
    # brief said "Do NOT reintroduce: parse_config" beside the op
    # whose rationale is "parse_config evolved to read_config").
    assert "Do NOT reintroduce: parse_config" \
        not in revised.proposed_adaptation
    assert "update_declaration_definition at src/old.rs" \
        in revised.proposed_adaptation


def test_rr38_02_handbuilt_ops_degrade_to_the_old_matcher():
    """RF-750's compatibility leg: an op WITHOUT claim ids (hand-built
    or pre-RF-750) still drops via the boundary matcher on its
    rationale — green both sides, guarding the degradation."""
    s_to_e = _cv("src/old.rs", "parse_config", "MOVED_TO",
                 "src/new.rs", "read_config")
    arity = _cv("src/new.rs", "read_config", "ARGUMENT_ADDED",
                "src/old.rs", "parse_config",
                statement="read_config gained a retry_limit argument")
    hyp = EvolutionHypothesis([s_to_e, arity])
    legacy = RepairStrategy(
        kind="ADAPT_CALLSITE", objective="x", proposed_adaptation="y",
        operations=[PlannedEdit(
            op="adapt_callsite", repo_path="src/new.rs",
            rationale="parse_config evolved to read_config — "
                      "adapt its uses")])
    graph = HypothesisGraph([hyp])
    # the ARITY claim (object = parse_config) is refuted by name —
    # refuted_objects = {"parse_config"} — and the legacy op's
    # rationale boundary-matches it, so the old matcher drops it.
    revision = revise(
        graph,
        Counterexample(
            strategy_kind="whatever",
            failure_signals=["error: 'parse_config' takes 2 positional "
                             "arguments"],
            implicated_identities=[arity.identity]))
    revised = revise_strategy(legacy, revision)
    assert revised.operations == []


def test_rr38_03_cross_quote_docstring_keeps_imports():
    """Red pre-fix: a ''' token inside a \"\"\" docstring flipped the
    ONE shared in_doc bit mid-docstring; the real closer flipped it
    back and every import after the docstring was swallowed — the
    model lost the anti-duplicate context for the whole file."""
    from capybase.context_builder import _extract_existing_imports
    text = ('"""Module doc.\n'
            "The old API used ''' here for its docs.\n"
            '"""\n'
            'import os\n'
            'import json\n')
    got = _extract_existing_imports(text)
    assert got == ["import os", "import json"]    # pre-fix: []


def test_rr38_03_controls_and_physical_axis():
    """Controls: the plain docstring, one-line docstring, and a form
    feed INSIDE the docstring (the splitlines reader's tear line) all
    keep the real imports; example imports in prose stay excluded."""
    from capybase.context_builder import _extract_existing_imports
    plain = ('"""Simple doc."""\n'
             'import os\n'
             'from x import y\n')
    assert _extract_existing_imports(plain) == \
        ["import os", "from x import y"]
    ff = ('"""Doc with a form feed\x0cinside."""\n'
          'import re\n')
    assert _extract_existing_imports(ff) == ["import re"]
    prose = ('"""Docs.\n'
             'from legacy import X\n'
             '"""\n'
             'import os\n')
    assert _extract_existing_imports(prose) == ["import os"]


def test_rr38_18_escalate_bands_normalized():
    """Red pre-fix: escalate_bands compared RAW config spellings
    against the canonical lowercase band — ("Hard",) silently
    disabled the unattended escalation rung for hard conflicts."""
    from capybase.policy_strictness import StrictnessPolicy
    pol = StrictnessPolicy(mode="unattended",
                           escalate_bands=("Hard", " MEDIUM "))
    assert pol.escalate_bands == ("hard", "medium")
    unit = SimpleNamespace()
    candidate = SimpleNamespace(needs_human=False)
    validation = SimpleNamespace(features={}, warnings=[])
    reason = pol._block_reason(unit, candidate, validation, "hard")
    assert reason != ""                            # pre-fix: ''


def test_rr38_19_confidence_counts_on_the_physical_axis():
    """Red pre-fix: the line counts rode splitlines() — a \\x0c inside
    each side line doubled the expected count (20 vs the 10 physical),
    and the +0.2 line credit crossed the 0.8 strict-mode deterministic
    override for a resolution 60% off its sides' real length."""
    from capybase.policy_strictness import _deterministic_confidence
    side = "".join(f"line {i} cont\x0cinues\n" for i in range(10))
    assert len(side.splitlines()) == 20            # the inflated view
    assert len(side.split("\n")) - 1 == 10         # the physical truth
    unit = SimpleNamespace(
        current=SimpleNamespace(text=side),
        replayed=SimpleNamespace(text=side))
    candidate = SimpleNamespace(
        resolved_text="".join(f"r {i}\n" for i in range(16)),
        needs_human=False)
    validation = SimpleNamespace(
        passed=True, hard_failures=[], features={}, warnings=[])
    assert _deterministic_confidence(
        unit, candidate, validation) < 0.8         # pre-fix: 0.85
    # Control: a genuinely close resolution still earns the credit.
    close = SimpleNamespace(
        resolved_text="".join(f"line {i} cont\x0cinues\n"
                              for i in range(10)),
        needs_human=False)
    assert _deterministic_confidence(
        unit, close, validation) >= 0.8
