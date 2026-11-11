"""M9 / SA20 (S29-313f's M9-Z arc, CLOSING the M9 task list):
rule-learning feedback — repeated counterexamples refine
deterministic transformation guards; the P74 miner gains the
guard-refinement input; M9-Z completes the flywheel.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from corpus._gitshim import git
from capybase.counterexample import (
    Counterexample,
    ProbeRef,
)
from capybase.differ import differential_run
from capybase.git_backend import GitBackend
from capybase.guard_refine import (
    GuardRefinement,
    guard_witnesses,
    refine_guard,
)
from capybase.mining import (
    CandidateRule,
    RegistryEntry,
    promote,
)
from capybase.semantic_assurance import (
    BehaviorClass,
    BehaviorVersion,
)
from capybase.semantic_probes import ProbeSpec


def _cx(cid, entities):
    return Counterexample(
        counterexample_id=cid, probe=ProbeRef(probe_id="p-x"),
        minimal_input={"command": ["py", "probe.py"]},
        classification=BehaviorClass.REPLAY_ONLY,
        violated_obligations=("bo-1",),
        expected_relation="candidate == replay",
        involved_entities=entities)


def _rule():
    return CandidateRule(
        pattern_old="parse($v1)",
        pattern_new="parse($v1, default=$v2)",
        mechanism="argument_add", support=3, consistency=1.0)


def test_the_refinement():
    """The registration's own example: signature adaptation
    preserves behavior only when default=false => the guard.
    The refinement carries the witness's identity (probe,
    input fingerprint, which side was lost) plus the
    constraint text; the guard only GROWS; the same witness
    twice is ONE entry (the P73 law); the original rule is
    untouched."""
    rule = _rule()
    witness = _cx("cx-w1", ("parse",))
    refined = refine_guard(
        rule, witness, condition="only when default=False")
    (entry,) = refined.guard
    assert entry["counterexample_id"] == "cx-w1"
    assert entry["probe_id"] == "p-x"
    assert entry["classification"] == "replay_only"
    assert entry["condition"] == "only when default=False"
    assert entry["entity"] == "parse"
    assert rule.guard == ()          # the original untouched

    again = refine_guard(
        refined, witness, condition="a different phrasing")
    assert again is refined          # idempotent: same object
    assert len(again.guard) == 1

    second = refine_guard(
        refined, _cx("cx-w2", ("parse",)),
        condition="not when the caller passes strict=True")
    assert len(second.guard) == 2    # the guard only grows
    assert guard_witnesses(second) == ("cx-w1", "cx-w2")

    # the gates: an unrelated witness is refused (the linkage
    # discipline), an empty condition is no refinement, and
    # the types are the IR's own
    with pytest.raises(ValueError, match="does not"):
        refine_guard(rule, _cx("cx-x", ("serialize",)),
                     condition="x")
    with pytest.raises(ValueError, match="STATE its condition"):
        refine_guard(rule, witness, condition="   ")
    with pytest.raises(ValueError, match="CandidateRules"):
        refine_guard(object(), witness, condition="x")
    with pytest.raises(ValueError, match="Counterexamples"):
        refine_guard(rule, object(), condition="x")

    # a rule with NO callee in its pattern links freely (the
    # degenerate shape — the guard still records the entity
    # as empty)
    freeform = CandidateRule(pattern_old="$v1", pattern_new="$v2",
                             mechanism="wrap", support=1,
                             consistency=1.0)
    ok = refine_guard(freeform, witness, condition="c")
    assert ok.guard[0]["entity"] == ""


def test_the_promotion_ride_and_legacy_compat():
    """The guard rides promote into the registry entry, the
    to_dict/from_dict roundtrip carries it, and a LEGACY entry
    (written before the field existed) loads with an empty
    guard — the registry's history stays readable."""
    rule = _rule()
    refined = refine_guard(
        rule, _cx("cx-w1", ("parse",)),
        condition="only when default=False")
    entry, reason = promote(refined)
    assert reason == ""
    assert [g["condition"] for g in entry.guard] == \
        ["only when default=False"]

    d = entry.to_dict()
    assert "guard" in d
    rt = RegistryEntry.from_dict(
        json.loads(json.dumps(d)))
    assert rt.guard == entry.guard

    legacy = RegistryEntry.from_dict(
        {k: v for k, v in d.items() if k != "guard"})
    assert legacy is not None and legacy.guard == ()

    # the refinement's own strict store
    gr = GuardRefinement.from_dict(dict(refined.guard[0]))
    assert gr.condition == "only when default=False"
    with pytest.raises(ValueError, match="required"):
        GuardRefinement.from_dict(
            {"probe_id": "p", "condition": "c"})
    with pytest.raises(ValueError, match="non-empty string"):
        GuardRefinement.from_dict(
            {"counterexample_id": "", "probe_id": "p",
             "condition": "c"})


def _oid(repo, *args):
    return subprocess.run(["git", *args], cwd=repo,
                          capture_output=True, text=True,
                          check=True).stdout.strip()


def test_the_flywheel_live():
    """The full M9-Z shape on a real repo: the witness is
    DISCOVERED by differential_run (not hand-built), and it
    refines the rule that would produce the fumbled shape —
    the counterexample is the flywheel's error signal, and
    applying the refined rule triggers the witness rerun
    (guard_witnesses feeds SA11's gate)."""
    # RR45-19 (RF-893's hygiene sweep, the family's fourth seat): the
    # populated repo is torn down (try/finally rmtree)
    import shutil as _sh
    repo = Path(subprocess.run(
        ["mktemp", "-d"], capture_output=True, text=True,
        check=True).stdout.strip())
    try:
        _flywheel_drive(repo)
    finally:
        _sh.rmtree(repo, ignore_errors=True)


def _flywheel_drive(repo):
    git(repo, "init", "-q", "-b", "main")
    (repo / "m.py").write_text(
        "def parse(x):\n    return 1\n")
    (repo / "probe.py").write_text(
        'import m\nprint(m.parse("i"))\n')
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "m.py").write_text(
        "def parse(x):\n    return 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R")
    git(repo, "checkout", "-q", "main")
    (repo / "g.py").write_text("G = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T")

    spec = ProbeSpec(
        probe_id="pr-parse",
        command=(sys.executable, "probe.py"), cwd_rel="",
        focus="parse", input_value=None, input_class="none",
        origin_kind="type_constraint", provenance="",
        region="", detail="")
    (witness,) = differential_run(
        GitBackend(repo), [spec],
        versions={BehaviorVersion.SOURCE:
                      _oid(repo, "rev-parse", "main~1"),
                  BehaviorVersion.REPLAY:
                      _oid(repo, "rev-parse", "feat"),
                  BehaviorVersion.TARGET:
                      _oid(repo, "rev-parse", "main"),
                  BehaviorVersion.CANDIDATE:
                      _oid(repo, "rev-parse", "main")}) \
        .candidates
    assert witness.involved_entities == ("parse",)

    refined = refine_guard(
        _rule(), witness, condition="only when default=False")
    (entry,) = refined.guard
    assert entry["counterexample_id"] \
        == witness.counterexample_id
    assert entry["classification"] == "replay_only"
    assert entry["input_fingerprint"] \
        == witness.probe.input_fingerprint
    assert guard_witnesses(refined) == \
        (witness.counterexample_id,)


def test_rr17_35_generic_calls_extract_the_callee():
    """RR17-35 (fails pre-fix): the tokenizer broke only at '(' —
    a generic call's '>(' does not START with '(', so the walk
    descended into the argument list and the head became the last
    argument name ('val' for convert<Target>(val), 's' for
    parse::<u32>(s)), and the LINKAGE discipline then refused the
    witness naming the real callee. The angle bracket opens the
    parameter list exactly as '(' opens the arguments: the head
    freezes at the last word before the FIRST opener."""
    from capybase.guard_refine import _callee
    assert _callee("convert<Target>(val)") == "convert"  # pre: val
    assert _callee("parse::<u32>(s)") == "parse"         # pre: s
    assert _callee("make_shared<Widget>()") == "make_shared"
    assert _callee("render(canvas)") == "render"          # unchanged
    assert _callee("$v1") == ""                           # freeform
    # the LINKAGE leg through the real refine_guard: a witness
    # naming the generic callee LINKS (pre-fix it was refused as
    # naming neither 'val' nor 'Target')
    rule = CandidateRule(pattern_old="convert<Target>($v1)",
                         pattern_new="transform($v1)",
                         mechanism="wrap", support=1, consistency=1.0)
    ok = refine_guard(rule, _cx("cx-gen", ("convert",)),
                      condition="when generic")
    # RR45-17: a FRESH refine returns a NEW object (probed) — the `is
    # rule` arm admitted a silent no-op refine regression. The refine
    # happened AND attached a guard.
    assert ok is not rule and ok.guard is not None


def test_rr24_69_anonymous_witnesses_never_refine_a_rule():
    """RR24-69 (fails pre-fix): the linkage guard read
    `callee and entities and callee not in entities` — an
    ANONYMOUS witness (involved_entities == (), the generic-probe
    shape differ.py emits for an empty focus) made `entities`
    falsy, the whole condition False, and the unrelated witness
    was stamped onto the rule's callee (entity laundering of
    exactly the kind design §19 exists to prevent). Positive
    entity proof is required."""
    rule = _rule()
    # the anonymous witness: no entities at all
    with pytest.raises(ValueError, match="does not"):
        refine_guard(rule, _cx("ce_anon", ()),
                     condition="default=False")
    # an explicitly-unrelated witness (the old guard's law)
    with pytest.raises(ValueError, match="does not"):
        refine_guard(rule, _cx("ce_other", ("serialize",)),
                     condition="default=False")
    # the LINKED witness still refines
    refined = refine_guard(
        rule, _cx("ce_ok", ("parse",)), condition="default=False")
    assert refined.guard[-1]["entity"] == "parse"
