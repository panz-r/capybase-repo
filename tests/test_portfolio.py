"""P63 (S29-253's M6-B): the transformation PORTFOLIO — retain all
admissible hypotheses; identical repairs collapse; a unique top rank
applies deterministically; a genuine tie goes to the model CHOOSING
among grounded options (never inventing); a tie without a chooser
declines honestly."""

from __future__ import annotations

from capybase.causal_validation import Diagnostic
from capybase.cluster_repair import (
    MECH_RENAME,
    RepairApplication,
    RepairHypothesis,
    attempt_cluster_repairs,
    resolve_portfolio,
)
from capybase.repair_graph import (
    CandidateEdit,
    build_repair_graph,
    extract_repair_cluster,
)


def _hyp(mech, file, new_text, rank, *, old="old", new="new"):
    return RepairHypothesis(
        mechanism=mech, kind="k", rank_key=rank, evidence=("e",),
        applications=[RepairApplication(
            file=file, new_text=new_text, mechanism=mech,
            evidence=("e",), changed_lines=(1,),
            rewrites=((old, new),))],
        shape=(old, new))


def test_single_hypothesis_applies():
    apps = resolve_portfolio([_hyp("m1", "a.py", "x\n", (1, 1))])
    assert [a.file for a in apps] == ["a.py"]


def test_identical_repairs_collapse():
    """The same transformation seen through two lenses is ONE repair —
    the winner's mechanism rides, no ambiguity is invented."""
    h1 = _hyp("family_member_substitution", "a.py", "NEW\n", (1, 3))
    h2 = _hyp("pattern_member_substitution", "a.py", "NEW\n", (0, 9))
    events = []
    apps = resolve_portfolio([h1, h2], emit=lambda e, p: events.append((e, p)))
    assert len(apps) == 1 and apps[0].new_text == "NEW\n"
    resolutions = [p for e, p in events
                   if e == "causal_repair_portfolio_resolved"]
    assert resolutions[-1]["resolution"] == "identical"


def test_unique_top_rank_applies_deterministically():
    """Exact beats pattern; more sightings beat fewer — no model, no
    ambiguity: the deterministic ranking IS the validation."""
    h_exact = _hyp("family_m", "a.py", "EXACT\n", (1, 1, 5))
    h_pattern = _hyp("pattern_m", "a.py", "PAT\n", (0, 9, 9))
    events = []
    apps = resolve_portfolio([h_pattern, h_exact],
                             emit=lambda e, p: events.append((e, p)))
    assert apps[0].new_text == "EXACT\n"
    resolutions = [p for e, p in events
                   if e == "causal_repair_portfolio_resolved"]
    assert resolutions[-1]["resolution"] == "ranked"
    assert resolutions[-1]["mechanism"] == "family_m"


def test_file_disjoint_hypotheses_are_not_competitors():
    """The S29-277 review's regression probe: a shape family for the
    diagnostic's file and an import family for another cluster file
    are COMPATIBLE repairs — both apply; the portfolio's competition
    is scoped to file-sharing groups only."""
    h_shape = RepairHypothesis(
        mechanism="family_default_arg_introduction", kind="k",
        rank_key=(1, 2, 5), evidence=("e",),
        applications=[RepairApplication(
            file="caller.py", new_text="A\n",
            mechanism="family_x", evidence=("e",), changed_lines=(1,),
            rewrites=(("o", "n"),))],
        shape=("o", "n"))
    h_import = RepairHypothesis(
        mechanism="family_import_update", kind="k",
        rank_key=(1, 2, 4), evidence=("e",),
        applications=[RepairApplication(
            file="helper.py", new_text="B\n",
            mechanism="family_import_update", evidence=("e",),
            changed_lines=(1,), rewrites=(("o", "n"),))],
        shape=("o", "n"))
    apps = resolve_portfolio([h_shape, h_import])
    assert sorted(a.file for a in apps) == ["caller.py", "helper.py"]


def test_tie_without_chooser_declines():
    events = []
    apps = resolve_portfolio(
        [_hyp("m1", "a.py", "A\n", (1, 3)),
         _hyp("m2", "a.py", "B\n", (1, 3))],
        emit=lambda e, p: events.append((e, p)))
    assert apps == []
    resolutions = [p for e, p in events
                   if e == "causal_repair_portfolio_resolved"]
    assert resolutions[-1]["resolution"] == "declined"
    assert "tie" in resolutions[-1]["reason"]


def test_tie_model_chooses_among_grounded_options():
    """CHOOSING PRECEDES INVENTING: the chooser receives ONLY the
    grounded options and its index selects one of them."""
    seen = {}

    def chooser(options):
        seen["options"] = options
        return 1

    apps = resolve_portfolio(
        [_hyp("m1", "a.py", "A\n", (1, 3), old="o1", new="n1"),
         _hyp("m2", "a.py", "B\n", (1, 3), old="o2", new="n2")],
        chooser=chooser)
    assert [a.new_text for a in apps] == ["B\n"]
    assert [o["mechanism"] for o in seen["options"]] == ["m1", "m2"]
    assert seen["options"][0]["old"] == "o1"


def test_tie_model_garbage_declines():
    for bad in (None, 5, -1, 2, "1", True):
        apps = resolve_portfolio(
            [_hyp("m1", "a.py", "A\n", (1, 3)),
             _hyp("m2", "a.py", "B\n", (1, 3))],
            chooser=lambda options, _b=bad: _b)
        assert apps == [], bad


# --- the M1 disagreement case: P63 supersedes the v1 decline ---------------


def _disagreement_shape():
    """The compiler suggests ListDatabases; the attributed edit renamed
    to GetDefaultDatabase; BOTH exist C-side — two proven relations,
    two hypotheses."""
    edit = CandidateEdit(
        id="manager.py:2-2", file="manager.py", span=(2, 2),
        before="    def HasDefaultDatabase(self):",
        after="    def GetDefaultDatabase(self):",
        provenance="resolver", obligation_ids=("PC-1",))
    texts = {"manager.py": C_MANAGER, "caller.py": C_CALLER}
    targets = {"manager.py": T_MANAGER, "caller.py": T_CALLER}
    diag = Diagnostic(tool="gcc", symbol="HasDefaultDatabase",
                      path="caller.py", line=4,
                      message="'DatabaseManager' has no member "
                              "'HasDefaultDatabase'; did you mean "
                              "'ListDatabases'?")
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[edit], new_diagnostics=[diag])
    cluster = extract_repair_cluster(
        g, "D0:caller.py:HasDefaultDatabase", candidate_texts=texts)
    return cluster, g, texts, targets, [diag]


C_MANAGER = (
    "class DatabaseManager:\n"
    "    def GetDefaultDatabase(self):\n"
    "        return 'default'\n"
    "def ListDatabases():\n"
    "    return []\n"
)
C_CALLER = (
    "from manager import DatabaseManager\n"
    "\n"
    "def describe(m):\n"
    "    return m.HasDefaultDatabase()\n"
)
T_MANAGER = (
    "class DatabaseManager:\n"
    "    def HasDefaultDatabase(self):\n"
    "        return 'default'\n"
)
T_CALLER = C_CALLER


def test_m1_disagreement_resolves_by_rank():
    """P63 supersedes the v1 exactly-one doctrine: two proven
    successors no longer decline — the candidate's OWN migration (the
    attributed edit, the richer retained ledger) outranks the bare
    compiler suggestion, deterministically, and the resolution is
    journaled."""
    cluster, g, texts, targets, diags = _disagreement_shape()
    events = []
    apps = attempt_cluster_repairs(
        cluster, graph=g, candidate_texts=texts, target_texts=targets,
        diagnostics=diags, emit=lambda e, p: events.append((e, p)))
    assert len(apps) == 1
    a = apps[0]
    # the edit-backed successor wins; the mechanism is honest (no
    # compiler suggestion in ITS evidence)
    assert "GetDefaultDatabase" in a.new_text
    assert "ListDatabases" not in a.new_text
    assert a.mechanism == MECH_RENAME
    resolutions = [p for e, p in events
                   if e == "causal_repair_portfolio_resolved"]
    assert resolutions[-1]["resolution"] == "ranked"


def test_m1_symmetric_tie_declines_without_chooser():
    """Two edits renaming to two C-defined successors with symmetric
    evidence: a genuine tie — no chooser, honest decline (the caller's
    model task remains)."""
    edit1 = CandidateEdit(id="e1", file="d1.py", span=(1, 1),
                          before="old(x)", after="Alpha(x)",
                          provenance="resolver")
    edit2 = CandidateEdit(id="e2", file="d2.py", span=(1, 1),
                          before="old(x)", after="Beta(x)",
                          provenance="resolver")
    texts = {"d1.py": "def Alpha(x):\n    return x\n",
             "d2.py": "def Beta(x):\n    return x\n",
             "caller.py": "out = old(1)\n"}
    targets = {"d1.py": "def old(x):\n    return x\n",
               "d2.py": "def old(x):\n    return x\n",
               "caller.py": texts["caller.py"]}
    diag = Diagnostic(tool="gcc", symbol="old", path="caller.py",
                      line=1, message="'old' is not defined")
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[edit1, edit2], new_diagnostics=[diag])
    cluster = extract_repair_cluster(g, "D0:caller.py:old",
                                     candidate_texts=texts)
    events = []
    apps = attempt_cluster_repairs(
        cluster, graph=g, candidate_texts=texts, target_texts=targets,
        diagnostics=[diag], emit=lambda e, p: events.append((e, p)))
    assert apps == []
    resolutions = [p for e, p in events
                   if e == "causal_repair_portfolio_resolved"]
    assert resolutions and resolutions[-1]["resolution"] == "declined"


def test_m1_tie_model_chooses():
    """With a chooser, the same symmetric tie resolves — the model's
    index selects among the grounded successors only."""
    edit1 = CandidateEdit(id="e1", file="d1.py", span=(1, 1),
                          before="old(x)", after="Alpha(x)",
                          provenance="resolver")
    edit2 = CandidateEdit(id="e2", file="d2.py", span=(1, 1),
                          before="old(x)", after="Beta(x)",
                          provenance="resolver")
    texts = {"d1.py": "def Alpha(x):\n    return x\n",
             "d2.py": "def Beta(x):\n    return x\n",
             "caller.py": "out = old(1)\n"}
    targets = {"d1.py": "def old(x):\n    return x\n",
               "d2.py": "def old(x):\n    return x\n",
               "caller.py": texts["caller.py"]}
    diag = Diagnostic(tool="gcc", symbol="old", path="caller.py",
                      line=1, message="'old' is not defined")
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[edit1, edit2], new_diagnostics=[diag])
    cluster = extract_repair_cluster(g, "D0:caller.py:old",
                                     candidate_texts=texts)
    apps = attempt_cluster_repairs(
        cluster, graph=g, candidate_texts=texts, target_texts=targets,
        diagnostics=[diag],
        chooser=lambda options: next(
            i for i, o in enumerate(options)
            if o["new"] == "Alpha"))
    assert len(apps) == 1
    assert "Alpha" in apps[0].new_text
    assert "Beta" not in apps[0].new_text


def test_rr_f28_bridging_hypothesis_merges_groups():
    """RR-F-28: H{f_a} + H{f_b} + a BRIDGING H{f_a,f_b} — the old
    first-match partition appended the bridge to f_a's group and broke,
    leaving f_b resolving independently; BOTH groups then produced
    applications rewriting f_b (conflicting rewrites on one file).
    Connected components: one merged group, one resolution, at most
    one application per file."""
    h_a = _hyp("m_a", "a.py", "A\n", (0,))
    h_b = _hyp("m_b", "b.py", "B\n", (0,))
    h_bridge = RepairHypothesis(
        mechanism="m_bridge", kind="k", rank_key=(1,), evidence=("e",),
        applications=[
            RepairApplication(file="a.py", new_text="A2\n",
                              mechanism="m_bridge", evidence=("e",),
                              changed_lines=(1,), rewrites=(("o", "n"),)),
            RepairApplication(file="b.py", new_text="B2\n",
                              mechanism="m_bridge", evidence=("e",),
                              changed_lines=(1,), rewrites=(("o", "n"),)),
        ],
        shape=("o", "n"))
    apps = resolve_portfolio([h_a, h_b, h_bridge])
    files = [a.file for a in apps]
    # the bridge (unique top rank of the MERGED group) wins — each file
    # rewritten exactly once (the old partition rewrote b.py twice)
    assert sorted(files) == ["a.py", "b.py"]
    assert len(files) == len(set(files))
    assert {a.new_text for a in apps} == {"A2\n", "B2\n"}
