"""TRIAL-R79 followup 2 — the unowned MODEL-chance cap at the causal
loop's intake.

duckdb-0189's forensics: the era-mix sibling (enum_util.cpp, an
error OUR materialized tree carries regardless of any resolution)
took the causal loop for FIVE model calls — three round-1 symbols
each banking a REPLACE_SYMBOL op, deferral re-asking, a fillin —
every op destined for the plan-time churn rejection (R50-IC1's
guard caught the EDITS, but only after the calls were spent).

THE LAW (and its boundary): the p38 golden stays the design — an
unowned includer the merge broke gets ONE model chance, one edit,
re-gate clean. The cap is exactly that, moved to the intake: once
an all-unowned cluster's files have SPENT a model chance (an op
BANKED — a decline does not spend it), later clusters on those
files skip the model seat. Deterministic rungs stay free; the
plan-time churn guard still rejects failed chances.

Pins (parent-RED: the seats did not exist): the cap's skip precedes
the model call and follows the deterministic rungs; only BANKED
model work spends the chance; the set resets per invocation.
"""
import inspect


def test_the_intake_cap_sits_before_the_model_seat():
    """The skip (journaled, `continue`) fires BEFORE
    _causal_model_repair — after attempt_cluster_repairs (the free
    deterministic rungs keep their shot)."""
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._try_causal_repair)
    i = src.index("causal_repair_unowned_chance_spent")
    cap = src[i - 900:i + 400]
    model_i = src.index("_causal_model_repair")
    det_i = src.index("attempt_cluster_repairs")
    assert i < model_i, "the cap must precede the model seat"
    assert det_i < i, "the deterministic rungs run first (free)"
    assert "continue" in cap
    assert "_causal_unowned_model" in cap


def test_only_banked_work_spends_the_chance():
    """A DECLINED model call does not spend the chance (the golden's
    retry shape): the set update rides the `if apps:` arm of the
    model path — not the decline path."""
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._try_causal_repair)
    i = src.index("_causal_unowned_model |= _cl_unowned")
    arm = src[i - 300:i + 100]
    assert "if apps:" in arm, \
        "the chance is spent only by banked (applied-able) work"


def test_the_cap_targets_all_unowned_clusters_only():
    """The golden's shape: a cluster carrying an OWNED file never
    skips (the cap keys on all-unowned, never on ownership alone —
    the same boundary R50-IC1's second pin holds for the plan-time
    guard)."""
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._try_causal_repair)
    i = src.index("causal_repair_unowned_chance_spent")
    cap = src[i - 700:i]
    assert "not (set(cluster.file_paths) - _cl_unowned)" in cap, \
        "the skip requires the cluster to be ENTIRELY unowned"
    assert "_cl_unowned & _causal_unowned_model" in cap, \
        "the skip requires a SPENT chance among the files"


def test_the_set_resets_per_invocation():
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._try_causal_repair)
    head = src.index("_causal_applied_files: set[str] = set()")
    assert "_causal_unowned_model: set[str] = set()" in src[head:head + 500]
