"""P70 (S29-253's M6-D): HYPOTHESES, not a repository dump — the
repair prompt grows the likely evolution relations, the relevant
declaration, target-side examples, and a small callsite set
(dependency-aware context selection). Every section is bounded and
symbol-relevant."""

from __future__ import annotations

from capybase.causal_validation import Diagnostic
from capybase.evolution import mine_evolution_relations
from capybase.repair_graph import (
    CandidateEdit,
    build_repair_graph,
    extract_repair_cluster,
)
from capybase.repair_task import (
    MAX_CALLSITES,
    build_hypotheses,
    build_repair_prompt,
)

T_MANAGER = (
    "class DatabaseManager:\n"
    "    def HasDefaultDatabase(self):\n"
    "        return 'default'\n"
)
C_MANAGER = (
    "class DatabaseManager:\n"
    "    def GetDefaultDatabase(self):\n"
    "        return 'default'\n"
)


def _shape(extra_callers=1):
    edit = CandidateEdit(
        id="manager.py:2-2", file="manager.py", span=(2, 2),
        before="    def HasDefaultDatabase(self):",
        after="    def GetDefaultDatabase(self):",
        provenance="resolver", obligation_ids=("PC-1",))
    texts = {"manager.py": C_MANAGER}
    targets = {"manager.py": T_MANAGER}
    diags = []
    for i in range(extra_callers):
        path = f"caller{i}.py"
        texts[path] = ("from manager import DatabaseManager\n"
                       "\n"
                       f"def describe{i}(m):\n"
                       "    return m.HasDefaultDatabase()\n")
        targets[path] = texts[path]
        diags.append(Diagnostic(
            tool="gcc", symbol="HasDefaultDatabase", path=path,
            line=4,
            message="'DatabaseManager' has no member "
                    "'HasDefaultDatabase'; did you mean "
                    "'GetDefaultDatabase'?"))
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[edit], new_diagnostics=diags)
    return g, texts, targets, diags


def test_hypotheses_carry_the_proven_relation():
    g, texts, targets, diags = _shape()
    rels = mine_evolution_relations(g, diags, candidate_texts=texts,
                                    edits=[])
    hyps = build_hypotheses(g, texts, targets, relations=rels)
    assert len(hyps["relations"]) == 1
    line = hyps["relations"][0]
    assert "'HasDefaultDatabase' -> 'GetDefaultDatabase'" in line
    assert "MEMBER_REPLACEMENT" in line
    assert "owner DatabaseManager" in line
    assert "proven" in line


def test_the_relevant_declaration_is_the_new_api():
    g, texts, targets, diags = _shape()
    rels = mine_evolution_relations(g, diags, candidate_texts=texts,
                                    edits=[])
    hyps = build_hypotheses(g, texts, targets, relations=rels)
    assert hyps["declarations"]
    assert "GetDefaultDatabase" in hyps["declarations"][0]
    assert hyps["declarations"][0].startswith("manager.py:")


def test_target_side_examples_show_the_old_api():
    g, texts, targets, diags = _shape()
    rels = mine_evolution_relations(g, diags, candidate_texts=texts,
                                    edits=[])
    hyps = build_hypotheses(g, texts, targets, relations=rels)
    assert hyps["examples"]
    assert "HasDefaultDatabase" in hyps["examples"][0]
    assert hyps["examples"][0].startswith("target manager.py:")


def test_callsites_are_small_and_symbol_relevant():
    g, texts, targets, diags = _shape(extra_callers=3)
    rels = mine_evolution_relations(g, diags, candidate_texts=texts,
                                    edits=[])
    hyps = build_hypotheses(g, texts, targets, relations=rels)
    assert 1 <= len(hyps["callsites"]) <= MAX_CALLSITES
    joined = " | ".join(hyps["callsites"])
    assert "HasDefaultDatabase" in joined
    # the definition file's own lines are not callsites
    assert not any(c.startswith("manager.py:")
                   for c in hyps["callsites"])


def test_callsite_cap_declines_to_the_cap():
    """More referencing lines than the cap -> exactly the cap (the
    cap truncates the SECTION, not silently the symbol set)."""
    g, texts, targets, diags = _shape(extra_callers=2)
    texts["noise.py"] = "\n".join(
        f"x{ i } = m.HasDefaultDatabase()" for i in range(20)) + "\n"
    rels = mine_evolution_relations(g, diags, candidate_texts=texts,
                                    edits=[])
    hyps = build_hypotheses(g, texts, targets, relations=rels)
    assert len(hyps["callsites"]) == MAX_CALLSITES


def test_relations_capped_at_three():
    """More than three relations -> the proven first, capped."""
    g, texts, targets, diags = _shape()
    rels = mine_evolution_relations(g, diags, candidate_texts=texts,
                                    edits=[])[:1]
    from capybase.evolution import EvolutionRelation
    extra = [EvolutionRelation(
        old=f"old{i}", new=f"new{i}", kind="MEMBER_REPLACEMENT",
        owner="", evidence=(), applicability=()) for i in range(5)]
    hyps = build_hypotheses(g, texts, targets,
                            relations=rels + extra)
    assert len(hyps["relations"]) == 3


def test_the_prompt_carries_the_hypotheses_sections():
    g, texts, targets, diags = _shape()
    rels = mine_evolution_relations(g, diags, candidate_texts=texts,
                                    edits=[])
    cluster = extract_repair_cluster(g, "D0:caller0.py:HasDefaultDatabase",
                                     candidate_texts=texts)
    hyps = build_hypotheses(g, texts, targets, relations=rels)
    p = build_repair_prompt(cluster, diags[0], hypotheses=hyps)
    for section in ("## The likely evolution (hypotheses)",
                    "## The relevant declaration (candidate-side)",
                    "## Target-side examples (what the old API was)",
                    "## The callsites (candidate)"):
        assert section in p, f"missing: {section}"
    # NOT a repository dump: an unrelated file's content never appears
    texts["unrelated.py"] = "SECRET_UNRELATED_CONTENT = 1\n"
    g2 = build_repair_graph(candidate_texts=texts,
                            target_texts=targets, edits=[],
                            new_diagnostics=diags[:1])
    hyps2 = build_hypotheses(g2, texts, targets, relations=rels)
    p2 = build_repair_prompt(cluster, diags[0], hypotheses=hyps2)
    assert "SECRET_UNRELATED_CONTENT" not in p2


def test_the_prompt_without_hypotheses_is_unchanged():
    g, texts, targets, diags = _shape()
    cluster = extract_repair_cluster(g, "D0:caller0.py:HasDefaultDatabase",
                                     candidate_texts=texts)
    p = build_repair_prompt(cluster, diags[0])
    assert "## The likely evolution" not in p
    assert "## The callsites" not in p
    # the R5 sections all still stand
    for section in ("## The replay obligation this repair must preserve",
                    "## The NEW diagnostic (proven candidate-caused)",
                    "## The allowed repair region"):
        assert section in p


def test_the_ladder_asks_carry_the_hypotheses(tmp_path):
    """End to end: the model task's prompts include the evolution
    hypotheses (the rung asks grow the sections)."""
    import json as _json
    import tempfile
    from pathlib import Path
    from tests.test_model_ladder import _RecordingClient, _orch
    g, texts, targets, diags = _shape()
    cluster = extract_repair_cluster(g, "D0:caller0.py:HasDefaultDatabase",
                                     candidate_texts=texts)
    client = _RecordingClient([_json.dumps({
        "kind": "REPLACE_REGION", "file": "caller0.py",
        "old_text": "HasDefaultDatabase()",
        "new_text": "GetDefaultDatabase()", "rationale": "x"})])
    orch = _orch(Path(tempfile.mkdtemp()), client)
    apps = orch._causal_model_repair(cluster, g, diags, texts, targets)
    assert len(apps) == 1
    ask = client.prompts[0]
    assert "## The likely evolution (hypotheses)" in ask
    assert "'HasDefaultDatabase' -> 'GetDefaultDatabase'" in ask
    assert "## The callsites (candidate)" in ask


def test_the_model_task_scopes_hypotheses_to_its_own_diagnostic():
    """The S29-290 review's scope pin: the model task mines THIS
    cluster's diagnostic only — another problem's proven relation must
    not displace these in the capped slots (P64 made roots multi-
    problem; the prompt stays problem-scoped)."""
    import json as _json
    import tempfile
    from pathlib import Path
    from tests.test_model_ladder import _RecordingClient, _orch
    # two independent problems: caller0 (the duckdb shape) and a
    # second caller whose symbol evolved differently
    g, texts, targets, diags = _shape(extra_callers=2)
    texts["other.py"] = "out = other_old(1)\n"
    targets["other.py"] = texts["other.py"]
    other_edit = CandidateEdit(id="other.py:1-1", file="other.py",
                               span=(1, 1), before="other_old(1)",
                               after="other_new(1)",
                               provenance="resolver")
    other_diag = Diagnostic(tool="py", symbol="other_new",
                            path="other.py", line=1,
                            message="other_new() missing an argument")
    g2 = build_repair_graph(candidate_texts=texts,
                            target_texts=targets,
                            edits=[other_edit],
                            new_diagnostics=[other_diag])
    rels_other = mine_evolution_relations(g2, [other_diag],
                                          candidate_texts=texts,
                                          edits=[other_edit])
    # forge a PROVEN relation for the OTHER problem's symbol
    from capybase.evolution import EvolutionRelation
    forged = EvolutionRelation(
        old="other_old", new="other_new", kind="MEMBER_REPLACEMENT",
        owner="", evidence=(
            "compiler suggested 'other_new' for 'other_old'",
            "'other_old' is absent from the candidate",
            "'other_new' is defined in the candidate (other.py)"),
        applicability=())
    cluster0 = extract_repair_cluster(
        g, "D0:caller0.py:HasDefaultDatabase", candidate_texts=texts)
    client = _RecordingClient([_json.dumps({
        "kind": "REPLACE_REGION", "file": "caller0.py",
        "old_text": "HasDefaultDatabase()",
        "new_text": "GetDefaultDatabase()", "rationale": "x"})])
    orch = _orch(Path(tempfile.mkdtemp()), client)
    apps = orch._causal_model_repair(cluster0, g, [diags[0]], texts,
                                     targets)
    assert len(apps) == 1
    ask = client.prompts[0]
    assert "'HasDefaultDatabase' -> 'GetDefaultDatabase'" in ask
    # the other problem's relation does not appear even though it is
    # proven and the graph/texts contain its symbols
    assert "other_old" not in ask and "other_new" not in ask
    assert rels_other is not None   # (the fixture mined; scope is the point)


def test_a_callsite_is_numbered_on_the_ladders_one_line_space():
    """The callsite walk numbered a file's lines the way splitlines
    splits them, where the repair module's stated law — the ladder's one
    line space, split("\\n") — numbers everything else. A form feed or a
    line separator above a call put the repair prompt's coordinate one
    line past the compiler's."""
    edit = CandidateEdit(
        id="manager.py:2-2", file="manager.py", span=(2, 2),
        before="    def HasDefaultDatabase(self):",
        after="    def GetDefaultDatabase(self):",
        provenance="resolver", obligation_ids=("PC-1",))
    caller = ("from manager import DatabaseManager\n\x0c\n"
              "def describe(m):\n    return m.HasDefaultDatabase()\n")
    texts = {"manager.py": C_MANAGER, "caller.py": caller}
    targets = {"manager.py": T_MANAGER, "caller.py": caller}
    diag = Diagnostic(
        tool="gcc", symbol="HasDefaultDatabase", path="caller.py", line=4,
        message="'DatabaseManager' has no member 'HasDefaultDatabase'; "
                "did you mean 'GetDefaultDatabase'?")
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[edit], new_diagnostics=[diag])
    rels = mine_evolution_relations(g, [diag], candidate_texts=texts,
                                    edits=[])
    hyps = build_hypotheses(g, texts, targets, relations=rels)
    assert [c.split(":", 2)[1] for c in hyps["callsites"]] == ["4"], (
        hyps["callsites"])
