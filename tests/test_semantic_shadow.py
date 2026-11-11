"""M9 / SA17 (S29-313f, M9-W): the semantic shadow policy —
normal decision + shadow, would_accept/would_reject/
counterexamples recorded, the silent-wrong-merge rate learned
BEFORE anything enforces.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from corpus._gitshim import git
from capybase.differ import differential_run
from capybase.git_backend import GitBackend
from capybase.semantic_assurance import BehaviorVersion
from capybase.semantic_probes import ProbeSpec
from capybase.semantic_shadow import (
    ShadowVerdict,
    shadow_summary,
    shadow_verdict,
)


def _oid(repo, *args):
    return subprocess.run(["git", *args], cwd=repo,
                          capture_output=True, text=True,
                          check=True).stdout.strip()


@pytest.fixture(scope="module")
def o17():
    """S: f=1. R: f=2 (the replay-only contribution). T: g
    added. The fumble is T's tree; the fix is R's — a real
    witness and a real clean run, one probe each."""
    # RR44-23 (RF-893's hygiene sweep): teardown — the module fixture's
    # mktemp repo leaked per run (the RR43-17 family)
    import shutil as _sh
    repo = Path(subprocess.run(
        ["mktemp", "-d"], capture_output=True, text=True,
        check=True).stdout.strip())
    git(repo, "init", "-q", "-b", "main")
    (repo / "m.py").write_text("def f():\n    return 1\n")
    (repo / "probe.py").write_text("import m\nprint(m.f())\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "m.py").write_text("def f():\n    return 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R")
    git(repo, "checkout", "-q", "main")
    (repo / "g.py").write_text("G = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T")
    git_backend = GitBackend(repo)
    spec = ProbeSpec(probe_id="pr-f",
                     command=(sys.executable, "probe.py"),
                     cwd_rel="", focus="f", input_value=None,
                     input_class="none",
                     origin_kind="type_constraint",
                     provenance="", region="", detail="")
    base = {BehaviorVersion.SOURCE: _oid(repo, "rev-parse",
                                         "main~1"),
            BehaviorVersion.REPLAY: _oid(repo, "rev-parse",
                                         "feat"),
            BehaviorVersion.TARGET: _oid(repo, "rev-parse",
                                         "main")}
    fumbled = differential_run(
        git_backend, [spec],
        versions={**base, BehaviorVersion.CANDIDATE:
                  base[BehaviorVersion.TARGET]}).candidates
    clean = differential_run(
        git_backend, [spec],
        versions={**base, BehaviorVersion.CANDIDATE:
                  base[BehaviorVersion.REPLAY]}).candidates
    out = {"witnesses": fumbled, "clean": clean}
    _sh.rmtree(repo, ignore_errors=True)  # RR44-23
    return out


def test_the_verdict_table(o17):
    """Any counterexample -> the semantic gate would REJECT
    (every witness is a loss the structural gates did not
    see); none -> would ACCEPT. The disagreement that matters:
    the pipeline ACCEPTED while the semantic gate would not
    have — silent_wrong_merge; a pipeline that caught it too
    is not silent."""
    (cx,) = o17["witnesses"]
    silent = shadow_verdict(
        subject="case-1:step-1",
        normal_accepted=True, counterexamples=[cx],
        levels_run=(0, 1, 2),
        stop_reason="counterexample_found")
    assert silent.would_reject is True
    assert silent.would_accept is False
    assert silent.silent_wrong_merge is True
    assert silent.counterexample_ids == (cx.counterexample_id,)

    caught = shadow_verdict(
        subject="case-1:step-1",
        normal_accepted=False, counterexamples=[cx],
        levels_run=(0, 1, 2),
        stop_reason="counterexample_found")
    assert caught.silent_wrong_merge is False

    clean = shadow_verdict(
        subject="case-1:step-1",
        normal_accepted=True, counterexamples=o17["clean"],
        levels_run=(0, 1, 2), stop_reason="all_levels_ran")
    assert clean.would_accept is True
    assert clean.silent_wrong_merge is False

    # the event payload: the registration's fields verbatim,
    # plus the context that makes them readable
    event = silent.event()
    assert set(event) == {"subject", "normal_accepted",
                          "would_accept",
                          "would_reject", "silent_wrong_merge",
                          "counterexample_ids", "levels_run",
                          "stop_reason"}

    # the gates
    with pytest.raises(ValueError, match="Counterexamples"):
        shadow_verdict(subject="case-1:step-1", normal_accepted=True,
                       counterexamples=[object()],
                       levels_run=(0,), stop_reason="all_levels_ran")
    with pytest.raises(ValueError, match="bool"):
        shadow_verdict(subject="case-1:step-1", normal_accepted="yes",
                       counterexamples=[], levels_run=(0,),
                       stop_reason="all_levels_ran")
    with pytest.raises(ValueError, match="zero levels"):
        shadow_verdict(subject="case-1:step-1", normal_accepted=True, counterexamples=[],
                       levels_run=(), stop_reason="all_levels_ran")
    with pytest.raises(ValueError, match="ascending"):
        shadow_verdict(subject="case-1:step-1", normal_accepted=True, counterexamples=[],
                       levels_run=(2, 0), stop_reason="all_levels_ran")
    with pytest.raises(ValueError, match="vocabulary"):
        shadow_verdict(subject="case-1:step-1", normal_accepted=True, counterexamples=[],
                       levels_run=(0,), stop_reason="got_tired")


def test_the_summary(o17):
    """The fold dedups by the row's signature (the
    journal-copies lesson: a replayed journal must not
    double-count a shadow) and reports the rate the policy
    exists to learn."""
    (cx,) = o17["witnesses"]
    silent = shadow_verdict(
        subject="case-1:step-1",
        normal_accepted=True, counterexamples=[cx],
        levels_run=(0, 1, 2),
        stop_reason="counterexample_found")
    caught = shadow_verdict(
        subject="case-1:step-1",
        normal_accepted=False, counterexamples=[cx],
        levels_run=(0, 1, 2),
        stop_reason="counterexample_found")
    clean = shadow_verdict(
        subject="case-1:step-1",
        normal_accepted=True, counterexamples=o17["clean"],
        levels_run=(0, 1, 2), stop_reason="all_levels_ran")
    summary = shadow_summary([silent, silent, caught, clean])
    assert summary == {"rows": 3, "would_accept": 1,
                       "would_reject": 2,
                       "silent_wrong_merge": 1,
                       "silent_wrong_merge_rate": 1 / 3}
    # the review's find: witness ids are CONTENT-DERIVED and
    # collide across cases — two cases with the same witness
    # shape are two rows (the rate must not undercount), while
    # the same case's replayed copy still collapses
    other_case = shadow_verdict(
        subject="case-2:step-1", normal_accepted=True,
        counterexamples=[cx], levels_run=(0, 1),
        stop_reason="counterexample_found")
    summary2 = shadow_summary([silent, other_case, silent])
    assert summary2["rows"] == 2
    assert summary2["silent_wrong_merge"] == 2
    assert shadow_summary([]) == {
        "rows": 0, "would_accept": 0, "would_reject": 0,
        "silent_wrong_merge": 0, "silent_wrong_merge_rate": 0.0}
    with pytest.raises(ValueError, match="ShadowVerdicts"):
        shadow_summary([object()])
    with pytest.raises(ValueError, match="SUBJECT"):
        shadow_verdict(subject="", normal_accepted=True,
                       counterexamples=[],
                       levels_run=(0,),
                       stop_reason="all_levels_ran")


def test_store_roundtrip(o17):
    """The strict roundtrip, including the consistency the
    fields must hold among themselves: the counterfactual is
    one decision, and the disagreement flag is its product."""
    (cx,) = o17["witnesses"]
    verdict = shadow_verdict(
        subject="case-1:step-1",
        normal_accepted=True, counterexamples=[cx],
        levels_run=(0, 1, 2),
        stop_reason="counterexample_found")
    rt = ShadowVerdict.from_dict(
        json.loads(json.dumps(verdict.to_dict())))
    assert rt == verdict

    d = verdict.to_dict()
    d["would_accept"] = True       # accept AND reject at once
    with pytest.raises(ValueError, match="simultaneously"):
        ShadowVerdict.from_dict(d)
    d = verdict.to_dict()
    d["silent_wrong_merge"] = False    # the product disagrees
    with pytest.raises(ValueError, match="must equal"):
        ShadowVerdict.from_dict(d)
    d = verdict.to_dict()
    d["counterexample_ids"] = [cx.counterexample_id, 7]
    with pytest.raises(ValueError, match="strings"):
        ShadowVerdict.from_dict(d)
    d = verdict.to_dict()
    d["levels_run"] = [True]
    with pytest.raises(ValueError, match="integers"):
        ShadowVerdict.from_dict(d)
    # the store path validates what the constructor validates
    d = verdict.to_dict()
    d["stop_reason"] = "gave_up"
    with pytest.raises(ValueError, match="vocabulary"):
        ShadowVerdict.from_dict(d)
    d = verdict.to_dict()
    d["levels_run"] = [2, 0]
    with pytest.raises(ValueError, match="ascending"):
        ShadowVerdict.from_dict(d)
    d = verdict.to_dict()
    del d["subject"]
    with pytest.raises(ValueError, match="SUBJECT"):
        ShadowVerdict.from_dict(d)


def test_rr15_30_witness_ids_canonical_order():
    """RR15-30 (fails pre-fix): ShadowVerdict stored witness ids in
    ENCOUNTER order — two runs with the same witness set enumerated
    in different orders produced distinct dedup keys, and replayed
    journals double-counted the shadow rate. The ids are CANONICAL
    (sorted); different subjects and different witness sets stay
    distinct rows."""
    from capybase.counterexample import Counterexample, ProbeRef
    from capybase.ladder import STOP_COUNTEREXAMPLE_FOUND
    from capybase.semantic_shadow import (
        shadow_verdict, dedup_verdicts)
    pr = ProbeRef(probe_id="p1")
    def cx(cid):
        return Counterexample(counterexample_id=cid, probe=pr)
    def verdict(subject, cxs):
        return shadow_verdict(subject=subject, normal_accepted=True,
                              counterexamples=cxs, levels_run=[1],
                              stop_reason=STOP_COUNTEREXAMPLE_FOUND)
    a = verdict("s", [cx("A"), cx("B")])
    b = verdict("s", [cx("B"), cx("A")])
    assert a.counterexample_ids == b.counterexample_ids == ("A", "B")
    assert len(dedup_verdicts([a, b])) == 1
    # controls: subject identity and witness-set identity hold
    c = verdict("other", [cx("A"), cx("B")])
    d = verdict("s", [cx("A")])
    assert len(dedup_verdicts([a, c])) == 2
    assert len(dedup_verdicts([a, d])) == 2


def test_rr19_23_strict_ladder_and_shape_honest_dedup():
    """RR19-23, three legs (each fails pre-fix on its leg):
    (1) duplicates passed the 'ascending' check — (1, 1, 2) satisfied
    sorted() equality; the ladder's law is each rung runs ONCE.
    (2) the report's POSITIVITY demand is calibrated WRONG: the live
    vocabulary is 0-BASED (pins above use (0, 1, 2); the orchestrator
    emits (0, 2)) — level 0 is legal, negatives are not.
    (3) the dedup key omitted levels_run/stop_reason — an aborted
    budget-exhausted L0 run and a complete (0, 1, 2) walk of the same
    clean subject collapsed to one row, deflating SA22's rung-coverage
    union; the widened key still collapses true replay copies."""
    import pytest
    from capybase.counterexample import Counterexample, ProbeRef
    from capybase.ladder import (
        STOP_ALL_LEVELS_RAN, STOP_BUDGET_EXHAUSTED)
    from capybase.semantic_shadow import (
        ShadowVerdict, dedup_verdicts, shadow_verdict)

    # leg 1: duplicates decline, both construction paths
    with pytest.raises(ValueError, match="strictly ascending"):
        shadow_verdict(subject="s", normal_accepted=True,
                       counterexamples=[], levels_run=(1, 1, 2),
                       stop_reason=STOP_ALL_LEVELS_RAN)
    with pytest.raises(ValueError, match="strictly ascending"):
        ShadowVerdict.from_dict({
            "subject": "s", "normal_accepted": True,
            "would_accept": True, "would_reject": False,
            "silent_wrong_merge": False,
            "counterexample_ids": [], "levels_run": [1, 1, 2],
            "stop_reason": STOP_ALL_LEVELS_RAN})
    # leg 2: 0 stays legal (the live vocabulary), negatives decline
    v0 = shadow_verdict(subject="s", normal_accepted=True,
                        counterexamples=[], levels_run=(0, 1, 2),
                        stop_reason=STOP_ALL_LEVELS_RAN)
    assert v0.levels_run == (0, 1, 2)
    with pytest.raises(ValueError, match="non-negative"):
        shadow_verdict(subject="s", normal_accepted=True,
                       counterexamples=[], levels_run=(-1, 0),
                       stop_reason=STOP_ALL_LEVELS_RAN)
    # leg 3: distinct runs are distinct rows; replay copies collapse
    partial = shadow_verdict(
        subject="s", normal_accepted=True, counterexamples=[],
        levels_run=(0,), stop_reason=STOP_BUDGET_EXHAUSTED)
    complete = shadow_verdict(
        subject="s", normal_accepted=True, counterexamples=[],
        levels_run=(0, 1, 2), stop_reason=STOP_ALL_LEVELS_RAN)
    assert len(dedup_verdicts([partial, complete])) == 2
    # identical replay copies still collapse to one row
    replay = shadow_verdict(
        subject="s", normal_accepted=True, counterexamples=[],
        levels_run=(0, 1, 2), stop_reason=STOP_ALL_LEVELS_RAN)
    assert len(dedup_verdicts([complete, replay])) == 1


def test_rr26_08_tuple_coercion_and_witness_set_dedup():
    """RR26-08 (probe verbatim: a ShadowVerdict built with plain
    lists crashed dedup_verdicts with 'cannot use tuple as a set
    element (unhashable type: list)' before the first comparison;
    and shadow_verdict's sorted-but-not-DEDUPED witness generator
    retained ('cx-dup', 'cx-dup') when one probe failed multiple
    obligations — differing obligation subsets then produced
    differing tuples, bypassed the seen set, and inflated the
    silent_wrong_merge rate). The fields coerce to immutable
    tuples at construction, and the witness SET is a set."""
    from types import SimpleNamespace

    from capybase.semantic_shadow import (
        ShadowVerdict, dedup_verdicts, shadow_verdict)

    # list inputs coerce; the fold no longer crashes
    v = ShadowVerdict("case1", True, False, True, True,
                      counterexample_ids=["cx1"],
                      levels_run=[0, 1])
    assert v.counterexample_ids == ("cx1",)
    assert v.levels_run == (0, 1)
    twin = ShadowVerdict("case1", True, False, True, True,
                         counterexample_ids=("cx1",),
                         levels_run=(0, 1))
    assert len(dedup_verdicts([v, twin])) == 1   # one identity
    # a list-carrying twin of a TUPLE row collapses too (the
    # round-trip through to_dict/from_dict stays one row)
    rt = ShadowVerdict(**{**v.to_dict(),
                          "counterexample_ids":
                              v.to_dict()["counterexample_ids"],
                          "levels_run":
                              v.to_dict()["levels_run"]})
    assert len(dedup_verdicts([v, rt])) == 1

    # the witness SET dedups before sorting (real Counterexamples
    # — the policy's isinstance door refuses fakes)
    from capybase.counterexample import (
        BehaviorClass, Counterexample, ProbeRef)
    from capybase.semantic_shadow import STOP_COUNTEREXAMPLE_FOUND         as STOP_REASON
    probe = ProbeRef(probe_id="p", command=("true",))
    cx = [Counterexample(
        counterexample_id="cx-dup", probe=probe,
        classification=BehaviorClass.REPLAY_ONLY,
        violated_obligations=()) for _ in range(2)]
    cx.append(Counterexample(
        counterexample_id="cx-aaa", probe=probe,
        classification=BehaviorClass.REPLAY_ONLY,
        violated_obligations=()))
    res = shadow_verdict(
        subject="case2", normal_accepted=False,
        counterexamples=cx,
        levels_run=(0,), stop_reason=STOP_REASON)
    assert res.counterexample_ids == ("cx-aaa", "cx-dup")
