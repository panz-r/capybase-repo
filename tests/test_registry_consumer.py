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
    mine_patterns,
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
    """The relevance gate (the M5 doctrine — never a bystander
    rewrite). RR48-32: the old fixture's pattern matched nothing in
    the cluster, so hypotheses == 0 was produced equally by the
    non-match — DELETING the production gate stayed green. The rule
    now MATCHES the cluster's own call shape (`compute(cfg, 11)` is
    the fixture's caller line) while its literals (cfg, 11) name
    nothing in the root symbols or the diagnostic message: the gate
    present -> zero hypotheses; the gate deleted -> one hypothesis
    and an applied bystander rewrite (probed both ways)."""
    from capybase.mining import RegistryEntry
    entries = [RegistryEntry(
        pattern_old="$v1(cfg, 11)", pattern_new="$v1(cfg)",
        mechanism="model_operations", support=9, consistency=1.0)]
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


# --- CX2: the flywheel's production side ------------------------------

def _record(i, pair, plan_id=None):
    return RepairExperience(
        provenance="MODEL_PLAN_CAUSALLY_VERIFIED",
        problem_keys=(f"S{i}:caller.py:compute",),
        problem_evidence=(),
        plan_id=plan_id or f"plan-{i}", plan_origin="model",
        mechanisms=("model_operations",),
        files=(f"caller{i}.py",),
        rewrites=(pair,), rounds=1)


def test_two_sessions_mine_as_one_corpus(tmp_path):
    """CX2's acceptance: two sessions' stores mine as ONE corpus —
    support counted ACROSS sessions (either store alone is an anecdote
    below the threshold; together they clear it)."""
    sessions = tmp_path / "sessions"
    s1 = ExperienceStore(sessions / "s1" / "experience.jsonl")
    s1.append(_record(0, _PAIRS[0]))
    s1.append(_record(1, _PAIRS[1]))
    s2 = ExperienceStore(sessions / "s2" / "experience.jsonl")
    s2.append(_record(2, _PAIRS[2]))
    # either store alone: below min_support=3
    assert mine_patterns(s1.load(), min_support=3) == []
    assert mine_patterns(s2.load(), min_support=3) == []
    corpus = ExperienceStore.load_aggregate(sessions)
    assert len(corpus) == 3
    rules = mine_patterns(corpus, min_support=3)
    assert len(rules) == 1
    assert rules[0].support == 3


def test_the_aggregate_dedupes_replayed_repairs(tmp_path):
    """A session re-run records the same repair again — the corpus
    counts it ONCE (support is evidence, not line count)."""
    sessions = tmp_path / "sessions"
    s1 = ExperienceStore(sessions / "s1" / "experience.jsonl")
    s1.append(_record(0, _PAIRS[0]))
    # the REPLAY: the same plan_id + the same rewrites, re-recorded
    # under another session dir
    rerun = ExperienceStore(
        sessions / "s1-rerun" / "experience.jsonl")
    rerun.append(_record(0, _PAIRS[0]))
    s2 = ExperienceStore(sessions / "s2" / "experience.jsonl")
    s2.append(_record(1, _PAIRS[1]))
    corpus = ExperienceStore.load_aggregate(sessions)
    assert len(corpus) == 2    # the duplicate counted once


def test_repromotion_is_idempotent_for_consumers(tmp_path):
    """The registry is append-only and the driver re-runs over a grown
    corpus — load() keeps ONE entry per shape, the highest support: a
    consumer never consults a stale or duplicated rule."""
    from capybase.mining import RegistryEntry
    reg = RuleRegistry(tmp_path / "registry.jsonl")
    reg.append(RegistryEntry(pattern_old="compute($v2, $v4)",
                             pattern_new="compute($v2)",
                             mechanism="model_operations",
                             support=3, consistency=1.0))
    # the corpus GREW: the refreshed entry re-promotes with support 7
    reg.append(RegistryEntry(pattern_old="compute($v2, $v4)",
                             pattern_new="compute($v2)",
                             mechanism="model_operations",
                             support=7, consistency=1.0))
    # a same-support re-append does not duplicate either
    reg.append(RegistryEntry(pattern_old="compute($v2, $v4)",
                             pattern_new="compute($v2)",
                             mechanism="model_operations",
                             support=7, consistency=1.0))
    loaded = reg.load()
    assert len(loaded) == 1
    assert loaded[0].support == 7


def test_the_promotion_hook(tmp_path):
    """The orchestrator's session-end driver: the aggregate over the
    sessions root mines and promotes into the durable registry, the
    census sees it, the double-run guard holds, and an empty corpus
    emits nothing."""
    from capybase.orchestrator import Orchestrator

    sessions = tmp_path / "sessions"
    (sessions / "s1").mkdir(parents=True)
    (sessions / "s2").mkdir(parents=True)
    s1 = ExperienceStore(sessions / "s1" / "experience.jsonl")
    s1.append(_record(0, _PAIRS[0]))
    s1.append(_record(1, _PAIRS[1]))
    s2 = ExperienceStore(sessions / "s2" / "experience.jsonl")
    s2.append(_record(2, _PAIRS[2]))

    class _Stub:
        def __init__(self, root):
            self.events = []
            self.journal = SimpleNamespace(
                paths=SimpleNamespace(root=root),
                emit=lambda event, payload, step_index=None:
                    self.events.append((event, payload)))
            self.step = 0

    stub = _Stub(sessions / "s3")
    Orchestrator._promote_repair_rules(stub)
    entries = RuleRegistry(
        sessions / "repair_rules.jsonl").load()
    assert len(entries) == 1
    assert entries[0].support == 3
    assert entries[0].pattern_old == "compute($v2, $v4)"
    promoted = [p for e, p in stub.events
                if e == "repair_rules_promoted"]
    assert len(promoted) == 1
    assert promoted[0] == {"records": 3, "candidates": 1,
                           "promoted": 1, "declined": 0}
    # the double-run guard: the second call emits nothing
    Orchestrator._promote_repair_rules(stub)
    assert len([1 for e, _ in stub.events
                if e == "repair_rules_promoted"]) == 1
    # a sibling session ending later RE-promotes the (unchanged) shape
    # and the consumer still sees ONE rule
    stub2 = _Stub(sessions / "s4")
    Orchestrator._promote_repair_rules(stub2)
    assert len(RuleRegistry(
        sessions / "repair_rules.jsonl").load()) == 1
    # an EMPTY corpus emits nothing (no store anywhere)
    stub3 = _Stub(tmp_path / "sessions-empty" / "s1")
    Orchestrator._promote_repair_rules(stub3)
    assert stub3.events == []


def test_the_shared_registry_override(tmp_path, monkeypatch):
    """CX2's harvest-driver mechanism: CAPYBASE_REPAIR_REGISTRY
    redirects BOTH the consumer's load and the promotion driver's
    write to one shared registry — each repo's pipeline still promotes
    from its OWN evidence (only the PROMOTED rules are shared, never
    the raw experience)."""
    from capybase.mining import RegistryEntry
    from capybase.orchestrator import Orchestrator

    class _Stub:
        def __init__(self, root):
            self.events = []
            self.journal = SimpleNamespace(
                paths=SimpleNamespace(root=root),
                emit=lambda event, payload, step_index=None:
                    self.events.append((event, payload)))
            self.step = 0

    shared = tmp_path / "shared" / "repair_rules.jsonl"
    RuleRegistry(shared).append(RegistryEntry(
        pattern_old="legacy_fetch($v2)",
        pattern_new="modern_fetch($v2)",
        mechanism="model_operations", support=5, consistency=1.0))
    monkeypatch.setenv("CAPYBASE_REPAIR_REGISTRY", str(shared))

    # the consumer loads from the OVERRIDE, not the sessions root
    stub = _Stub(tmp_path / "sessions" / "s1")
    assert len(Orchestrator._repair_registry(stub)) == 1
    assert stub.events[0][1]["entries"] == 1

    # the promotion driver writes into the OVERRIDE too — this repo's
    # corpus promotes its own shape beside the shared one
    sessions = tmp_path / "sessions"
    (sessions / "s1").mkdir(parents=True)
    store = ExperienceStore(sessions / "s1" / "experience.jsonl")
    for i, pair in enumerate(_PAIRS):
        store.append(_record(i, pair))
    Orchestrator._promote_repair_rules(stub)
    loaded = RuleRegistry(shared).load()
    assert len(loaded) == 2    # the shared rule + the newly promoted
    assert {e.pattern_old for e in loaded} == {
        "legacy_fetch($v2)", "compute($v2, $v4)"}


def test_the_verifier_still_judges_a_registry_application(tmp_path):
    """CX1's contract, second half, PINNED: the M5 stage only PROPOSES
    — the obligation guard and verify_plan judge the application
    exactly as for M1-M4. The flywheel's application survives both;
    a laundering variant (erasing the attributed edit) is declined."""
    from capybase.cluster_repair import (
        build_repair_plan,
        repair_erases_edits,
        verify_plan,
    )

    registry, _report = _promoted(tmp_path)
    entries = registry.load()
    cluster, g, texts, targets, diag = _fresh_case()
    apps = attempt_cluster_repairs(
        cluster, graph=g, candidate_texts=texts, target_texts=targets,
        diagnostics=[diag], chooser=None, registry=entries)
    assert len(apps) == 1
    a = apps[0]
    edits = [CandidateEdit(
        id="calc.py:1-1", file="calc.py", span=(1, 1),
        before="def compute(a, b):", after="def compute(a):",
        provenance="resolver", obligation_ids=("PC-1",))]
    # the obligation guard: the registry rewrite of caller.py does not
    # erase what the attributed edit introduced in calc.py
    assert repair_erases_edits(a, edits) == []
    # the plan verifier accepts the construction (scope, preimage,
    # budgets, paths — the ONE enforcement point)
    plan = build_repair_plan(
        [a], origin="deterministic", scope=tuple(texts),
        expected_effect="eliminate D0:caller.py:compute")
    assert plan is not None
    assert verify_plan(plan, texts, edits) == []
    # and the erasing variant — the free-form revert that restores the
    # TARGET-side text (dropping the edit's introduced line, with no
    # rewrite accounting for it) — is caught by the same guard
    from capybase.cluster_repair import RepairApplication
    bad = RepairApplication(
        file="calc.py", new_text=T_CALC,
        mechanism=a.mechanism, evidence=a.evidence,
        changed_lines=(1,),
        rewrites=(("compute(cfg, 11)", "compute(cfg)"),))
    reverted = repair_erases_edits(bad, edits)
    assert reverted == ["calc.py:1-1"], \
        "the erasing variant must be declined"
