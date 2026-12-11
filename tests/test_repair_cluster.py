"""P33 (S29-235): bounded RepairCluster extraction — from a ROOT
diagnostic to a SMALL problem whose every file is justified.
"""

from __future__ import annotations

from capybase.causal_validation import Diagnostic
from capybase.repair_graph import (
    build_repair_graph,
    extract_repair_cluster,
)

T_MANAGER = (
    "class DatabaseManager:\n"
    "    def HasDefaultDatabase(self):\n"
    "        return 'default'\n"
    "    def ListDatabases(self):\n"
    "        return []\n"
)
C_MANAGER = (
    "class DatabaseManager:\n"
    "    def GetDefaultDatabase(self):\n"
    "        return 'default'\n"
    "    def ListDatabases(self):\n"
    "        return []\n"
)
T_CALLER = C_CALLER = (
    "from manager import DatabaseManager\n"
    "\n"
    "def describe(m):\n"
    "    return m.HasDefaultDatabase()\n"
)
MANAGER_EDIT_PROV = "resolver"


def _duckdb_cluster(**kw):
    from capybase.repair_graph import CandidateEdit

    edit = CandidateEdit(
        id="manager.py:2-2", file="manager.py", span=(2, 2),
        before="    def HasDefaultDatabase(self):",
        after="    def GetDefaultDatabase(self):",
        provenance=MANAGER_EDIT_PROV, obligation_ids=("PC-1",))
    texts = {"manager.py": C_MANAGER, "caller.py": C_CALLER}
    targets = {"manager.py": T_MANAGER, "caller.py": T_CALLER}
    diag = Diagnostic(
        tool="gcc", message="'DatabaseManager' has no member "
        "'HasDefaultDatabase'; did you mean 'GetDefaultDatabase'?",
        symbol="HasDefaultDatabase", path="caller.py", line=4)
    from types import SimpleNamespace as NS

    defaults = dict(
        candidate_texts=texts, target_texts=targets, edits=[edit],
        obligations=[NS(id="PC-1", path="manager.py")],
        residuals=[NS(change_id="t:0", path="manager.py")],
        new_diagnostics=[diag])
    extract_kw = {k: kw.pop(k) for k in ("max_files", "context_budget",
                                         "max_distance") if k in kw}
    defaults.update(kw)
    g = build_repair_graph(**defaults)
    return extract_repair_cluster(g, "D0:caller.py:HasDefaultDatabase",
                                  candidate_texts=texts, **extract_kw), g


def test_cluster_carries_the_whole_story():
    """Files: caller.py (the failure site) + manager.py (the change
    site), each with WHY strings; the ranked edit, the obligation, the
    residual, and the mentioned symbols all ride the cluster."""
    c, _ = _duckdb_cluster()
    assert c is not None
    assert c.file_paths == ("caller.py", "manager.py")
    caller = c.files[0]
    assert any("OCCURS_IN" in w for w in caller.why)
    manager = c.files[1]
    assert any("attributed edit" in w and "MODIFIES" in w
               for w in manager.why)
    assert [e.id for e in c.edits] == ["manager.py:2-2"]
    assert c.obligations == ("PC-1",)
    assert c.residuals == ("t:0",)
    assert {"HasDefaultDatabase", "GetDefaultDatabase",
            "DatabaseManager"} <= set(c.symbols)


def test_snippets_target_the_relevant_regions():
    """The manager snippet shows the renamed definition; the caller
    snippet shows the stale call — the exact repair surfaces."""
    c, _ = _duckdb_cluster()
    manager = c.files[1]
    assert "GetDefaultDatabase" in manager.snippet
    caller = c.files[0]
    assert "HasDefaultDatabase" in caller.snippet
    assert c.context_chars <= 12_000


def test_file_cap_keeps_priority_order():
    """max_files=1 keeps the diagnostic's own file — the repair needs
    the failure site first; the truncation is flagged."""
    c, _ = _duckdb_cluster(max_files=1)
    assert c.file_paths == ("caller.py",)
    assert c.capped is True


def test_context_budget_truncates():
    """A tiny budget truncates the LAST file's snippet (priority order)
    and never exceeds the budget."""
    c, _ = _duckdb_cluster(context_budget=200)
    assert c.context_chars <= 200
    assert c.capped is True
    # the failure site survived intact
    assert "HasDefaultDatabase" in c.files[0].snippet


def test_decoy_reference_file_never_enters_under_caps():
    """decoy.py merely REFERENCES DatabaseManager (lexical coincidence,
    no definition, no edit, no include path from the diagnostic's
    file): it stays out while caps hold, and with a generous cap it
    still ranks LAST (evidence beats coincidence)."""
    from capybase.repair_graph import CandidateEdit

    decoy_c = "from manager import DatabaseManager\nD = DatabaseManager\n"
    edit = CandidateEdit(
        id="manager.py:2-2", file="manager.py", span=(2, 2),
        before="    def HasDefaultDatabase(self):",
        after="    def GetDefaultDatabase(self):",
        provenance="resolver", obligation_ids=("PC-1",))
    texts = {"manager.py": C_MANAGER, "caller.py": C_CALLER,
             "decoy.py": decoy_c}
    diag = Diagnostic(
        tool="gcc", message="'DatabaseManager' has no member "
        "'HasDefaultDatabase'; did you mean 'GetDefaultDatabase'?",
        symbol="HasDefaultDatabase", path="caller.py", line=4)
    g = build_repair_graph(
        candidate_texts=texts,
        target_texts={"manager.py": T_MANAGER, "caller.py": T_CALLER,
                      "decoy.py": "D = 1\n"},
        edits=[edit], new_diagnostics=[diag])
    tight = extract_repair_cluster(g, "D0:caller.py:HasDefaultDatabase",
                                   candidate_texts=texts, max_files=2)
    assert "decoy.py" not in tight.file_paths
    loose = extract_repair_cluster(g, "D0:caller.py:HasDefaultDatabase",
                                   candidate_texts=texts, max_files=6)
    if "decoy.py" in loose.file_paths:
        assert loose.file_paths.index("decoy.py") == \
            len(loose.file_paths) - 1


def test_distance_cap_excludes_far_definitions():
    """A definition site beyond the include distance from the
    diagnostic's file is excluded (flagged as capped), even though it
    defines a mentioned symbol."""
    from capybase.repair_graph import CandidateEdit

    far = ("class DatabaseManager:\n"
           "    def HasDefaultDatabase(self):\n"
           "        return 'far'\n")
    edit = CandidateEdit(
        id="manager.py:2-2", file="manager.py", span=(2, 2),
        before="    def HasDefaultDatabase(self):",
        after="    def GetDefaultDatabase(self):",
        provenance="resolver", obligation_ids=("PC-1",))
    texts = {"manager.py": C_MANAGER, "caller.py": C_CALLER,
             "far/other.py": far}
    diag = Diagnostic(
        tool="gcc", message="'DatabaseManager' has no member "
        "'HasDefaultDatabase'", symbol="HasDefaultDatabase",
        path="caller.py", line=4)
    g = build_repair_graph(
        candidate_texts=texts,
        target_texts={"manager.py": T_MANAGER, "caller.py": T_CALLER,
                      "far/other.py": far},
        edits=[edit], new_diagnostics=[diag])
    c = extract_repair_cluster(g, "D0:caller.py:HasDefaultDatabase",
                               candidate_texts=texts)
    assert "far/other.py" not in c.file_paths


def test_unknown_diagnostic_returns_none():
    _, g = _duckdb_cluster()
    assert extract_repair_cluster(g, "nope", candidate_texts={}) is None


def test_distance_cap_enforced_by_depth():
    """THE review catch: max_distance must actually bound the include
    walk (the first implementation walked the whole chain — a depth-3
    definition site wrongly counted as 'within distance 2'). Chain:
    main.c -> mid1.h -> mid2.h -> far.h; far.h defines the mentioned
    symbol; the edit sits in mid1.h. far.h is at depth 3 from main.c:
    excluded at max_distance=2, present at 3."""
    from capybase.repair_graph import CandidateEdit

    texts = {
        "far.h": "int deep(int v);\n",
        "mid2.h": '#include "far.h"\n',
        "mid1.h": '#include "mid2.h"\n',
        "main.c": '#include "mid1.h"\nint run(void){ return deep(1); }\n',
    }
    edit = CandidateEdit(id="mid1.h:1-1", file="mid1.h", span=(1, 1),
                         before="#include <old.h>",
                         after='#include "mid2.h"',
                         provenance="patch_map_transport")
    diag = Diagnostic(tool="gcc",
                      message="implicit declaration of function 'deep'",
                      symbol="deep", path="main.c", line=2)
    g = build_repair_graph(candidate_texts=texts, target_texts=dict(texts),
                           edits=[edit], new_diagnostics=[diag])
    tight = extract_repair_cluster(g, "D0:main.c:deep",
                                   candidate_texts=texts, max_distance=2)
    assert "far.h" not in tight.file_paths
    assert tight.capped is True
    loose = extract_repair_cluster(g, "D0:main.c:deep",
                                   candidate_texts=texts, max_distance=3)
    assert "far.h" in loose.file_paths
    # the walk itself is depth-bounded
    assert g.files_including("far.h", max_depth=2) == {"mid2.h", "mid1.h"}
    assert g.files_including("far.h") == {"mid2.h", "mid1.h", "main.c"}


def test_every_cluster_lookup_key_goes_through_the_one_spelling():
    """The diagnostic node key is spelled once, in repair_graph
    (diagnostic_node_key): the producer and every orchestrator seat
    that builds or compares a key call it. The causal repair's
    typed-plan seat hand-spelled a fourth copy to find a cluster's root
    diagnostic; a drift from the producer's spelling reads as "no
    repair application" on every round."""
    from pathlib import Path

    src = (Path(__file__).resolve().parent.parent
           / "src" / "capybase" / "orchestrator.py").read_text()
    assert 'f"D{' not in src
    assert src.count("diagnostic_node_key(") == 3


def test_edits_from_diffs_skips_a_path_with_no_candidate_entry():
    """Absent means unreadable: a path with no candidate entry derives
    no edit. The causal round's reader used to turn a FAILED read into
    the empty string, and the diff folded "no entry" and "empty entry"
    together — an unreadable file reached the graph as "a file that is
    present and empty" and derived a whole-file DELETION edit (the
    entire target in before, nothing in after). "" keeps meaning
    deleted (the modify/delete resolution's honest diff); absent keeps
    meaning unreadable."""
    from capybase.repair_graph import edits_from_diffs

    # unreadable: no candidate entry — no edit derived
    assert edits_from_diffs({"f.py": "a\nb\n"}, {}) == []
    # deleted: the empty entry keeps its whole-file deletion edit
    edits = edits_from_diffs({"f.py": "a\nb\n"}, {"f.py": ""})
    assert len(edits) == 1, edits
    assert edits[0].file == "f.py"
    assert edits[0].after == ""
    assert "a" in edits[0].before and "b" in edits[0].before


def test_verify_plan_declines_a_plan_over_an_absent_candidate_path():
    """A declaration-only application for a path absent from the
    candidate texts is declined — the guard that keeps an unreadable
    file from being overwritten by a stub once the reader omits
    unreadable paths instead of spelling them as empty."""
    from capybase.cluster_repair import (
        RepairApplication,
        build_repair_plan,
        verify_plan,
    )

    app = RepairApplication(
        file="g.py", new_text="int helper(void);\n",
        mechanism="injection",
        evidence=("undeclared identifier 'helper'",),
        changed_lines=(1,))
    plan = build_repair_plan(
        [app], origin="deterministic", scope=("g.py",),
        expected_effect="declares helper")
    assert plan is not None
    reasons = verify_plan(plan, {"f.py": "a\nb\n"}, [])
    assert any("absent from the candidate texts" in r for r in reasons), reasons
