"""P34 (S29-235): the existing deterministic machinery over the cluster
FIRST — substitution from the compiler's own suggestion, edit-derived
rename propagation, declaration injection. Conservative, in-cluster,
typed evidence.
"""

from __future__ import annotations

from capybase.causal_validation import Diagnostic
from capybase.cluster_repair import (
    MECH_INJECTION,
    MECH_RENAME,
    MECH_SUBSTITUTION,
    RepairApplication,
    attempt_cluster_repairs,
    derive_rename,
    parse_suggestion,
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


def _duckdb(**kw):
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
    cluster = extract_repair_cluster(
        g, "D0:caller.py:HasDefaultDatabase", candidate_texts=texts)
    return attempt_cluster_repairs(
        cluster, graph=g, candidate_texts=texts, target_texts=targets,
        diagnostics=[diag]), cluster, g, texts


def test_m1_suggested_substitution_repairs_the_caller():
    apps, cluster, _, _ = _duckdb()
    assert len(apps) == 1
    a = apps[0]
    assert a.file == "caller.py"
    assert a.mechanism == MECH_SUBSTITUTION
    assert "GetDefaultDatabase" in a.new_text
    assert "HasDefaultDatabase" not in a.new_text
    assert "compiler suggested" in " | ".join(a.evidence)
    assert a.changed_lines == (4,)
    # the definition file is NOT rewritten (it already carries the new
    # name; whole-word old is absent there)
    assert all(x.file != "manager.py" for x in apps)


def test_m2_edit_rename_propagates_without_suggestion():
    apps, _, _, _ = _duckdb(
        msg="'DatabaseManager' has no member 'HasDefaultDatabase'")
    assert apps, "the edit-derived rename should still fire"
    a = apps[0]
    assert a.mechanism == MECH_RENAME
    assert "attributed edit" in " | ".join(a.evidence)
    assert "GetDefaultDatabase" in a.new_text


def test_m1_and_m2_agreeing_is_strongest():
    apps, _, _, _ = _duckdb()
    ev = " | ".join(apps[0].evidence)
    assert "compiler suggested" in ev and "renamed" in ev


def test_disagreement_resolves_by_rank():
    """P63 SUPERSEDES the v1 exactly-one decline: the compiler
    suggests ListDatabases (C-defined here) while the attributed edit
    renamed to GetDefaultDatabase — two proven successors, two
    hypotheses. The candidate's OWN migration (the attributed edit,
    the stronger grounding) outranks the bare suggestion
    deterministically; the portfolio's journal records the rank."""
    apps, _, _, _ = _duckdb(
        msg="'DatabaseManager' has no member 'HasDefaultDatabase'; "
            "did you mean 'ListDatabases'?")
    assert len(apps) == 1
    a = apps[0]
    assert "GetDefaultDatabase" in a.new_text
    assert "ListDatabases" not in a.new_text
    assert a.mechanism == MECH_RENAME   # no suggestion in ITS evidence
    assert any("attributed edit" in e for e in a.evidence)


def test_whole_word_only():
    """A longer identifier containing the old name as a substring is
    not rewritten."""
    caller = ("from manager import DatabaseManager\n"
              "def describe(m):\n"
              "    return m.HasDefaultDatabase() + "
              "m.HasDefaultDatabaseExtended()\n")
    texts = {"manager.py": C_MANAGER, "caller.py": caller}
    edit = CandidateEdit(
        id="manager.py:2-2", file="manager.py", span=(2, 2),
        before="    def HasDefaultDatabase(self):",
        after="    def GetDefaultDatabase(self):",
        provenance="resolver")
    diag = Diagnostic(tool="gcc",
                      message="'DatabaseManager' has no member "
                              "'HasDefaultDatabase'; did you mean "
                              "'GetDefaultDatabase'?",
                      symbol="HasDefaultDatabase", path="caller.py", line=4)
    g = build_repair_graph(candidate_texts=texts,
                           target_texts={"manager.py": T_MANAGER,
                                         "caller.py": caller},
                           edits=[edit], new_diagnostics=[diag])
    cluster = extract_repair_cluster(
        g, "D0:caller.py:HasDefaultDatabase", candidate_texts=texts)
    apps = attempt_cluster_repairs(
        cluster, graph=g, candidate_texts=texts,
        target_texts={"manager.py": T_MANAGER, "caller.py": caller},
        diagnostics=[diag])
    a = [x for x in apps if x.file == "caller.py"][0]
    assert "m.GetDefaultDatabase()" in a.new_text
    assert "HasDefaultDatabaseExtended" in a.new_text  # substring intact


def test_outside_cluster_files_never_touched():
    """A file referencing the old symbol but NOT in the cluster is not
    rewritten (outside-cluster edits are the verifier's rejection
    class; the action layer stays in-cluster by construction)."""
    outsider = ("from manager import DatabaseManager\n"
                "def other(m):\n"
                "    return m.HasDefaultDatabase()\n")
    texts = {"manager.py": C_MANAGER, "caller.py": C_CALLER,
             "outsider.py": outsider}
    edit = CandidateEdit(
        id="manager.py:2-2", file="manager.py", span=(2, 2),
        before="    def HasDefaultDatabase(self):",
        after="    def GetDefaultDatabase(self):",
        provenance="resolver")
    diag = Diagnostic(tool="gcc",
                      message="'DatabaseManager' has no member "
                              "'HasDefaultDatabase'; did you mean "
                              "'GetDefaultDatabase'?",
                      symbol="HasDefaultDatabase", path="caller.py", line=4)
    g = build_repair_graph(candidate_texts=texts,
                           target_texts={"manager.py": T_MANAGER,
                                         "caller.py": C_CALLER,
                                         "outsider.py": outsider},
                           edits=[edit], new_diagnostics=[diag])
    cluster = extract_repair_cluster(
        g, "D0:caller.py:HasDefaultDatabase", candidate_texts=texts,
        max_files=2)
    assert "outsider.py" not in cluster.file_paths
    apps = attempt_cluster_repairs(
        cluster, graph=g, candidate_texts=texts,
        target_texts={"manager.py": T_MANAGER, "caller.py": C_CALLER,
                      "outsider.py": outsider},
        diagnostics=[diag])
    assert all(a.file != "outsider.py" for a in apps)


def test_m3_declaration_injection():
    """Undeclared identifier whose declaration exists in the cluster's
    target side: the declaration is injected after the imports."""
    t_caller = ("from manager import DatabaseManager\n"
                "from util import helper\n"
                "def describe(m):\n"
                "    return helper(m)\n")
    c_caller = ("from manager import DatabaseManager\n"
                "def describe(m):\n"
                "    return helper(m)\n")     # the import was lost
    texts = {"manager.py": C_MANAGER, "caller.py": c_caller}
    targets = {"manager.py": T_MANAGER, "caller.py": t_caller}
    diag = Diagnostic(tool="gcc",
                      message="'helper' undeclared (first use in this "
                              "function)", symbol="helper",
                      path="caller.py", line=3)
    edit = CandidateEdit(
        id="caller.py:1-1", file="caller.py", span=(1, 2),
        before="from manager import DatabaseManager\nfrom util import "
               "helper\n",
        after="from manager import DatabaseManager\n",
        provenance="resolver")
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[edit], new_diagnostics=[diag])
    cluster = extract_repair_cluster(
        g, "D0:caller.py:helper", candidate_texts=texts)
    apps = attempt_cluster_repairs(
        cluster, graph=g, candidate_texts=texts, target_texts=targets,
        diagnostics=[diag])
    inj = [a for a in apps if a.mechanism == MECH_INJECTION]
    assert inj, "declaration injection should fire"
    a = inj[0]
    assert a.file == "caller.py"
    assert "from util import helper" in a.new_text
    # injected after the last remaining import, before the function
    assert a.new_text.index("from manager") < \
        a.new_text.index("from util import helper") < \
        a.new_text.index("def describe")


def test_rr_n53_injection_respects_shebang():
    """RR-N-53: with NO import lines in the candidate, the old
    fallback injected at line 0 — displacing the shebang and the
    coding pragma. The injection now lands after the leading meta
    region (member_lookup's law, shared via families.import_insert_at)."""
    t_caller = ("#!/usr/bin/env python3\n"
                "# -*- coding: utf-8 -*-\n"
                "from util import helper\n"
                "def describe(m):\n"
                "    return helper(m)\n")
    c_caller = ("#!/usr/bin/env python3\n"
                "# -*- coding: utf-8 -*-\n"
                "def describe(m):\n"
                "    return helper(m)\n")     # the import was lost
    texts = {"manager.py": C_MANAGER, "caller.py": c_caller}
    targets = {"manager.py": T_MANAGER, "caller.py": t_caller}
    diag = Diagnostic(tool="gcc",
                      message="'helper' undeclared (first use in this "
                              "function)", symbol="helper",
                      path="caller.py", line=4)
    edit = CandidateEdit(
        id="caller.py:1-1", file="caller.py", span=(1, 2),
        before="#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\n"
               "from util import helper\n",
        after="#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\n",
        provenance="resolver")
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[edit], new_diagnostics=[diag])
    cluster = extract_repair_cluster(
        g, "D0:caller.py:helper", candidate_texts=texts)
    apps = attempt_cluster_repairs(
        cluster, graph=g, candidate_texts=texts, target_texts=targets,
        diagnostics=[diag])
    inj = [a for a in apps if a.mechanism == MECH_INJECTION]
    assert inj, "declaration injection should fire"
    out = inj[0].new_text.splitlines()
    assert out[0] == "#!/usr/bin/env python3"
    assert out[1] == "# -*- coding: utf-8 -*-"
    assert out[2] == "from util import helper"
    assert "def describe" in out[3]


def test_parse_suggestion_families():
    assert parse_suggestion("error: 'x'; did you mean 'X'?") == "X"
    assert parse_suggestion(
        "no method named `foo`; a method with a similar name exists: "
        "`foo_`") == "foo_"
    assert parse_suggestion("consider using `bar`") == "bar"
    assert parse_suggestion("plain error") is None


def test_derive_rename_shapes():
    e = CandidateEdit(id="a:1-1", file="a", span=(1, 1),
                      before="def old():", after="def new():",
                      provenance="x")
    assert derive_rename(e) == ("old", "new")
    e2 = CandidateEdit(id="a:1-1", file="a", span=(1, 1),
                       before="x = 1", after="y = 2; z = 3",
                       provenance="x")
    assert derive_rename(e2) is None   # not a single-identifier rename


def test_symbol_still_defined_elsewhere_in_candidate_declines():
    """THE review catch: class A KEEPS HasDefaultDatabase; only class
    M's method was renamed. The missing name still EXISTS in the
    candidate, so a whole-word rewrite would corrupt a's legitimate
    call — the deterministic layer must decline (member-access shape;
    the model task is P36's)."""
    t_mgr = ("class A:\n    def HasDefaultDatabase(self):\n"
             "        return 1\n"
             "class M:\n    def HasDefaultDatabase(self):\n"
             "        return 2\n")
    c_mgr = ("class A:\n    def HasDefaultDatabase(self):\n"
             "        return 1\n"
             "class M:\n    def GetDefaultDatabase(self):\n"
             "        return 2\n")
    caller = ("from mgr import A, M\n"
              "def f(a, m):\n"
              "    return a.HasDefaultDatabase() + m.HasDefaultDatabase()\n")
    edit = CandidateEdit(id="mgr.py:5-5", file="mgr.py", span=(5, 5),
                         before="    def HasDefaultDatabase(self):",
                         after="    def GetDefaultDatabase(self):",
                         provenance="resolver")
    diag = Diagnostic(tool="gcc", message="'M' has no member "
                      "'HasDefaultDatabase'; did you mean "
                      "'GetDefaultDatabase'?",
                      symbol="HasDefaultDatabase", path="caller.py", line=3)
    texts = {"mgr.py": c_mgr, "caller.py": caller}
    g = build_repair_graph(candidate_texts=texts,
                           target_texts={"mgr.py": t_mgr,
                                         "caller.py": caller},
                           edits=[edit], new_diagnostics=[diag])
    cl = extract_repair_cluster(g, "D0:caller.py:HasDefaultDatabase",
                                candidate_texts=texts)
    apps = attempt_cluster_repairs(cl, graph=g, candidate_texts=texts,
                                   target_texts={"mgr.py": t_mgr,
                                                 "caller.py": caller},
                                   diagnostics=[diag])
    assert apps == []


# ---------------------------------------------------------------------------
# S29-250 (the P39 review): the rewrite-aware obligation guard.
# ---------------------------------------------------------------------------

def test_guard_rewriting_the_edits_own_lines_is_legitimate():
    """THE false positive, pinned purely: the stale call lives INSIDE
    the edit's after-text; the repair's whole-word rewrite touches it.
    The verbatim guard declined this CORRECT repair; the rewrite-aware
    guard transforms the after-text by the application's own rewrite
    and accepts."""
    from capybase.cluster_repair import repair_erases_edits
    from capybase.repair_graph import CandidateEdit

    edit = CandidateEdit(
        id="manager.py:2-5", file="manager.py", span=(2, 5),
        before="    def CurrentDefaultDatabase(self):\n"
               "        return 'default'\n"
               "    def describe(self):\n"
               "        return 'db:' + self.CurrentDefaultDatabase()",
        after="    def GetDefaultDatabase(self):\n"
              "        return 'default'\n"
              "    def describe(self):\n"
              "        return 'db:' + self.CurrentDefaultDatabase()",
        provenance="resolver")
    # the repair rewrites the stale call in the SAME file
    app = RepairApplication(
        file="manager.py",
        new_text="class DatabaseManager:\n"
                 "    def GetDefaultDatabase(self):\n"
                 "        return 'default'\n"
                 "    def describe(self):\n"
                 "        return 'db:' + self.GetDefaultDatabase()\n",
        mechanism="diagnostic_suggested_substitution",
        evidence=(), changed_lines=(5,),
        rewrites=(("CurrentDefaultDatabase", "GetDefaultDatabase"),))
    assert repair_erases_edits(app, [edit]) == []


def test_guard_scoped_rewrite_leaves_the_unscoped_lines_standing():
    """THE scoped twin: the applier confined the rename to one line
    OUTSIDE the edit (the model scoped it because the old name must
    survive on lines 2-3), so the edit's lines stand verbatim in the
    applied text. The projection rewrote every occurrence in the
    after-text regardless of that scope, the projected fragment
    matched nothing, and a correct scoped repair was declined as an
    erasure that did not happen."""
    from capybase.cluster_repair import repair_erases_edits
    from capybase.repair_graph import CandidateEdit

    edit = CandidateEdit(
        id="manager.py:2-3", file="manager.py", span=(2, 3),
        before="    dflt = CurrentDefaultDatabase()\n"
               "    keep = CurrentDefaultDatabase()",
        after="    dflt = CurrentDefaultDatabase()\n"
              "    keep = CurrentDefaultDatabase()",
        provenance="resolver")
    # the rename applied only on line 13 — lines 2 and 3 keep the
    # old name, the ordinary scoped-rename case
    app = RepairApplication(
        file="manager.py",
        new_text="class DatabaseManager:\n"
                 "    dflt = CurrentDefaultDatabase()\n"
                 "    keep = CurrentDefaultDatabase()\n"
                 "    def one(self):\n"
                 "        return 1\n"
                 "    def two(self):\n"
                 "        return 2\n"
                 "    def three(self):\n"
                 "        return 3\n"
                 "    def four(self):\n"
                 "        return 4\n"
                 "    def current(self):\n"
                 "        return self.GetDefaultDatabase()\n",
        mechanism="typed_REPLACE_SYMBOL", evidence=(),
        changed_lines=(13,),
        rewrites=(("CurrentDefaultDatabase", "GetDefaultDatabase"),))
    assert repair_erases_edits(app, [edit]) == []


def test_guard_still_declines_the_revert():
    """Without the rewrite (the free-form revert), the after-text's
    disappearance is a true erasure — the original P39(b) semantics."""
    from capybase.cluster_repair import repair_erases_edits
    from capybase.repair_graph import CandidateEdit

    edit = CandidateEdit(
        id="manager.py:2-2", file="manager.py", span=(2, 2),
        before="    def CurrentDefaultDatabase(self):",
        after="    def dflt(self):", provenance="resolver")
    app = RepairApplication(
        file="manager.py",
        new_text="class DatabaseManager:\n"
                 "    def CurrentDefaultDatabase(self):\n"
                 "        return 'default'\n",
        mechanism="typed_FREEFORM", evidence=(), changed_lines=(2,))
    assert repair_erases_edits(app, [edit]) == ["manager.py:2-2"]


def test_guard_call_rewrites_transform_too():
    from capybase.cluster_repair import repair_erases_edits
    from capybase.repair_graph import CandidateEdit

    edit = CandidateEdit(
        id="caller.py:3-3", file="caller.py", span=(3, 3),
        before="    return m.CurrentDefaultDatabase()",
        after="    return m.CurrentDefaultDatabase() + extra()",
        provenance="resolver")
    app = RepairApplication(
        file="caller.py",
        new_text="    return m.dflt() + extra()\n",
        mechanism="typed_UPDATE_CALL", evidence=(), changed_lines=(3,),
        rewrites=(("m.CurrentDefaultDatabase()", "m.dflt()"),))
    assert repair_erases_edits(app, [edit]) == []


def test_guard_scoped_call_rewrite_leaves_the_unscoped_call_standing():
    """The call-text twin of the scoped rename: the applier rewrote the
    call on ONE line — the same call shape must survive elsewhere — and
    the edit's own lines carry it verbatim. The substring leg replaced
    every occurrence in the after-text regardless of the scope, the
    projected fragment matched nothing, and the correct scoped repair was
    declined as an erasure that did not happen."""
    from capybase.cluster_repair import repair_erases_edits
    from capybase.repair_graph import CandidateEdit

    after = "        conn = open()\n        conn.close()"
    edit = CandidateEdit(
        id="region.py:4-5", file="region.py", span=(4, 5),
        before="        conn = connect()\n        conn.close()", after=after,
        provenance="resolver")
    app = RepairApplication(
        file="region.py",
        new_text="class Region:\n"
                 "    def setup(self):\n"
                 "        self.path = 'r'\n"
                 + after + "\n"
                 "\n"
                 "    def teardown(self):\n"
                 "        conn = self.take()\n"
                 "        conn.close(timeout=5)\n",
        mechanism="typed_UPDATE_CALL", evidence=(), changed_lines=(10,),
        rewrites=(("conn.close()", "conn.close(timeout=5)"),))
    assert repair_erases_edits(app, [edit]) == []


def test_the_projection_scopes_a_call_rewrite_occurrence_wise():
    """The projection's own law for call texts: an occurrence rewrites
    when its line span touches a scoped line, as the applier rewrites it;
    a scope of None rewrites every occurrence; a multi-line occurrence is
    one unit."""
    from capybase.cluster_repair import project_expected_after_rewrites as P

    after = "conn.close()\nother = 1\nconn.close()\n"
    pair = [("conn.close()", "conn.close(timeout=5)")]
    assert P(after, pair, target_lines={3}) == (
        "conn.close()\nother = 1\nconn.close(timeout=5)\n")
    assert P(after, pair, target_lines=set()) == after
    assert P(after, pair) == (
        "conn.close(timeout=5)\nother = 1\nconn.close(timeout=5)\n")
    two = "g()\nf(\n    1)\n"
    assert P(two, [("f(\n    1)", "h(\n    2)")],
             target_lines={2}) == "g()\nh(\n    2)\n"
    assert P(two, [("f(\n    1)", "h(\n    2)")],
             target_lines={4}) == two


def test_guard_maps_the_scope_into_the_stripped_after_text():
    """The edit's after-text opens with a blank line. The guard judges the
    stripped text, so the fragment's second line is the first one the
    projection sees; the mapping took the fragment's line for the
    stripped text's, aimed the scope one line low, and declined a correct
    scoped repair as an erasure."""
    from capybase.cluster_repair import (
        changed_lines_in_after, repair_erases_edits)
    from capybase.repair_graph import CandidateEdit

    after = ("\n    dflt = CurrentDefaultDatabase()\n"
             "    keep = CurrentDefaultDatabase()")
    edit = CandidateEdit(
        id="manager.py:2-4", file="manager.py", span=(2, 4),
        before="\n    dflt = None\n    keep = None", after=after,
        provenance="resolver")
    app = RepairApplication(
        file="manager.py",
        new_text="class DatabaseManager:\n"
                 "\n"
                 "    dflt = GetDefaultDatabase()\n"
                 "    keep = CurrentDefaultDatabase()\n",
        mechanism="typed_REPLACE_SYMBOL", evidence=(), changed_lines=(3,),
        rewrites=(("CurrentDefaultDatabase", "GetDefaultDatabase"),))
    assert repair_erases_edits(app, [edit]) == []
    # the mapping itself: one stripped opening line shifts it by one
    assert changed_lines_in_after(edit, {3}) == {1}
    plain = CandidateEdit(
        id="manager.py:2-4", file="manager.py", span=(2, 4),
        before="x", after=after.lstrip(), provenance="resolver")
    assert changed_lines_in_after(plain, {2, 3}) == {1, 2}
    assert changed_lines_in_after(plain, None) is None


def test_guard_ignores_other_files():
    from capybase.cluster_repair import repair_erases_edits
    from capybase.repair_graph import CandidateEdit

    edit = CandidateEdit(id="other.py:1-1", file="other.py", span=(1, 1),
                         before="a", after="b", provenance="x")
    app = RepairApplication(file="caller.py", new_text="anything",
                            mechanism="m", evidence=(), changed_lines=(1,))
    assert repair_erases_edits(app, [edit]) == []


# ---------------------------------------------------------------------------
# P55 (S29-253): the unified RepairPlan IR — both paths produce the
# same bounded representation.
# ---------------------------------------------------------------------------

def test_repair_plan_ir_and_id_stability():
    from capybase.cluster_repair import RepairApplication, build_repair_plan
    ops = [RepairApplication(file="caller.py", new_text="new\n",
                             mechanism="m", evidence=("e",),
                             changed_lines=(4,),
                             rewrites=(("old", "new"),))]
    p1 = build_repair_plan(ops, origin="deterministic",
                           scope=("caller.py",),
                           expected_effect="eliminate D0")
    p2 = build_repair_plan(ops, origin="deterministic",
                           scope=("caller.py",),
                           expected_effect="eliminate D0")
    assert p1 is not None and p2 is not None
    assert p1.plan_id == p2.plan_id          # deterministic identity
    assert p1.origin == "deterministic"
    assert p1.scope == ("caller.py",)
    assert p1.expected_effect == "eliminate D0"
    assert p1.operations == ops


def test_repair_plan_declines_over_count_and_scope():
    from capybase.cluster_repair import MAX_PLAN_OPERATIONS, \
        RepairApplication, build_repair_plan
    ops = [RepairApplication(file=f"f{i}.py", new_text="x", mechanism="m",
                             evidence=(), changed_lines=(1,))
           for i in range(MAX_PLAN_OPERATIONS + 1)]
    assert build_repair_plan(ops, origin="deterministic",
                             scope=tuple(o.file for o in ops),
                             expected_effect="e") is None  # count cap
    one = RepairApplication(file="caller.py", new_text="x", mechanism="m",
                            evidence=(), changed_lines=(1,))
    assert build_repair_plan([one], origin="deterministic",
                             scope=("manager.py",),
                             expected_effect="e") is None  # outside scope
    assert build_repair_plan([], origin="deterministic",
                             scope=("caller.py",),
                             expected_effect="e") is None  # empty declines


def test_repair_plan_origin_tracks_the_source_path():
    from capybase.cluster_repair import RepairApplication, build_repair_plan
    op = RepairApplication(file="caller.py", new_text="x", mechanism="m",
                           evidence=(), changed_lines=(1,))
    det = build_repair_plan([op], origin="deterministic",
                            scope=("caller.py",), expected_effect="e")
    mod = build_repair_plan([op], origin="model",
                            scope=("caller.py",), expected_effect="e")
    assert det.plan_id != mod.plan_id      # provenance is in the id
    assert det.origin == "deterministic" and mod.origin == "model"


# ---------------------------------------------------------------------------
# P57 (S29-253): the plan verifier — one pre-apply enforcement point.
# ---------------------------------------------------------------------------

def _op(file="caller.py", new="x\n", lines=(2,), mech="m",
        rewrites=()):
    return RepairApplication(file=file, new_text=new, mechanism=mech,
                             evidence=(), changed_lines=lines,
                             rewrites=rewrites)


def _plan(op, scope=("caller.py", "manager.py")):
    from capybase.cluster_repair import build_repair_plan
    return build_repair_plan([op], origin="deterministic", scope=scope,
                             expected_effect="e")


def test_verify_clean_plan_passes():
    from capybase.cluster_repair import verify_plan
    texts = {"caller.py": "old\n"}
    plan = _plan(_op(new="new\n"))
    assert verify_plan(plan, texts, []) == []


def test_verify_rejects_outside_scope():
    """Defense-in-depth for directly-constructed plans: build_repair_
    plan already declines outside-scope ops, so this plan is built by
    hand to exercise the verifier's own scope check."""
    from capybase.cluster_repair import RepairPlan, verify_plan
    plan = RepairPlan(plan_id="t", origin="deterministic",
                      operations=[_op(file="other.py", new="x\n")],
                      evidence=(), scope=("caller.py",),
                      expected_effect="e")
    reasons = verify_plan(plan, {"other.py": "old\n"}, [])
    assert any("outside the plan scope" in r for r in reasons)


def test_verify_rejects_generated_paths():
    from capybase.cluster_repair import verify_plan
    plan = _plan(_op(file="build/gen/x.cpp", new="x\n"),
                 scope=("build/gen/x.cpp",))
    reasons = verify_plan(plan, {"build/gen/x.cpp": "old\n"}, [])
    assert any("forbidden" in r for r in reasons)
    for evil in ("../escape.cpp", ".rebase-agent/x", "/abs/x.cpp"):
        plan = _plan(_op(file=evil, new="x\n"), scope=(evil,))
        reasons = verify_plan(plan, {evil: "old\n"}, [])
        assert any("forbidden" in r for r in reasons), evil


def test_verify_rejects_no_ops():
    """S29-265's recorded nit becomes a check: an application whose
    new_text equals the candidate text is a no-op and rejects."""
    from capybase.cluster_repair import verify_plan
    plan = _plan(_op(new="same\n"))
    reasons = verify_plan(plan, {"caller.py": "same\n"}, [])
    assert any("no-op" in r for r in reasons)


def test_verify_rejects_multiple_ops_per_file():
    """The composable-writer doctrine (the S29-269 review): each
    RepairApplication carries the FULL repaired file and the applier
    writes it whole — a second operation for the same file would
    silently clobber the first. Overlapping or disjoint, the plan
    rejects; the deferred root re-attempts next round."""
    from capybase.cluster_repair import build_repair_plan, verify_plan
    texts = {"caller.py": "a\nb\nc\n"}
    overlapping = [_op(new="a\nb\nc\n", lines=(1, 2)),
                   _op(new="a\nB\nc\n", lines=(2, 3), mech="m2")]
    disjoint = [_op(new="A2\nb\nc\n", lines=(1,)),
                _op(new="a\nb\nC3\n", lines=(3,), mech="m2")]
    for ops in (overlapping, disjoint):
        plan = build_repair_plan(ops, origin="deterministic",
                                 scope=("caller.py",),
                                 expected_effect="e")
        reasons = verify_plan(plan, texts, [])
        assert any("multiple operations for caller.py" in r
                   for r in reasons), ops


def test_verify_enforces_budgets():
    from capybase.cluster_repair import build_repair_plan, verify_plan
    ops = [_op(file=f"f{i}.py", new="x\n", lines=(1,))
           for i in range(6)]
    plan = build_repair_plan(ops, origin="deterministic",
                             scope=tuple(o.file for o in ops),
                             expected_effect="e")
    texts = {o.file: "old\n" for o in ops}
    assert verify_plan(plan, texts, [], max_changed_files=6) == []
    reasons = verify_plan(plan, texts, [], max_changed_files=4)
    assert any("file budget" in r for r in reasons)
    fat = [_op(file="caller.py", new="x\n", lines=tuple(range(1, 500)),
               mech=f"m{i}") for i in range(1)]
    plan2 = build_repair_plan(fat, origin="deterministic",
                              scope=("caller.py",), expected_effect="e")
    reasons2 = verify_plan(plan2, {"caller.py": "old\n"}, [],
                           max_changed_lines=100)
    assert any("change budget" in r for r in reasons2)


def test_verify_rejects_obligation_erasure():
    """The free-form revert, caught at PLAN level (P39(b) generalized
    to multi-operation plans)."""
    from capybase.repair_graph import CandidateEdit
    from capybase.cluster_repair import repair_erases_edits
    edit = CandidateEdit(id="manager.py:2-2", file="manager.py",
                         span=(2, 2), before="    def old(self):",
                         after="    def dflt(self):", provenance="resolver")
    plan = _plan(_op(file="manager.py",
                     new="class M:\n    def old(self):\n"
                         "        return 1\n",
                     mech="typed_FREEFORM"))
    assert repair_erases_edits(plan.operations[0], [edit]) == \
        ["manager.py:2-2"]


def test_m3_declaration_injection_rust_live_shape():
    """S30-118: the M3 remedy hears LIVE rust renderings — the old
    _UNDECLARED_RE covered value/function but not `type` nor the
    compound constructor form, so a rust not-found diagnostic never
    entered the remedy (a missed repair opportunity, never a wrong
    action). The ONE shared shape source (RUST_NOT_FOUND_SYM) now
    extracts the symbol; the injectable rust declaration is the
    target side's use line (the v1 complete-lines-only doctrine)."""
    t_caller = ("use config::Cfg;\n"
                "\n"
                "fn main() {\n"
                "    let c: Cfg = make();\n"
                "}\n")
    c_caller = ("fn main() {\n"          # the use line was lost
                "    let c: Cfg = make();\n"
                "}\n")
    texts = {"caller.rs": c_caller}
    targets = {"caller.rs": t_caller}
    diag = Diagnostic(tool="rustc",
                      message="error[E0412]: cannot find type `Cfg` "
                              "in this scope", symbol="Cfg",
                      path="caller.rs", line=2)
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[], new_diagnostics=[diag])
    cluster = extract_repair_cluster(
        g, "D0:caller.rs:Cfg", candidate_texts=texts)
    apps = attempt_cluster_repairs(
        cluster, graph=g, candidate_texts=texts, target_texts=targets,
        diagnostics=[diag])
    inj = [a for a in apps if a.mechanism == MECH_INJECTION]
    assert inj, "the rust not-found shape must enter the remedy"
    assert "use config::Cfg;" in inj[0].new_text
    assert inj[0].new_text.index("use config::Cfg;") < \
        inj[0].new_text.index("fn main")


def test_rr_f28_coalesced_slice_diagnostic_still_matches():
    """RR-F-28: the D{i} prefix is the diagnostic's index in the FULL
    roots list; a coalesced problem's diagnostics slice re-numbers from
    D0, so every root beyond the first could never match its own key —
    the deterministic stage silently declined and the model task burned
    the call. The matcher compares the STABLE path:symbol tail now."""
    texts = {"manager.py": C_MANAGER, "caller.py": C_CALLER}
    targets = {"manager.py": T_MANAGER, "caller.py": T_CALLER}
    edit = CandidateEdit(
        id="manager.py:2-2", file="manager.py", span=(2, 2),
        before="    def HasDefaultDatabase(self):",
        after="    def GetDefaultDatabase(self):",
        provenance="resolver", obligation_ids=("PC-1",))
    diag = Diagnostic(
        tool="gcc",
        message="'DatabaseManager' has no member 'HasDefaultDatabase'; "
                "did you mean 'GetDefaultDatabase'?",
        symbol="HasDefaultDatabase", path="caller.py", line=4)
    other = Diagnostic(tool="gcc", message="unrelated", symbol="other",
                       path="other.py", line=1)
    # ROOTS order: [other, diag] — the graph indexes diagnostics by the
    # D-prefix, so the D1 key names OUR diagnostic (roots[1])
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[edit], new_diagnostics=[other, diag])
    cluster = extract_repair_cluster(
        g, "D1:caller.py:HasDefaultDatabase", candidate_texts=texts)
    # the coalesced problem's SLICE: diagnostics=[diag] alone — the
    # production shape whose re-numbered D0 broke the old matcher
    apps = attempt_cluster_repairs(
        cluster, graph=g, candidate_texts=texts, target_texts=targets,
        diagnostics=[diag])
    assert apps, "the D1-prefixed key must still find its diagnostic"
    assert "GetDefaultDatabase" in apps[0].new_text


def test_rr12_55_scoped_insertion_sites():
    """RR12-55 (fails pre-fix): three unscoped scans. (1) import_insert_at
    matched the OPENING line of a multiline import — the insertion
    landed INSIDE the unclosed paren/brace list; and a `use` inside
    `#[cfg(test)] mod tests` moved it into the nested scope. (2)
    apply_use_line's last-use scan had the same mod-tests blindness.
    (3) _try_inject_missing_member bound a FORWARD declaration
    (`struct Foo;`) and the brace walk continued into the NEXT struct —
    Foo's member injected into the wrong type. Matches require top
    level depth, multiline imports extend to their closing line, and
    forward declarations are skipped for the definition."""
    from capybase.families import import_insert_at
    from capybase.verification import _try_inject_missing_member as F
    lines = ("import os\nfrom typing import (\n    Any,\n    Optional,\n)\n"
             "def f(): pass\n").split("\n")
    assert import_insert_at(lines) == 5          # AFTER the closing paren
    lines2 = ("use a::b;\n#[cfg(test)]\nmod tests {\n    use super::*;\n}\n").split("\n")
    assert import_insert_at(lines2) == 1         # outside the mod
    from capybase.member_lookup import apply_use_line
    out = apply_use_line("use a::b;\n#[cfg(test)]\nmod tests {\n    use super::*;\n}\n",
                         "use c::d;")
    assert out.index("use c::d;") < out.index("mod tests")
    # the forward declaration is skipped — Foo's member lands in FOO
    whole = ("struct Foo;\nstruct Other {\n    int x;\n};\n"
             "struct Foo {\n    int y;\n};\n")
    inj = F(whole, "'struct Foo' has no member named 'bar'", ["void bar();"])
    assert inj is not None
    assert "int x;\n    void bar();" not in inj       # not into Other
    assert "int y;\n    void bar();" in inj           # into Foo


def test_rr13_11_sync_language_and_multiline_imports():
    """RR13-11 (fails pre-fix on all legs). LEG 1: DECLARATION_SYNC
    hardcoded Python `def name(args):` — a Rust `fn foo(x: i32)` or Go
    `func` sync synthesized PYTHON syntax into the target file. The
    rebuild is verbatim prefix/suffix reconstruction (each line keeps
    its own keyword and tail). LEG 2: _align_gen's permutation branch
    mapped duplicated argument names via list.index (the FIRST
    occurrence), collapsing duplicates onto one capture. LEG 3: the
    python import fallback matched the first line of a MULTILINE
    import (from pkg import (A, ...) — unclosed), injecting a
    syntax-breaking fragment; the scan accumulates until the parens
    balance."""
    from capybase.families import _align_gen, _DEF_LINE_RE
    # LEG 2: duplicate argument names map occurrence-wise
    # occurrence-wise: the second ctx in the new list maps to the
    # SECOND ctx in the old (pre-fix: list.index collapsed it to $a1)
    assert _align_gen(["ctx", "x", "ctx"], ["ctx", "ctx", "x"],
                      literal_check=False) == ("$a1, $a2, $a3",
                                               "$a1, $a3, $a2")
    # LEG 1: the rebuild preserves the Rust shape (no synthetic def/:)
    o = "fn foo(a: i32)"
    m = _DEF_LINE_RE.match(o)
    rebuilt = o[:m.start("args")] + "$a1" + o[m.end("args"):]
    assert rebuilt == "fn foo($a1)"
    # LEG 3: the multiline import fallback accumulates — the
    # BEHAVIORAL witness (RR55-11: the old seat's only evidence was
    # `"_pending" in inspect.getsource(...)` beside a dead binding, the
    # fossil of this abandoned drive — a regression restoring the
    # first-line-only match shipped green). See
    # test_rr55_11_multiline_import_injects_the_balanced_statement.


def test_rr14_15_rewrites_respect_scope_comments_and_strings():
    """RR14-15 (fails pre-fix): _rewrite_identifier was an
    indiscriminate whole-buffer regex — it rewrote COMMENT lines
    (# poll loop comment), STRING literals ("starting poll cycle"),
    and every file in the cluster regardless of the evolution
    relation's applicability ((path, line) pairs the relation itself
    scopes its rewrites to — the field existed and was ignored).
    Comment-led lines are skipped, string spans are masked
    (escape-aware), and target_lines scopes the rewrite; the
    relation-backed candidates carry their applicability into the
    cluster loop (files never named get an empty target set)."""
    from capybase.cluster_repair import _rewrite_identifier
    text = ("def run():\n"
            "    # poll loop comment\n"
            '    logger.info("starting poll cycle")\n'
            "    return poll(1)\n")
    out, changed = _rewrite_identifier(text, "poll", "poll_events")
    assert changed == [4]
    assert "# poll loop comment" in out
    assert '"starting poll cycle"' in out
    assert "return poll_events(1)" in out
    # scoping: only the attested line; an empty set rewrites nothing
    _, ch4 = _rewrite_identifier(text, "poll", "poll_events",
                                 target_lines={4})
    assert ch4 == [4]
    _, ch0 = _rewrite_identifier(text, "poll", "poll_events",
                                 target_lines=set())
    assert ch0 == []
    # escape-aware masking: the quoted occurrence stays, the call goes
    out5, _ = _rewrite_identifier(
        'msg = "say \\"poll\\" now"; x = poll(2)\n', "poll", "P")
    assert '"say \\"poll\\" now"' in out5 and "x = P(2)" in out5
    # whole-word law unchanged
    out6, _ = _rewrite_identifier("poll_events(); poll();\n",
                                  "poll", "P")
    assert "poll_events();" in out6 and " P();" in out6


def test_rr14_15_review_unnamed_files_get_an_empty_set():
    """RR14-15 review catch (fails pre-fix): the applicability wiring
    passed lines_by_path.get(cf.path) — .get's None DEFAULT for a
    file the relation never names meant WHOLE-FILE rewrite, the exact
    cross-file corruption the applicability exists to prevent (the
    comment and the original commit both claimed 'empty target set';
    the code said otherwise). Unnamed files now get a literal empty
    set: the unit rewrite is a no-op, the file never enters capps."""
    from capybase.cluster_repair import _rewrite_identifier
    # the load-bearing unit law: empty set rewrites NOTHING
    out, changed = _rewrite_identifier("poll(1)\npoll(2)\n", "poll",
                                       "P", target_lines=set())
    assert changed == [] and "poll(1)" in out
    # and the caller-level default: simulate the dict the loop builds
    lines_by_path = {"client.py": {84}}       # relation names ONLY client
    target = lines_by_path.get("log_utils.py", set())   # the fixed default
    assert target == set()
    _, ch = _rewrite_identifier("poll(1)\n", "poll", "P",
                                target_lines=target)
    assert ch == []


def test_rr14_15_review_caller_default_is_empty_set():
    """The wiring freeze for the RR14-15 review catch: the cluster
    loop must pass .get(cf.path, set()) — the bare .get default
    (None = whole-file) resurrected the cross-file corruption for
    every file the relation never named."""
    import inspect
    import re
    from capybase import cluster_repair as cr
    src = inspect.getsource(cr)
    assert re.search(
        r"lines_by_path\.get\(cf\.path, set\(\)\)", src), \
        "the applicability lookup must default to an EMPTY set"
    assert not re.search(r"lines_by_path\.get\(cf\.path\)\s*\n", src), \
        "a bare .get(cf.path) reintroduces the whole-file default"


def test_rr20_07_lifetime_quotes_do_not_mask_the_renamer():
    """RR20-07 (fails pre-fix: changed == []): Rust lifetime quotes
    paired with each other in the string scanner and the LAST one
    masked to end-of-line — every identifier after it (OldBuffer) was
    invisible to the rename repair. Lifetimes are code: the scan
    mirrors string_lexer's Family-A lifetime guard."""
    from capybase.cluster_repair import _rewrite_identifier, _string_spans
    ln = "fn parse<'a>(data: &'a [u8], buf: &'a mut OldBuffer) -> usize {"
    # the spans contain no lifetime-pair masking to EOL
    assert all(e < len(ln) - 1 for s, e in _string_spans(ln, rust=True))
    out, changed = _rewrite_identifier(ln + "\n", "OldBuffer", "NewBuffer",
                                      language="rust")
    assert "NewBuffer" in out and changed == [1]   # pre-fix: unchanged []


def test_rr20_07_char_literals_and_other_languages_unchanged():
    """Controls: a real char literal ('X') still masks in rust, python
    single-quoted strings (multi-char AND single) stay masked, and the
    default language keeps today's behavior (python's 'x' pair also
    masks without the rust flag)."""
    from capybase.cluster_repair import _rewrite_identifier
    out, ch = _rewrite_identifier("let c = 'a';\nlet d = 'b';\n", "a", "z",
                                  language="rust")
    assert out == "let c = 'a';\nlet d = 'b';\n" and ch == []
    out2, ch2 = _rewrite_identifier("x = 'hello OldBuffer world'\n",
                                    "OldBuffer", "NewBuffer",
                                    language="python")
    assert "OldBuffer" in out2 and ch2 == []
    out3, ch3 = _rewrite_identifier("s = 'OldBuffer'\n", "OldBuffer", "N")
    assert "OldBuffer" in out3 and ch3 == []  # default lang: masked as today


def test_rr55_11_multiline_import_injects_the_balanced_statement():
    """RR55-11: the RR13-11 LEG-3 law (the python import fallback's
    multiline accumulation — the scan continues until the parens
    balance) had NO behavioral witness anywhere in tests/ (the only
    evidence was a source-substring assert beside a dead binding).
    The drive: a candidate that LOST a 3-line ``from util import
    (helper, helper2,)`` while another cluster file still carries it;
    the undeclared-symbol diagnostic names ``helper``. The injected
    declaration is the COMPLETE balanced statement — one joined line,
    parens balanced, both names present, inserted after the last
    import and before the use — never the syntax-breaking first-line
    fragment the pre-RR13-11 scan injected."""
    from capybase.cluster_repair import attempt_cluster_repairs
    from capybase.repair_graph import ClusterFile, RepairCluster
    from capybase.causal_validation import Diagnostic

    class _G:
        def files_defining_in_candidate(self, sym):
            return []

    diag = Diagnostic(
        tool="gcc", path="app.py", symbol="helper",
        message="error: 'helper' undeclared", line=3)
    cluster = RepairCluster(
        diagnostic="D0:app.py:helper",
        symbols=("helper",), edits=(), obligations=(), residuals=(),
        files=(ClusterFile(path="app.py", why=(), snippet=""),),
        context_chars=0, capped=False)
    candidate = "import os\n\n\ndef use():\n    return helper(1)\n"
    other = ("from util import (\n    helper,\n    helper2,\n)\n\n"
             "def other(): pass\n")
    apps = attempt_cluster_repairs(
        cluster, graph=_G(),
        candidate_texts={"app.py": candidate, "lib.py": other},
        target_texts={"app.py": "import os\n", "lib.py": other},
        diagnostics=[diag])
    assert len(apps) == 1, [a.mechanism for a in apps]
    app = apps[0]
    assert app.file == "app.py" and app.mechanism == "declaration_injection"
    injected = next(
        ln for ln in app.new_text.splitlines() if ln.startswith("from util"))
    # the COMPLETE statement, balanced, both names — the joined
    # accumulation, not the first line
    assert injected == "from util import ( helper, helper2, )", injected
    assert injected.count("(") == injected.count(")")
    # and it lands before the use that needs it, after the last import
    lines = app.new_text.splitlines()
    assert lines.index(injected) < lines.index("    return helper(1)")
    assert lines.index("import os") < lines.index(injected)


# ---------------------------------------------------------------------------
# The substring rewrite answers the text and the lines it touched

def test_the_substring_rewrite_answers_text_and_lines():
    """One walk serves the applier's call rewrites and the projection:
    the text it rewrites, and the 1-based lines of the ORIGINAL text
    the rewritten occurrences span — every occurrence's, sorted."""
    from capybase.cluster_repair import _rewrite_substring

    text = ("a()\nb(\n    x,\n)\na()\n")
    old = "b(\n    x,\n)"
    # unscoped: the one occurrence spans lines 2-4
    out, changed = _rewrite_substring(text, old, "b(y)")
    assert out == "a()\nb(y)\na()\n"
    assert changed == [2, 3, 4]
    # scoped to a line the occurrence touches
    out, changed = _rewrite_substring(
        text, "a()", "c()", {1, 5})
    assert out == "c()\nb(\n    x,\n)\nc()\n"
    assert changed == [1, 5]
    # scoped past every occurrence: nothing rewritten, nothing declared
    out, changed = _rewrite_substring(text, "a()", "c()", {3})
    assert out == text and changed == []
    # a multi-line occurrence rewrites whole when one of its lines is named
    out, changed = _rewrite_substring(text, old, "b(y)", {3})
    assert out == "a()\nb(y)\na()\n" and changed == [2, 3, 4]
