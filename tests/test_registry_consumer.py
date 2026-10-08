"""CX1 (S29-313e): the learning flywheel's CONSUMER — the promoted
registry consulted by the deterministic ladder (the M5 stage).

THE ACCEPTANCE, end to end: model repair -> experience record ->
mining -> promotion -> a FRESH case repaired deterministically with
ZERO model calls (attempt_cluster_repairs takes no client; the
registry stage proposes, the obligation guard and verify_plan still
judge — the same machinery as M1-M4).
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.causal_validation import Diagnostic
from capybase.cluster_repair import (
    MECH_SUBSTITUTION,
    attempt_cluster_repairs,
)
from capybase.experience import ExperienceStore, RepairExperience
from capybase.mining import (
    RuleRegistry,
    entry_pattern,
    run_pipeline,
)
from capybase.repair_graph import (
    CandidateEdit,
    build_repair_graph,
    extract_repair_cluster,
)

# --- the flywheel's production side (synthetic session-1 corpus) ------

_PAIRS = [("compute(ctx, 9)", "compute(ctx)"),
          ("compute(cfg, 3)", "compute(cfg)"),
          ("compute(env, 7)", "compute(env)")]


def _corpus():
    """Three accepted MODEL repairs of one migration shape — three
    merges where the single-edit family lacked corroboration and the
    model closed the caller; the miner's raw material."""
    return [RepairExperience(
        provenance="MODEL_PLAN_CAUSALLY_VERIFIED",
        problem_keys=(f"S{i}:caller.py:compute",),
        problem_evidence=(),
        plan_id=f"plan-{i}", plan_origin="model",
        mechanisms=("model_operations",),
        files=(f"caller{i}.py",),
        rewrites=(pair,), rounds=1)
        for i, pair in enumerate(_PAIRS)]


# --- the fresh case: the fourth merge of the same shape ---------------

C_CALC = "def compute(a):\n    return a\n"
T_CALC = "def compute(a, b):\n    return a + b\n"
C_CALLER = ("from calc import compute\n"
            "\n"
            "def total(cfg):\n"
            "    return compute(cfg, 11)\n")


def _fresh_case():
    """The fourth merge: the one-arg definition arrived (the attributed
    edit), the caller still passes two args. The symbol EXISTS in the
    candidate so the substitution ladder declines by its guarded rule;
    the single edit cannot prove the family (no corroboration) so M4
    declines — exactly the shape the model owned until the registry
    learned it."""
    edit = CandidateEdit(
        id="calc.py:1-1", file="calc.py", span=(1, 1),
        before="def compute(a, b):", after="def compute(a):",
        provenance="resolver", obligation_ids=("PC-1",))
    diag = Diagnostic(
        tool="pyright",
        message="compute() takes 1 positional argument but 2 were "
                "given",
        symbol="compute", path="caller.py", line=4)
    texts = {"calc.py": C_CALC, "caller.py": C_CALLER}
    targets = {"calc.py": T_CALC, "caller.py": C_CALLER}
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[edit], new_diagnostics=[diag])
    cluster = extract_repair_cluster(
        g, "D0:caller.py:compute", candidate_texts=texts)
    return cluster, g, texts, targets, diag


def _promoted(tmp_path):
    store = ExperienceStore(tmp_path / "session-a" / "experience.jsonl")
    for rec in _corpus():
        store.append(rec)
    registry = RuleRegistry(tmp_path / "sessions" / "repair_rules.jsonl")
    report = run_pipeline(store.load(), registry)
    return registry, report


def test_the_flywheel_closes_end_to_end(tmp_path):
    registry, report = _promoted(tmp_path)
    # mining -> ONE candidate of the right shape, promoted
    assert report["candidates"] == 1
    assert len(report["promoted"]) == 1
    entries = registry.load()
    assert len(entries) == 1
    assert entries[0].pattern_old == "compute($v2, $v4)"
    assert entries[0].pattern_new == "compute($v2)"
    assert entries[0].mechanism == "model_operations"
    assert entries[0].support == 3

    # the FRESH case: no chooser, no client, no model — the registry
    # repairs it deterministically
    cluster, g, texts, targets, diag = _fresh_case()
    events: list[tuple[str, dict]] = []

    apps = attempt_cluster_repairs(
        cluster, graph=g, candidate_texts=texts, target_texts=targets,
        diagnostics=[diag], chooser=None,
        emit=lambda e, p: events.append((e, p)),
        registry=entries)
    assert len(apps) == 1
    a = apps[0]
    assert a.file == "caller.py"
    # the rule's OWN mechanism — the loop REINFORCES: this repair's
    # experience record joins the same mining group, growing support
    assert a.mechanism == "model_operations"
    assert "compute(cfg)" in a.new_text
    assert "compute(cfg, 11)" not in a.new_text
    assert a.rewrites == (("compute(cfg, 11)", "compute(cfg)"),)
    ev = " | ".join(a.evidence)
    assert "promoted registry rule" in ev
    assert "support 3" in ev
    # the definition file is untouched (diag-files only, the M4 rule)
    assert all(x.file != "calc.py" for x in apps)
    # the census events: the stage ran and the application is visible
    kinds = [e for e, _p in events]
    assert "registry_rule_stage" in kinds
    applied = [p for e, p in events if e == "registry_rule_applied"]
    assert len(applied) == 1
    assert applied[0]["support"] == 3
    assert applied[0]["sites"] == 1
    assert applied[0]["pattern_old"] == "compute($v2, $v4)"


def test_no_registry_keeps_the_honest_decline(tmp_path):
    """Pre-CX1 behavior: without the registry the fresh case declines
    (the model task remains the last resort) — the stage is absent,
    not silently skipped."""
    cluster, g, texts, targets, diag = _fresh_case()
    events: list[tuple[str, dict]] = []
    apps = attempt_cluster_repairs(
        cluster, graph=g, candidate_texts=texts, target_texts=targets,
        diagnostics=[diag], chooser=None,
        emit=lambda e, p: events.append((e, p)))
    assert apps == []
    assert "registry_rule_stage" not in [e for e, _p in events]


def test_m1_still_wins_over_the_registry(tmp_path):
    """Stage order: the in-session evidence outranks the remembered
    shape — when M1 repairs the cluster, the registry is never
    consulted (no stage event at all)."""
    from tests.test_cluster_repair import (
        T_CALLER, T_MANAGER, _duckdb)

    _apps, cluster, g, texts = _duckdb()
    diag = Diagnostic(
        tool="gcc",
        message="'DatabaseManager' has no member 'HasDefaultDatabase'; "
                "did you mean 'GetDefaultDatabase'?",
        symbol="HasDefaultDatabase", path="caller.py", line=4)
    from capybase.mining import RegistryEntry
    entry = [RegistryEntry(
        pattern_old="$v0.HasDefaultDatabase()",
        pattern_new="$v0.GetDefaultDatabase()",
        mechanism="model_operations", support=9, consistency=1.0)]
    events: list[tuple[str, dict]] = []
    apps = attempt_cluster_repairs(
        cluster, graph=g, candidate_texts=texts,
        target_texts={"manager.py": T_MANAGER, "caller.py": T_CALLER},
        diagnostics=[diag], chooser=None,
        emit=lambda e, p: events.append((e, p)), registry=entry)
    assert apps and apps[0].mechanism == MECH_SUBSTITUTION
    assert "registry_rule_stage" not in [e for e, _p in events]


def test_unrelated_rule_never_fires(tmp_path):
    """The relevance gate: a rule whose literals do not name the
    cluster's problem (symbols or messages) is not applied even though
    its pattern matches nothing here anyway — the stage runs, produces
    zero hypotheses, and the census sees it."""
    from capybase.mining import RegistryEntry
    entries = [RegistryEntry(
        pattern_old="unrelated_thing($v2, $v5)",
        pattern_new="unrelated_thing($v2)",
        mechanism="model_operations", support=3, consistency=1.0)]
    cluster, g, texts, targets, diag = _fresh_case()
    events: list[tuple[str, dict]] = []
    apps = attempt_cluster_repairs(
        cluster, graph=g, candidate_texts=texts, target_texts=targets,
        diagnostics=[diag], chooser=None,
        emit=lambda e, p: events.append((e, p)), registry=entries)
    assert apps == []
    stage = [p for e, p in events if e == "registry_rule_stage"]
    assert stage and stage[0]["hypotheses"] == 0
    assert "registry_rule_applied" not in [e for e, _p in events]


# --- the converter's rails (mining.entry_pattern) ---------------------

def test_entry_pattern_rails():
    from capybase.mining import RegistryEntry

    def _e(po, pn):
        return RegistryEntry(pattern_old=po, pattern_new=pn,
                             mechanism="m", support=3, consistency=1.0)

    # WRAPPER-shaped: the new side invents a variable the old side
    # never captured — declined, never guessed
    pat, why = entry_pattern(_e("foo($v2)", "wrap(foo($v4))"))
    assert pat is None and "$v4" in why
    # no literal anchor (a hand-added line, not the pipeline's output)
    pat, why = entry_pattern(_e("$v2", "$v3"))
    assert pat is None and "anchor" in why
    # foreign variable grammar (the families layer's $recv semantics
    # are not the mining grammar)
    pat, why = entry_pattern(_e("$recv.old()", "$recv.new()"))
    assert pat is None and "grammar" in why
    # the healthy rule converts with its provenance as the source
    pat, why = entry_pattern(_e("compute($v2, $v4)", "compute($v2)"))
    assert pat is not None and why == ""
    assert pat.kind == "REGISTRY"
    assert pat.variables == ("v2", "v4")
    assert "support 3" in pat.source


def test_the_loader_is_fail_open_and_observable(tmp_path):
    """The orchestrator's _repair_registry: the durable location (the
    sessions ROOT, shared across sessions of the repo), the tolerant
    load, the cached second call, and the OBSERVABLE failure."""
    from capybase.orchestrator import Orchestrator

    class _Stub:
        def __init__(self, root):
            self.events = []
            self.journal = SimpleNamespace(
                paths=SimpleNamespace(root=root),
                emit=lambda event, payload, step_index=None:
                    self.events.append((event, payload)))
            self.step = 0

    sessions = tmp_path / "sessions"
    sessions.mkdir()
    (sessions / "repair_rules.jsonl").write_text(
        '{"pattern_old": "compute($v2, $v4)", "pattern_new": '
        '"compute($v2)", "mechanism": "model_operations", '
        '"support": 3, "consistency": 1.0}\n'
        "this line is corrupt, the tolerant reader skips it\n",
        encoding="utf-8")
    stub = _Stub(sessions / "s1")
    entries = Orchestrator._repair_registry(stub)
    assert len(entries) == 1    # the corrupt line skipped, never fatal
    assert stub.events[0][0] == "repair_registry_load"
    assert stub.events[0][1] == {"entries": 1, "error": ""}
    # the cache: the second call does not re-emit
    assert Orchestrator._repair_registry(stub) is entries
    assert len(stub.events) == 1
    # a SIBLING session under the same sessions root sees the SAME
    # promoted rules — the cross-session design, pinned
    sibling = _Stub(sessions / "s2")
    assert Orchestrator._repair_registry(sibling) == entries
    # a MISSING registry is the empty load, not an error — a fresh
    # root with no file at all
    stub2 = _Stub(tmp_path / "sessions2" / "s1")
    assert Orchestrator._repair_registry(stub2) == []
    assert stub2.events[0][1] == {"entries": 0, "error": ""}
