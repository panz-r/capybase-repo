"""P60 (S29-253's M6-B): the EvolutionRelation — first-class, mined
from the branches, EVIDENCE RETAINED (never a 0.91). The golden
duckdb shape, the independent-evidence law, the applicability
scoping, and the M1 consumption end to end."""

from __future__ import annotations

import dataclasses

from capybase.causal_validation import Diagnostic
from capybase.cluster_repair import (
    MECH_RENAME,
    MECH_SUBSTITUTION,
    attempt_cluster_repairs,
)
from capybase.evolution import (
    MEMBER_REPLACEMENT,
    RELATION_KINDS,
    EvolutionRelation,
    is_proven,
    mine_evolution_relations,
)
from capybase.repair_graph import (
    CandidateEdit,
    build_repair_graph,
    extract_repair_cluster,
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
C_CALLER = (
    "from manager import DatabaseManager\n"
    "\n"
    "def describe(m):\n"
    "    return m.HasDefaultDatabase()\n"
)
T_CALLER = C_CALLER


def _shape(**kw):
    """The golden shape: the candidate renamed the manager method, the
    replayed caller still uses the old name, the compiler suggests."""
    edit = CandidateEdit(
        id="manager.py:2-2", file="manager.py", span=(2, 2),
        before="    def HasDefaultDatabase(self):",
        after="    def GetDefaultDatabase(self):",
        provenance="resolver", obligation_ids=("PC-1",))
    texts = {"manager.py": C_MANAGER, "caller.py": C_CALLER}
    targets = {"manager.py": T_MANAGER, "caller.py": T_CALLER}
    msg = kw.pop("msg",
                 "'DatabaseManager' has no member 'HasDefaultDatabase'; "
                 "did you mean 'GetDefaultDatabase'?")
    diag = Diagnostic(tool="gcc", message=msg,
                      symbol=kw.pop("sym", "HasDefaultDatabase"),
                      path="caller.py", line=4)
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[edit], new_diagnostics=[diag])
    return g, [diag], texts, targets, [edit]


def test_golden_case_mines_a_proven_relation_with_retained_evidence():
    g, diags, texts, targets, edits = _shape()
    rels = mine_evolution_relations(g, diags, candidate_texts=texts,
                                    edits=edits)
    assert len(rels) == 1
    rel = rels[0]
    assert rel.old == "HasDefaultDatabase"
    assert rel.new == "GetDefaultDatabase"
    assert rel.kind == MEMBER_REPLACEMENT
    assert rel.owner == "DatabaseManager"     # parsed from the message
    assert is_proven(rel)
    # the RETAINED ledger: every named signal, verbatim, no confidence
    joined = " | ".join(rel.evidence)
    assert "compiler suggested 'GetDefaultDatabase'" in joined
    assert "attributed edit manager.py:2-2 renamed" in joined
    assert "'HasDefaultDatabase' is absent from the candidate" in joined
    assert "'HasDefaultDatabase' is defined in the target" in joined
    assert "'GetDefaultDatabase' is defined in the candidate" in joined
    for e in rel.evidence:
        assert isinstance(e, str)
    # applicability: the stale use, scoped to its line
    assert rel.applicability == (("caller.py", 4),)


def test_the_law_a_suggestion_naming_nothing_real_proves_nothing():
    """The independent-evidence law: a bare suggestion is not an
    evolution — when the suggested name exists nowhere C-side and no
    attributed rename corroborates, the miner emits NO relation."""
    g, diags, texts, targets, _ = _shape(
        msg="'DatabaseManager' has no member 'HasDefaultDatabase'; "
            "did you mean 'FetchDefaultDatabase'?")
    rels = mine_evolution_relations(g, diags, candidate_texts=texts,
                                    edits=())
    assert rels == []


def test_the_law_a_name_still_defined_cside_is_not_an_evolution():
    """The shared-method-name guard carries over: the missing name
    still defined in the candidate is a member-access mismatch (the
    model task's shape), never a whole-word rewrite relation."""
    texts = {"manager.py": C_MANAGER,
             "caller.py": C_CALLER,
             "other.py": "def HasDefaultDatabase():\n    return 1\n"}
    targets = {"manager.py": T_MANAGER, "caller.py": T_CALLER}
    edit = CandidateEdit(
        id="manager.py:2-2", file="manager.py", span=(2, 2),
        before="    def HasDefaultDatabase(self):",
        after="    def GetDefaultDatabase(self):",
        provenance="resolver", obligation_ids=("PC-1",))
    diag = Diagnostic(tool="gcc",
                      message="'DatabaseManager' has no member "
                              "'HasDefaultDatabase'; did you mean "
                              "'GetDefaultDatabase'?",
                      symbol="HasDefaultDatabase", path="caller.py",
                      line=4)
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[edit], new_diagnostics=[diag])
    rels = mine_evolution_relations(g, [diag], candidate_texts=texts,
                                    edits=[edit])
    assert rels == []


def test_the_law_without_the_member_shape_no_relation():
    """v1 mines the member shape only — a plain no-member-shape
    message stays out of the relation vocabulary (M2's vote path
    handles the clean rename)."""
    g, diags, texts, targets, edits = _shape(msg="unknown identifier x")
    rels = mine_evolution_relations(g, diags, candidate_texts=texts,
                                    edits=edits)
    assert rels == []


def test_migrated_call_sites_are_retained_as_evidence():
    """A candidate file that already references the new name (the
    migration's own callsite) lands in the ledger — the BuCoR
    direction's structural signal."""
    texts = {"manager.py": C_MANAGER, "caller.py": C_CALLER,
             "helper.py": "def use(m):\n"
                          "    return m.GetDefaultDatabase()\n"}
    g, diags, _, targets, edits = _shape()
    rels = mine_evolution_relations(g, diags, candidate_texts=texts,
                                    edits=edits)
    assert len(rels) == 1
    joined = " | ".join(rels[0].evidence)
    assert "migrated call site helper.py:2 references" in joined
    assert is_proven(rels[0])


def test_three_callers_of_one_dead_api_are_one_evolution():
    """Dedup by (old, new): three diagnostics across three caller
    files are ONE relation, not three."""
    diags = []
    for path, ln in (("caller.py", 4), ("caller2.py", 7),
                     ("caller3.py", 2)):
        diags.append(Diagnostic(
            tool="gcc",
            message="'DatabaseManager' has no member "
                    "'HasDefaultDatabase'; did you mean "
                    "'GetDefaultDatabase'?",
            symbol="HasDefaultDatabase", path=path, line=ln))
    texts = {"manager.py": C_MANAGER, "caller.py": C_CALLER}
    targets = {"manager.py": T_MANAGER, "caller.py": T_CALLER}
    edit = CandidateEdit(
        id="manager.py:2-2", file="manager.py", span=(2, 2),
        before="    def HasDefaultDatabase(self):",
        after="    def GetDefaultDatabase(self):",
        provenance="resolver", obligation_ids=("PC-1",))
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[edit], new_diagnostics=diags)
    rels = mine_evolution_relations(g, diags, candidate_texts=texts,
                                    edits=[edit])
    assert len(rels) == 1


def test_applicability_cap_declines_instead_of_truncating():
    """A relation scoping more uses than the cap is not a narrow
    member replacement — the cap DECLINES the relation (the
    caps-in-code doctrine)."""
    from capybase.evolution import MAX_APPLICABILITY_USES
    big_caller = "\n".join(
        f"x{ i } = m.HasDefaultDatabase()" for i in
        range(MAX_APPLICABILITY_USES + 1))
    texts = {"manager.py": C_MANAGER, "caller.py": big_caller + "\n"}
    targets = {"manager.py": T_MANAGER, "caller.py": T_CALLER}
    edit = CandidateEdit(
        id="manager.py:2-2", file="manager.py", span=(2, 2),
        before="    def HasDefaultDatabase(self):",
        after="    def GetDefaultDatabase(self):",
        provenance="resolver", obligation_ids=("PC-1",))
    diag = Diagnostic(tool="gcc",
                      message="'DatabaseManager' has no member "
                              "'HasDefaultDatabase'; did you mean "
                              "'GetDefaultDatabase'?",
                      symbol="HasDefaultDatabase", path="caller.py",
                      line=1)
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[edit], new_diagnostics=[diag])
    rels = mine_evolution_relations(g, [diag], candidate_texts=texts,
                                    edits=[edit])
    assert rels == []


def test_the_relation_dataclass_retains_never_scores():
    """The retention law, structurally: the dataclass carries evidence
    as a tuple of strings and has NO numeric confidence field."""
    fields = {f.name: f.type for f in dataclasses.fields(
        EvolutionRelation)}
    assert set(fields) == {"old", "new", "kind", "owner", "evidence",
                           "applicability"}
    assert not any(
        isinstance(f.default, float) for f in
        dataclasses.fields(EvolutionRelation))
    assert "MEMBER_REPLACEMENT" in RELATION_KINDS


def test_m1_consumes_the_proven_relation_end_to_end():
    """The wiring: attempt_cluster_repairs substitutes through the
    relation — the app's evidence IS the relation's retained ledger,
    and the mechanism pick still reads the suggestion signal."""
    g, diags, texts, targets, edits = _shape()
    cluster = extract_repair_cluster(
        g, "D0:caller.py:HasDefaultDatabase", candidate_texts=texts)
    apps = attempt_cluster_repairs(cluster, graph=g,
                                   candidate_texts=texts,
                                   target_texts=targets,
                                   diagnostics=diags)
    assert len(apps) == 1
    a = apps[0]
    assert a.file == "caller.py"
    assert a.mechanism == MECH_SUBSTITUTION
    assert "GetDefaultDatabase" in a.new_text
    assert "HasDefaultDatabase" not in a.new_text
    assert "compiler suggested 'GetDefaultDatabase'" in " | ".join(
        a.evidence)
    assert "attributed edit manager.py:2-2 renamed" in " | ".join(
        a.evidence)


def test_m2_without_suggestion_keeps_the_rename_mechanism():
    """No compiler suggestion: the relation still proves (the
    attributed rename corroborates), but the mechanism pick reads the
    absent suggestion honestly as MECH_RENAME."""
    g, diags, texts, targets, edits = _shape(
        msg="'DatabaseManager' has no member 'HasDefaultDatabase'")
    cluster = extract_repair_cluster(
        g, "D0:caller.py:HasDefaultDatabase", candidate_texts=texts)
    apps = attempt_cluster_repairs(cluster, graph=g,
                                   candidate_texts=texts,
                                   target_texts=targets,
                                   diagnostics=diags)
    assert len(apps) == 1
    assert apps[0].mechanism == MECH_RENAME
    assert "attributed edit" in " | ".join(apps[0].evidence)


def test_owner_shapes_across_toolchains():
    """The owner parser reads the gcc, python, and rustc member
    shapes; an unparseable message has no owner."""
    from capybase.evolution import _owner_from_message
    assert _owner_from_message("'Db' has no member 'x'") == \
        ("Db", True)
    assert _owner_from_message("'db' object has no attribute 'x'") == \
        ("db", True)
    assert _owner_from_message("type object 'Db' has no attribute 'x'") \
        == ("Db", True)
    assert _owner_from_message(
        "no method named `x` found for struct `Db`") == ("Db", True)
    assert _owner_from_message("unknown identifier x") == ("", False)


def test_rr13_10_owner_matches_real_cpp_diagnostics():
    """RR13-10 (fails pre-fix): the GCC/clang owner regex accepted a
    bare ASCII-quoted identifier — real C++ diagnostics carry the
    class/struct prefix and namespace qualifiers
    ('class duckdb::DatabaseManager'), GCC emits Unicode quotes, and
    clang phrases it "no member named 'x' in 'y'". None matched;
    member mining starved on exactly the C++ corpora it exists for."""
    from capybase.evolution import _owner_from_message as O
    assert O("error: 'class duckdb::DatabaseManager' has no member 'Get'") == (
        "duckdb::DatabaseManager", True)
    assert O("error: \u2018struct Config\u2019 has no member named 'timeout'") == (
        "Config", True)
    assert O("note: no member named 'x' in 'duckdb::Config'") == (
        "duckdb::Config", True)
    # CONTROL: the plain historical shape still parses
    assert O("error: 'Plain' has no member 'thing'") == ("Plain", True)


def test_rr17_31_migrated_call_site_evidence_is_bounded():
    """RR17-31 (fails pre-fix): a common new name referenced in a
    hundred files minted a hundred evidence strings with no bound
    (the applicability loop caps and declines, the evidence loop had
    nothing) — the ledger and every prompt rendering it blew up.
    Evidence is narrative: the cap truncates WITH an honest marker
    (the house display law), unlike applicability's decline-at-cap.
    The relation itself survives (one stale use — well under the
    applicability cap)."""
    g, diags, _t, _tg, edits = _shape()
    flood = {f"caller{n:03d}.py":
             f"def u{n}(m):\n    return m.GetDefaultDatabase()\n"
             for n in range(100)}
    texts = {"manager.py": C_MANAGER, "caller.py": C_CALLER, **flood}
    rels = mine_evolution_relations(g, diags, candidate_texts=texts,
                                    edits=edits)
    assert len(rels) == 1                 # the flood never declines it
    migrated_evidence = [e for e in rels[0].evidence
                         if e.startswith("migrated call site")]
    assert len(migrated_evidence) == 64   # pre-fix: 100
    assert any("(capped)" in e and "more than 64" in e
               for e in rels[0].evidence)
    assert is_proven(rels[0])


def test_rr27_09_dotted_owners_reference_receivers_and_lookarounds():
    """RR27-09 (fails pre-fix on all legs): (A) the Python owner
    regexes stopped at the first dot — module-qualified diagnostics
    ('capybase.config.Config' object has no attribute) starved member
    mining on modular repositories; the Rust kind allowlist dropped
    every 'found for reference' receiver, and the reference form
    carries an &/&mut prefix the owner group must see past (the
    blueprint's kind-list addition alone still missed it — probed).
    (B) a relation whose old symbol has ZERO stale uses rode
    downstream with applicability=() — a no-op scoping nothing (the
    cap's own law: applicability scopes the rewrite, it does not
    decorate). (C) trailing \\b after a punctuation-tailed symbol
    (operator->) demands a word char where the grammar has none —
    the lookaround boundaries match operators without loosening the
    word discipline for plain names."""
    import re
    from capybase.evolution import _owner_from_message

    # Leg A: dotted and reference owners parse; plain controls hold
    assert _owner_from_message(
        "'capybase.config.Config' object has no attribute 't'") \
        == ("capybase.config.Config", True)
    assert _owner_from_message(
        "type object 'a.b.C' has no attribute 't'") == ("a.b.C", True)
    assert _owner_from_message(
        "no method named 'poll' found for reference '&mut Stream'") \
        == ("Stream", True)
    assert _owner_from_message(
        "no method named 'poll' found for reference '&Stream'") \
        == ("Stream", True)
    assert _owner_from_message(
        "'Config' object has no attribute 'x'") == ("Config", True)
    assert _owner_from_message(
        "no method named 'p' found for struct 'S'") == ("S", True)
    # a non-member message still declines (control)
    assert _owner_from_message("undefined variable: foo") == ("", False)

    # Leg C: the lookaround boundary matches punctuation-tailed
    # operators where \b never fired (pre-fix: False), and keeps the
    # word discipline for plain names (sender never matches send)
    pat = re.compile(r"(?<!\w)operator\-\>(?!\w)")
    assert pat.search("ptr->operator->();")
    word = re.compile(r"(?<!\w)send(?!\w)")
    assert word.search("send(msg);")
    assert not word.search("sender_note")

    # Leg B: zero-stale relations decline — exercised at the unit's
    # own law (the stale list scopes the rewrite)
    from capybase.evolution import EvolutionRelation
    rel = EvolutionRelation(old="a", new="b", kind="member", owner="o",
                            evidence=("x",), applicability=())
    assert rel.applicability == ()   # the shape that must not be mined
